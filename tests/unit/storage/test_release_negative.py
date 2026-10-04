"""WP1 negative, boundary and branch tests for ``aiquant.storage.release``."""

import hashlib
import json
import shutil
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.errors import (
    ReleaseBlockedError,
    ReleaseVersionExistsError,
    StorageError,
)
from aiquant.storage.release import (
    DEFAULT_NORMALIZED_ROOT,
    RELEASE_MANIFEST_NAME,
    CheckResult,
    check_release_gate,
    publish_release,
    release_id_for,
)
from aiquant.storage.snapshot import SnapshotStore

from .conftest import COMMIT, ingest_kwargs

PASS = CheckResult(passed=True, summary="ok", details={"rows": 3})
PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)


@pytest.fixture
def snapshot_id(store: SnapshotStore) -> str:
    return store.ingest_file(
        "simfin",
        b"a,b\n1,2\n",
        original_filename="x.csv",
        **ingest_kwargs(),  # type: ignore[arg-type]
    ).snapshot_id


@pytest.fixture
def parquet(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "part-0.parquet"
    path.parent.mkdir(exist_ok=True)
    pl.DataFrame({"security_id": ["A", "B", "C"], "close": [1.0, 2.0, 3.0]}).write_parquet(path)
    return path


@pytest.fixture
def coverage(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "coverage.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text("coverage: 3 securities\n")
    return path


@pytest.fixture
def kwargs(tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path) -> dict[str, Any]:
    return {
        "table_name": "prices",
        "version": "v1",
        "parquet_files": [parquet],
        "input_snapshot_ids": [snapshot_id],
        "schema_check": PASS,
        "duplicate_reconciliation": PASS,
        "coverage_report_path": coverage,
        "code_commit": COMMIT,
        "published_at_utc": PUBLISHED_AT,
        "normalized_root": tmp_path / "normalized",
    }


def _no_zone(tmp_path: Path) -> bool:
    return not (tmp_path / "normalized").exists()


# -- names ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "table",
    [
        "",
        "Prices",
        "1prices",
        "_prices",
        "a-b",
        "a b",
        "a.b",
        "../x",
        "a/b",
        "prices\n",
        "é",
        "a" * 65,
    ],
)
def test_release_id_for_rejects_invalid_table_names(table: str) -> None:
    with pytest.raises(ValueError, match="invalid table name"):
        release_id_for(table, "v1")


@pytest.mark.parametrize(
    "version",
    ["", ".v1", "-v1", "_v1", "v 1", "v/1", "../v1", "v1\n", "é", "v" * 65, "v1@x", "v*"],
)
def test_release_id_for_rejects_invalid_versions(version: str) -> None:
    with pytest.raises(ValueError, match="invalid version"):
        release_id_for("prices", version)


@pytest.mark.parametrize(
    ("table", "version"),
    [("p", "1"), ("a" * 64, "v" * 64), ("p_1", "2026.10.04"), ("p", "v1-rc.2_x"), ("p9", "V1")],
)
def test_release_id_for_accepts_boundary_names(table: str, version: str) -> None:
    assert release_id_for(table, version) == f"{table}@{version}"


def test_publish_rejects_invalid_names_before_touching_anything(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    for bad in (
        {"table_name": "../escape"},
        {"table_name": "Prices"},
        {"version": "../v1"},
        {"version": ""},
    ):
        with pytest.raises(ValueError, match="invalid"):
            publish_release(registry, **{**kwargs, **bad})
    assert _no_zone(tmp_path)
    assert registry.list_releases() == []


@pytest.mark.parametrize("commit", ["", " ", "\t\n"])
def test_publish_rejects_blank_code_commit(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], commit: str
) -> None:
    with pytest.raises(ValueError, match="code_commit must be a non-empty string"):
        publish_release(registry, **{**kwargs, "code_commit": commit})
    assert _no_zone(tmp_path)


@pytest.mark.parametrize(
    ("moment", "message"),
    [
        (datetime(2026, 10, 4, 11, 0), "naive"),
        (datetime(2026, 10, 4, 11, 0, tzinfo=timezone(timedelta(hours=2))), "UTC"),
    ],
)
def test_publish_rejects_naive_or_non_utc_publication_time(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], moment: datetime, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        publish_release(registry, **{**kwargs, "published_at_utc": moment})
    assert _no_zone(tmp_path)


def test_publish_rejects_non_datetime_publication_time(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(TypeError, match="must be a datetime"):
        publish_release(registry, **{**kwargs, "published_at_utc": "2026-10-04"})
    assert _no_zone(tmp_path)


def test_names_are_validated_before_the_gate(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    broken = {**kwargs, "table_name": "BAD", "schema_check": None}
    with pytest.raises(ValueError, match="invalid table name"):  # not ReleaseBlockedError
        publish_release(registry, **broken)


# -- the gate (direct) -----------------------------------------------------------------------


def test_check_release_gate_open_returns_empty_list(coverage: Path) -> None:
    assert (
        check_release_gate(
            schema_check=PASS, duplicate_reconciliation=PASS, coverage_report_path=coverage
        )
        == []
    )


def test_check_release_gate_returns_problems_in_a_stable_order(tmp_path: Path) -> None:
    problems = check_release_gate(
        schema_check=CheckResult(False, "s"),
        duplicate_reconciliation=CheckResult(False, "d"),
        coverage_report_path=tmp_path / "missing.txt",
    )
    assert problems == [
        "schema check did not pass: s",
        "duplicate-key reconciliation did not pass: d",
        f"coverage report does not exist: {tmp_path / 'missing.txt'}",
    ]
    assert check_release_gate(
        schema_check=None, duplicate_reconciliation=None, coverage_report_path=None
    ) == [
        "schema check result is missing",
        "duplicate-key reconciliation result is missing",
        "coverage report path is missing",
    ]


def test_a_failing_check_blocks_even_with_non_empty_details(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    failing = CheckResult(passed=False, summary="x", details={"passed": True, "duplicates": 0})
    with pytest.raises(ReleaseBlockedError, match="did not pass"):
        publish_release(registry, **{**kwargs, "schema_check": failing})
    assert _no_zone(tmp_path)


def test_defensive_assertion_if_the_gate_function_ever_returns_no_problems_for_missing_evidence(
    registry: Registry, kwargs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("aiquant.storage.release.check_release_gate", lambda **_: [])
    with pytest.raises(AssertionError, match="unreachable"):
        publish_release(registry, **{**kwargs, "schema_check": None})
    assert registry.list_releases() == []


def test_check_result_as_record_is_json_compatible_and_copies_details() -> None:
    details = {"rows": 3}
    result = CheckResult(passed=True, summary="ok", details=details)
    record = result.as_record()
    assert record == {"passed": True, "summary": "ok", "details": {"rows": 3}}
    details["rows"] = 99
    assert result.as_record() == {"passed": True, "summary": "ok", "details": {"rows": 99}}
    assert record["details"] == {"rows": 3}  # the earlier record is an independent copy
    assert CheckResult(passed=False, summary="x").as_record()["details"] == {}
    with pytest.raises(AttributeError):
        result.passed = False  # type: ignore[misc]


# -- inputs and files --------------------------------------------------------------------------


def test_duplicate_input_ids_are_blocked(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], snapshot_id: str
) -> None:
    with pytest.raises(ReleaseBlockedError, match="input snapshot IDs contain duplicates"):
        publish_release(registry, **{**kwargs, "input_snapshot_ids": [snapshot_id, snapshot_id]})
    assert _no_zone(tmp_path)


def test_input_snapshot_ids_are_recorded_sorted(
    registry: Registry, store: SnapshotStore, kwargs: dict[str, Any], snapshot_id: str
) -> None:
    other = store.ingest_file(
        "french",
        b"zz",
        original_filename="y.bin",
        **ingest_kwargs(),  # type: ignore[arg-type]
    ).snapshot_id
    ordered = sorted([snapshot_id, other])
    record = publish_release(registry, **{**kwargs, "input_snapshot_ids": ordered[::-1]})
    assert record.input_snapshot_ids == tuple(ordered)
    assert registry.get_release("prices@v1") == record
    assert registry.releases_using_snapshot(other) == ["prices@v1"]


@pytest.mark.parametrize("bad_id", ["../etc/passwd", "", "simfin", "not-an-id", "x" * 300])
def test_unregistered_or_malformed_input_ids_are_blocked_not_trusted(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], bad_id: str
) -> None:
    with pytest.raises(ReleaseBlockedError, match="is not registered"):
        publish_release(registry, **{**kwargs, "input_snapshot_ids": [bad_id]})
    assert _no_zone(tmp_path)


@pytest.mark.parametrize(
    "name",
    [
        "data.txt",
        "data.parquet.bak",
        ".hidden.parquet",
        "-lead.parquet",
        "sp ace.parquet",
        "a;b.parquet",
    ],
)
def test_invalid_parquet_file_names_are_blocked(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], parquet: Path, name: str
) -> None:
    bad = parquet.with_name(name)
    bad.write_bytes(parquet.read_bytes())
    with pytest.raises(ReleaseBlockedError, match="invalid Parquet file name"):
        publish_release(registry, **{**kwargs, "parquet_files": [bad]})
    assert _no_zone(tmp_path)


def test_missing_and_directory_parquet_paths_are_unreadable(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    directory = tmp_path / "dir.parquet"
    directory.mkdir()
    for bad in (tmp_path / "ghost.parquet", directory):
        with pytest.raises(ReleaseBlockedError, match="unreadable Parquet file"):
            publish_release(registry, **{**kwargs, "parquet_files": [bad]})
    assert _no_zone(tmp_path)


def test_parquet_file_names_must_be_unique_across_directories(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], parquet: Path
) -> None:
    other = tmp_path / "other" / parquet.name
    other.parent.mkdir()
    other.write_bytes(parquet.read_bytes())
    with pytest.raises(ReleaseBlockedError, match="Parquet file names are not unique"):
        publish_release(registry, **{**kwargs, "parquet_files": [parquet, other]})
    assert _no_zone(tmp_path)


def test_zero_row_parquet_is_published_with_row_count_zero(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    empty = tmp_path / "work" / "empty.parquet"
    pl.DataFrame({"x": []}, schema={"x": pl.Int64}).write_parquet(empty)
    record = publish_release(registry, **{**kwargs, "parquet_files": [empty]})
    assert record.files[0].row_count == 0


def test_multiple_files_are_recorded_sorted_by_name_with_exact_hashes(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    paths = []
    for name, rows in (("part-b.parquet", 2), ("part-a.parquet", 5), ("part-c.parquet", 0)):
        path = tmp_path / "work" / name
        pl.DataFrame({"x": list(range(rows))}, schema={"x": pl.Int64}).write_parquet(path)
        paths.append(path)
    record = publish_release(registry, **{**kwargs, "parquet_files": paths})
    assert [f.path for f in record.files] == ["part-a.parquet", "part-b.parquet", "part-c.parquet"]
    assert [f.row_count for f in record.files] == [5, 2, 0]
    directory = tmp_path / "normalized" / "prices" / "v1"
    for entry in record.files:
        data = (directory / entry.path).read_bytes()
        assert entry.sha256 == hashlib.sha256(data).hexdigest()  # independent oracle
        assert entry.byte_size == len(data)
    assert sorted(p.name for p in directory.iterdir()) == [
        *[f.path for f in record.files],
        RELEASE_MANIFEST_NAME,
    ]


# -- what is written -------------------------------------------------------------------------


def test_release_json_matches_the_registry_record_and_is_read_only(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    record = publish_release(registry, **kwargs)
    directory = tmp_path / "normalized" / "prices" / "v1"
    manifest = directory / RELEASE_MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8")
    assert text == json.dumps(record.to_dict(), sort_keys=True, indent=2) + "\n"
    assert json.loads(text) == record.to_dict()
    for p in directory.iterdir():
        assert stat.S_IMODE(p.stat().st_mode) == 0o444
    assert registry.get_release("prices@v1") == record
    assert [r.release_id for r in registry.list_releases("prices")] == ["prices@v1"]
    assert registry.list_releases("other") == []


def test_coverage_report_hash_and_path_are_recorded_and_not_copied(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], coverage: Path
) -> None:
    record = publish_release(registry, **kwargs)
    assert record.coverage_report_sha256 == hashlib.sha256(coverage.read_bytes()).hexdigest()
    assert record.coverage_report_path == str(coverage)
    assert not (tmp_path / "normalized" / "prices" / "v1" / "coverage.txt").exists()
    coverage.write_text("edited after publication")  # the recorded hash still pins the old report
    assert registry.get_release("prices@v1").coverage_report_sha256 == record.coverage_report_sha256  # type: ignore[union-attr]
    assert record.coverage_report_sha256 != hashlib.sha256(coverage.read_bytes()).hexdigest()


def test_published_parquet_is_a_byte_copy_of_the_source(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], parquet: Path
) -> None:
    publish_release(registry, **kwargs)
    published = tmp_path / "normalized" / "prices" / "v1" / parquet.name
    assert published.read_bytes() == parquet.read_bytes()
    assert published != parquet
    assert stat.S_IMODE(parquet.stat().st_mode) != 0o444  # the source was not locked down


def test_release_event_is_appended_with_inputs(
    registry: Registry, kwargs: dict[str, Any], snapshot_id: str
) -> None:
    publish_release(registry, **kwargs)
    (event,) = registry.events("release", "prices@v1")
    assert (event.from_state, event.to_state) == (None, "published")
    assert event.payload == {"input_snapshot_ids": [snapshot_id]}
    assert event.code_commit == COMMIT


def test_default_root_is_data_normalized() -> None:
    assert Path("data/normalized") == DEFAULT_NORMALIZED_ROOT
    assert RELEASE_MANIFEST_NAME == "release.json"


# -- existing versions / orphans ---------------------------------------------------------------


def test_existing_version_is_refused_and_files_stay_byte_identical(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], parquet: Path
) -> None:
    publish_release(registry, **kwargs)
    directory = tmp_path / "normalized" / "prices" / "v1"
    before = {p.name: (p.read_bytes(), p.stat().st_ino) for p in directory.iterdir()}
    pl.DataFrame({"security_id": ["Z"], "close": [0.0]}).write_parquet(parquet)
    with pytest.raises(ReleaseVersionExistsError, match="a correction must use a new version"):
        publish_release(registry, **kwargs)
    assert {p.name: (p.read_bytes(), p.stat().st_ino) for p in directory.iterdir()} == before
    assert [p.name for p in (tmp_path / "normalized" / "prices").iterdir()] == ["v1"]  # no staging


def test_version_exists_is_decided_after_the_gate(
    registry: Registry, kwargs: dict[str, Any]
) -> None:
    publish_release(registry, **kwargs)
    with pytest.raises(ReleaseBlockedError):  # incomplete evidence is reported first
        publish_release(registry, **{**kwargs, "schema_check": None})


def test_registry_entry_without_directory_still_blocks_the_version(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    publish_release(registry, **kwargs)
    shutil.rmtree(tmp_path / "normalized" / "prices" / "v1")
    with pytest.raises(ReleaseVersionExistsError):
        publish_release(registry, **kwargs)
    assert not (tmp_path / "normalized" / "prices" / "v1").exists()


def test_orphan_directory_blocks_the_version(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    orphan = tmp_path / "normalized" / "prices" / "v1"
    orphan.mkdir(parents=True)
    (orphan / "stuff.txt").write_text("x")
    with pytest.raises(ReleaseVersionExistsError):
        publish_release(registry, **kwargs)
    assert [p.name for p in orphan.iterdir()] == ["stuff.txt"]
    assert registry.list_releases() == []


def test_versions_are_independent_per_table(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    publish_release(registry, **kwargs)
    other = publish_release(registry, **{**kwargs, "table_name": "volumes"})
    assert other.release_id == "volumes@v1"
    again = publish_release(registry, **{**kwargs, "version": "v2"})
    assert again.release_id == "prices@v2"
    assert sorted(r.release_id for r in registry.list_releases()) == [
        "prices@v1",
        "prices@v2",
        "volumes@v1",
    ]


def test_version_and_table_ids_cannot_alias_through_the_separator(
    registry: Registry, kwargs: dict[str, Any]
) -> None:
    """'a_b@v1' and 'a@b_v1' style ambiguity cannot arise: '@' is not allowed in either part."""
    with pytest.raises(ValueError, match="invalid"):
        publish_release(registry, **{**kwargs, "table_name": "a@b"})
    with pytest.raises(ValueError, match="invalid"):
        publish_release(registry, **{**kwargs, "version": "b@c"})


# -- serialisation failures leave nothing behind ---------------------------------------------------


@pytest.mark.parametrize(
    ("details", "error"),
    [
        ({"v": float("nan")}, ValueError),
        ({"v": float("inf")}, ValueError),
        ({"v": {1, 2}}, TypeError),
        ({"v": object()}, TypeError),
    ],
)
def test_non_json_check_details_fail_cleanly_and_publish_nothing(
    registry: Registry,
    tmp_path: Path,
    kwargs: dict[str, Any],
    details: dict[str, object],
    error: type[Exception],
) -> None:
    bad = CheckResult(passed=True, summary="ok", details=details)
    with pytest.raises(error):
        publish_release(registry, **{**kwargs, "schema_check": bad})
    table_dir = tmp_path / "normalized" / "prices"
    assert not table_dir.exists() or list(table_dir.iterdir()) == []  # staging removed
    assert registry.list_releases() == []
    assert [e for e in registry.events() if e.entity_type == "release"] == []
    publish_release(registry, **kwargs)  # the version stays free


def test_publish_error_is_a_storage_error_subclass_for_callers() -> None:
    for cls in (ReleaseBlockedError, ReleaseVersionExistsError):
        assert issubclass(cls, StorageError)
        assert not issubclass(cls, ValueError)
