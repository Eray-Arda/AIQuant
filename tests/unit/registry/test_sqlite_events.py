"""WP1 builder smoke tests for the append-only registry (full harness: quant-tester)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import (
    APPEND_ONLY_TABLES,
    SCHEMA_VERSION,
    TRIAL_INITIAL_STATE,
    TRIAL_TRANSITIONS,
    InvalidTransitionError,
    Registry,
    ReleaseFile,
    ReleaseRecord,
    SourceSnapshot,
    validate_transition,
)

SHA = "ab" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _fixed_clock() -> datetime:
    return datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)


def _snapshot(provider: str = "simfin", sha: str = SHA) -> SourceSnapshot:
    return SourceSnapshot(
        snapshot_id=f"{provider}-{sha[:16]}",
        provider=provider,
        url="https://example.invalid/file.csv",
        fetched_at="2026-10-04T12:00:00.000000Z",
        sha256=sha,
        byte_size=3,
        row_count=None,
        row_count_basis="unavailable:unsupported_format:.bin",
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


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[Registry]:
    reg = Registry(tmp_path / "reg" / "registry.sqlite3", clock=_fixed_clock)
    yield reg
    reg.close()


def _append(reg: Registry, from_state: str | None, to_state: str, entity_id: str = "t1") -> int:
    return reg.append_event(
        entity_type="trial",
        entity_id=entity_id,
        from_state=from_state,
        to_state=to_state,
        payload={"k": 1},
        code_commit=COMMIT,
    )


def test_schema_has_all_tables_triggers_and_version(registry: Registry) -> None:
    conn = sqlite3.connect(registry.path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        triggers = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    assert {"source_snapshot", "release", "event", "release_input"} <= tables
    for table in APPEND_ONLY_TABLES:
        assert {f"{table}_no_update", f"{table}_no_delete", f"{table}_no_replace"} <= triggers
    assert version == SCHEMA_VERSION


def test_snapshot_round_trip_and_ingested_event(registry: Registry) -> None:
    snap = _snapshot()
    registry.register_snapshot(snap, event_payload={"event": "ingested"})
    assert registry.get_snapshot(snap.snapshot_id) == snap
    assert registry.get_snapshot("simfin-0000000000000000") is None
    events = registry.events("source_snapshot", snap.snapshot_id)
    assert [(e.from_state, e.to_state) for e in events] == [(None, "ingested")]
    assert events[0].created_at_utc == "2026-10-04T12:00:00.000000Z"
    assert events[0].code_commit == COMMIT
    assert events[0].payload == {"event": "ingested"}


def test_row_count_none_round_trips_as_none_not_zero(registry: Registry) -> None:
    registry.register_snapshot(_snapshot(), event_payload={})
    assert registry.list_snapshots()[0].row_count is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE source_snapshot SET url = 'x'",
        "DELETE FROM source_snapshot",
        "UPDATE release SET version = 'v2'",
        "DELETE FROM release",
        "UPDATE release_input SET snapshot_id = snapshot_id",
        "DELETE FROM release_input",
        "UPDATE event SET to_state = 'x'",
        "DELETE FROM event",
    ],
)
def test_update_delete_blocked_on_every_table(registry: Registry, statement: str) -> None:
    snap = _snapshot()
    registry.register_snapshot(snap, event_payload={})
    registry.register_release(_release(snap.snapshot_id))
    # A plain connection (no pragmas set by us) proves the protection lives in the database.
    conn = sqlite3.connect(registry.path, isolation_level=None)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(statement)
    finally:
        conn.close()
    assert registry.get_snapshot(snap.snapshot_id) == snap


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT OR REPLACE INTO source_snapshot VALUES "
        "('simfin-abababababababab','simfin','u','2026-01-01T00:00:00.000000Z',"
        "'abababababababababababababababababababababababababababababababab',9,NULL,"
        "'unavailable:x','v','l','c','a')",
        "INSERT OR REPLACE INTO event (event_id, entity_type, entity_id, from_state, to_state, "
        "payload_json, created_at_utc, code_commit) VALUES (1,'a','b',NULL,'c','{}','t','x')",
    ],
)
def test_insert_or_replace_cannot_overwrite(registry: Registry, statement: str) -> None:
    registry.register_snapshot(_snapshot(), event_payload={})
    conn = sqlite3.connect(registry.path, isolation_level=None)  # recursive_triggers is OFF here
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(statement)
    finally:
        conn.close()
    assert registry.list_snapshots()[0].byte_size == 3


def test_duplicate_snapshot_registration_raises(registry: Registry) -> None:
    registry.register_snapshot(_snapshot(), event_payload={})
    with pytest.raises(sqlite3.IntegrityError):
        registry.register_snapshot(_snapshot(), event_payload={})
    assert len(registry.events("source_snapshot")) == 1  # the failed attempt left no event


def test_foreign_keys_enforced_for_release_inputs(registry: Registry) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        registry.register_release(_release("simfin-0123456789abcdef"))
    assert registry.list_releases() == []
    assert registry.events("release") == []


def test_release_round_trip(registry: Registry) -> None:
    snap = _snapshot()
    registry.register_snapshot(snap, event_payload={})
    rel = _release(snap.snapshot_id)
    registry.register_release(rel)
    assert registry.get_release("prices@v1") == rel
    assert registry.release_exists("prices", "v1")
    assert not registry.release_exists("prices", "v2")
    assert registry.releases_using_snapshot(snap.snapshot_id) == ["prices@v1"]


def test_manifest_fields_exact() -> None:
    assert list(_snapshot().to_manifest_dict()) == [
        "snapshot_id", "provider", "url", "fetched_at", "sha256", "byte_size",
        "row_count", "row_count_basis", "schema_version", "license_note", "coverage",
        "adapter_commit",
    ]  # fmt: skip


def _edges() -> list[tuple[str, str]]:
    return [(a, b) for a, nexts in TRIAL_TRANSITIONS.items() for b in sorted(nexts)]


def _non_edges() -> list[tuple[str, str]]:
    states = sorted(TRIAL_TRANSITIONS)
    return [(a, b) for a in states for b in states if b not in TRIAL_TRANSITIONS[a]]


def test_transition_table_matches_guide_sequence() -> None:
    # [G p.26]: proposed -> invalid/duplicate/queued -> running -> failed/completed ->
    # screened/rejected -> frozen_for_validation -> rejected/frozen_for_holdout -> final_decision
    assert TRIAL_INITIAL_STATE == "proposed"
    assert TRIAL_TRANSITIONS["proposed"] == {"invalid", "duplicate", "queued"}
    assert TRIAL_TRANSITIONS["queued"] == {"running"}
    assert TRIAL_TRANSITIONS["running"] == {"failed", "completed"}
    assert TRIAL_TRANSITIONS["completed"] == {"screened", "rejected"}
    assert TRIAL_TRANSITIONS["screened"] == {"frozen_for_validation"}
    assert TRIAL_TRANSITIONS["frozen_for_validation"] == {"rejected", "frozen_for_holdout"}
    assert TRIAL_TRANSITIONS["frozen_for_holdout"] == {"final_decision"}
    assert len(_edges()) == 3 + 1 + 2 + 2 + 1 + 2 + 1


@pytest.mark.parametrize(("from_state", "to_state"), _edges())
def test_every_listed_edge_is_valid(from_state: str, to_state: str) -> None:
    validate_transition("trial", from_state, to_state)


@pytest.mark.parametrize(("from_state", "to_state"), _non_edges())
def test_every_other_pair_is_invalid(from_state: str, to_state: str) -> None:
    with pytest.raises(InvalidTransitionError):
        validate_transition("trial", from_state, to_state)


def test_registry_walks_the_full_happy_path(registry: Registry) -> None:
    path = ["proposed", "queued", "running", "completed", "screened",
            "frozen_for_validation", "frozen_for_holdout", "final_decision"]  # fmt: skip
    previous: str | None = None
    for state in path:
        _append(registry, previous, state)
        previous = state
    assert registry.current_state("trial", "t1") == "final_decision"
    assert [e.to_state for e in registry.events("trial", "t1")] == path


def test_registry_rejects_invalid_and_stale_transitions(registry: Registry) -> None:
    with pytest.raises(InvalidTransitionError):
        _append(registry, None, "running")  # must start at proposed
    _append(registry, None, "proposed")
    with pytest.raises(InvalidTransitionError):
        _append(registry, "proposed", "running")  # skips queued
    with pytest.raises(InvalidTransitionError):
        _append(registry, "queued", "running")  # stale/wrong from_state
    with pytest.raises(InvalidTransitionError):
        _append(registry, None, "proposed")  # entity already exists
    _append(registry, "proposed", "invalid")
    with pytest.raises(InvalidTransitionError):
        _append(registry, "invalid", "queued")  # terminal
    assert [e.to_state for e in registry.events("trial", "t1")] == ["proposed", "invalid"]


def test_non_trial_entities_are_not_state_validated(registry: Registry) -> None:
    registry.append_event(
        entity_type="cache", entity_id="n", from_state=None, to_state="anything",
        payload={}, code_commit=COMMIT,
    )  # fmt: skip
    assert registry.current_state("cache", "n") == "anything"


def test_payload_must_be_json_without_nan(registry: Registry) -> None:
    with pytest.raises(ValueError, match="Out of range float"):
        registry.append_event(
            entity_type="cache", entity_id="y", from_state=None, to_state="z",
            payload={"v": float("nan")}, code_commit=COMMIT,
        )  # fmt: skip


def test_sql_injection_text_is_stored_verbatim(registry: Registry) -> None:
    evil = "x'); DROP TABLE event; --"
    registry.append_event(
        entity_type="cache", entity_id=evil, from_state=None, to_state="s",
        payload={"q": evil}, code_commit=COMMIT,
    )  # fmt: skip
    assert registry.events("cache", evil)[0].payload == {"q": evil}


@pytest.mark.parametrize("wal", [True, False])
def test_journal_mode_is_configurable(tmp_path: Path, wal: bool) -> None:
    with Registry(tmp_path / "r.sqlite3", wal=wal) as reg:
        mode = reg._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == ("wal" if wal else "delete")


def test_foreign_keys_pragma_is_on(registry: Registry) -> None:
    assert registry._conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_reopen_keeps_data_and_rejects_foreign_schema_version(tmp_path: Path) -> None:
    db = tmp_path / "r.sqlite3"
    with Registry(db) as reg:
        reg.register_snapshot(_snapshot(), event_payload={})
    with Registry(db) as reg:
        assert len(reg.list_snapshots()) == 1
    raw = sqlite3.connect(db)
    raw.execute("PRAGMA user_version = 99")
    raw.close()
    with pytest.raises(RuntimeError, match="schema version 99"):
        Registry(db)
