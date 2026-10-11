"""WP1 negative and branch tests for ``aiquant.registry.sqlite_events``.

Covers record validation, the trial state machine [G p.26] (invalid transitions, every
terminal state, ``from_state`` mismatch), event input validation, transactions and open errors.
"""

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import (
    APPEND_ONLY_TABLES,
    EVENT_GUARD_TRIGGERS,
    SCHEMA_VERSION,
    TRIAL_INITIAL_STATE,
    TRIAL_TRANSITIONS,
    InvalidTransitionError,
    Registry,
    RegistryEvent,
    ReleaseFile,
    ReleaseRecord,
    SourceSnapshot,
    canonical_json,
    validate_transition,
)

SHA = "ab" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"
ALL_STATES = sorted(TRIAL_TRANSITIONS)


def _valid_snapshot() -> SourceSnapshot:
    return SourceSnapshot(
        snapshot_id=f"simfin-{SHA[:16]}",
        provider="simfin",
        url="https://example.invalid/f.csv",
        fetched_at="2026-10-04T12:00:00.000000Z",
        sha256=SHA,
        byte_size=3,
        row_count=2,
        row_count_basis="caller_supplied",
        schema_version="v1",
        license_note="test",
        coverage="not yet measured",
        adapter_commit=COMMIT,
    )


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[Registry]:
    reg = Registry(tmp_path / "reg.sqlite3", clock=lambda: datetime(2026, 10, 4, 12, 0, tzinfo=UTC))
    yield reg
    reg.close()


def _append(reg: Registry, from_state: str | None, to_state: str, entity_id: str = "t1") -> int:
    return reg.append_event(
        entity_type="trial",
        entity_id=entity_id,
        from_state=from_state,
        to_state=to_state,
        payload={},
        code_commit=COMMIT,
    )


# -- SourceSnapshot validation ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"snapshot_id": "nope"}, "invalid snapshot_id"),
        ({"snapshot_id": "simfin-ABABABABABABABAB"}, "invalid snapshot_id"),
        ({"snapshot_id": "simfin-" + SHA[:15]}, "invalid snapshot_id"),
        ({"snapshot_id": "sim-fin-" + SHA[:16]}, "invalid snapshot_id"),
        ({"snapshot_id": "simfin-" + "0" * 16}, "snapshot_id must equal"),
        ({"provider": "SimFin", "snapshot_id": "SimFin-" + SHA[:16]}, "invalid"),
        ({"provider": "sim-fin"}, "invalid provider"),
        ({"provider": ""}, "invalid provider"),
        ({"provider": "../x"}, "invalid provider"),
        ({"sha256": SHA.upper()}, "sha256 must be 64 lowercase hex"),
        ({"sha256": SHA[:-1]}, "sha256 must be 64 lowercase hex"),
        ({"sha256": SHA + "a"}, "sha256 must be 64 lowercase hex"),
        ({"sha256": "g" * 64}, "sha256 must be 64 lowercase hex"),
        ({"byte_size": -1}, "byte_size"),
        ({"byte_size": True}, "byte_size"),
        ({"row_count": -1}, "row_count"),
        ({"row_count": True}, "row_count"),
        ({"url": ""}, "url must be a non-empty"),
        ({"url": "   "}, "url must be a non-empty"),
        ({"schema_version": ""}, "schema_version must be a non-empty"),
        ({"license_note": " \t"}, "license_note must be a non-empty"),
        ({"coverage": ""}, "coverage must be a non-empty"),
        ({"adapter_commit": "\n"}, "adapter_commit must be a non-empty"),
        ({"fetched_at": "2026-10-04T12:00:00.000000"}, "ending in 'Z'"),
        ({"fetched_at": ""}, "ending in 'Z'"),
    ],
)
def test_source_snapshot_rejects_invalid_fields(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_valid_snapshot(), **changes)


def test_source_snapshot_accepts_boundary_values() -> None:
    assert replace(_valid_snapshot(), byte_size=0, row_count=0).row_count == 0
    unknown = replace(
        _valid_snapshot(), row_count=None, row_count_basis="unavailable:unsupported_format:.zip"
    )
    assert unknown.row_count is None
    underscored = replace(_valid_snapshot(), provider="a_1", snapshot_id="a_1-" + SHA[:16])
    assert underscored.provider == "a_1"


def test_source_snapshot_is_frozen() -> None:
    snap = _valid_snapshot()
    with pytest.raises(AttributeError):
        snap.url = "x"  # type: ignore[misc]


def test_manifest_json_layout_is_canonical() -> None:
    text = _valid_snapshot().to_manifest_json()
    assert text.endswith("}\n")
    decoded = json.loads(text)
    assert list(decoded) == sorted(decoded)  # sorted keys
    assert text == json.dumps(decoded, sort_keys=True, indent=2) + "\n"
    assert set(decoded) == set(_valid_snapshot().__dataclass_fields__)


def _manifest() -> dict[str, object]:
    return _valid_snapshot().to_manifest_dict()


def test_from_manifest_dict_round_trip() -> None:
    snap = _valid_snapshot()
    assert SourceSnapshot.from_manifest_dict(snap.to_manifest_dict()) == snap
    null_count = replace(snap, row_count=None, row_count_basis="unavailable:csv_not_auto_counted")
    assert SourceSnapshot.from_manifest_dict(null_count.to_manifest_dict()) == null_count


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("coverage"), "missing=\\['coverage'\\]"),
        (lambda d: d.update(extra=1), "unexpected=\\['extra'\\]"),
        (lambda d: d.update(row_count="5"), "row_count must be an int or null"),
        (lambda d: d.update(row_count=1.5), "row_count must be an int or null"),
        (lambda d: d.update(byte_size="3"), "byte_size must be an int"),
        (lambda d: d.update(byte_size=3.0), "byte_size must be an int"),
        (lambda d: d.update(byte_size=None), "byte_size must be an int"),
        (lambda d: d.update(byte_size=True), "byte_size"),
        (lambda d: d.update(row_count=True), "row_count"),
        (lambda d: d.update(sha256="xyz"), "sha256"),
    ],
)
def test_from_manifest_dict_rejects_tampered_content(mutate: object, message: str) -> None:
    data = _manifest()
    mutate(data)  # type: ignore[operator]
    with pytest.raises(ValueError, match=message):
        SourceSnapshot.from_manifest_dict(data)


def test_release_dataclasses_serialise_to_plain_json() -> None:
    file = ReleaseFile(path="a.parquet", sha256=SHA, byte_size=1, row_count=2)
    assert file.to_dict() == {"path": "a.parquet", "sha256": SHA, "byte_size": 1, "row_count": 2}
    record = ReleaseRecord(
        release_id="prices@v1",
        table_name="prices",
        version="v1",
        published_at_utc="2026-10-04T12:00:00.000000Z",
        input_snapshot_ids=("simfin-aaaaaaaaaaaaaaaa", "simfin-bbbbbbbbbbbbbbbb"),
        schema_check={"passed": True},
        duplicate_reconciliation={"passed": True},
        coverage_report_path="c.txt",
        coverage_report_sha256=SHA,
        files=(file,),
        code_commit=COMMIT,
    )
    as_dict = record.to_dict()
    assert json.loads(json.dumps(as_dict)) == as_dict
    assert as_dict["input_snapshot_ids"] == ["simfin-aaaaaaaaaaaaaaaa", "simfin-bbbbbbbbbbbbbbbb"]
    assert as_dict["files"] == [file.to_dict()]


# -- canonical_json and events -----------------------------------------------------------------


def test_canonical_json_is_order_independent_compact_and_utf8() -> None:
    assert canonical_json({"b": 1, "a": [2, {"d": 1, "c": 2}]}) == '{"a":[2,{"c":2,"d":1}],"b":1}'
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1})
    assert canonical_json({"k": "é日本"}) == '{"k":"é日本"}'


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_non_finite_numbers(bad: float) -> None:
    with pytest.raises(ValueError, match="Out of range float"):
        canonical_json({"v": bad})


def test_canonical_json_rejects_non_json_types() -> None:
    with pytest.raises(TypeError):
        canonical_json({"v": {1, 2}})
    with pytest.raises(TypeError):
        canonical_json({"v": b"bytes"})


def test_registry_event_payload_must_be_a_json_object() -> None:
    event = RegistryEvent(1, "e", "i", None, "s", '{"a":1}', "t", "c")
    assert event.payload == {"a": 1}
    with pytest.raises(TypeError, match="not a JSON object"):
        RegistryEvent(1, "e", "i", None, "s", "[1,2]", "t", "c").payload  # noqa: B018


@pytest.mark.parametrize("field", ["entity_type", "entity_id", "to_state", "code_commit"])
@pytest.mark.parametrize("blank", ["", " ", "\t\n"])
def test_append_event_rejects_blank_required_fields(
    registry: Registry, field: str, blank: str
) -> None:
    kwargs: dict[str, object] = {
        "entity_type": "cache",
        "entity_id": "n",
        "from_state": None,
        "to_state": "s",
        "payload": {},
        "code_commit": COMMIT,
    }
    kwargs[field] = blank
    with pytest.raises(ValueError, match=f"{field} must be a non-empty string"):
        registry.append_event(**kwargs)  # type: ignore[arg-type]
    assert registry.events() == []


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"v": float("nan")}, ValueError),
        ({"v": float("inf")}, ValueError),
        ({"v": {1}}, TypeError),
        ({"v": object()}, TypeError),
    ],
)
def test_append_event_rejects_non_json_payload_without_side_effects(
    registry: Registry, payload: dict[str, object], error: type[Exception]
) -> None:
    with pytest.raises(error):
        registry.append_event(
            entity_type="cache",
            entity_id="n",
            from_state=None,
            to_state="s",
            payload=payload,
            code_commit=COMMIT,
        )
    assert registry.events() == []


@pytest.mark.parametrize(
    ("clock_value", "message"),
    [
        (datetime(2026, 10, 4, 12, 0), "naive"),
        (datetime(2026, 10, 4, 12, 0, tzinfo=timezone(timedelta(hours=1))), "UTC"),
    ],
)
def test_clock_must_return_aware_utc(tmp_path: Path, clock_value: datetime, message: str) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=lambda: clock_value) as reg:
        with pytest.raises(ValueError, match=message):
            reg.append_event(
                entity_type="cache",
                entity_id="n",
                from_state=None,
                to_state="s",
                payload={},
                code_commit=COMMIT,
            )
        assert reg.events() == []


def test_default_clock_is_utc_wall_clock(tmp_path: Path) -> None:
    before = datetime.now(UTC) - timedelta(seconds=1)
    with Registry(tmp_path / "r.sqlite3") as reg:
        reg.append_event(
            entity_type="cache",
            entity_id="n",
            from_state=None,
            to_state="s",
            payload={},
            code_commit=COMMIT,
        )
        stamp = reg.events()[0].created_at_utc
    assert stamp.endswith("Z")
    assert before <= datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def test_event_ids_are_strictly_increasing_and_never_reused(registry: Registry) -> None:
    ids = [
        registry.append_event(
            entity_type="cache",
            entity_id=f"n{i}",
            from_state=None,
            to_state="s",
            payload={"i": i},
            code_commit=COMMIT,
        )
        for i in range(5)
    ]
    assert ids == sorted(ids)
    assert len(set(ids)) == 5
    assert [e.event_id for e in registry.events()] == ids


def test_events_filters_by_type_and_id(registry: Registry) -> None:
    for entity_type, entity_id in [("cache", "1"), ("cache", "2"), ("release", "1")]:
        registry.append_event(
            entity_type=entity_type,
            entity_id=entity_id,
            from_state=None,
            to_state="s",
            payload={},
            code_commit=COMMIT,
        )
    assert len(registry.events()) == 3
    assert len(registry.events("cache")) == 2
    assert len(registry.events(entity_id="1")) == 2
    assert len(registry.events("cache", "2")) == 1
    assert registry.events("zzz") == []


# -- trial state machine ---------------------------------------------------------------------


def test_validate_transition_checks_first_state_unknown_states_and_other_entities() -> None:
    validate_transition("trial", None, TRIAL_INITIAL_STATE)
    for first in ALL_STATES:
        if first != TRIAL_INITIAL_STATE:
            with pytest.raises(InvalidTransitionError, match="first state must be 'proposed'"):
                validate_transition("trial", None, first)
    # A to_state outside the closed vocabulary is reported as such even for a first event: the
    # vocabulary is checked before the initial-state rule (C1; the fixture's unknown-state probes).
    with pytest.raises(InvalidTransitionError, match="unknown state 'bogus'"):
        validate_transition("trial", None, "bogus")
    with pytest.raises(InvalidTransitionError, match="unknown state 'bogus'"):
        validate_transition("trial", "bogus", "queued")
    with pytest.raises(InvalidTransitionError, match="unknown state 'bogus'"):
        validate_transition("trial", "proposed", "bogus")
    with pytest.raises(InvalidTransitionError, match="unknown state 'bogus'"):
        validate_transition("trial", "failed", "bogus")
    # Entity types without a state machine are not validated at all.
    validate_transition("release", "anything", "goes")
    validate_transition("source_snapshot", None, "ingested")
    validate_transition("campaign", None, "recorded")
    # The two lifecycle types are both validated.
    validate_transition("attempt", None, TRIAL_INITIAL_STATE)
    with pytest.raises(InvalidTransitionError, match="first state must be 'proposed'"):
        validate_transition("attempt", None, "running")


def test_invalid_transition_error_is_a_value_error() -> None:
    assert issubclass(InvalidTransitionError, ValueError)


def test_terminal_message_names_the_terminal_state() -> None:
    with pytest.raises(InvalidTransitionError, match=r"none \(terminal\)"):
        validate_transition("trial", "failed", "queued")
    with pytest.raises(InvalidTransitionError, match="allowed from 'proposed'"):
        validate_transition("trial", "proposed", "running")


_PATH_TO = {
    "invalid": ["proposed", "invalid"],
    "duplicate": ["proposed", "duplicate"],
    "failed": ["proposed", "queued", "running", "failed"],
    "rejected": ["proposed", "queued", "running", "completed", "rejected"],
    "final_decision": [
        "proposed",
        "queued",
        "running",
        "completed",
        "screened",
        "frozen_for_validation",
        "frozen_for_holdout",
        "final_decision",
    ],
}
_REJECTED_LATE = [
    "proposed",
    "queued",
    "running",
    "completed",
    "screened",
    "frozen_for_validation",
    "rejected",
]


def _walk(reg: Registry, path: list[str], entity_id: str) -> None:
    previous: str | None = None
    for state in path:
        _append(reg, previous, state, entity_id)
        previous = state


@pytest.mark.parametrize("terminal", sorted(_PATH_TO))
def test_no_transition_out_of_any_terminal_state_through_the_registry(
    registry: Registry, terminal: str
) -> None:
    assert TRIAL_TRANSITIONS[terminal] == frozenset()
    _walk(registry, _PATH_TO[terminal], "t1")
    events_before = registry.events("trial", "t1")
    for target in [*ALL_STATES, "bogus"]:
        with pytest.raises(InvalidTransitionError):
            _append(registry, terminal, target)
        with pytest.raises(InvalidTransitionError):
            _append(registry, None, target)  # cannot restart the entity either
    assert registry.events("trial", "t1") == events_before
    assert registry.current_state("trial", "t1") == terminal


def test_rejected_is_terminal_when_reached_from_frozen_for_validation(registry: Registry) -> None:
    _walk(registry, _REJECTED_LATE, "t1")
    for target in ALL_STATES:
        with pytest.raises(InvalidTransitionError):
            _append(registry, "rejected", target)


def test_failed_run_is_never_overwritten_by_a_retry_transition(registry: Registry) -> None:
    """[G p.26]: 'Do not overwrite a failed run with a successful retry.'"""
    _walk(registry, _PATH_TO["failed"], "t1")
    for target in ("queued", "running", "completed"):
        with pytest.raises(InvalidTransitionError):
            _append(registry, "failed", target)
    # A retry is a new entity (a new record), which starts at 'proposed'.
    _append(registry, None, "proposed", "t1-retry")
    assert registry.current_state("trial", "t1") == "failed"


@pytest.mark.parametrize(
    ("setup", "from_state", "to_state"),
    [
        (["proposed", "queued"], "proposed", "queued"),  # stale: the trial already moved on
        (["proposed", "queued"], "queued", "queued"),  # self transition via matching from_state
        (["proposed", "queued", "running"], "queued", "running"),  # stale but a valid edge
        (["proposed"], None, "proposed"),  # first-state claim on an existing entity
        (["proposed"], "running", "completed"),  # from_state ahead of the recorded state
        (["proposed"], "bogus", "queued"),
        ([], "proposed", "queued"),  # entity does not exist yet
        ([], "queued", "running"),
    ],
)
def test_from_state_must_equal_the_recorded_current_state(
    registry: Registry, setup: list[str], from_state: str | None, to_state: str
) -> None:
    _walk(registry, setup, "t1")
    before = registry.events("trial", "t1")
    with pytest.raises(InvalidTransitionError):
        _append(registry, from_state, to_state)
    assert registry.events("trial", "t1") == before


def test_from_state_mismatch_message_names_the_recorded_state(registry: Registry) -> None:
    _walk(registry, ["proposed", "queued"], "t1")
    with pytest.raises(InvalidTransitionError, match="recorded current state 'queued'"):
        _append(registry, "proposed", "queued")


def test_trials_do_not_share_state(registry: Registry) -> None:
    _walk(registry, ["proposed", "queued", "running"], "a")
    _append(registry, None, "proposed", "b")
    assert registry.current_state("trial", "a") == "running"
    assert registry.current_state("trial", "b") == "proposed"
    assert registry.current_state("trial", "c") is None
    with pytest.raises(InvalidTransitionError):
        _append(registry, "running", "failed", "b")  # b is only proposed


def test_every_listed_edge_is_accepted_by_the_registry_from_the_correct_state(
    registry: Registry,
) -> None:
    """Edge coverage through the real ``append_event`` path, not just the pure function."""
    prefix = {  # shortest legal path that ends in each non-terminal source state
        "proposed": ["proposed"],
        "queued": ["proposed", "queued"],
        "running": ["proposed", "queued", "running"],
        "completed": ["proposed", "queued", "running", "completed"],
        "screened": ["proposed", "queued", "running", "completed", "screened"],
        "frozen_for_validation": [
            "proposed",
            "queued",
            "running",
            "completed",
            "screened",
            "frozen_for_validation",
        ],
        "frozen_for_holdout": [
            "proposed",
            "queued",
            "running",
            "completed",
            "screened",
            "frozen_for_validation",
            "frozen_for_holdout",
        ],
    }
    count = 0
    for source, targets in TRIAL_TRANSITIONS.items():
        for target in sorted(targets):
            entity = f"{source}->{target}"
            _walk(registry, prefix[source], entity)
            _append(registry, source, target, entity)
            assert registry.current_state("trial", entity) == target
            count += 1
    assert count == 12


# -- transactions, open errors -------------------------------------------------------------------


def test_transaction_rolls_back_everything_on_error(registry: Registry) -> None:
    class BoomError(Exception):
        pass

    def work() -> None:
        with registry.transaction():
            _append(registry, None, "proposed", "x")
            raise BoomError

    with pytest.raises(BoomError):
        work()
    assert registry.events() == []
    _append(registry, None, "proposed", "x")  # the registry is usable afterwards
    assert len(registry.events()) == 1


def test_nested_transaction_joins_the_outer_one(registry: Registry) -> None:
    class BoomError(Exception):
        pass

    def work() -> None:
        with registry.transaction():
            with registry.transaction():
                _append(registry, None, "proposed", "inner")
            _append(registry, None, "proposed", "outer")
            assert len(registry.events()) == 2  # visible inside, not yet committed
            raise BoomError

    with pytest.raises(BoomError):
        work()
    assert registry.events() == []  # inner work was rolled back with the outer transaction


def test_nested_transaction_commits_only_with_the_outermost(registry: Registry) -> None:
    with registry.transaction():
        with registry.transaction():
            _append(registry, None, "proposed", "a")
        _append(registry, None, "proposed", "b")
    other = sqlite3.connect(registry.path)
    try:
        assert other.execute("SELECT count(*) FROM event").fetchone()[0] == 2
    finally:
        other.close()


def test_uncommitted_work_is_invisible_to_other_connections(registry: Registry) -> None:
    other = sqlite3.connect(registry.path)
    try:
        with registry.transaction():
            _append(registry, None, "proposed", "a")
            assert other.execute("SELECT count(*) FROM event").fetchone()[0] == 0
        assert other.execute("SELECT count(*) FROM event").fetchone()[0] == 1
    finally:
        other.close()


def test_transaction_survives_a_statement_that_already_ended_the_transaction(
    registry: Registry,
) -> None:
    """If the transaction was already rolled back by SQLite, the error still propagates."""

    def work() -> None:
        with registry.transaction():
            registry._conn.execute("ROLLBACK")
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        work()
    _append(registry, None, "proposed", "after")  # depth counter was reset
    assert len(registry.events()) == 1


def test_open_creates_missing_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "c" / "registry.sqlite3"
    with Registry(path) as reg:
        assert reg.path == path
    assert path.is_file()


def test_reopening_is_idempotent_and_does_not_duplicate_triggers(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    for _ in range(3):
        Registry(path).close()
    conn = sqlite3.connect(path)
    try:
        guard_count = 3 * len(APPEND_ONLY_TABLES) + len(EVENT_GUARD_TRIGGERS)
        assert conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='trigger'"
        ).fetchone() == (guard_count,)
        assert conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    finally:
        conn.close()


@pytest.mark.parametrize("version", [1, 99, -1])
def test_foreign_schema_version_is_refused_and_the_connection_is_released(
    tmp_path: Path, version: int
) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {version}")
    raw.close()
    with pytest.raises(RuntimeError, match=f"schema version {version}"):
        Registry(path)
    # The failed open left nothing locked: a plain connection can still write.
    conn = sqlite3.connect(path, timeout=0.1)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_context_manager_closes_the_connection(tmp_path: Path) -> None:
    with Registry(tmp_path / "r.sqlite3") as reg:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        reg.events()


def test_register_snapshot_is_atomic_when_the_event_append_fails(
    registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_: object) -> int:
        raise RuntimeError("simulated failure after the row insert")

    monkeypatch.setattr(registry, "append_event", broken)
    with pytest.raises(RuntimeError, match="simulated failure"):
        registry.register_snapshot(_valid_snapshot(), event_payload={})
    monkeypatch.undo()
    assert registry.list_snapshots() == []  # the row insert was rolled back with the event
    assert registry.events() == []


def test_register_snapshot_rejects_unserialisable_event_payload_atomically(
    registry: Registry,
) -> None:
    with pytest.raises(TypeError):
        registry.register_snapshot(_valid_snapshot(), event_payload={"x": {1}})
    assert registry.list_snapshots() == []
    assert registry.events() == []


def test_get_and_list_on_empty_registry(registry: Registry) -> None:
    assert registry.get_snapshot("simfin-0123456789abcdef") is None
    assert registry.get_release("prices@v1") is None
    assert registry.list_snapshots() == []
    assert registry.list_releases() == []
    assert registry.release_exists("prices", "v1") is False
    assert registry.releases_using_snapshot("simfin-0123456789abcdef") == []
    assert registry.events() == []


def test_listings_preserve_registration_order_and_filter(registry: Registry) -> None:
    shas = ["11" * 32, "22" * 32, "33" * 32]
    providers = ["simfin", "french", "simfin"]
    snaps = [
        replace(_valid_snapshot(), snapshot_id=f"{p}-{s[:16]}", provider=p, sha256=s)
        for p, s in zip(providers, shas, strict=True)
    ]
    for snap in snaps:
        registry.register_snapshot(snap, event_payload={})
    assert registry.list_snapshots() == snaps
    assert registry.list_snapshots("simfin") == [snaps[0], snaps[2]]
    assert registry.list_snapshots("french") == [snaps[1]]
    assert registry.list_snapshots("osap") == []


def test_connection_hardening_pragmas_are_set(registry: Registry) -> None:
    conn = registry._conn
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert conn.execute("PRAGMA recursive_triggers").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
