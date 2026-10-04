"""WP1 builder smoke tests for normalized releases (full harness: quant-tester)."""

import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.errors import ReleaseBlockedError, ReleaseVersionExistsError
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

from .conftest import COMMIT, ingest_kwargs

PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)
PASS = CheckResult(passed=True, summary="ok", details={"rows": 3})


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
    path.parent.mkdir()
    pl.DataFrame({"security_id": ["A", "B", "C"], "close": [1.0, 2.0, 3.0]}).write_parquet(path)
    return path


@pytest.fixture
def coverage(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "coverage.txt"
    path.write_text("coverage: 3 securities\n")
    return path


def _publish(registry: Registry, tmp_path: Path, **overrides: Any) -> Any:
    kwargs: dict[str, Any] = {
        "table_name": "prices",
        "version": "v1",
        "code_commit": COMMIT,
        "published_at_utc": PUBLISHED_AT,
        "normalized_root": tmp_path / "normalized",
        "raw_root": tmp_path / "raw",
        "schema_check": PASS,
        "duplicate_reconciliation": PASS,
    }
    kwargs.update(overrides)
    return publish_release(registry, **kwargs)


def test_publish_writes_files_record_and_event(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    record = _publish(
        registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[snapshot_id],
        coverage_report_path=coverage,
    )  # fmt: skip
    directory = tmp_path / "normalized" / "prices" / "v1"
    assert sorted(p.name for p in directory.iterdir()) == ["part-0.parquet", "release.json"]
    assert stat.S_IMODE((directory / "part-0.parquet").stat().st_mode) == 0o444
    assert record.release_id == "prices@v1"
    assert record.input_snapshot_ids == (snapshot_id,)
    assert record.files[0].row_count == 3
    assert record.published_at_utc == "2026-10-04T11:00:00.000000Z"
    assert json.loads((directory / "release.json").read_text()) == record.to_dict()
    assert registry.get_release("prices@v1") == record
    assert registry.releases_using_snapshot(snapshot_id) == ["prices@v1"]
    assert registry.events("release", "prices@v1")[0].to_state == "published"
    assert [p.name for p in (tmp_path / "normalized" / "prices").iterdir()] == ["v1"]  # no staging


def test_blocked_without_coverage_report(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path
) -> None:
    with pytest.raises(ReleaseBlockedError, match="coverage report path is missing"):
        _publish(
            registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[snapshot_id],
            coverage_report_path=None,
        )  # fmt: skip
    assert registry.list_releases() == []
    assert not (tmp_path / "normalized" / "prices" / "v1").exists()


def test_blocked_names_everything_that_is_missing(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path
) -> None:
    with pytest.raises(ReleaseBlockedError) as info:
        _publish(
            registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[snapshot_id],
            schema_check=None, duplicate_reconciliation=None, coverage_report_path=None,
        )  # fmt: skip
    message = str(info.value)
    assert "schema check result is missing" in message
    assert "duplicate-key reconciliation result is missing" in message
    assert "coverage report path is missing" in message


def test_blocked_when_a_check_failed_or_report_missing_on_disk_or_empty(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    common: dict[str, Any] = {"parquet_files": [parquet], "input_snapshot_ids": [snapshot_id]}
    failed = CheckResult(
        passed=False, summary="3 duplicate keys unresolved", details={"duplicates": 3}
    )
    with pytest.raises(ReleaseBlockedError, match="schema check did not pass"):
        _publish(registry, tmp_path, coverage_report_path=coverage, schema_check=failed, **common)
    with pytest.raises(ReleaseBlockedError, match="duplicate-key reconciliation did not pass"):
        _publish(
            registry, tmp_path, coverage_report_path=coverage, duplicate_reconciliation=failed,
            **common,
        )  # fmt: skip
    with pytest.raises(ReleaseBlockedError, match="does not exist"):
        _publish(registry, tmp_path, coverage_report_path=tmp_path / "nope.txt", **common)
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    with pytest.raises(ReleaseBlockedError, match="is empty"):
        _publish(registry, tmp_path, coverage_report_path=empty, **common)
    assert registry.list_releases() == []


def test_blocked_on_bad_inputs_and_files(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    base: dict[str, Any] = {"coverage_report_path": coverage}
    with pytest.raises(ReleaseBlockedError, match="no input snapshot IDs"):
        _publish(registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[], **base)
    with pytest.raises(ReleaseBlockedError, match="is not registered"):
        _publish(
            registry, tmp_path, parquet_files=[parquet],
            input_snapshot_ids=["simfin-0123456789abcdef"], **base,
        )  # fmt: skip
    with pytest.raises(ReleaseBlockedError, match="no Parquet files"):
        _publish(registry, tmp_path, parquet_files=[], input_snapshot_ids=[snapshot_id], **base)
    junk = tmp_path / "junk.parquet"
    junk.write_bytes(b"not parquet")
    with pytest.raises(ReleaseBlockedError, match="unreadable Parquet"):
        _publish(registry, tmp_path, parquet_files=[junk], input_snapshot_ids=[snapshot_id], **base)
    with pytest.raises(ReleaseBlockedError, match="not unique"):
        _publish(
            registry, tmp_path, parquet_files=[parquet, parquet],
            input_snapshot_ids=[snapshot_id], **base,
        )  # fmt: skip
    assert registry.list_releases() == []


def test_existing_version_raises_and_a_correction_is_a_new_version(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs: dict[str, Any] = {
        "parquet_files": [parquet],
        "input_snapshot_ids": [snapshot_id],
        "coverage_report_path": coverage,
    }
    first = _publish(registry, tmp_path, **kwargs)
    with pytest.raises(ReleaseVersionExistsError):
        _publish(registry, tmp_path, **kwargs)
    pl.DataFrame({"security_id": ["A"], "close": [9.0]}).write_parquet(parquet)
    second = _publish(registry, tmp_path, version="v2", **kwargs)
    assert second.release_id == "prices@v2"
    assert second.files[0].sha256 != first.files[0].sha256
    published = tmp_path / "normalized" / "prices" / "v1" / "part-0.parquet"
    assert pl.read_parquet(published).height == 3  # v1 is untouched by the correction
    assert [r.release_id for r in registry.list_releases("prices")] == ["prices@v1", "prices@v2"]


def test_orphan_directory_blocks_publication_visibly(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    (tmp_path / "normalized" / "prices" / "v1").mkdir(parents=True)
    with pytest.raises(ReleaseVersionExistsError):
        _publish(
            registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[snapshot_id],
            coverage_report_path=coverage,
        )  # fmt: skip


@pytest.mark.parametrize(
    ("table", "version"),
    [("Prices", "v1"), ("../x", "v1"), ("prices", "../v1"), ("prices", ""), ("1prices", "v1")],
)
def test_invalid_names_rejected(
    registry: Registry, tmp_path: Path, parquet: Path, coverage: Path, table: str, version: str
) -> None:
    with pytest.raises(ValueError, match="invalid"):
        _publish(
            registry, tmp_path, table_name=table, version=version, parquet_files=[parquet],
            input_snapshot_ids=["x"], coverage_report_path=coverage,
        )  # fmt: skip


def test_naive_publication_time_rejected(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    with pytest.raises(ValueError, match="naive"):
        _publish(
            registry, tmp_path, parquet_files=[parquet], input_snapshot_ids=[snapshot_id],
            coverage_report_path=coverage, published_at_utc=datetime(2026, 10, 4),
        )  # fmt: skip
