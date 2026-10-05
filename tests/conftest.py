"""Shared persistent-release support for tests that run the as-of join (WP7, WP6, WP4; D35).

The as-of join accepts only a persistent WP1 release, so every test publishes a real release
(Parquet files under ``normalized/``, registered in a SQLite WP1 registry, raw input snapshot
ingested and verified) into a temporary directory and joins against it. One session-wide store
keeps this fast: releases are content-addressed (same rows -> same release version), and a
release is immutable, so reuse cannot leak state between tests. Hypothesis tests use the same
store (a session-scoped fixture is allowed under ``@given``).

The ``pit_store`` fixture is session scoped and shared by every test directory.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from aiquant.pit import (
    JoinResult,
    Panel,
    PeriodRule,
    Query,
    ReleaseSource,
    StatementVersion,
    as_of_join,
    statement_versions_to_table,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

TABLE = "statement_version"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
PUBLISHED = datetime(2026, 10, 4, 10, 0, 0, tzinfo=UTC)


@dataclass
class PitStore:
    """A temporary WP1 store: registry + raw zone + normalized zone, all under ``root``."""

    root: Path
    registry: Registry
    raw_root: Path
    normalized_root: Path
    input_snapshot_id: str
    coverage_report: Path
    _memo: dict[Any, ReleaseSource] = field(default_factory=dict)

    def publish_files(self, files: Sequence[Path], version: str) -> ReleaseSource:
        """Publish Parquet files as ``statement_version@<version>`` (immutable, WP1 gate)."""
        publish_release(
            self.registry,
            table_name=TABLE,
            version=version,
            parquet_files=list(files),
            input_snapshot_ids=[self.input_snapshot_id],
            schema_check=CheckResult(True, "schema ok", {"checked": True}),
            duplicate_reconciliation=CheckResult(True, "no duplicate keys", {"duplicates": 0}),
            coverage_report_path=self.coverage_report,
            code_commit=COMMIT,
            published_at_utc=PUBLISHED,
            normalized_root=self.normalized_root,
            raw_root=self.raw_root,
        )
        return ReleaseSource(self.registry, f"{TABLE}@{version}", self.normalized_root)

    def source(self, rows: Iterable[StatementVersion], version: str | None = None) -> ReleaseSource:
        """A persistent release holding exactly ``rows`` (content-addressed unless named)."""
        materialized = tuple(rows)
        # str(value): Decimal('100') == Decimal('100.0') but they are different content
        memo_key = (frozenset((r, str(r.value)) for r in materialized), version)
        cached = self._memo.get(memo_key)
        if cached is not None:
            return cached
        source = self._publish_rows(materialized, version)
        self._memo[memo_key] = source
        return source

    def _publish_rows(
        self, rows: tuple[StatementVersion, ...], version: str | None
    ) -> ReleaseSource:
        table = statement_versions_to_table(rows)
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression="zstd")
        data = buffer.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        name = version or f"v{digest[:24]}"
        if self.registry.release_exists(TABLE, name):
            record = self.registry.get_release(f"{TABLE}@{name}")
            assert record is not None
            assert [f.sha256 for f in record.files] == [digest], (
                f"release {name!r} already exists with different content (a release is immutable)"
            )
            return ReleaseSource(self.registry, f"{TABLE}@{name}", self.normalized_root)
        staging = self.root / "staging"
        staging.mkdir(exist_ok=True)
        path = staging / f"{name}.parquet"
        path.write_bytes(data)
        try:
            return self.publish_files([path], name)
        finally:
            path.unlink(missing_ok=True)

    def release_dir(self, source: ReleaseSource) -> Path:
        table, version = source.release_id.split("@")
        return self.normalized_root / table / version

    def join_many(
        self,
        rows: Iterable[StatementVersion],
        when: datetime,
        queries: Iterable[Query],
        panel: Panel,
        rule: PeriodRule,
    ) -> tuple[JoinResult, ...]:
        return as_of_join(self.source(rows), when, queries=queries, panel=panel, period_rule=rule)


@pytest.fixture(scope="session")
def pit_store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[PitStore]:
    root = tmp_path_factory.mktemp("pit_store")
    registry = Registry(
        root / "registry" / "registry.sqlite3",
        clock=lambda: PUBLISHED,
    )
    raw_root = root / "raw"
    store = SnapshotStore(registry, raw_root)
    snapshot = store.ingest_file(
        "pit_test",
        b"input of the WP7 test releases\n",
        url="https://example.invalid/pit.csv",
        fetched_at_utc=PUBLISHED,
        schema_version="test-v1",
        license_note="synthetic test data",
        adapter_commit=COMMIT,
        coverage_note="not yet measured",
        original_filename="input.csv",
    )
    coverage = root / "coverage.txt"
    coverage.write_text("synthetic coverage report for the WP7 tests\n", encoding="utf-8")
    yield PitStore(
        root=root,
        registry=registry,
        raw_root=raw_root,
        normalized_root=root / "normalized",
        input_snapshot_id=snapshot.snapshot_id,
        coverage_report=coverage,
    )
    registry.close()
