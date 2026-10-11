"""WP1 fixer regression tests for the registry: closed entity types, DDL drift on open,
snapshot field validation, schema version 2 (``row_count_basis``) and the C1 v3 bump.

On the pre-fix commit a4d7e02 a dropped trigger was silently recreated on open, any
``entity_type`` was accepted, ``adapter_commit='a'`` and ``fetched_at='garbageZ'`` were stored.
"""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import (
    APPEND_ONLY_TABLES,
    ENTITY_TYPES,
    EVENT_GUARD_TRIGGERS,
    MAX_SOURCE_LENGTH,
    SCHEMA_VERSION,
    Registry,
    RegistryIntegrityError,
    SourceSnapshot,
    require_db_int,
    validate_adapter_commit,
)

SHA = "ab" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _clock() -> datetime:
    return datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)


def _snapshot(**changes: object) -> SourceSnapshot:
    base = SourceSnapshot(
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
    return replace(base, **changes)  # type: ignore[arg-type]


# -- schema version / basis column --------------------------------------------------------------


def test_schema_version_is_3_and_the_basis_column_exists(tmp_path: Path) -> None:
    assert SCHEMA_VERSION == 3
    with Registry(tmp_path / "r.sqlite3") as reg:
        columns = [r[1] for r in reg._conn.execute("PRAGMA table_info(source_snapshot)")]
        assert reg._conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert columns[columns.index("row_count") + 1] == "row_count_basis"


def test_a_version_1_database_is_refused_not_silently_migrated(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 1")
    raw.close()
    with pytest.raises(RegistryIntegrityError, match="schema version 1, expected 3"):
        Registry(path)


def test_basis_round_trips_through_the_registry(tmp_path: Path) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=_clock) as reg:
        unknown = _snapshot(
            row_count=None, row_count_basis="unavailable:csv_not_auto_counted", provider="a_b",
            snapshot_id=f"a_b-{SHA[:16]}",
        )  # fmt: skip
        known = _snapshot()
        reg.register_snapshot(unknown, event_payload={})
        reg.register_snapshot(known, event_payload={})
        assert reg.get_snapshot(unknown.snapshot_id) == unknown
        assert reg.get_snapshot(known.snapshot_id) == known
        assert reg.list_snapshots() == [unknown, known]


# -- SourceSnapshot validation ------------------------------------------------------------------


@pytest.mark.parametrize(
    "basis", ["", " ", "caller_supplied_", "computed", "unavailable:x", "Caller_supplied"]
)
def test_known_row_count_needs_a_caller_or_computed_basis(basis: str) -> None:
    with pytest.raises(ValueError, match="row_count_basis"):
        _snapshot(row_count=5, row_count_basis=basis)


@pytest.mark.parametrize("basis", ["", " ", "caller_supplied", "computed:x", "unavailable"])
def test_unknown_row_count_needs_an_unavailable_reason(basis: str) -> None:
    with pytest.raises(ValueError, match="row_count_basis"):
        _snapshot(row_count=None, row_count_basis=basis)


def test_row_count_zero_is_a_known_count_not_unknown() -> None:
    assert _snapshot(row_count=0, row_count_basis="computed:parquet_metadata").row_count == 0
    with pytest.raises(ValueError, match="row_count_basis"):
        _snapshot(row_count=0, row_count_basis="unavailable:no_trade")


@pytest.mark.parametrize("bad", [True, False, -1, 2**63, 2**64, 1.0, "1", None])
def test_byte_size_must_be_a_real_int_below_2_pow_63(bad: object) -> None:
    with pytest.raises(ValueError, match="byte_size"):
        _snapshot(byte_size=bad)


def test_int_boundaries() -> None:
    assert _snapshot(byte_size=0).byte_size == 0
    assert _snapshot(byte_size=2**63 - 1, row_count=2**63 - 1).byte_size == 2**63 - 1
    with pytest.raises(ValueError, match="row_count"):
        _snapshot(row_count=2**63)


@pytest.mark.parametrize(
    "fetched_at",
    [
        "", "Z", "garbageZ", "2026-10-04Z", "2026-10-04T12:00:00Z", "2026-10-04T12:00:00.0Z",
        "2026-10-04T12:00:00.000000", "2026-10-04T12:00:00.000000z",
        "2026-10-04T12:00:00.000000+00:00", "2026-10-04T12:00:00.000000Z ",
        "2026-10-04T12:00:00.000000Z\n", " 2026-10-04T12:00:00.000000Z",
        "2026-13-01T00:00:00.000000Z", "2026-02-30T00:00:00.000000Z",
        "2026-10-04T24:00:00.000000Z", "2026-10-04T23:59:60.000000Z",
        "0000-01-01T00:00:00.000000Z", "2026-10-04 12:00:00.000000Z",
        "\uff12\uff10\uff12\uff16-10-04T12:00:00.000000Z",  # full-width digits
        "2026-10-04T12:00:00.0000000Z",
    ],
)  # fmt: skip
def test_fetched_at_must_be_canonical(fetched_at: str) -> None:
    with pytest.raises(ValueError, match="fetched_at"):
        _snapshot(fetched_at=fetched_at)


@pytest.mark.parametrize("value", [None, 5, b"2026-10-04T12:00:00.000000Z"])
def test_fetched_at_must_be_text(value: object) -> None:
    with pytest.raises(ValueError, match="fetched_at"):
        _snapshot(fetched_at=value)


@pytest.mark.parametrize("field", ["url", "schema_version", "license_note", "coverage"])
@pytest.mark.parametrize("value", [None, 5, b"x", ["x"]])
def test_text_fields_must_be_strings(field: str, value: object) -> None:
    with pytest.raises(ValueError, match=f"{field} must be a non-empty string"):
        _snapshot(**{field: value})


def test_manifest_dict_rejects_non_string_text_fields() -> None:
    data = _snapshot().to_manifest_dict()
    for name in ("url", "provider", "snapshot_id", "sha256", "row_count_basis", "adapter_commit"):
        tampered = {**data, name: 5}
        with pytest.raises(ValueError, match=f"manifest {name} must be a string"):
            SourceSnapshot.from_manifest_dict(tampered)


def test_manifest_dict_round_trip_includes_the_basis() -> None:
    snap = _snapshot()
    data = snap.to_manifest_dict()
    assert data["row_count_basis"] == "caller_supplied"
    assert SourceSnapshot.from_manifest_dict(data) == snap
    missing = {k: v for k, v in data.items() if k != "row_count_basis"}
    with pytest.raises(ValueError, match="missing=\\['row_count_basis'\\]"):
        SourceSnapshot.from_manifest_dict(missing)


# -- adapter_commit (D16) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "ok", ["0" * 40, "a" * 40, "0123456789abcdef" * 2 + "01234567", "f" * 40 + "-dirty"]
)
def test_validate_adapter_commit_accepts_git_shas(ok: str) -> None:
    assert validate_adapter_commit(ok) == ok
    assert _snapshot(adapter_commit=ok).adapter_commit == ok


@pytest.mark.parametrize(
    "bad",
    ["", " ", "\n", "a", "deadbeef", "A" * 40, "0" * 39, "0" * 41, "0" * 40 + "-clean",
     "0" * 40 + " -dirty", "0" * 40 + "-dirty\n", 5, None, b"0" * 40],
)  # fmt: skip
def test_validate_adapter_commit_rejects_everything_else(bad: object) -> None:
    with pytest.raises(ValueError, match="adapter_commit"):
        validate_adapter_commit(bad)
    with pytest.raises(ValueError, match="adapter_commit"):
        _snapshot(adapter_commit=bad)


# -- source length ------------------------------------------------------------------------------


def test_provider_is_limited_to_64_characters() -> None:
    assert MAX_SOURCE_LENGTH == 64
    longest = "p" * 64
    assert _snapshot(provider=longest, snapshot_id=f"{longest}-{SHA[:16]}").provider == longest
    too_long = "p" * 65
    with pytest.raises(ValueError, match="invalid"):
        _snapshot(provider=too_long, snapshot_id=f"{too_long}-{SHA[:16]}")


# -- require_db_int -----------------------------------------------------------------------------


def test_require_db_int_wording_names_the_field() -> None:
    assert require_db_int("x", 0) == 0
    assert require_db_int("x", 2**63 - 1) == 2**63 - 1
    for bad in (True, -1, 2**63, 1.5, "1"):
        with pytest.raises(ValueError, match="x must be an int >= 0 and < 2"):
            require_db_int("x", bad)
        with pytest.raises(ValueError, match="x must be None or an int >= 0 and < 2"):
            require_db_int("x", bad, or_none=True)


# -- closed entity_type set ---------------------------------------------------------------------


def test_entity_types_are_the_documented_closed_set() -> None:
    documented = {
        "source_snapshot",
        "release",
        "trial",
        "cache",
        # C1 (plan C1 schema bullet, pinned by the C1 fixture's entity_types_added): the
        # closed set grows by exactly these five.
        "attempt",
        "hypothesis",
        "campaign",
        "holdout_access",
    }
    assert documented == ENTITY_TYPES


@pytest.mark.parametrize(
    "entity_type", ["note", "x", "Trial", "trials", "snapshot", "TRIAL", "a b"]
)
def test_unknown_entity_types_are_rejected_without_side_effects(
    tmp_path: Path, entity_type: str
) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=_clock) as reg:
        with pytest.raises(ValueError, match="unknown entity_type"):
            reg.append_event(
                entity_type=entity_type, entity_id="1", from_state=None, to_state="s",
                payload={}, code_commit=COMMIT,
            )  # fmt: skip
        assert reg.events() == []


# `trial` and `attempt` are the two lifecycle types the [G p.26] state machine governs, so
# neither accepts an arbitrary to_state; every OTHER member of the closed set does.
@pytest.mark.parametrize("entity_type", sorted(ENTITY_TYPES - {"trial", "attempt"}))
def test_every_allowed_non_lifecycle_type_is_accepted(tmp_path: Path, entity_type: str) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=_clock) as reg:
        reg.append_event(
            entity_type=entity_type, entity_id="1", from_state=None, to_state="s",
            payload={}, code_commit=COMMIT,
        )  # fmt: skip
        assert reg.current_state(entity_type, "1") == "s"


def test_trial_is_allowed_and_still_state_checked(tmp_path: Path) -> None:
    with Registry(tmp_path / "r.sqlite3", clock=_clock) as reg:
        reg.append_event(
            entity_type="trial", entity_id="t", from_state=None, to_state="proposed",
            payload={}, code_commit=COMMIT,
        )  # fmt: skip
        assert reg.current_state("trial", "t") == "proposed"


# -- DDL drift on open --------------------------------------------------------------------------


def _tamper(path: Path, *statements: str) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        for statement in statements:
            conn.execute(statement)
    finally:
        conn.close()


@pytest.fixture(params=[True, False], ids=["wal", "rollback-journal"])
def wal(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


def test_fresh_empty_database_initialises_and_reopens_cleanly(tmp_path: Path, wal: bool) -> None:
    path = tmp_path / "r.sqlite3"
    for _ in range(3):
        Registry(path, wal=wal).close()
    conn = sqlite3.connect(path)
    try:
        kinds = [r[0] for r in conn.execute("SELECT type FROM sqlite_master")]
    finally:
        conn.close()
    assert kinds.count("table") >= len(APPEND_ONLY_TABLES)
    assert kinds.count("trigger") == 3 * len(APPEND_ONLY_TABLES) + len(EVENT_GUARD_TRIGGERS)


@pytest.mark.parametrize("trigger_suffix", ["no_update", "no_delete", "no_replace"])
@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_a_dropped_trigger_is_reported_not_recreated(
    tmp_path: Path, wal: bool, table: str, trigger_suffix: str
) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path, wal=wal).close()
    _tamper(path, f"DROP TRIGGER {table}_{trigger_suffix}")
    with pytest.raises(RegistryIntegrityError, match=rf"trigger {table}_{trigger_suffix}"):
        Registry(path, wal=wal)
    conn = sqlite3.connect(path)  # and the failed open did not repair it behind our back
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    finally:
        conn.close()
    assert f"{table}_{trigger_suffix}" not in names


def test_an_altered_trigger_body_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(
        path,
        "DROP TRIGGER event_no_update",
        "CREATE TRIGGER event_no_update BEFORE UPDATE ON event BEGIN SELECT 1; END",
    )
    with pytest.raises(RegistryIntegrityError, match="trigger event_no_update"):
        Registry(path)


def test_a_trigger_that_no_longer_fires_before_update_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(
        path,
        "DROP TRIGGER release_no_delete",
        "CREATE TRIGGER release_no_delete AFTER DELETE ON release "
        "BEGIN SELECT RAISE(ABORT, 'append-only'); END",
    )
    with pytest.raises(RegistryIntegrityError, match="release_no_delete"):
        Registry(path)


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_a_dropped_table_is_reported_not_recreated(tmp_path: Path, table: str) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    # Dropping a table drops its triggers too; foreign keys are off on this raw connection.
    _tamper(path, f"DROP TABLE {table}")
    with pytest.raises(RegistryIntegrityError, match=rf"table {table}"):
        Registry(path)


def test_a_renamed_table_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(path, "ALTER TABLE source_snapshot RENAME TO source_snapshot_old")
    with pytest.raises(RegistryIntegrityError, match="source_snapshot"):
        Registry(path)


def test_an_altered_table_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(path, "ALTER TABLE event ADD COLUMN sneaky TEXT")
    with pytest.raises(RegistryIntegrityError, match="table event"):
        Registry(path)


def test_an_extra_trigger_or_table_or_index_is_reported(tmp_path: Path) -> None:
    for extra, label in (
        ("CREATE TRIGGER evil AFTER INSERT ON event BEGIN SELECT 1; END", "trigger evil"),
        ("CREATE TABLE extra (x INTEGER)", "table extra"),
        ("CREATE INDEX extra_idx ON event (code_commit)", "index extra_idx"),
    ):
        path = tmp_path / f"{label.replace(' ', '_')}.sqlite3"
        Registry(path).close()
        _tamper(path, extra)
        with pytest.raises(RegistryIntegrityError, match=label):
            Registry(path)


def test_a_dropped_index_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(path, "DROP INDEX event_entity")
    with pytest.raises(RegistryIntegrityError, match="index event_entity"):
        Registry(path)


def test_a_foreign_populated_database_with_version_zero_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "foreign.sqlite3"
    _tamper(path, "CREATE TABLE something_else (x INTEGER)")
    with pytest.raises(RegistryIntegrityError, match="schema version 0"):
        Registry(path)


def test_a_failed_open_releases_the_database(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    _tamper(path, "DROP TRIGGER event_no_update")
    with pytest.raises(RegistryIntegrityError):
        Registry(path)
    conn = sqlite3.connect(path, timeout=0.1)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_integrity_error_is_still_a_runtime_error() -> None:
    assert issubclass(RegistryIntegrityError, RuntimeError)
