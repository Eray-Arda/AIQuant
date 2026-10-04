"""WP1 negative, boundary and branch tests for ``aiquant.storage.catalog``.

Covers run-manifest validation, DuckDB view creation (hash verification, glob characters, view
names), derived-cache behaviour (stale, corrupt, crashed writes) and cache-key input validation.
"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
import pytest

import aiquant.storage.catalog as catalog_module
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.catalog import (
    DerivedCache,
    ResolvedTable,
    RunManifest,
    cache_key,
    create_release_view,
    create_views,
    latest_release_id,
    resolve_run,
)
from aiquant.storage.errors import (
    ChecksumMismatchError,
    StaleCacheError,
    StorageError,
    UnresolvedTableError,
)
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

from .conftest import COMMIT, ingest_kwargs

OK = CheckResult(passed=True, summary="ok", details={"rows": 3})


@pytest.fixture
def snapshot_id(store: SnapshotStore) -> str:
    return store.ingest_file(
        "simfin",
        b"a\n1\n",
        original_filename="x.csv",
        **ingest_kwargs(),  # type: ignore[arg-type]
    ).snapshot_id


def _publish(
    registry: Registry,
    tmp_path: Path,
    snapshot_id: str,
    *,
    version: str = "v1",
    table: str = "prices",
    values: list[int] | None = None,
    root_name: str = "normalized",
    parts: int = 1,
) -> str:
    """Publish a release of ``parts`` parquet files (values split round-robin)."""
    values = list(range(3)) if values is None else values
    work = tmp_path / f"work_{table}_{version}"
    work.mkdir()
    files = []
    for part in range(parts):
        path = work / f"part-{part}.parquet"
        pl.DataFrame({"x": values[part::parts]}, schema={"x": pl.Int64}).write_parquet(path)
        files.append(path)
    coverage = work / "coverage.txt"
    coverage.write_text("coverage\n")
    return publish_release(
        registry,
        table_name=table,
        version=version,
        parquet_files=files,
        input_snapshot_ids=[snapshot_id],
        schema_check=OK,
        duplicate_reconciliation=OK,
        coverage_report_path=coverage,
        code_commit=COMMIT,
        published_at_utc=datetime(2026, 10, 4, tzinfo=UTC),
        normalized_root=tmp_path / root_name,
        raw_root=tmp_path / "raw",
    ).release_id


@pytest.fixture
def con() -> Any:
    connection = duckdb.connect(":memory:")
    yield connection
    connection.close()


# -- ResolvedTable / RunManifest -----------------------------------------------------------------


def test_run_manifest_requires_sorted_unique_logical_names() -> None:
    a = ResolvedTable("a", "snapshot", "simfin-0123456789abcdef")
    b = ResolvedTable("b", "snapshot", "simfin-0123456789abcdef")
    RunManifest((a, b))
    RunManifest(())
    for bad in ((b, a), (a, a)):
        with pytest.raises(ValueError, match="unique logical names, sorted"):
            RunManifest(bad)


def test_run_manifest_get_and_to_dict() -> None:
    a = ResolvedTable("a", "release", "t@v1")
    manifest = RunManifest((a,))
    assert manifest.get("a") is a
    with pytest.raises(UnresolvedTableError, match="'zzz' is not in this run manifest"):
        manifest.get("zzz")
    assert manifest.to_dict() == {
        "tables": [{"logical_name": "a", "kind": "release", "resolved_id": "t@v1"}]
    }
    assert RunManifest(()).to_json() == '{"tables":[]}'


def test_run_manifest_json_is_canonical_and_data_version_is_its_sha256() -> None:
    manifest = RunManifest(
        (
            ResolvedTable("a", "release", "t@v1"),
            ResolvedTable("b", "snapshot", "s-0123456789abcdef"),
        )
    )
    text = manifest.to_json()
    assert text == (
        '{"tables":[{"kind":"release","logical_name":"a","resolved_id":"t@v1"},'
        '{"kind":"snapshot","logical_name":"b","resolved_id":"s-0123456789abcdef"}]}'
    )
    assert manifest.data_version == hashlib.sha256(text.encode()).hexdigest()
    assert RunManifest(()).data_version == hashlib.sha256(b'{"tables":[]}').hexdigest()


def test_data_version_changes_with_any_binding_change() -> None:
    base = RunManifest((ResolvedTable("a", "release", "t@v1"),))
    variants = [
        RunManifest((ResolvedTable("a", "release", "t@v2"),)),
        RunManifest((ResolvedTable("a", "snapshot", "t@v1"),)),
        RunManifest((ResolvedTable("b", "release", "t@v1"),)),
        RunManifest((ResolvedTable("a", "release", "t@v1"), ResolvedTable("b", "release", "t@v1"))),
        RunManifest(()),
    ]
    versions = {m.data_version for m in [base, *variants]}
    assert len(versions) == 6


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "malformed run manifest"),
        ('"x"', "malformed run manifest"),
        ("null", "malformed run manifest"),
        ("{}", "malformed run manifest"),
        ('{"tables": {}}', "malformed run manifest"),
        ('{"tables": "x"}', "malformed run manifest"),
        ('{"tables": [], "extra": 1}', "malformed run manifest"),
        ('{"tables": [1]}', "malformed run manifest entry"),
        ('{"tables": [[]]}', "malformed run manifest entry"),
        ('{"tables": [{}]}', "malformed run manifest entry"),
        (
            '{"tables": [{"logical_name": "a", "kind": "release", "resolved_id": "x", "z": 1}]}',
            "malformed run manifest entry",
        ),
        (
            '{"tables": [{"logical_name": "a", "kind": "view", "resolved_id": "x"}]}',
            "unknown table kind 'view'",
        ),
        (
            '{"tables": [{"logical_name": "b", "kind": "release", "resolved_id": "x"},'
            '{"logical_name": "a", "kind": "release", "resolved_id": "x"}]}',
            "unique logical names, sorted",
        ),
        (
            '{"tables": [{"logical_name": "a", "kind": "release", "resolved_id": "x"},'
            '{"logical_name": "a", "kind": "release", "resolved_id": "y"}]}',
            "unique logical names, sorted",
        ),
        ("{not json", "Expecting property name"),
        ("", "Expecting value"),
    ],
)
def test_run_manifest_from_json_rejects_malformed_input(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RunManifest.from_json(text)


def test_run_manifest_json_round_trip_keeps_identity_and_data_version() -> None:
    manifest = RunManifest(
        (
            ResolvedTable("a", "release", "t@v1"),
            ResolvedTable("b", "snapshot", "s-0123456789abcdef"),
        )
    )
    again = RunManifest.from_json(manifest.to_json())
    assert again == manifest
    assert again.data_version == manifest.data_version


# -- resolve_run -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reference",
    ["", "prices", "latest", "LATEST", "prices@", "@v1", "prices@v9", "a@b@c", "../x@y", " "],
)
def test_resolve_run_refuses_unknown_or_inexact_references(
    registry: Registry, tmp_path: Path, snapshot_id: str, reference: str
) -> None:
    _publish(registry, tmp_path, snapshot_id)
    with pytest.raises(UnresolvedTableError):
        resolve_run(registry, {"prices": reference})


@pytest.mark.parametrize(
    "reference",
    ["simfin-0123456789abcdef", "simfin-0123456789ABCDEF", "simfin-0123", "x-0123456789abcdef0"],
)
def test_resolve_run_refuses_unregistered_or_malformed_snapshot_ids(
    registry: Registry, snapshot_id: str, reference: str
) -> None:
    with pytest.raises(UnresolvedTableError):
        resolve_run(registry, {"raw": reference})


@pytest.mark.parametrize(
    "name", ["", "A", "Prices", "1a", "_a", "a-b", "a b", "a.b", "a" * 65, "é"]
)
def test_resolve_run_refuses_invalid_logical_names(
    registry: Registry, snapshot_id: str, name: str
) -> None:
    with pytest.raises(UnresolvedTableError, match="invalid logical table name"):
        resolve_run(registry, {name: snapshot_id})


@pytest.mark.parametrize("name", ["a", "a" * 64, "a_1", "z9_"])
def test_resolve_run_accepts_boundary_logical_names(
    registry: Registry, snapshot_id: str, name: str
) -> None:
    assert resolve_run(registry, {name: snapshot_id}).get(name).resolved_id == snapshot_id


def test_resolve_run_with_no_requests_is_an_error(registry: Registry) -> None:
    with pytest.raises(UnresolvedTableError, match="at least one logical table"):
        resolve_run(registry, {})


def test_resolve_run_is_all_or_nothing_and_error_names_the_table(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    with pytest.raises(UnresolvedTableError, match="'zz_bad'"):
        resolve_run(registry, {"a_ok": release_id, "zz_bad": "prices@v9"})


def test_resolve_run_sorts_and_is_independent_of_request_order(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    one = resolve_run(registry, {"b": snapshot_id, "a": release_id})
    two = resolve_run(registry, {"a": release_id, "b": snapshot_id})
    assert one == two
    assert one.data_version == two.data_version
    assert [t.logical_name for t in one.tables] == ["a", "b"]


def test_resolve_run_kinds(registry: Registry, tmp_path: Path, snapshot_id: str) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    manifest = resolve_run(registry, {"r": release_id, "s": snapshot_id})
    assert manifest.get("r").kind == "release"
    assert manifest.get("s").kind == "snapshot"


def test_latest_release_id_is_publication_order_not_version_order(
    registry: Registry, tmp_path: Path, snapshot_id: str
) -> None:
    _publish(registry, tmp_path, snapshot_id, version="v2")
    _publish(registry, tmp_path, snapshot_id, version="v1")  # a later publication of an older label
    _publish(registry, tmp_path, snapshot_id, table="other", version="v9")
    assert latest_release_id(registry, "prices") == "prices@v1"
    assert latest_release_id(registry, "other") == "other@v9"
    with pytest.raises(UnresolvedTableError, match="'nope' has no published release"):
        latest_release_id(registry, "nope")


# -- DuckDB views ------------------------------------------------------------------------------


def test_view_returns_exactly_the_published_rows(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id, values=[5, 1, 3])
    name = create_release_view(con, registry, release_id, normalized_root=tmp_path / "normalized")
    assert name == "prices"  # default: the release's table name
    assert con.sql("SELECT x FROM prices ORDER BY x").fetchall() == [(1,), (3,), (5,)]


def test_view_over_a_release_with_several_files_unions_them(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id, values=list(range(10)), parts=3)
    create_release_view(con, registry, release_id, normalized_root=tmp_path / "normalized")
    assert con.sql("SELECT sum(x), count(*) FROM prices").fetchone() == (45, 10)


def test_view_is_replaced_not_duplicated_and_custom_names_work(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    v1 = _publish(registry, tmp_path, snapshot_id, version="v1", values=[1])
    v2 = _publish(registry, tmp_path, snapshot_id, version="v2", values=[1, 2])
    root = tmp_path / "normalized"
    create_release_view(con, registry, v1, normalized_root=root, view_name="current")
    assert con.sql("SELECT count(*) FROM current").fetchone() == (1,)
    create_release_view(con, registry, v2, normalized_root=root, view_name="current")
    assert con.sql("SELECT count(*) FROM current").fetchone() == (2,)


def test_create_views_only_builds_release_entries_and_names_them_logically(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    root = tmp_path / "normalized"
    only_snapshot = resolve_run(registry, {"raw": snapshot_id})
    assert create_views(con, registry, only_snapshot, normalized_root=root) == []
    mixed = resolve_run(registry, {"px": release_id, "raw": snapshot_id})
    assert create_views(con, registry, mixed, normalized_root=root) == ["px"]
    assert con.sql("SELECT count(*) FROM px").fetchone() == (3,)
    with pytest.raises(duckdb.CatalogException):
        con.sql("SELECT * FROM raw")


def test_view_for_unknown_release_is_unresolved(registry: Registry, con: Any) -> None:
    with pytest.raises(UnresolvedTableError, match="'prices@v1' is not registered"):
        create_release_view(con, registry, "prices@v1")


@pytest.mark.parametrize(
    "bad", ["", "A", "1x", "x y", "x;drop table t", "x-y", 'x"y', "x.y", "a" * 65, "x\n", "é"]
)
def test_invalid_view_names_are_rejected(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any, bad: str
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    with pytest.raises(ValueError, match="invalid view name"):
        create_release_view(
            con, registry, release_id, normalized_root=tmp_path / "normalized", view_name=bad
        )
    assert con.sql("SHOW TABLES").fetchall() == []


@pytest.mark.parametrize("glob", ["*", "?", "["])
def test_glob_characters_in_the_path_are_refused(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any, glob: str
) -> None:
    root_name = f"zone{glob}x"
    release_id = _publish(registry, tmp_path, snapshot_id, root_name=root_name)
    with pytest.raises(ValueError, match="glob characters"):
        create_release_view(con, registry, release_id, normalized_root=tmp_path / root_name)
    with pytest.raises(ValueError, match="glob characters"):
        create_release_view(
            con, registry, release_id, normalized_root=tmp_path / root_name, verify=False
        )
    assert con.sql("SHOW TABLES").fetchall() == []


def test_glob_characters_are_refused_through_create_views_too(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    root_name = "zone[1]"
    release_id = _publish(registry, tmp_path, snapshot_id, root_name=root_name)
    manifest = resolve_run(registry, {"px": release_id})
    with pytest.raises(ValueError, match="glob characters"):
        create_views(con, registry, manifest, normalized_root=tmp_path / root_name)


def test_square_brackets_do_not_expand_into_other_files(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    """The reason for the refusal: ``zone[12]`` would otherwise glob-match ``zone1``/``zone2``."""
    wrong = tmp_path / "zone1" / "prices" / "v1"
    wrong.mkdir(parents=True)
    pl.DataFrame({"x": [999]}).write_parquet(wrong / "part-0.parquet")
    release_id = _publish(registry, tmp_path, snapshot_id, root_name="zone[12]")
    with pytest.raises(ValueError, match="glob characters"):
        create_release_view(
            con, registry, release_id, normalized_root=tmp_path / "zone[12]", verify=False
        )


def test_tampered_file_fails_verification_and_no_view_is_created(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    target = tmp_path / "normalized" / "prices" / "v1" / "part-0.parquet"
    original = target.read_bytes()
    target.chmod(0o644)
    for tampered in (
        original[:-1] + bytes([original[-1] ^ 1]),  # one bit, same size
        original + b"\x00",  # appended
        original[:-4],  # truncated
        b"",
    ):
        target.write_bytes(tampered)
        with pytest.raises(ChecksumMismatchError, match="expected sha256="):
            create_release_view(con, registry, release_id, normalized_root=tmp_path / "normalized")
        assert con.sql("SHOW TABLES").fetchall() == []
    target.write_bytes(original)  # restored bytes verify again
    create_release_view(con, registry, release_id, normalized_root=tmp_path / "normalized")
    assert con.sql("SELECT count(*) FROM prices").fetchone() == (3,)


def test_missing_release_file_fails_verification(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    (tmp_path / "normalized" / "prices" / "v1" / "part-0.parquet").unlink()
    with pytest.raises(ChecksumMismatchError, match="release file missing"):
        create_release_view(con, registry, release_id, normalized_root=tmp_path / "normalized")


def test_wrong_normalized_root_is_a_visible_failure(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    with pytest.raises(ChecksumMismatchError, match="release file missing"):
        create_release_view(con, registry, release_id, normalized_root=tmp_path / "elsewhere")


def test_verification_can_be_disabled_explicitly_and_then_reads_whatever_is_there(
    registry: Registry, tmp_path: Path, snapshot_id: str, con: Any
) -> None:
    release_id = _publish(registry, tmp_path, snapshot_id)
    target = tmp_path / "normalized" / "prices" / "v1" / "part-0.parquet"
    target.chmod(0o644)
    pl.DataFrame({"x": [7]}, schema={"x": pl.Int64}).write_parquet(target)
    create_release_view(
        con, registry, release_id, normalized_root=tmp_path / "normalized", verify=False
    )
    assert con.sql("SELECT x FROM prices").fetchall() == [(7,)]  # documented opt-out
    target.unlink()
    with pytest.raises(duckdb.IOException):
        create_release_view(
            con, registry, release_id, normalized_root=tmp_path / "normalized", verify=False
        )


# -- derived cache --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["", ".", "..", "../x", "a/b", "a\\b", ".hidden", "-lead", "a b", "a\n", "é", "a" * 129]
)
def test_invalid_cache_names_are_rejected_on_every_operation(tmp_path: Path, name: str) -> None:
    cache = DerivedCache(tmp_path / "c")
    with pytest.raises(ValueError, match="invalid cache name"):
        cache.put(name, "k", b"x")
    with pytest.raises(ValueError, match="invalid cache name"):
        cache.get(name, "k")
    with pytest.raises(ValueError, match="invalid cache name"):
        cache.invalidate(name)
    assert not (tmp_path / "c").exists()


@pytest.mark.parametrize("name", ["a", "a" * 128, "a.b-c_d", "0", "A1"])
def test_boundary_cache_names_are_accepted(tmp_path: Path, name: str) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put(name, "k", b"x")
    assert cache.get(name, "k") == b"x"


@pytest.mark.parametrize("key", ["", " ", "\t\n"])
def test_put_rejects_blank_key_and_stores_nothing(tmp_path: Path, key: str) -> None:
    cache = DerivedCache(tmp_path / "c")
    with pytest.raises(ValueError, match="key must be a non-empty string"):
        cache.put("m", key, b"x")
    assert not (tmp_path / "c").exists()


def test_get_on_a_cold_cache_is_a_miss_not_an_error(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "never_created")
    assert cache.get("anything", "k") is None
    assert not (tmp_path / "never_created").exists()  # reading does not create directories


def test_invalidate_of_unknown_name_and_double_invalidate_are_noops(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.invalidate("never_stored")
    cache.put("m", "k", b"x")
    cache.invalidate("m")
    cache.invalidate("m")
    assert cache.get("m", "k") is None


def test_empty_payload_is_cacheable_and_distinct_from_a_miss(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"")
    assert cache.get("m", "k") == b""


def test_names_are_independent_namespaces(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("a", "key-a", b"A")
    cache.put("b", "key-b", b"B")
    assert cache.get("a", "key-a") == b"A"
    assert cache.get("b", "key-b") == b"B"
    with pytest.raises(StaleCacheError):
        cache.get("a", "key-b")
    cache.invalidate("a")
    assert cache.get("b", "key-b") == b"B"


@pytest.mark.parametrize("asked", ["", " ", "K", "k ", "key-2"])
def test_any_different_key_string_is_stale_including_blank_ones(tmp_path: Path, asked: str) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"payload")
    with pytest.raises(StaleCacheError):
        cache.get("m", asked)


def test_put_replaces_and_the_old_key_becomes_stale(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k1", b"one")
    cache.put("m", "k2", b"two-longer")
    assert cache.get("m", "k2") == b"two-longer"
    with pytest.raises(StaleCacheError):
        cache.get("m", "k1")
    cache.put("m", "k2", b"short")  # same key, new payload: replaced
    assert cache.get("m", "k2") == b"short"


def test_corrupt_payload_is_a_checksum_mismatch_not_data(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"good")
    payload = tmp_path / "c" / "m" / "payload.bin"
    for corrupt in (b"evil", b"", b"goodx", b"goo", b"gooe"):
        payload.write_bytes(corrupt)
        with pytest.raises(ChecksumMismatchError, match="does not match its hash"):
            cache.get("m", "k")


def test_missing_payload_with_an_entry_is_a_checksum_mismatch(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"good")
    (tmp_path / "c" / "m" / "payload.bin").unlink()
    with pytest.raises(ChecksumMismatchError, match="cache payload missing"):
        cache.get("m", "k")


def test_stale_key_is_reported_before_payload_corruption(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"good")
    (tmp_path / "c" / "m" / "payload.bin").write_bytes(b"evil")
    with pytest.raises(StaleCacheError):
        cache.get("m", "other")


@pytest.mark.parametrize(
    "entry_text", ["not json", "[]", "{}", '{"key": "k"}', '{"key": "k", "sha256": 5}', "null"]
)
def test_corrupt_entry_file_never_returns_data(tmp_path: Path, entry_text: str) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k", b"good")
    (tmp_path / "c" / "m" / "entry.json").write_text(entry_text)
    result: bytes | None = None
    with pytest.raises((StorageError, ValueError, KeyError, TypeError)):
        result = cache.get("m", "k")
    assert result is None


def test_crash_between_removing_the_entry_and_rewriting_it_reads_as_a_miss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "k1", b"old payload")
    calls = {"n": 0}
    real = catalog_module._atomic_replace

    def crash_on_second(path: Path, data: bytes) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # payload written, entry.json not yet
            raise RuntimeError("simulated crash")
        real(path, data)

    monkeypatch.setattr("aiquant.storage.catalog._atomic_replace", crash_on_second)
    with pytest.raises(RuntimeError, match="simulated crash"):
        cache.put("m", "k2", b"new payload")
    monkeypatch.undo()
    # A half-written replacement must never be served under the old key or the new one.
    assert cache.get("m", "k1") is None
    assert cache.get("m", "k2") is None
    assert [p.name for p in (tmp_path / "c" / "m").iterdir()] == ["payload.bin"]


def test_failed_atomic_write_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = DerivedCache(tmp_path / "c")

    def failing_replace(src: object, dst: object) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("aiquant.storage.catalog.os.replace", failing_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        cache.put("m", "k", b"x")
    monkeypatch.undo()
    assert list((tmp_path / "c" / "m").iterdir()) == []


def test_cache_entry_layout_on_disk(tmp_path: Path) -> None:
    cache = DerivedCache(tmp_path / "c")
    cache.put("m", "the-key", b"payload")
    assert sorted(p.name for p in (tmp_path / "c" / "m").iterdir()) == ["entry.json", "payload.bin"]
    entry = json.loads((tmp_path / "c" / "m" / "entry.json").read_text())
    assert entry == {
        "key": "the-key",
        "sha256": hashlib.sha256(b"payload").hexdigest(),
        "byte_size": 7,
    }


# -- cache_key -----------------------------------------------------------------------------------


@pytest.mark.parametrize("index", range(5))
@pytest.mark.parametrize("blank", ["", " ", "\t\n", None, 5, b"x"])
def test_cache_key_rejects_blank_or_non_string_parts(index: int, blank: object) -> None:
    args: list[Any] = ["d", "o", "u", "s", "h"]
    args[index] = blank
    with pytest.raises(ValueError, match="must be a non-empty string"):
        cache_key(*args)


def test_cache_key_error_names_the_offending_part() -> None:
    parts = ["data_version", "operator_version", "universe_version", "split_version", "spec_hash"]
    for index, name in enumerate(parts):
        args = ["d", "o", "u", "s", "h"]
        args[index] = ""
        with pytest.raises(ValueError, match=f"{name} must be"):
            cache_key(*args)


def test_cache_key_is_a_lowercase_64_hex_string() -> None:
    key = cache_key("d", "o", "u", "s", "h")
    assert len(key) == 64
    assert key == key.lower()
    assert set(key) <= set("0123456789abcdef")


def test_cache_key_has_no_concatenation_ambiguity_across_every_boundary() -> None:
    base = ["ab", "cd", "ef", "gh", "ij"]
    seen = {cache_key(*base)}
    for boundary in range(4):
        shifted = list(base)
        shifted[boundary] = shifted[boundary][:-1]
        shifted[boundary + 1] = base[boundary][-1] + shifted[boundary + 1]
        key = cache_key(*shifted)
        assert key not in seen
        seen.add(key)
    # separators and quotes inside values cannot forge another tuple either
    assert cache_key('a","operator_version":"b', "c", "u", "s", "h") != cache_key(
        "a", "b", "c", "u", "s"
    )


def test_cache_key_parts_are_not_interchangeable() -> None:
    assert cache_key("x", "y", "u", "s", "h") != cache_key("y", "x", "u", "s", "h")
    assert cache_key("u", "u", "u", "u", "u") != cache_key("u", "u", "u", "u", "v")
