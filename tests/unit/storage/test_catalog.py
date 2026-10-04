"""WP1 builder smoke tests for the catalog: run manifest, DuckDB views, cache keys."""

import stat
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.catalog import (
    DerivedCache,
    RunManifest,
    cache_key,
    create_release_view,
    create_views,
    latest_release_id,
    resolve_run,
)
from aiquant.storage.errors import ChecksumMismatchError, StaleCacheError, UnresolvedTableError
from aiquant.storage.reasons import MissingReason
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

from .conftest import COMMIT, ingest_kwargs

OK = CheckResult(passed=True, summary="ok", details={"rows": 3})


def _release(registry: Registry, tmp_path: Path, snapshot_id: str, version: str, rows: int) -> str:
    parquet = tmp_path / f"src_{version}" / "part.parquet"
    parquet.parent.mkdir()
    pl.DataFrame({"x": list(range(rows))}).write_parquet(parquet)
    coverage = tmp_path / f"cov_{version}.txt"
    coverage.write_text("coverage\n")
    return publish_release(
        registry,
        table_name="prices",
        version=version,
        parquet_files=[parquet],
        input_snapshot_ids=[snapshot_id],
        schema_check=OK,
        duplicate_reconciliation=OK,
        coverage_report_path=coverage,
        code_commit=COMMIT,
        published_at_utc=datetime(2026, 10, 4, tzinfo=UTC),
        normalized_root=tmp_path / "normalized",
        raw_root=tmp_path / "raw",
    ).release_id


@pytest.fixture
def snapshot_id(store: SnapshotStore) -> str:
    return store.ingest_file(
        "simfin",
        b"a\n1\n",
        original_filename="x.csv",
        **ingest_kwargs(),  # type: ignore[arg-type]
    ).snapshot_id


def test_resolve_run_binds_exact_ids(registry: Registry, tmp_path: Path, snapshot_id: str) -> None:
    release_id = _release(registry, tmp_path, snapshot_id, "v1", 3)
    manifest = resolve_run(registry, {"prices": release_id, "raw_prices": snapshot_id})
    assert [(t.logical_name, t.kind, t.resolved_id) for t in manifest.tables] == [
        ("prices", "release", release_id),
        ("raw_prices", "snapshot", snapshot_id),
    ]
    assert manifest.get("prices").resolved_id == release_id
    assert RunManifest.from_json(manifest.to_json()) == manifest
    assert len(manifest.data_version) == 64
    # A different binding gives a different data_version.
    other = resolve_run(registry, {"prices": release_id})
    assert other.data_version != manifest.data_version


def test_resolve_run_refuses_inexact_or_unknown_references(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    _release(registry, tmp_path, snapshot_id, "v1", 3)
    for bad in ["prices", "latest", "prices@v9", "simfin-0123456789abcdef", ""]:
        with pytest.raises(UnresolvedTableError):
            resolve_run(registry, {"prices": bad})
    with pytest.raises(UnresolvedTableError):
        resolve_run(registry, {})
    with pytest.raises(UnresolvedTableError):
        resolve_run(registry, {"Bad Name": snapshot_id})
    with pytest.raises(UnresolvedTableError):
        resolve_run(registry, {"prices": snapshot_id}).get("missing")


def test_latest_release_id_pins_explicitly(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    with pytest.raises(UnresolvedTableError):
        latest_release_id(registry, "prices")
    _release(registry, tmp_path, snapshot_id, "v1", 3)
    _release(registry, tmp_path, snapshot_id, "v2", 5)
    assert latest_release_id(registry, "prices") == "prices@v2"


def test_view_over_resolved_release_and_hash_verification(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    v1 = _release(registry, tmp_path, snapshot_id, "v1", 3)
    v2 = _release(registry, tmp_path, snapshot_id, "v2", 5)
    root = tmp_path / "normalized"
    con = duckdb.connect(":memory:")
    try:
        manifest = resolve_run(registry, {"prices": v1, "prices_next": v2, "raw": snapshot_id})
        assert create_views(con, registry, manifest, normalized_root=root) == [
            "prices",
            "prices_next",
        ]
        assert con.sql("SELECT count(*) FROM prices").fetchone() == (3,)
        assert con.sql("SELECT count(*) FROM prices_next").fetchone() == (5,)
        with pytest.raises(UnresolvedTableError):
            create_release_view(con, registry, "prices@v9", normalized_root=root)
        with pytest.raises(ValueError, match="invalid view name"):
            create_release_view(con, registry, v1, normalized_root=root, view_name="x; DROP")
        # Tamper with a published file: verification fails visibly, the view is not rebuilt.
        target = root / "prices" / "v1" / "part.parquet"
        target.chmod(0o644)
        pl.DataFrame({"x": [1]}).write_parquet(target)
        with pytest.raises(ChecksumMismatchError):
            create_release_view(con, registry, v1, normalized_root=root, view_name="again")
        target.unlink()
        with pytest.raises(ChecksumMismatchError, match="missing"):
            create_release_view(con, registry, v1, normalized_root=root, view_name="again")
    finally:
        con.close()


def test_cache_key_is_stable_hex_and_sensitive_to_every_part() -> None:
    args = ("d1", "o1", "u1", "s1", "h1")
    base = cache_key(*args)
    assert base == cache_key(*args)
    assert len(base) == 64
    int(base, 16)
    for index in range(5):
        changed = list(args)
        changed[index] += "x"
        assert cache_key(*changed) != base, index
    # No concatenation ambiguity: moving a character between neighbours changes the key.
    assert cache_key("ab", "c", "u1", "s1", "h1") != cache_key("a", "bc", "u1", "s1", "h1")
    for index in range(5):
        empty = list(args)
        empty[index] = " "
        with pytest.raises(ValueError, match="non-empty"):
            cache_key(*empty)


def test_stale_cache_fails_visibly_and_never_returns_data(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "features")
    key_a = cache_key("data-1", "op-1", "uni-1", "split-1", "spec-1")
    key_b = cache_key("data-2", "op-1", "uni-1", "split-1", "spec-1")  # vendor revision changed
    assert cache.get("momentum", key_a) is None  # miss, not an error
    cache.put("momentum", key_a, b"payload-a")
    assert cache.get("momentum", key_a) == b"payload-a"
    with pytest.raises(StaleCacheError, match=key_a):
        cache.get("momentum", key_b)
    cache.put("momentum", key_b, b"payload-b")  # explicit recompute replaces the entry
    assert cache.get("momentum", key_b) == b"payload-b"
    with pytest.raises(StaleCacheError):
        cache.get("momentum", key_a)
    cache.invalidate("momentum")
    assert cache.get("momentum", key_b) is None
    cache.invalidate("momentum")  # idempotent


def test_corrupt_cache_payload_is_detected(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "features")
    cache.put("m", "k", b"good")
    (tmp_path / "features" / "m" / "payload.bin").write_bytes(b"evil")
    with pytest.raises(ChecksumMismatchError):
        cache.get("m", "k")
    with pytest.raises(ValueError, match="invalid cache name"):
        cache.get("../escape", "k")


def test_missing_reason_vocabulary_matches_guide() -> None:
    # [G p.7]: pre-listing, no trade, outage, late publication, schema error, terminated, unknown
    assert {r.value for r in MissingReason} == {
        "pre_listing", "no_trade", "outage", "late_publication",
        "schema_error", "terminated", "unknown",
    }  # fmt: skip
    assert MissingReason("terminated") is MissingReason.TERMINATED


def test_published_release_files_are_read_only(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    _release(registry, tmp_path, snapshot_id, "v1", 2)
    mode = stat.S_IMODE((tmp_path / "normalized" / "prices" / "v1" / "part.parquet").stat().st_mode)
    assert mode == 0o444
