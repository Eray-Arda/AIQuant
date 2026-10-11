"""C1 acceptance: the v2 -> v3 migration is additive, logged and byte-identical (PD47, closes D17).

The fixture ``05_migration_invariant.yaml`` states properties, never DDL (its SCHEMA section 7
puts the exact SQL in the builder's hands): no pre-existing row may change, the new objects are
created empty except the seeded allowed-transition table, and every unexpected object refuses.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.codes import RefusalCode
from aiquant.registry.sqlite_events import (
    ENTITY_TYPES,
    EVENT_GUARD_TRIGGERS,
    MIGRATION_LOG_TABLE,
    PREVIOUS_SCHEMA_VERSION,
    SCHEMA_VERSION,
    TRIAL_ALLOWED_EDGES,
    TRIAL_TRANSITION_ALLOWED_TABLE,
    Registry,
    RegistryIntegrityError,
    RegistryMigrationError,
    _expected_schema,
    assert_expected_schema,
    check_byte_identity,
    digest_registry,
    digest_rows,
    legacy_v2_ddl,
    migrate_v2_to_v3,
    registry_digest,
    table_digest,
)

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
CLOCK = datetime(2026, 10, 11, 9, 0, 0, tzinfo=UTC)
_DIGEST_ORDER = (
    ("source_snapshot", "snapshot_id"),
    ("release", "release_id"),
    ("release_input", "release_id, snapshot_id"),
    ("event", "event_id"),
)
_RECORD_GROUP_TABLES = (
    "hypothesis",
    "trial_specification",
    "trial_data_timing",
    "search_provenance",
    "trial_results",
    "governance",
)


def _build_v2(path: Path) -> None:
    """A real version-2 registry with rows in all four tables, built from the frozen v2 DDL."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        for ddl in legacy_v2_ddl():
            conn.execute(ddl)
        snapshots = (
            (
                "src_a-aaaaaaaaaaaaaaaa",
                "src_a",
                "https://example.invalid/a",
                "2026-10-01T00:00:00.000000Z",
                "a" * 64,
                2048,
                128,
            ),
            (
                "src_b-bbbbbbbbbbbbbbbb",
                "src_b",
                "https://example.invalid/b",
                "2026-10-02T00:00:00.000000Z",
                "b" * 64,
                1024,
                64,
            ),
        )
        for snapshot_id, provider, url, fetched_at, sha256, size, rows in snapshots:
            conn.execute(
                "INSERT INTO source_snapshot (snapshot_id, provider, url, fetched_at, sha256, "
                "byte_size, row_count, row_count_basis, schema_version, license_note, coverage, "
                "adapter_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_id,
                    provider,
                    url,
                    fetched_at,
                    sha256,
                    size,
                    rows,
                    "caller_supplied",
                    "v1",
                    "note",
                    "coverage",
                    COMMIT,
                ),
            )
        conn.execute(
            "INSERT INTO release (release_id, table_name, version, published_at_utc, "
            "schema_check_json, duplicate_reconciliation_json, coverage_report_path, "
            "coverage_report_sha256, files_json, code_commit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "crypto_bar@1",
                "crypto_bar",
                "1",
                "2026-10-03T00:00:00.000000Z",
                "{}",
                "{}",
                "reports/x.md",
                "c" * 64,
                "[]",
                COMMIT,
            ),
        )
        conn.execute(
            "INSERT INTO release_input (release_id, snapshot_id) VALUES (?, ?)",
            ("crypto_bar@1", "src_a-aaaaaaaaaaaaaaaa"),
        )
        events = (
            (
                "source_snapshot",
                "src_a-aaaaaaaaaaaaaaaa",
                None,
                "ingested",
                "2026-10-01T00:00:00.000000Z",
            ),
            ("release", "crypto_bar@1", None, "published", "2026-10-03T00:00:00.000000Z"),
            ("trial", "TR-LEGACY-1", "proposed", "queued", "2026-10-04T00:00:00.000000Z"),
        )
        for entity_type, entity_id, from_state, to_state, at in events:
            conn.execute(
                "INSERT INTO event (entity_type, entity_id, from_state, to_state, payload_json, "
                "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (entity_type, entity_id, from_state, to_state, "{}", at, COMMIT),
            )
        conn.execute(f"PRAGMA user_version = {PREVIOUS_SCHEMA_VERSION}")
    finally:
        conn.close()


def _digests(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(path)
    try:
        return {table: table_digest(conn, table, order_by=order) for table, order in _DIGEST_ORDER}
    finally:
        conn.close()


def _registry_digest_of(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        return registry_digest(conn)
    finally:
        conn.close()


def _fresh_v3_objects() -> set[str]:
    """Every table and trigger of a freshly created v3 registry, as ``"type:name"``."""
    with tempfile.TemporaryDirectory() as tmp:
        registry = Registry(Path(tmp) / "r.sqlite3", clock=lambda: CLOCK)
        try:
            rows = registry._conn.execute(
                "SELECT type, name FROM sqlite_master WHERE type IN ('table', 'trigger')"
            ).fetchall()
            return {f"{row[0]}:{row[1]}" for row in rows}
        finally:
            registry.close()


def test_digest_rule_reproduces_the_fixture(c1: dict[str, dict[str, Any]]) -> None:
    """The row / table / registry digest rules of ``05`` reproduced byte-for-byte."""
    doc = c1["05_migration_invariant"]
    before = doc["before"]
    assert [row["table"] for row in before["tables"]] == [t for t, _ in _DIGEST_ORDER]
    digests: list[str] = []
    for table in before["tables"]:
        rows = table["rows"]
        assert len(rows) == table["row_count"]
        assert len("\n".join(rows).encode()) + 1 == table["bytes"]
        assert all(
            json.dumps(json.loads(row), sort_keys=True, separators=(",", ":")) == row
            for row in rows
        )
        computed = digest_rows(list(rows))
        assert computed == table["sha256"], table["table"]
        digests.append(computed)
    registry = digest_registry(digests)
    assert registry == before["registry_digest"]
    assert registry == doc["after"]["registry_digest"]
    assert before["user_version"] == PREVIOUS_SCHEMA_VERSION
    assert doc["after"]["user_version"] == SCHEMA_VERSION


def test_a_v2_registry_migrates_additively(tmp_path: Path) -> None:
    """A real v2 registry holding rows: every pre-existing row stays byte-identical."""
    path = tmp_path / "r.sqlite3"
    _build_v2(path)
    before = _digests(path)
    before_registry = digest_registry(list(before.values()))

    registry = Registry(path, clock=lambda: CLOCK, migration_code_commit=COMMIT)
    try:
        assert registry._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        record = registry.migration
        assert record is not None
        assert (record.from_version, record.to_version) == (PREVIOUS_SCHEMA_VERSION, SCHEMA_VERSION)
        assert record.code_commit == COMMIT
        assert record.rows_unchanged
        assert record.before_digests == record.after_digests
        seeded = registry._conn.execute(
            f"SELECT from_state, to_state FROM {TRIAL_TRANSITION_ALLOWED_TABLE}"  # noqa: S608
        ).fetchall()
        assert [(str(r[0]), str(r[1])) for r in seeded] == list(TRIAL_ALLOWED_EDGES)
        assert len(seeded) == 12
        log = registry._conn.execute(
            f"SELECT count(*) FROM {MIGRATION_LOG_TABLE}"  # noqa: S608
        ).fetchone()[0]
        assert log == 1
        for table in _RECORD_GROUP_TABLES:
            count = registry._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
            assert count == 0, table
        assert [event.entity_id for event in registry.events("trial")] == ["TR-LEGACY-1"]
    finally:
        registry.close()

    assert _digests(path) == before
    assert _registry_digest_of(path) == before_registry


def test_migration_mutations_are_detected(c1: dict[str, dict[str, Any]]) -> None:
    """The fixture's mutation rows, each against the code path it names."""
    before = c1["05_migration_invariant"]["before"]
    snap = next(row for row in before["tables"] if row["table"] == "source_snapshot")
    rows = snap["rows"]
    base = digest_rows(list(rows))
    assert base == snap["sha256"]
    mutations = {row["mutation"]: row for row in c1["05_migration_invariant"]["mutations"]}
    assert len(mutations) == 8

    reordered = mutations["re_encode_a_row_with_a_different_key_order"]["mutated_row"]
    mutated = digest_rows([reordered, rows[1]])
    assert mutated == mutations["re_encode_a_row_with_a_different_key_order"]["mutated_sha256"]
    assert mutated != base
    with pytest.raises(RegistryMigrationError) as exc:
        check_byte_identity({"source_snapshot": base}, {"source_snapshot": mutated})
    assert exc.value.code is RefusalCode.MIGRATION_ROW_MUTATED

    changed = mutations["change_one_value"]["mutated_row"]
    mutated = digest_rows([changed, rows[1]])
    assert mutated == mutations["change_one_value"]["mutated_sha256"]
    with pytest.raises(RegistryMigrationError) as exc:
        check_byte_identity({"source_snapshot": base}, {"source_snapshot": mutated})
    assert exc.value.code is RefusalCode.MIGRATION_ROW_MUTATED

    deleted = digest_rows([rows[1]])
    assert deleted == mutations["delete_a_pre_existing_row"]["mutated_sha256"]
    with pytest.raises(RegistryMigrationError) as exc:
        check_byte_identity({"source_snapshot": base, "event": "e"}, {"source_snapshot": deleted})
    assert exc.value.code is RefusalCode.MIGRATION_ROW_MUTATED
    with pytest.raises(RegistryMigrationError) as exc:
        check_byte_identity({"source_snapshot": base}, {})
    assert exc.value.code is RefusalCode.MIGRATION_ROW_DELETED


def test_unexpected_object_refuses_and_touches_nothing(tmp_path: Path) -> None:
    """``MIGRATION_UNEXPECTED_OBJECT``: the pre-migration audit refuses before writing anything."""
    path = tmp_path / "r.sqlite3"
    _build_v2(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("CREATE TABLE scratch (a INTEGER)")
    conn.close()
    before = _digests(path)
    raw = sqlite3.connect(path)
    try:
        with pytest.raises(RegistryMigrationError) as exc:
            migrate_v2_to_v3(raw, code_commit=COMMIT, clock=lambda: CLOCK)
    finally:
        raw.close()
    assert exc.value.code is RefusalCode.MIGRATION_UNEXPECTED_OBJECT
    assert _digests(path) == before
    check = sqlite3.connect(path)
    try:
        assert check.execute("PRAGMA user_version").fetchone()[0] == PREVIOUS_SCHEMA_VERSION
    finally:
        check.close()


def test_re_running_at_the_target_version_refuses(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    _build_v2(path)
    Registry(path, clock=lambda: CLOCK, migration_code_commit=COMMIT).close()
    raw = sqlite3.connect(path)
    try:
        with pytest.raises(RegistryMigrationError) as exc:
            migrate_v2_to_v3(raw, code_commit=COMMIT, clock=lambda: CLOCK)
    finally:
        raw.close()
    assert exc.value.code is RefusalCode.MIGRATION_ALREADY_AT_VERSION


@pytest.mark.parametrize("mutation", ["drop_a_new_trigger", "alter_a_pre_existing_table"])
def test_ddl_comparison_after_migration(tmp_path: Path, mutation: str) -> None:
    """``MIGRATION_DDL_MISMATCH``: the post-migration comparison catches a changed object."""
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        raw = sqlite3.connect(registry.path)
        try:
            if mutation == "drop_a_new_trigger":
                raw.execute(f"DROP TRIGGER {EVENT_GUARD_TRIGGERS[0]}")
            else:
                raw.execute("ALTER TABLE source_snapshot ADD COLUMN extra TEXT")
            raw.commit()
            with pytest.raises(RegistryMigrationError) as exc:
                assert_expected_schema(raw, _expected_schema())
        finally:
            raw.close()
    finally:
        registry.close()
    assert exc.value.code is RefusalCode.MIGRATION_DDL_MISMATCH


def test_migration_needs_a_real_code_commit(tmp_path: Path) -> None:
    """No placeholder commit is ever invented: the log row is evidence."""
    path = tmp_path / "r.sqlite3"
    _build_v2(path)
    raw = sqlite3.connect(path)
    try:
        with pytest.raises(ValueError, match="non-empty string"):
            migrate_v2_to_v3(raw, code_commit="  ", clock=lambda: CLOCK)
    finally:
        raw.close()
    with pytest.raises(RegistryIntegrityError, match="migration_code_commit"):
        Registry(path)
    check = sqlite3.connect(path)
    try:
        assert check.execute("PRAGMA user_version").fetchone()[0] == PREVIOUS_SCHEMA_VERSION
    finally:
        check.close()


def test_version_1_is_still_refused(tmp_path: Path) -> None:
    """Only the v2 -> v3 step exists; a version-1 database refuses (no silent migration)."""
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 1")
    raw.close()
    message = f"schema version 1, expected {SCHEMA_VERSION}"
    with pytest.raises(RegistryIntegrityError, match=message):
        Registry(path)


def test_new_objects_and_entity_types_match_the_fixture(c1: dict[str, dict[str, Any]]) -> None:
    """The fixture's nine objects are a subset of the created set; the five entity types match."""
    after = c1["05_migration_invariant"]["after"]
    created = _fresh_v3_objects()
    for entry in after["new_objects"]:
        assert entry["object"] in created, entry
    assert after["new_objects_count"] == len(after["new_objects"]) == 9
    assert len([o for o in after["new_objects"] if o["kind"] == "table"]) == 7
    seeded = next(
        o for o in after["new_objects"] if o["object"] == f"table:{TRIAL_TRANSITION_ALLOWED_TABLE}"
    )
    assert seeded["row_count"] == len(TRIAL_ALLOWED_EDGES) == 12
    added = set(after["entity_types_added"])
    assert added == {"attempt", "trial", "hypothesis", "campaign", "holdout_access"}
    assert added <= ENTITY_TYPES
    before = c1["05_migration_invariant"]["before"]
    assert (
        after["pre_existing_rows_unchanged_count"]
        == sum(row["row_count"] for row in before["tables"])
        == 7
    )
    assert after["migration_log_rows"] == 1
