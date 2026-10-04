"""Shared fixtures for the WP1 storage smoke tests. Everything lives under ``tmp_path``."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore

FETCHED_AT = datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC)
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def ingest_kwargs() -> dict[str, object]:
    return {
        "url": "https://example.invalid/data.csv",
        "fetched_at_utc": FETCHED_AT,
        "schema_version": "test-v1",
        "license_note": "test data, not redistributable",
        "adapter_commit": COMMIT,
        "coverage_note": "not yet measured",
    }


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[Registry]:
    reg = Registry(
        tmp_path / "registry" / "registry.sqlite3",
        clock=lambda: datetime(2026, 10, 4, 10, 0, 0, tzinfo=UTC),
    )
    yield reg
    reg.close()


@pytest.fixture
def store(registry: Registry, tmp_path: Path) -> SnapshotStore:
    return SnapshotStore(registry, tmp_path / "raw")
