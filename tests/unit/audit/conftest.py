"""Shared fixtures for the WP4 audit tests (offline; fictional synthetic data only)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

from aiquant.adapters.simfin import (
    LICENSE_NOTE,
    SCHEMA_VERSION,
    SIMFIN_TABLES,
    measure_archive,
    table_url,
)
from aiquant.adapters.simfin_normalize import normalize_bars, read_table
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "wp4"
COMMIT = "b" * 40
FETCHED = datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)


def _load_synthetic() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "wp4_synth_audit", _FIXTURES / "synthetic_simfin.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp4_synth_audit"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def syn() -> ModuleType:
    return _load_synthetic()


IngestFn = Callable[..., Path]


@pytest.fixture
def registry_and_store(tmp_path: Path) -> Iterator[tuple[Registry, SnapshotStore]]:
    registry = Registry(tmp_path / "registry.sqlite")
    yield registry, SnapshotStore(registry, tmp_path / "raw")
    registry.close()


@pytest.fixture
def ingest(
    tmp_path: Path, syn: ModuleType, registry_and_store: tuple[Registry, SnapshotStore]
) -> IngestFn:
    """``ingest(overrides=None) -> manifest path``: ingest the synthetic archives as snapshots."""
    _, store = registry_and_store

    def run(overrides: dict[str, str] | None = None, name: str = "source_manifest.json") -> Path:
        texts = dict(syn.build_tables())
        texts.update(overrides or {})
        tables: dict[str, dict[str, str]] = {}
        for table in SIMFIN_TABLES:
            data = syn.make_zip(table.csv_member, texts[table.logical_name])
            measure = measure_archive(data, table)
            snap = store.ingest_file(
                "simfin",
                data,
                url=table_url(table),
                fetched_at_utc=FETCHED,
                schema_version=SCHEMA_VERSION,
                license_note=LICENSE_NOTE,
                adapter_commit=COMMIT,
                coverage_note=measure.coverage_note(),
                original_filename=table.zip_name,
                row_count=measure.row_count,
            )
            tables[table.logical_name] = {"snapshot_id": snap.snapshot_id}
        path = tmp_path / name
        path.write_text(json.dumps({"tables": tables}), encoding="utf-8")
        return path

    return run


@pytest.fixture
def synthetic_frames(tmp_path: Path, syn: ModuleType) -> dict[str, pl.DataFrame]:
    """Typed synthetic tables keyed by logical name; ``bars`` is the normalized price table."""
    frames: dict[str, pl.DataFrame] = {}
    for table in SIMFIN_TABLES:
        path = tmp_path / table.csv_member
        path.write_bytes(syn.build_tables()[table.logical_name].encode("utf-8"))
        frames[table.logical_name] = read_table(path, table)
    frames["bars"] = normalize_bars(frames["shareprices_daily"])
    return frames
