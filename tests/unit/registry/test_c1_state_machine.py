"""C1 acceptance: the `[G p.26]` state machine enforced IN the database, and the claim log's rules.

Every row of the fixture's 144-pair matrix is driven through the **real trigger** over a raw
``sqlite3`` connection (`docs/plan_phase0c.md` C1 acceptance: "A raw SQL connection cannot insert an
invalid transition (trigger test)"), the eight unknown-state probes and the eight retry rows are
exercised, and the append-only guarantees are re-asserted on the new tables.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.codes import RefusalCode
from aiquant.registry.sqlite_events import (
    APPEND_ONLY_TABLES,
    ENTITY_TYPES,
    EVENT_GUARD_TRIGGERS,
    TRIAL_ALLOWED_EDGES,
    TRIAL_CHAIN_STAGES,
    TRIAL_STATES,
    InvalidTransitionError,
    Registry,
    canonical_json,
    classify_transition,
    digest_rows,
    validate_transition,
)
from aiquant.registry.trials import (
    RECORD_GROUPS,
    AttemptRecord,
    RecordGroupError,
    RetryError,
    counts,
    record_attempt,
    record_campaign,
    validate_group_row,
)

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
HASH_S1 = "837417f9c27f3fadab965b1427b23b047ecb68c95c5e58efe27c3c330b488e5d"
CLOCK = datetime(2026, 10, 11, 9, 0, 1, tzinfo=UTC)

#: A legal path to each state, used to put an entity into ``from_state`` before a matrix row.
_PATH_TO_STATE: dict[str, tuple[str, ...]] = {
    "proposed": ("proposed",),
    "invalid": ("proposed", "invalid"),
    "duplicate": ("proposed", "duplicate"),
    "queued": ("proposed", "queued"),
    "running": ("proposed", "queued", "running"),
    "failed": ("proposed", "queued", "running", "failed"),
    "completed": ("proposed", "queued", "running", "completed"),
    "screened": ("proposed", "queued", "running", "completed", "screened"),
    "rejected": ("proposed", "queued", "running", "completed", "rejected"),
    "frozen_for_validation": (
        "proposed",
        "queued",
        "running",
        "completed",
        "screened",
        "frozen_for_validation",
    ),
    "frozen_for_holdout": (
        "proposed",
        "queued",
        "running",
        "completed",
        "screened",
        "frozen_for_validation",
        "frozen_for_holdout",
    ),
    "final_decision": (
        "proposed",
        "queued",
        "running",
        "completed",
        "screened",
        "frozen_for_validation",
        "frozen_for_holdout",
        "final_decision",
    ),
}

_INSERT = (
    "INSERT INTO event (entity_type, entity_id, from_state, to_state, payload_json, "
    "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)"
)


def _raw(registry: Registry) -> sqlite3.Connection:
    """A fresh raw connection to the registry file (deliberately not the registry's own)."""
    conn = sqlite3.connect(registry.path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _transition(conn: sqlite3.Connection, entity: str, frm: str | None, to: str) -> None:
    conn.execute(_INSERT, ("trial", entity, frm, to, "{}", "2026-10-11T09:00:01Z", COMMIT))


def _drive(conn: sqlite3.Connection, entity: str, state: str) -> None:
    """Put ``entity`` into ``state`` along a legal path, over raw SQL."""
    path = _PATH_TO_STATE[state]
    for index, step in enumerate(path):
        _transition(conn, entity, None if index == 0 else path[index - 1], step)


def test_state_vocabulary_and_chain_are_the_fixture(
    c1: dict[str, dict[str, Any]],
) -> None:
    doc = c1["01_state_machine"]
    assert [row["states"] for row in doc["stages"]] == [list(group) for group in TRIAL_CHAIN_STAGES]
    assert tuple(doc["state_vocabulary"]["states"]) == TRIAL_STATES
    assert tuple(doc["terminal_states"]) == tuple(
        state for state in TRIAL_STATES if not _outgoing(state)
    )
    assert [(row["from_state"], row["to_state"]) for row in doc["allowed_edges"]] == list(
        TRIAL_ALLOWED_EDGES
    )
    assert doc["allowed_edges_count"] == len(TRIAL_ALLOWED_EDGES) == 12


def _outgoing(state: str) -> tuple[str, ...]:
    return tuple(to for frm, to in TRIAL_ALLOWED_EDGES if frm == state)


def test_the_fixture_refusal_classes_are_reproduced(
    c1: dict[str, dict[str, Any]],
) -> None:
    """The pure classifier reproduces all 144 rows' verdicts **and** their refusal classes."""
    doc = c1["01_state_machine"]
    codes = c1["00_inputs"]["refusal_codes"]
    class_by_name = {row["class"]: row["code"] for row in doc["refusal_classes"]}
    matrix = doc["transition_matrix"]
    assert len(matrix) == 144
    counts_by_class: dict[str, int] = {}
    for row in matrix:
        code = classify_transition(row["from_state"], row["to_state"])
        if row["verdict"] == "allowed":
            assert code is None, f"{row} should be allowed"
            continue
        expected = class_by_name[row["class"]]
        assert code is not None, f"{row} must be refused"
        assert code.value == expected, f"{row}: got {code}"
        counts_by_class[row["class"]] = counts_by_class.get(row["class"], 0) + 1
    declared = {row["class"]: row["count"] for row in doc["refusal_classes"]}
    assert counts_by_class == declared
    assert sum(counts_by_class.values()) == doc["totals"]["refused"] == 132
    assert all(code in codes for code in class_by_name.values())


def test_raw_sql_refuses_every_matrix_row(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """All 144 rows through the real BEFORE INSERT trigger, over a raw connection."""
    matrix = c1["01_state_machine"]["transition_matrix"]
    class_by_name = {row["class"]: row["code"] for row in c1["01_state_machine"]["refusal_classes"]}
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    conn = _raw(registry)
    try:
        allowed = refused = 0
        for index, row in enumerate(matrix):
            entity = f"TR-M{index}"
            _drive(conn, entity, row["from_state"])
            failure: str | None = None
            try:
                _transition(conn, entity, row["from_state"], row["to_state"])
            except sqlite3.IntegrityError as exc:
                failure = str(exc)
            if row["verdict"] == "allowed":
                assert failure is None, f"{row} was refused: {failure}"
                allowed += 1
            else:
                assert failure is not None, f"{row} was allowed but the fixture refuses it"
                expected = class_by_name[row["class"]]
                assert expected == failure, f"{row}: expected {expected}, got {failure}"
                refused += 1
        assert (allowed, refused) == (12, 132)
    finally:
        conn.close()
        registry.close()


def test_raw_sql_refuses_out_of_order_transitions(tmp_path: Path) -> None:
    """An allowed pair whose ``from_state`` is not the entity's latest recorded state refuses."""
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    conn = _raw(registry)
    try:
        _drive(conn, "TR-LATEST", "screened")
        with pytest.raises(sqlite3.IntegrityError, match=RefusalCode.TRANSITION_NOT_FROM_LATEST):
            _transition(conn, "TR-LATEST", "proposed", "queued")
        assert registry.current_state("trial", "TR-LATEST") == "screened"
    finally:
        conn.close()
        registry.close()


@pytest.mark.parametrize("index", range(8))
def test_unknown_state_probes(c1: dict[str, dict[str, Any]], index: int, tmp_path: Path) -> None:
    """The eight probes: the classifier names the code, and the database refuses them."""
    probe = c1["01_state_machine"]["unknown_state_probes"][index]
    frm, to = probe["from_state"], probe["to_state"]
    if to is None:
        # `to_state` is NOT NULL in the event table, so the column constraint refuses it before the
        # trigger; the API-level classifier still names the fixture's code.
        assert classify_transition(frm, to) == RefusalCode.STATE_UNKNOWN
        return
    assert classify_transition(frm, to) is not None
    assert classify_transition(frm, to).value == probe["code"]
    with pytest.raises(InvalidTransitionError) as exc:
        validate_transition("trial", frm, to)
    assert exc.value.code.value == probe["code"]
    registry = Registry(tmp_path / f"r{index}.sqlite3", clock=lambda: CLOCK)
    conn = _raw(registry)
    try:
        with pytest.raises(sqlite3.IntegrityError, match=probe["code"]):
            conn.execute(_INSERT, ("trial", "TR-P", frm, to, "{}", "2026-10-11T09:00:01Z", COMMIT))
    finally:
        conn.close()
        registry.close()


def test_non_lifecycle_entity_types_are_not_transition_validated(tmp_path: Path) -> None:
    """The guard covers the two lifecycle types; the others keep their own vocabulary."""
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        for kind in ("source_snapshot", "release", "cache", "hypothesis", "campaign"):
            registry.append_event(
                entity_type=kind,
                entity_id=f"{kind}-1",
                from_state=None,
                to_state="recorded",
                payload={},
                code_commit=COMMIT,
            )
        assert {"attempt", "campaign", "holdout_access", "hypothesis", "trial"} <= ENTITY_TYPES
        expected = c1_entity_types() | {"source_snapshot", "release", "trial", "cache"}
        assert expected == ENTITY_TYPES
    finally:
        registry.close()


def c1_entity_types() -> frozenset[str]:
    """The five C1 entity types the fixture pins (``after.entity_types_added``)."""
    return frozenset({"attempt", "trial", "hypothesis", "campaign", "holdout_access"})


_APPEND_ONLY_SEED_SQL: dict[str, tuple[str, tuple[object, ...]] | None] = {
    "source_snapshot": (
        "INSERT INTO source_snapshot (snapshot_id, provider, url, fetched_at, sha256, byte_size, "
        "row_count, row_count_basis, schema_version, license_note, coverage, adapter_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "src_a-aaaaaaaaaaaaaaaa",
            "src_a",
            "u",
            "t",
            "a" * 64,
            1,
            1,
            "caller_supplied",
            "v1",
            "n",
            "c",
            COMMIT,
        ),
    ),
    "release": (
        "INSERT INTO release (release_id, table_name, version, published_at_utc, "
        "schema_check_json, duplicate_reconciliation_json, coverage_report_path, "
        "coverage_report_sha256, files_json, "
        "code_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("crypto_bar@1", "crypto_bar", "1", "t", "{}", "{}", "p", "b" * 64, "[]", COMMIT),
    ),
    "release_input": (
        "INSERT INTO release_input (release_id, snapshot_id) VALUES (?, ?)",
        ("crypto_bar@1", "src_a-aaaaaaaaaaaaaaaa"),
    ),
    "event": None,
    "hypothesis": (
        "INSERT INTO hypothesis (attempt_id, hypothesis_id, campaign_id, row_json, "
        "null_reasons_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("A", "H", "C", "{}", "{}", "t", COMMIT),
    ),
    "trial_specification": (
        "INSERT INTO trial_specification (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("A", "C", "{}", "{}", "t", COMMIT),
    ),
    "trial_data_timing": (
        "INSERT INTO trial_data_timing (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("A", "C", "{}", "{}", "t", COMMIT),
    ),
    "search_provenance": (
        "INSERT INTO search_provenance (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("A", "C", "{}", "{}", "t", COMMIT),
    ),
    "trial_results": (
        "INSERT INTO trial_results (attempt_id, trial_id, campaign_id, row_json, "
        "null_reasons_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("A", "T", "C", "{}", "{}", "t", COMMIT),
    ),
    "governance": (
        "INSERT INTO governance (attempt_id, campaign_id, row_json, null_reasons_json, "
        "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?)",
        ("A", "C", "{}", "{}", "t", COMMIT),
    ),
    "trial_attempt": (
        "INSERT INTO trial_attempt (attempt_id, trial_id, hypothesis_id, campaign_id, "
        "canonical_hash, outcome, return_vector, evaluation_reused, created_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("A", "T", "H", "C", "a" * 64, "completed", 0, 0, "t", COMMIT),
    ),
    "result_array": (
        "INSERT INTO result_array (attempt_id, trial_id, column_name, path, sha256, byte_count, "
        "row_count, calendar_version, created_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("A", "T", "net_return", "p", "c" * 64, 1, 1, "cal-v1", "t", COMMIT),
    ),
    "result_array_integrity": (
        "INSERT INTO result_array_integrity (array_id, trial_id, code, trial_marker, "
        "recorded_sha256, recorded_row_count, detected_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (1, "T", "RESULTS_UNREADABLE", "results_unreadable", "c" * 64, 1, "t", COMMIT),
    ),
    "trial_transition_allowed": None,
    "holdout_access_receipt": (
        "INSERT INTO holdout_access_receipt (access_id, access_index, holdout_id, freeze_id, "
        "artefact_path, artefact_sha256, artefact_bytes, roles_json, requested_at, written_at, "
        "manifest_json, manifest_sha256, recorded_at_utc, code_commit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "HA-1",
            1,
            "H",
            "F",
            "p",
            "d" * 64,
            1,
            "[]",
            "t",
            "t",
            "{}",
            "e" * 64,
            "t",
            COMMIT,
        ),
    ),
    "campaign_receipt": (
        "INSERT INTO campaign_receipt (campaign_id, snapshot_ids_json, release_ids_json, "
        "uv_lock_sha256, calendar_version, schema_mappings_sha256, spec_sha256, code_commit, "
        "decision_table_json, manifest_json, manifest_sha256, created_at_utc) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("C", "[]", "[]", "f", "cal-v1", "g", "h", COMMIT, "{}", "{}", "e" * 64, "t"),
    ),
    "registry_migration_log": (
        "INSERT INTO registry_migration_log (from_version, to_version, objects_json, "
        "applied_at_utc, code_commit) VALUES (?, ?, ?, ?, ?)",
        (2, 3, "[]", "t", COMMIT),
    ),
}
"""A minimal, valid row for every append-only table, so the guards fire on a real row."""


def test_append_only_rows_refuse(tmp_path: Path) -> None:
    """UPDATE / DELETE / REPLACE on every registry table (new ones included)."""
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        registry.append_event(
            entity_type="campaign",
            entity_id="CAMP-A",
            from_state=None,
            to_state="recorded",
            payload={},
            code_commit=COMMIT,
        )
        conn = _raw(registry)
        try:
            triggers = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'"
                ).fetchall()
            }
            assert len(triggers) == 3 * len(APPEND_ONLY_TABLES) + len(EVENT_GUARD_TRIGGERS)
            for table in APPEND_ONLY_TABLES:
                assert {
                    f"{table}_no_update",
                    f"{table}_no_delete",
                    f"{table}_no_replace",
                } <= triggers
                seed = _APPEND_ONLY_SEED_SQL[table]
                if seed is not None:
                    conn.execute(*seed)
                with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                    conn.execute(f"UPDATE {table} SET rowid = rowid")  # noqa: S608
                with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                    conn.execute(f"DELETE FROM {table}")  # noqa: S608
                replace = f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}"  # noqa: S608
                with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                    conn.execute(replace)
        finally:
            conn.close()
    finally:
        registry.close()


# -- retries -----------------------------------------------------------------------------------


def _attempt(
    attempt_id: str,
    *,
    canonical_hash: str | None = HASH_S1,
    trial_id: str | None = "TR-1",
    outcome: str = "completed",
    return_vector: bool = True,
    **changes: object,
) -> AttemptRecord:
    base: dict[str, object] = {
        "attempt_id": attempt_id,
        "hypothesis_id": "HYP-1",
        "campaign_id": "CAMP-1",
        "outcome": outcome,
        "canonical_hash": canonical_hash,
        "trial_id": trial_id,
        "return_vector": return_vector,
    }
    base.update(changes)
    return AttemptRecord(**base)  # type: ignore[arg-type]


def test_retry_rules(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The eight retry rows of ``01_state_machine.yaml``, each exercised against the registry."""
    rules = c1["01_state_machine"]["retry_rules"]["rows"]
    assert len(rules) == 8
    by_case = {row["case"]: row for row in rules}
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        record_campaign(registry, campaign_id="CAMP-1", code_commit=COMMIT)
        # row 1: a retry with no predecessor
        with pytest.raises(RetryError) as exc:
            _attempt("ATT-R1", is_retry=True)
        assert exc.value.code.value == by_case["retry_without_predecessor"]["code"]
        # a failed predecessor to retry
        record_attempt(
            registry,
            _attempt("ATT-P", outcome="failed", return_vector=False, trial_id="TR-1"),
            state_sequence=("proposed", "queued", "running", "failed"),
            code_commit=COMMIT,
        )
        # row 2: inputs unchanged and the hash equal -> allowed
        record_attempt(
            registry,
            _attempt(
                "ATT-R2",
                is_retry=True,
                retry_of="ATT-P",
                predecessor_state="failed",
                inputs_changed=False,
                predecessor_canonical_hash=HASH_S1,
                trial_id="TR-2",
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        # row 3: inputs changed and the hash different -> allowed (a new unique evaluation)
        hash_s2 = c1["00_inputs"]["spec_canonical_strings"]["S2"]["sha256"]
        record_attempt(
            registry,
            _attempt(
                "ATT-R3",
                canonical_hash=hash_s2,
                trial_id="TR-3",
                is_retry=True,
                retry_of="ATT-P",
                predecessor_state="failed",
                inputs_changed=True,
                predecessor_canonical_hash=HASH_S1,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        # row 4: declares unchanged while the hash changed
        with pytest.raises(RetryError) as exc:
            record_attempt(
                registry,
                _attempt(
                    "ATT-R4",
                    canonical_hash=hash_s2,
                    trial_id="TR-4",
                    is_retry=True,
                    retry_of="ATT-P",
                    predecessor_state="failed",
                    inputs_changed=False,
                    predecessor_canonical_hash=HASH_S1,
                ),
                state_sequence=("proposed",),
                code_commit=COMMIT,
            )
        assert (
            exc.value.code.value
            == by_case["retry_declares_inputs_unchanged_but_hash_changed"]["code"]
        )
        # row 5: declares changed while the hashes are identical
        with pytest.raises(RetryError) as exc:
            record_attempt(
                registry,
                _attempt(
                    "ATT-R5",
                    is_retry=True,
                    retry_of="ATT-P",
                    predecessor_state="failed",
                    inputs_changed=True,
                    predecessor_canonical_hash=HASH_S1,
                ),
                state_sequence=("proposed",),
                code_commit=COMMIT,
            )
        assert (
            exc.value.code.value
            == by_case["retry_declares_inputs_changed_but_hash_identical"]["code"]
        )
        # row 7: the predecessor is not failed
        conn = _raw(registry)
        try:
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute("UPDATE trial_attempt SET outcome = 'completed'")
        finally:
            conn.close()
        with pytest.raises(RetryError) as exc:
            record_attempt(
                registry,
                _attempt(
                    "ATT-R7",
                    is_retry=True,
                    retry_of="ATT-R2",
                    predecessor_state="failed",
                    inputs_changed=False,
                    predecessor_canonical_hash=HASH_S1,
                ),
                state_sequence=("proposed",),
                code_commit=COMMIT,
            )
        assert exc.value.code.value == by_case["retry_of_a_predecessor_not_in_failed"]["code"]
        # row 8: a retry of a retry whose predecessor reached completed -> the same rule
        assert (
            by_case["retry_of_a_retry"]["code"]
            == by_case["retry_of_a_predecessor_not_in_failed"]["code"]
        )
        # row 6: the predecessor's rows are untouched by the retry (append-only)
        predecessor = registry._conn.execute(
            "SELECT outcome, canonical_hash FROM trial_attempt WHERE attempt_id = 'ATT-P'"
        ).fetchone()
        assert (str(predecessor["outcome"]), str(predecessor["canonical_hash"])) == (
            "failed",
            HASH_S1,
        )
        events = registry.events("attempt", "ATT-P")
        assert [e.to_state for e in events] == ["proposed", "queued", "running", "failed"]
    finally:
        registry.close()


def test_a_retry_without_a_predecessor_is_refused_by_the_row(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        record_campaign(registry, campaign_id="CAMP-1", code_commit=COMMIT)
        with pytest.raises(RetryError) as exc:
            record_attempt(
                registry,
                _attempt(
                    "ATT-X",
                    is_retry=True,
                    retry_of="ATT-MISSING",
                    predecessor_state="failed",
                ),
                state_sequence=("proposed",),
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.RETRY_NO_PREDECESSOR
    finally:
        registry.close()


def test_attempt_record_invariants_are_enforced() -> None:
    with pytest.raises(ValueError, match="compilation failure has neither"):
        _attempt("ATT-1", canonical_hash=None, trial_id="TR-1")
    with pytest.raises(ValueError, match="exactly one reason code"):
        _attempt("ATT-1", canonical_hash=None, trial_id=None)
    with pytest.raises(ValueError, match="return vector without a canonical"):
        _attempt(
            "ATT-1",
            canonical_hash=None,
            canonical_hash_reason_code="compilation_failed",
            trial_id=None,
            outcome="failed",
            return_vector=True,
        )
    with pytest.raises(ValueError, match="only a duplicate attempt"):
        _attempt("ATT-1", evaluation_reused=True)
    with pytest.raises(ValueError, match="not one of the 12"):
        _attempt("ATT-1", outcome="promoted")


def test_counts_requires_a_recorded_campaign(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        with pytest.raises(KeyError, match="not zero"):
            counts(registry, "CAMP-NONE")
    finally:
        registry.close()


# -- determinism (05_migration_invariant.yaml event_payload_determinism) -------------------------


def _row_sha256(row: Mapping[str, object]) -> str:
    """SHA-256 of one row's canonical JSON (the fixture's event-row digest rule)."""
    return hashlib.sha256(canonical_json(dict(row)).encode()).hexdigest()


def _event_row_object(registry: Registry, event_id: int) -> dict[str, Any]:
    row = registry._conn.execute(
        "SELECT code_commit, created_at_utc, entity_id, entity_type, event_id, from_state, "
        "payload_json, to_state FROM event WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    return dict(row)


def _append_probe(clock: datetime, tmp_path: Path, name: str) -> dict[str, Any]:
    registry = Registry(tmp_path / name, clock=lambda: clock)
    try:
        registry.append_event(
            entity_type="trial",
            entity_id="TR-001",
            from_state=None,
            to_state="proposed",
            payload={},
            code_commit=COMMIT,
        )
        event_id = registry.append_event(
            entity_type="trial",
            entity_id="TR-001",
            from_state="proposed",
            to_state="queued",
            payload={
                "attempt_id": "ATT-001",
                "spec_sha256": HASH_S1,
                "trial_id": "TR-001",
            },
            code_commit=COMMIT,
        )
        return _event_row_object(registry, event_id)
    finally:
        registry.close()


def test_event_payload_determinism(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The three determinism rows: two identical clocks agree, the control clock differs."""
    block = c1["05_migration_invariant"]["event_payload_determinism"]
    payload = canonical_json(block["payload_object"])
    assert payload == block["payload_canonical_json"]
    assert digest_rows([payload])
    assert len(payload.encode()) == block["payload_bytes"]

    rows = block["rows"]
    same_clock = datetime.fromisoformat(rows[0]["clock"].replace("Z", "+00:00"))
    other_clock = datetime.fromisoformat(rows[2]["clock"].replace("Z", "+00:00"))
    first = _append_probe(same_clock, tmp_path, "a.sqlite3")
    second = _append_probe(same_clock, tmp_path, "b.sqlite3")
    control = _append_probe(other_clock, tmp_path, "c.sqlite3")
    assert first == second, "two runs on an identical injected clock must be byte-identical"
    assert first != control, "the different-clock control must differ (otherwise vacuous)"
    assert first["payload_json"] == payload
    assert first["from_state"] == "proposed"
    assert first["to_state"] == "queued"


def test_the_fixture_row_digest_rule_reproduces(c1: dict[str, dict[str, Any]]) -> None:
    """The digest of ``05``'s event row, rebuilt from the fixture's own object.

    The row digest here is a plain SHA-256 of the row's canonical JSON (the fixture's
    ``event_payload_determinism`` rule); the *table* rule adds a trailing newline and the join,
    which ``test_c1_migration`` exercises.
    """
    block = c1["05_migration_invariant"]["event_payload_determinism"]
    assert _row_sha256(block["row_object"]) == block["row_sha256"]
    other = dict(block["row_object"])
    other["created_at_utc"] = "2026-10-11T09:00:02Z"
    assert _row_sha256(other) == block["rows"][2]["row_sha256"]
    assert digest_rows([canonical_json(block["payload_object"])]) != block["row_sha256"]


def test_record_group_error_is_typed() -> None:
    with pytest.raises(RecordGroupError) as exc:
        validate_group_row(RECORD_GROUPS[0], {"attempt_id": "A"}, {})
    assert exc.value.code == "required_field_missing"
