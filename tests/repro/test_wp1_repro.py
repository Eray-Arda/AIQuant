"""WP1 reproducibility tests [plan section 6: "Run twice -> identical output hashes"; G p.26].

* The same fixture files ingested twice into two fresh roots give identical manifests (and,
  with identical injected arguments, identical raw trees and registry dumps). When provenance
  arguments differ, only the allowed provenance fields differ.
* A release published twice in separate roots with an identical injected clock gives identical
  release records, ``release.json`` bytes, Parquet bytes and registry contents.
* The same holds across processes with different ``PYTHONHASHSEED``.
"""

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import textwrap
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from aiquant.registry.sqlite_events import Registry, ReleaseRecord, SourceSnapshot
from aiquant.storage.catalog import cache_key, resolve_run
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

REPO = Path(__file__).resolve().parents[2]
HAND_FIXTURES = sorted((REPO / "tests" / "fixtures" / "hand" / "wp3").glob("*.yaml"))

CLOCK = datetime(2026, 10, 4, 10, 0, 0, tzinfo=UTC)
FETCHED_AT = datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC)
PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)
COMMIT = "0123456789abcdef0123456789abcdef01234567"

PROVENANCE_FIELDS = {
    "url",
    "fetched_at",
    "schema_version",
    "license_note",
    "coverage",
    "adapter_commit",
}
CONTENT_FIELDS = {"snapshot_id", "provider", "sha256", "byte_size", "row_count", "row_count_basis"}


@pytest.fixture(scope="module")
def input_files(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[str, Path]]:
    """(source, path) pairs: real hand-fixture files plus generated CSV and Parquet files."""
    directory = tmp_path_factory.mktemp("repro_inputs")
    files: list[tuple[str, Path]] = [("hand", path) for path in HAND_FIXTURES]
    csv_path = directory / "prices.csv"
    csv_path.write_bytes(b"date,close\n2026-01-02,10.5\n2026-01-05,10.7\n2026-01-06,10.1\n")
    pq_path = directory / "bars.parquet"
    pl.DataFrame({"id": list(range(50)), "px": [i * 1.5 for i in range(50)]}).write_parquet(pq_path)
    blob = directory / "archive.zip"
    blob.write_bytes(bytes(range(256)) * 40)
    files += [("simfin", csv_path), ("osap", pq_path), ("french", blob)]
    return files


def _provenance(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "url": "https://example.invalid/export",
        "fetched_at_utc": FETCHED_AT,
        "schema_version": "repro-v1",
        "license_note": "test only",
        "adapter_commit": COMMIT,
        "coverage_note": "not yet measured",
    }
    base.update(overrides)
    return base


def _ingest_all(
    root: Path, files: list[tuple[str, Path]], **overrides: Any
) -> tuple[Registry, SnapshotStore, list[SourceSnapshot]]:
    registry = Registry(root / "registry" / "r.sqlite3", clock=lambda: CLOCK)
    store = SnapshotStore(registry, root / "raw")
    records = [
        store.ingest_file(source, path, **_provenance(**overrides)) for source, path in files
    ]
    return registry, store, records


def _dump(registry_path: Path) -> dict[str, list[tuple[Any, ...]]]:
    conn = sqlite3.connect(registry_path)
    try:
        return {
            table: [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]  # noqa: S608
            for table in ("source_snapshot", "release", "release_input", "event")
        }
    finally:
        conn.close()


def _tree(root: Path) -> dict[str, tuple[str, int]]:
    """Relative path -> (sha256, mode) of every file below ``root``."""
    return {
        str(p.relative_to(root)): (
            hashlib.sha256(p.read_bytes()).hexdigest(),
            stat.S_IMODE(p.stat().st_mode),
        )
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def two_roots(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "root_a", tmp_path / "root_b"


def test_fixture_inputs_are_real_files(input_files: list[tuple[str, Path]]) -> None:
    assert len(HAND_FIXTURES) >= 10, "hand fixtures must exist to serve as repro inputs"
    assert all(path.is_file() for _, path in input_files)
    assert len({path for _, path in input_files}) == len(input_files)


# -- ingest --------------------------------------------------------------------------------------


def test_same_files_ingested_twice_give_identical_manifests_and_trees(
    two_roots: tuple[Path, Path], input_files: list[tuple[str, Path]]
) -> None:
    root_a, root_b = two_roots
    reg_a, store_a, records_a = _ingest_all(root_a, input_files)
    reg_b, store_b, records_b = _ingest_all(root_b, input_files)
    try:
        assert records_a == records_b
        manifests_a = {
            r.snapshot_id: (store_a.snapshot_dir(r.snapshot_id) / "manifest.json").read_bytes()
            for r in records_a
        }
        manifests_b = {
            r.snapshot_id: (store_b.snapshot_dir(r.snapshot_id) / "manifest.json").read_bytes()
            for r in records_b
        }
        assert manifests_a == manifests_b  # byte for byte
        assert len(manifests_a) == len(input_files)
        assert _tree(root_a / "raw") == _tree(root_b / "raw")  # data files, manifests, modes
        assert _dump(reg_a.path) == _dump(reg_b.path)  # registry rows and events, clock injected
        for record in records_a:
            assert store_a.verify_snapshot(record.snapshot_id) == record
            assert store_b.verify_snapshot(record.snapshot_id) == record
    finally:
        reg_a.close()
        reg_b.close()


def test_ingest_order_does_not_change_ids_or_manifests(
    two_roots: tuple[Path, Path], input_files: list[tuple[str, Path]]
) -> None:
    root_a, root_b = two_roots
    reg_a, _, records_a = _ingest_all(root_a, input_files)
    reg_b, _, records_b = _ingest_all(root_b, list(reversed(input_files)))
    try:
        assert {r.snapshot_id: r for r in records_a} == {r.snapshot_id: r for r in records_b}
        assert _tree(root_a / "raw") == _tree(root_b / "raw")
    finally:
        reg_a.close()
        reg_b.close()


def test_only_allowed_provenance_fields_differ_when_provenance_differs(
    two_roots: tuple[Path, Path], input_files: list[tuple[str, Path]]
) -> None:
    root_a, root_b = two_roots
    reg_a, _, records_a = _ingest_all(root_a, input_files)
    reg_b, store_b, records_b = _ingest_all(
        root_b,
        input_files,
        url="https://mirror.invalid/export",
        fetched_at_utc=FETCHED_AT + timedelta(days=90, microseconds=3),
        schema_version="repro-v2",
        license_note="different note",
        adapter_commit="f" * 40,
        coverage_note="measured later",
    )
    try:
        assert set(SourceSnapshot.__dataclass_fields__) == PROVENANCE_FIELDS | CONTENT_FIELDS
        for a, b in zip(records_a, records_b, strict=True):
            da, db = asdict(a), asdict(b)
            differing = {k for k in da if da[k] != db[k]}
            assert differing == PROVENANCE_FIELDS  # all of them, and only them
            for field in CONTENT_FIELDS:
                assert da[field] == db[field]
        # The raw data files and directory layout are identical; only manifests differ.
        data_a = {k: v for k, v in _tree(root_a / "raw").items() if not k.endswith("manifest.json")}
        data_b = {k: v for k, v in _tree(root_b / "raw").items() if not k.endswith("manifest.json")}
        assert data_a == data_b
        assert set(_tree(root_a / "raw")) == set(_tree(root_b / "raw"))
        for record in records_b:
            assert store_b.verify_snapshot(record.snapshot_id) == record
        # Identical content hashes mean identical cache-relevant run bindings.
        ids = {s: r.snapshot_id for (s, _), r in zip(input_files, records_a, strict=True)}
        run_a = resolve_run(reg_a, {"hand": ids["hand"], "osap": ids["osap"]})
        run_b = resolve_run(reg_b, {"hand": ids["hand"], "osap": ids["osap"]})
        assert run_a.data_version == run_b.data_version
        assert cache_key(run_a.data_version, "op", "uni", "split", "spec") == cache_key(
            run_b.data_version, "op", "uni", "split", "spec"
        )
    finally:
        reg_a.close()
        reg_b.close()


def test_rerunning_the_whole_ingest_in_the_same_root_changes_nothing(
    tmp_path: Path, input_files: list[tuple[str, Path]]
) -> None:
    registry, _, records = _ingest_all(tmp_path, input_files)
    try:
        tree_before = _tree(tmp_path / "raw")
        dump_before = _dump(registry.path)
        store = SnapshotStore(registry, tmp_path / "raw")
        again = [
            store.ingest_file(s, p, **_provenance(fetched_at_utc=FETCHED_AT + timedelta(days=1)))
            for s, p in input_files
        ]
        assert again == records
        assert _tree(tmp_path / "raw") == tree_before
        assert _dump(registry.path) == dump_before
    finally:
        registry.close()


# -- release -------------------------------------------------------------------------------------


def _make_release_inputs(work: Path) -> tuple[list[Path], Path]:
    work.mkdir(parents=True)
    parts = []
    for index in range(3):
        path = work / f"part-{index}.parquet"
        pq.write_table(
            pa.table(
                {
                    "security_id": pa.array([f"S{index}{i}" for i in range(20)]),
                    "close": pa.array([100.0 + i * 0.25 for i in range(20)]),
                }
            ),
            path,
        )
        parts.append(path)
    coverage = work / "coverage.txt"
    coverage.write_text("coverage: 60 rows over 3 files\n")
    return parts, coverage


def _publish(
    root: Path, parts: list[Path], coverage: Path, snapshot_ids: list[str], registry: Registry
) -> ReleaseRecord:
    return publish_release(
        registry,
        table_name="prices",
        version="2026.10",
        parquet_files=parts,
        input_snapshot_ids=snapshot_ids,
        schema_check=CheckResult(True, "schema ok", {"columns": 2, "rows": 60}),
        duplicate_reconciliation=CheckResult(True, "no duplicates", {"duplicates": 0}),
        coverage_report_path=coverage,
        code_commit=COMMIT,
        published_at_utc=PUBLISHED_AT,
        normalized_root=root / "normalized",
        raw_root=root / "raw",
    )


def test_release_published_twice_in_separate_roots_gives_identical_records(
    two_roots: tuple[Path, Path], input_files: list[tuple[str, Path]], tmp_path: Path
) -> None:
    root_a, root_b = two_roots
    parts, coverage = _make_release_inputs(tmp_path / "shared_work")
    reg_a, _, records_a = _ingest_all(root_a, input_files)
    reg_b, _, records_b = _ingest_all(root_b, input_files)
    try:
        ids_a = [r.snapshot_id for r in records_a[-3:]]
        ids_b = [r.snapshot_id for r in records_b[-3:]]
        assert ids_a == ids_b
        record_a = _publish(root_a, parts, coverage, ids_a, reg_a)
        record_b = _publish(root_b, parts, coverage, ids_b[::-1], reg_b)  # input order differs
        assert record_a == record_b  # identical release records
        assert record_a.to_dict() == record_b.to_dict()
        assert reg_a.get_release("prices@2026.10") == reg_b.get_release("prices@2026.10")
        assert _tree(root_a / "normalized") == _tree(root_b / "normalized")
        release_json_a = (
            root_a / "normalized" / "prices" / "2026.10" / "release.json"
        ).read_bytes()
        release_json_b = (
            root_b / "normalized" / "prices" / "2026.10" / "release.json"
        ).read_bytes()
        assert release_json_a == release_json_b
        assert _dump(reg_a.path) == _dump(reg_b.path)  # incl. published event with injected clock
        assert record_a.published_at_utc == "2026-10-04T11:00:00.000000Z"
        # A different clock changes the record, so the equality above is not vacuous.
        reg_c = Registry(root_a / "registry" / "other.sqlite3", clock=lambda: CLOCK)
        store_c = SnapshotStore(reg_c, root_a / "raw")
        for source, path in input_files:
            store_c.ingest_file(source, path, **_provenance())
        later = publish_release(
            reg_c,
            table_name="prices",
            version="2026.10",
            parquet_files=parts,
            input_snapshot_ids=ids_a,
            schema_check=CheckResult(True, "schema ok", {"columns": 2, "rows": 60}),
            duplicate_reconciliation=CheckResult(True, "no duplicates", {"duplicates": 0}),
            coverage_report_path=coverage,
            code_commit=COMMIT,
            published_at_utc=PUBLISHED_AT + timedelta(seconds=1),
            normalized_root=root_a / "normalized_other",
            raw_root=root_a / "raw",
        )
        reg_c.close()
        assert later != record_a
        assert later.files == record_a.files
    finally:
        reg_a.close()
        reg_b.close()


def test_release_records_differ_only_in_the_coverage_path_when_inputs_live_elsewhere(
    two_roots: tuple[Path, Path], input_files: list[tuple[str, Path]], tmp_path: Path
) -> None:
    """Coverage report is referenced by path + SHA-256 (design 4.4); the path is machine-local."""
    root_a, root_b = two_roots
    reg_a, _, records_a = _ingest_all(root_a, input_files)
    reg_b, _, records_b = _ingest_all(root_b, input_files)
    try:
        parts_a, coverage_a = _make_release_inputs(root_a / "work")
        parts_b, coverage_b = _make_release_inputs(root_b / "work")
        ids = [r.snapshot_id for r in records_a[-3:]]
        rec_a = _publish(root_a, parts_a, coverage_a, ids, reg_a)
        rec_b = _publish(root_b, parts_b, coverage_b, ids, reg_b)
        da, db = rec_a.to_dict(), rec_b.to_dict()
        assert {k for k in da if da[k] != db[k]} == {"coverage_report_path"}
        assert rec_a.coverage_report_sha256 == rec_b.coverage_report_sha256
        assert rec_a.files == rec_b.files
        assert records_a == records_b
    finally:
        reg_a.close()
        reg_b.close()


# -- across processes ----------------------------------------------------------------------------

_PIPELINE_SCRIPT = textwrap.dedent(
    """
    import hashlib, json, sqlite3, stat, sys
    from datetime import UTC, datetime
    from pathlib import Path

    import pyarrow as pa
    import pyarrow.parquet as pq

    from aiquant.registry.sqlite_events import Registry
    from aiquant.storage.catalog import cache_key, resolve_run
    from aiquant.storage.release import CheckResult, publish_release
    from aiquant.storage.snapshot import SnapshotStore

    root = Path(sys.argv[1])
    shared = Path(sys.argv[2])  # files that live outside the root (same path in both runs)
    clock = datetime(2026, 10, 4, 10, 0, tzinfo=UTC)
    registry = Registry(root / "registry" / "r.sqlite3", clock=lambda: clock)
    store = SnapshotStore(registry, root / "raw")
    ids = []
    for path in sorted(shared.glob("input_*")):
        ids.append(store.ingest_file(
            "simfin" if path.suffix == ".csv" else "osap", path,
            url="https://example.invalid/x",
            fetched_at_utc=datetime(2026, 10, 4, 9, 30, tzinfo=UTC),
            schema_version="v1", license_note="test", adapter_commit="0" * 40,
            coverage_note="not yet measured",
        ).snapshot_id)
    parquet = root / "work" / "part-0.parquet"
    parquet.parent.mkdir()
    pq.write_table(pa.table({"x": pa.array(list(range(100)), type=pa.int64())}), parquet)
    record = publish_release(
        registry, table_name="t", version="v1", parquet_files=[parquet], input_snapshot_ids=ids,
        schema_check=CheckResult(True, "ok", {"n": 1}),
        duplicate_reconciliation=CheckResult(True, "ok", {"n": 0}),
        coverage_report_path=shared / "coverage.txt", code_commit="0" * 40,
        published_at_utc=datetime(2026, 10, 4, 11, tzinfo=UTC), normalized_root=root / "normalized",
        raw_root=root / "raw",
    )
    manifest = resolve_run(registry, {"t": record.release_id, "raw": ids[0]})
    tree = {}
    for zone in ("raw", "normalized"):
        for p in sorted((root / zone).rglob("*")):
            if p.is_file():
                tree[str(p.relative_to(root))] = [
                    hashlib.sha256(p.read_bytes()).hexdigest(), stat.S_IMODE(p.stat().st_mode)
                ]
    registry.close()
    conn = sqlite3.connect(root / "registry" / "r.sqlite3")
    dump = {t: [list(r) for r in conn.execute("SELECT * FROM " + t + " ORDER BY rowid")]
            for t in ("source_snapshot", "release", "release_input", "event")}
    print(json.dumps({
        "tree": tree, "dump": dump, "record": record.to_dict(),
        "data_version": manifest.data_version,
        "cache_key": cache_key(manifest.data_version, "op", "uni", "split", "spec"),
    }, sort_keys=True))
    """
)


def test_the_whole_pipeline_is_reproducible_across_processes_and_hash_seeds(
    tmp_path: Path,
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "input_1.csv").write_bytes(b"a,b\n1,2\n3,4\n")
    pl.DataFrame({"v": list(range(30))}).write_parquet(shared / "input_2.parquet")
    (shared / "coverage.txt").write_text("covered\n")

    def run(root: Path, seed: str) -> dict[str, Any]:
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run(  # noqa: S603 - fixed argv, test-controlled script
            [sys.executable, "-c", _PIPELINE_SCRIPT, str(root), str(shared)],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        return json.loads(out.stdout)  # type: ignore[no-any-return]

    first = run(tmp_path / "run_1", "0")
    second = run(tmp_path / "run_2", "random")
    third = run(tmp_path / "run_3", "4242")
    assert first["tree"] == second["tree"] == third["tree"]
    assert len(first["tree"]) >= 6  # 2 data + 2 manifests + parquet + release.json
    assert first["dump"] == second["dump"] == third["dump"]
    assert first["record"] == second["record"] == third["record"]
    assert first["data_version"] == second["data_version"] == third["data_version"]
    assert first["cache_key"] == second["cache_key"] == third["cache_key"]
