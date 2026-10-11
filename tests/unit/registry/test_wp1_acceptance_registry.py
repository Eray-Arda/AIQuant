"""WP1 plan acceptance test: "The registry rejects UPDATE/DELETE" [plan WP1; G p.26].

Plan WP1 test                                   | Test in this module
------------------------------------------------|------------------------------------------------
The registry rejects UPDATE/DELETE              | test_plan_registry_rejects_update_and_delete_*
  ... on every table                            |   (parametrized over all tables)
  ... including INSERT OR REPLACE attempts      | test_plan_registry_rejects_replace_*
  ... and raw sqlite3 connections outside API   | every test here opens ``sqlite3.connect`` itself;
                                                |   test_plan_raw_sqlite_connection_in_a_fresh_*

Every attempt must raise ``sqlite3.IntegrityError('append-only')`` and leave the stored rows
exactly as they were (compared against a full dump taken before the attempt).
"""

import json
import sqlite3
import subprocess
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import (
    APPEND_ONLY_TABLES,
    Registry,
    ReleaseFile,
    ReleaseRecord,
    SourceSnapshot,
)

SHA = "ab" * 32
SHA_2 = "cd" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"

# Static column lists (cross-checked against PRAGMA table_info in test_column_lists_are_current).
COLUMNS: dict[str, tuple[str, ...]] = {
    "source_snapshot": (
        "snapshot_id",
        "provider",
        "url",
        "fetched_at",
        "sha256",
        "byte_size",
        "row_count",
        "row_count_basis",
        "schema_version",
        "license_note",
        "coverage",
        "adapter_commit",
    ),
    "release": (
        "release_id",
        "table_name",
        "version",
        "published_at_utc",
        "schema_check_json",
        "duplicate_reconciliation_json",
        "coverage_report_path",
        "coverage_report_sha256",
        "files_json",
        "code_commit",
    ),
    "release_input": ("release_id", "snapshot_id"),
    "event": (
        "event_id",
        "entity_type",
        "entity_id",
        "from_state",
        "to_state",
        "payload_json",
        "created_at_utc",
        "code_commit",
    ),
    # -- C1 (plan_phase0c C1 schema bullet): the six record groups, the attempt log, the result
    # arrays, the seeded transition table, the receipts and the migration log.
    "hypothesis": (
        "row_id",
        "attempt_id",
        "trial_id",
        "hypothesis_id",
        "campaign_id",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "trial_specification": (
        "row_id",
        "attempt_id",
        "trial_id",
        "campaign_id",
        "canonical_hash",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "trial_data_timing": (
        "row_id",
        "attempt_id",
        "trial_id",
        "campaign_id",
        "discovery_id",
        "validation_id",
        "holdout_id",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "search_provenance": (
        "row_id",
        "attempt_id",
        "trial_id",
        "campaign_id",
        "proposer_policy_version",
        "seed",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "trial_results": (
        "row_id",
        "attempt_id",
        "trial_id",
        "campaign_id",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "governance": (
        "row_id",
        "attempt_id",
        "trial_id",
        "campaign_id",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ),
    "trial_attempt": (
        "attempt_id",
        "trial_id",
        "hypothesis_id",
        "campaign_id",
        "canonical_hash",
        "canonical_hash_reason_code",
        "outcome",
        "return_vector",
        "evaluation_reused",
        "reuses_evaluation_of",
        "retry_of",
        "predecessor_state",
        "inputs_changed",
        "predecessor_canonical_hash",
        "created_at_utc",
        "code_commit",
    ),
    "result_array": (
        "array_id",
        "attempt_id",
        "trial_id",
        "column_name",
        "path",
        "sha256",
        "byte_count",
        "row_count",
        "calendar_version",
        "created_at_utc",
        "code_commit",
    ),
    "result_array_integrity": (
        "marker_id",
        "array_id",
        "trial_id",
        "code",
        "trial_marker",
        "recorded_sha256",
        "observed_sha256",
        "recorded_row_count",
        "observed_row_count",
        "observed_bytes",
        "detected_at_utc",
        "code_commit",
    ),
    "trial_transition_allowed": ("from_state", "to_state"),
    "holdout_access_receipt": (
        "access_id",
        "access_index",
        "holdout_id",
        "freeze_id",
        "artefact_path",
        "artefact_sha256",
        "artefact_bytes",
        "roles_json",
        "requested_at",
        "written_at",
        "manifest_json",
        "manifest_sha256",
        "recorded_at_utc",
        "code_commit",
    ),
    "campaign_receipt": (
        "campaign_id",
        "snapshot_ids_json",
        "release_ids_json",
        "uv_lock_sha256",
        "calendar_version",
        "schema_mappings_sha256",
        "spec_sha256",
        "code_commit",
        "decision_table_json",
        "manifest_json",
        "manifest_sha256",
        "created_at_utc",
    ),
    "registry_migration_log": (
        "migration_id",
        "from_version",
        "to_version",
        "objects_json",
        "applied_at_utc",
        "code_commit",
    ),
}

_SELECT_ALL = {
    # Every append-only table of the v3 schema, in APPEND_ONLY_TABLES order, so the parametrized
    # attacks below cover the C1 tables as well as the four 0A ones.
    table: f"SELECT * FROM {table} ORDER BY rowid"  # noqa: S608
    for table in APPEND_ONLY_TABLES
}


def _snapshot(provider: str = "simfin", sha: str = SHA) -> SourceSnapshot:
    return SourceSnapshot(
        snapshot_id=f"{provider}-{sha[:16]}",
        provider=provider,
        url="https://example.invalid/file.csv",
        fetched_at="2026-10-04T12:00:00.000000Z",
        sha256=sha,
        byte_size=3,
        row_count=1,
        row_count_basis="caller_supplied",
        schema_version="v1",
        license_note="test",
        coverage="not yet measured",
        adapter_commit=COMMIT,
    )


def _release(snapshot_id: str) -> ReleaseRecord:
    return ReleaseRecord(
        release_id="prices@v1",
        table_name="prices",
        version="v1",
        published_at_utc="2026-10-04T12:00:00.000000Z",
        input_snapshot_ids=(snapshot_id,),
        schema_check={"passed": True},
        duplicate_reconciliation={"passed": True},
        coverage_report_path="cov.txt",
        coverage_report_sha256=SHA,
        files=(ReleaseFile(path="a.parquet", sha256=SHA, byte_size=1, row_count=1),),
        code_commit=COMMIT,
    )


_CONFLICT_TARGETS: dict[str, str] = {
    "source_snapshot": "snapshot_id",
    "release": "release_id",
    "release_input": "release_id, snapshot_id",
    "event": "event_id",
    "hypothesis": "row_id",
    "trial_specification": "row_id",
    "trial_data_timing": "row_id",
    "search_provenance": "row_id",
    "trial_results": "row_id",
    "governance": "row_id",
    "trial_attempt": "attempt_id",
    "result_array": "array_id",
    "result_array_integrity": "marker_id",
    "trial_transition_allowed": "from_state, to_state",
    "holdout_access_receipt": "access_id",
    "campaign_receipt": "campaign_id",
    "registry_migration_log": "migration_id",
}


@pytest.fixture(params=[True, False], ids=["wal", "rollback-journal"])
def seeded(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """A registry file with at least one row in every table, closed and ready for raw access."""
    path = tmp_path / "registry.sqlite3"
    with Registry(
        path, clock=lambda: datetime(2026, 10, 4, 12, 0, tzinfo=UTC), wal=request.param
    ) as reg:
        snap = _snapshot()
        reg.register_snapshot(snap, event_payload={"event": "ingested"})
        reg.register_release(_release(snap.snapshot_id))
        reg.append_event(
            entity_type="trial",
            entity_id="t1",
            from_state=None,
            to_state="proposed",
            payload={},
            code_commit=COMMIT,
        )
        _seed_c1_tables(reg)
    return path


_C1_SEED_SQL: dict[str, tuple[str, tuple[object, ...]]] = {
    "hypothesis": (
        "INSERT INTO hypothesis (attempt_id, hypothesis_id, campaign_id, row_json, "
        "null_reasons_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("a1", "h1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "trial_specification": (
        "INSERT INTO trial_specification (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("a1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "trial_data_timing": (
        "INSERT INTO trial_data_timing (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("a1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "search_provenance": (
        "INSERT INTO search_provenance (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("a1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "trial_results": (
        "INSERT INTO trial_results (attempt_id, trial_id, campaign_id, row_json, "
        "null_reasons_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("a1", "t1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "governance": (
        "INSERT INTO governance (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("a1", "c1", "{}", "{}", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "trial_attempt": (
        "INSERT INTO trial_attempt (attempt_id, trial_id, hypothesis_id, campaign_id, "
        "canonical_hash, outcome, return_vector, evaluation_reused, created_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("a1", "t1", "h1", "c1", SHA, "completed", 0, 0, "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
    "result_array": (
        "INSERT INTO result_array (attempt_id, trial_id, column_name, path, sha256, byte_count, "
        "row_count, calendar_version, created_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "a1",
            "t1",
            "net_return",
            "data/x.parquet",
            SHA,
            1,
            1,
            "cal-v1",
            "2026-10-04T12:00:00.000000Z",
            COMMIT,
        ),
    ),
    "result_array_integrity": (
        "INSERT INTO result_array_integrity (array_id, trial_id, code, trial_marker, "
        "recorded_sha256, recorded_row_count, detected_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            1,
            "t1",
            "RESULTS_UNREADABLE",
            "results_unreadable",
            SHA,
            1,
            "2026-10-04T12:00:00.000000Z",
            COMMIT,
        ),
    ),
    "holdout_access_receipt": (
        "INSERT INTO holdout_access_receipt (access_id, access_index, holdout_id, freeze_id, "
        "artefact_path, artefact_sha256, artefact_bytes, roles_json, requested_at, written_at, "
        "manifest_json, manifest_sha256, recorded_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "HA-1",
            1,
            "H1",
            "F1",
            "sealed/x.csv",
            SHA,
            1,
            "[]",
            "2026-10-04T12:00:00Z",
            "2026-10-04T12:00:00Z",
            "{}",
            SHA_2,
            "2026-10-04T12:00:00.000000Z",
            COMMIT,
        ),
    ),
    "campaign_receipt": (
        "INSERT INTO campaign_receipt (campaign_id, snapshot_ids_json, release_ids_json, "
        "uv_lock_sha256, calendar_version, schema_mappings_sha256, spec_sha256, code_commit, "
        "decision_table_json, manifest_json, manifest_sha256, created_at_utc) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "c1",
            "[]",
            "[]",
            SHA,
            "cal-v1",
            SHA,
            SHA,
            COMMIT,
            "{}",
            "{}",
            SHA_2,
            "2026-10-04T12:00:00.000000Z",
        ),
    ),
    "registry_migration_log": (
        "INSERT INTO registry_migration_log (from_version, to_version, objects_json, "
        "applied_at_utc, code_commit) VALUES (?, ?, ?, ?, ?)",
        (2, 3, "[]", "2026-10-04T12:00:00.000000Z", COMMIT),
    ),
}
#: ``trial_transition_allowed`` needs no seed: the schema creation seeds its 12 rows.


def _seed_c1_tables(reg: Registry) -> None:
    """One row in every C1 table, so "every table has rows before attacks" still holds."""
    for table, (statement, params) in _C1_SEED_SQL.items():
        reg._conn.execute(statement, params)
        assert table in APPEND_ONLY_TABLES


def _dump(path: Path) -> dict[str, list[tuple[object, ...]]]:
    conn = sqlite3.connect(path)
    try:
        return {t: [tuple(r) for r in conn.execute(sql)] for t, sql in _SELECT_ALL.items()}
    finally:
        conn.close()


def _raw(path: Path) -> sqlite3.Connection:
    """A connection opened outside the API: no pragmas set (recursive_triggers/foreign_keys OFF)."""
    return sqlite3.connect(path, isolation_level=None)


def test_column_lists_are_current(seeded: Path) -> None:
    conn = _raw(seeded)
    try:
        assert set(COLUMNS) == set(APPEND_ONLY_TABLES)
        for table, columns in COLUMNS.items():
            info = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
            assert tuple(info) == columns, table
    finally:
        conn.close()


def test_every_table_has_rows_before_attacks(seeded: Path) -> None:
    dump = _dump(seeded)
    assert all(len(rows) >= 1 for rows in dump.values()), {t: len(r) for t, r in dump.items()}


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_plan_registry_rejects_update_and_delete_on_every_table(seeded: Path, table: str) -> None:
    before = _dump(seeded)
    statements = [f"DELETE FROM {table}", f"DELETE FROM {table} WHERE rowid >= 1"]  # noqa: S608
    statements += [f"UPDATE {table} SET {c} = {c}" for c in COLUMNS[table]]  # noqa: S608
    statements += [f"UPDATE {table} SET {c} = {c} WHERE rowid = 1" for c in COLUMNS[table]]  # noqa: S608
    statements += [f"UPDATE OR REPLACE {table} SET {COLUMNS[table][0]} = {COLUMNS[table][0]}"]  # noqa: S608
    for statement in statements:
        conn = _raw(seeded)
        try:
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(statement)
        finally:
            conn.close()
    assert _dump(seeded) == before


def _first_row(path: Path, table: str) -> tuple[object, ...]:
    conn = sqlite3.connect(path)
    try:
        return tuple(conn.execute(_SELECT_ALL[table]).fetchone())
    finally:
        conn.close()


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
@pytest.mark.parametrize(
    "verb",
    ["INSERT OR REPLACE INTO", "REPLACE INTO", "INSERT OR IGNORE INTO", "INSERT INTO"],
)
def test_plan_registry_rejects_replace_of_an_existing_row_on_every_table(
    seeded: Path, table: str, verb: str
) -> None:
    before = _dump(seeded)
    row = _first_row(seeded, table)
    placeholders = ", ".join("?" for _ in row)
    conn = _raw(seeded)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(f"{verb} {table} VALUES ({placeholders})", row)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(f"{verb} {table} SELECT * FROM {table}")  # noqa: S608
    finally:
        conn.close()
    assert _dump(seeded) == before


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_plan_registry_rejects_upsert_do_update_on_every_table(seeded: Path, table: str) -> None:
    before = _dump(seeded)
    row = _first_row(seeded, table)
    columns = COLUMNS[table]
    placeholders = ", ".join("?" for _ in row)
    assignments = ", ".join(f"{c} = excluded.{c}" for c in columns)
    conflict_target = _CONFLICT_TARGETS[table]
    conn = _raw(seeded)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                f"INSERT INTO {table} VALUES ({placeholders}) "  # noqa: S608
                f"ON CONFLICT({conflict_target}) DO UPDATE SET {assignments}",
                row,
            )
    finally:
        conn.close()
    assert _dump(seeded) == before


def test_plan_registry_rejects_replace_that_collides_only_on_a_secondary_unique_key(
    seeded: Path,
) -> None:
    """``INSERT OR REPLACE`` deletes the *other* row that clashes on a UNIQUE column set."""
    before = _dump(seeded)
    conn = _raw(seeded)
    try:
        # Same (provider, sha256) as the stored snapshot, but a different primary key.
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "INSERT OR REPLACE INTO source_snapshot (snapshot_id, provider, url, fetched_at, "
                "sha256, byte_size, row_count, row_count_basis, schema_version, license_note, "
                "coverage, adapter_commit) SELECT 'simfin-ffffffffffffffff', provider, 'evil', "
                "fetched_at, sha256, 999, row_count, row_count_basis, schema_version, "
                "license_note, coverage, adapter_commit "
                "FROM source_snapshot"
            )
        # Same (table_name, version) as the stored release, different release_id.
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "INSERT OR REPLACE INTO release (release_id, table_name, version, "
                "published_at_utc, schema_check_json, duplicate_reconciliation_json, "
                "coverage_report_path, coverage_report_sha256, files_json, code_commit) "
                "SELECT 'prices@other', table_name, version, published_at_utc, '{}', '{}', "
                "'evil', coverage_report_sha256, '[]', code_commit FROM release"
            )
    finally:
        conn.close()
    assert _dump(seeded) == before


def test_registry_does_not_expose_any_mutating_api() -> None:
    forbidden = ("update", "delete", "remove", "replace", "drop", "truncate", "overwrite", "set_")
    public = [n for n in dir(Registry) if not n.startswith("_")]
    assert [n for n in public if n.startswith(forbidden)] == []
    assert {"append_event", "register_snapshot", "register_release"} <= set(public)


def test_append_only_is_not_read_only_new_rows_are_still_accepted(seeded: Path) -> None:
    """The guard targets modification of existing rows; plain appends must keep working."""
    conn = _raw(seeded)
    try:
        conn.execute(
            "INSERT INTO event (entity_type, entity_id, from_state, to_state, payload_json, "
            "created_at_utc, code_commit) VALUES ('note', 'n', NULL, 's', '{}', "
            "'2026-10-04T12:00:00.000000Z', 'x')"
        )
    finally:
        conn.close()
    assert len(_dump(seeded)["event"]) == 4  # snapshot ingested + release published + trial + note


def test_failed_attack_inside_an_open_transaction_does_not_commit_partial_damage(
    seeded: Path,
) -> None:
    before = _dump(seeded)
    conn = _raw(seeded)
    try:
        conn.execute("BEGIN")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM source_snapshot")
        conn.execute("ROLLBACK")
    finally:
        conn.close()
    assert _dump(seeded) == before


def test_plan_raw_sqlite_connection_in_a_fresh_interpreter_cannot_modify_rows(
    seeded: Path,
) -> None:
    """The protection lives in the database file, not in any Python object of this process."""
    before = _dump(seeded)
    script = textwrap.dedent(
        """
        import json, sqlite3, sys
        path = sys.argv[1]
        outcomes = {}
        attempts = {
            "delete_snapshot": "DELETE FROM source_snapshot",
            "update_snapshot": "UPDATE source_snapshot SET byte_size = 0",
            "delete_release": "DELETE FROM release",
            "update_release": "UPDATE release SET version = 'v2'",
            "delete_release_input": "DELETE FROM release_input",
            "update_release_input": "UPDATE release_input SET snapshot_id = snapshot_id",
            "delete_event": "DELETE FROM event",
            "update_event": "UPDATE event SET to_state = 'x'",
            "replace_event": "INSERT OR REPLACE INTO event SELECT * FROM event",
            "replace_snapshot": "INSERT OR REPLACE INTO source_snapshot "
                               "SELECT * FROM source_snapshot",
        }
        for label, sql in attempts.items():
            conn = sqlite3.connect(path, isolation_level=None)
            try:
                conn.execute(sql)
                outcomes[label] = "NO ERROR"
            except sqlite3.IntegrityError as exc:
                outcomes[label] = str(exc)
            finally:
                conn.close()
        print(json.dumps(outcomes))
        """
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, test-controlled script
        [sys.executable, "-c", script, str(seeded)], capture_output=True, text=True, check=True
    )
    outcomes = json.loads(result.stdout)
    assert len(outcomes) == 10
    assert set(outcomes.values()) == {"append-only"}, outcomes
    assert _dump(seeded) == before


def test_duplicate_registration_through_the_api_is_rejected_and_leaves_no_partial_rows(
    tmp_path: Path,
) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=lambda: datetime(2026, 10, 4, tzinfo=UTC)) as reg:
        snap = _snapshot()
        reg.register_snapshot(snap, event_payload={})
        reg.register_release(_release(snap.snapshot_id))
        events_before = len(reg.events())
        with pytest.raises(sqlite3.IntegrityError):
            reg.register_snapshot(snap, event_payload={})
        # Same (table, version) under a different release_id: secondary unique key.
        clash = ReleaseRecord(**{**_release(snap.snapshot_id).__dict__, "release_id": "prices@zz"})
        with pytest.raises(sqlite3.IntegrityError):
            reg.register_release(clash)
        # Same sha256 and provider but a different snapshot_id cannot even be constructed.
        with pytest.raises(ValueError, match="snapshot_id must equal"):
            SourceSnapshot(**{**snap.__dict__, "snapshot_id": "simfin-ffffffffffffffff"})
        assert len(reg.events()) == events_before
        assert [r.release_id for r in reg.list_releases()] == ["prices@v1"]
        assert reg.releases_using_snapshot(snap.snapshot_id) == ["prices@v1"]
        assert len(reg.list_snapshots()) == 1


def test_register_release_with_one_unknown_input_inserts_nothing(tmp_path: Path) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=lambda: datetime(2026, 10, 4, tzinfo=UTC)) as reg:
        good = _snapshot()
        reg.register_snapshot(good, event_payload={})
        bad_inputs = (good.snapshot_id, "simfin-0123456789abcdef")  # second one is unregistered
        record = ReleaseRecord(
            **{**_release(good.snapshot_id).__dict__, "input_snapshot_ids": bad_inputs}
        )
        with pytest.raises(sqlite3.IntegrityError):
            reg.register_release(record)
        assert reg.list_releases() == []
        assert reg.releases_using_snapshot(good.snapshot_id) == []
        assert [e.entity_type for e in reg.events()] == ["source_snapshot"]
