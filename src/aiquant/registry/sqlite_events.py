"""Append-only SQLite registry: source snapshots, releases and state-transition events.

Guide basis: [G p.7] (SQLite stores registry metadata; ``source_snapshot`` minimum payload)
and [G p.26] ("State transitions are append-only"; the trial transition sequence).

Design: ``specs/wp1_design.md``. Highlights:

* Every table has BEFORE UPDATE and BEFORE DELETE triggers that abort with ``append-only``.
  A BEFORE INSERT guard additionally aborts any insert that would conflict with an existing
  key, because ``INSERT OR REPLACE`` deletes the old row without firing delete triggers
  unless ``recursive_triggers`` is on. Both defences are installed; neither relies on the
  other.
* ``PRAGMA foreign_keys=ON``. ``journal_mode=WAL`` is optional (``wal`` argument).
* All statements are parameterized; DDL is static text.
* Trial transitions come from the data table :data:`TRIAL_TRANSITIONS`.
* On open, the stored table and trigger DDL is compared with the expected DDL; any drift
  raises :class:`RegistryIntegrityError` (a dropped, renamed or altered trigger would
  silently disable the append-only guarantee).

This module has no dependency on :mod:`aiquant.storage`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Final, Self

from aiquant.utc import parse_utc_iso_z, to_utc_iso_z

__all__ = [
    "ENTITY_TYPES",
    "MAX_SOURCE_LENGTH",
    "SCHEMA_VERSION",
    "TRIAL_INITIAL_STATE",
    "TRIAL_TRANSITIONS",
    "InvalidTransitionError",
    "Registry",
    "RegistryEvent",
    "RegistryIntegrityError",
    "ReleaseFile",
    "ReleaseRecord",
    "SourceSnapshot",
    "canonical_json",
    "require_db_int",
    "validate_adapter_commit",
    "validate_transition",
]

SCHEMA_VERSION: Final = 2
"""Value of ``PRAGMA user_version`` for this DDL.

Version 2 adds ``source_snapshot.row_count_basis`` (decision D14). Version 1 databases are
not migrated: no Phase 0A registry holding data existed when the column was added.
"""

MAX_SOURCE_LENGTH: Final = 64
"""Maximum length of a ``source``/``provider`` key."""

ENTITY_TYPES: Final = frozenset({"source_snapshot", "release", "trial", "cache"})
"""The closed set of ``event.entity_type`` values; anything else is rejected."""

_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_SNAPSHOT_ID_RE: Final = re.compile(rf"^[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}-[0-9a-f]{{16}}$")
_SOURCE_RE: Final = re.compile(rf"^[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}$")
_ADAPTER_COMMIT_RE: Final = re.compile(r"^[0-9a-f]{40}(-dirty)?$")
_INT64_LIMIT: Final = 2**63


class InvalidTransitionError(ValueError):
    """A state transition is not allowed by the transition table [G p.26]."""


class RegistryIntegrityError(RuntimeError):
    """The registry file does not carry the expected schema (version or table/trigger DDL)."""


def require_db_int(name: str, value: object, *, or_none: bool = False) -> int:
    """Return ``value`` if it is a real ``int`` (not ``bool``) with ``0 <= value < 2**63``.

    ``2**63`` is the first value SQLite's 64-bit INTEGER cannot store. ``or_none`` only
    changes the wording of the error (for optional fields such as ``row_count``); the caller
    handles ``None`` itself.

    Raises:
        ValueError: otherwise (the message names ``name``).
    """
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < _INT64_LIMIT:
        subject = f"{name} must be None or an int" if or_none else f"{name} must be an int"
        raise ValueError(f"{subject} >= 0 and < 2**63, got {value!r}")
    return value


def validate_adapter_commit(value: object) -> str:
    """Return ``value`` if it is a git SHA-1 (40 lowercase hex), optionally ``-dirty``.

    Raises:
        ValueError: if empty or not of that form (decision D16).
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("adapter_commit must be a non-empty string")
    if not _ADAPTER_COMMIT_RE.fullmatch(value):
        raise ValueError(
            f"adapter_commit must be 40 lowercase hex characters, optionally suffixed "
            f"'-dirty', got {value!r}"
        )
    return value


# ---------------------------------------------------------------------------
# Trial state machine [G p.26]
# ---------------------------------------------------------------------------

TRIAL_INITIAL_STATE: Final = "proposed"

# [G p.26]: "proposed -> invalid/duplicate/queued -> running -> failed/completed ->
# screened/rejected -> frozen_for_validation -> rejected/frozen_for_holdout -> final_decision".
# Dead-end alternatives (invalid, duplicate, failed, rejected) are terminal: see
# specs/wp1_design.md section 3.4 for the interpretation.
TRIAL_TRANSITIONS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "proposed": frozenset({"invalid", "duplicate", "queued"}),
        "invalid": frozenset(),
        "duplicate": frozenset(),
        "queued": frozenset({"running"}),
        "running": frozenset({"failed", "completed"}),
        "failed": frozenset(),
        "completed": frozenset({"screened", "rejected"}),
        "screened": frozenset({"frozen_for_validation"}),
        "rejected": frozenset(),
        "frozen_for_validation": frozenset({"rejected", "frozen_for_holdout"}),
        "frozen_for_holdout": frozenset({"final_decision"}),
        "final_decision": frozenset(),
    }
)

_TRIAL_ENTITY_TYPE: Final = "trial"
# entity_type -> (initial state, transition table). Only trials are validated.
_STATE_MACHINES: Final[Mapping[str, tuple[str, Mapping[str, frozenset[str]]]]] = MappingProxyType(
    {_TRIAL_ENTITY_TYPE: (TRIAL_INITIAL_STATE, TRIAL_TRANSITIONS)}
)


def validate_transition(entity_type: str, from_state: str | None, to_state: str) -> None:
    """Check one transition against the data-driven table (pure, no database).

    Entity types without a state machine are not validated.

    Raises:
        InvalidTransitionError: if the transition is not allowed.
    """
    machine = _STATE_MACHINES.get(entity_type)
    if machine is None:
        return
    initial, table = machine
    if from_state is None:
        if to_state != initial:
            raise InvalidTransitionError(
                f"{entity_type}: first state must be {initial!r}, got {to_state!r}"
            )
        return
    allowed = table.get(from_state)
    if allowed is None:
        raise InvalidTransitionError(f"{entity_type}: unknown from_state {from_state!r}")
    if to_state not in table:
        raise InvalidTransitionError(f"{entity_type}: unknown to_state {to_state!r}")
    if to_state not in allowed:
        raise InvalidTransitionError(
            f"{entity_type}: transition {from_state!r} -> {to_state!r} is not allowed; "
            f"allowed from {from_state!r}: {sorted(allowed) or 'none (terminal)'}"
        )


# ---------------------------------------------------------------------------
# Record types
# ---------------------------------------------------------------------------


def canonical_json(obj: object) -> str:
    """Deterministic JSON: sorted keys, compact separators, no NaN/Infinity."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


@dataclass(frozen=True)
class SourceSnapshot:
    """One immutable raw-zone file [G p.7 ``source_snapshot``].

    Field set and order are exactly those of ``manifest.json``: the [G p.5/p.7] fields plus
    ``row_count_basis`` (decision D14). ``row_count`` is ``None`` when it was neither
    supplied nor computable; it is never 0 as a stand-in, and ``row_count_basis`` then reads
    ``unavailable:<reason>``. A known count has basis ``caller_supplied`` or
    ``computed:<method>``.
    """

    snapshot_id: str
    provider: str
    url: str
    fetched_at: str
    sha256: str
    byte_size: int
    row_count: int | None
    row_count_basis: str
    schema_version: str
    license_note: str
    coverage: str
    adapter_commit: str

    def __post_init__(self) -> None:
        if not _SNAPSHOT_ID_RE.fullmatch(self.snapshot_id):
            raise ValueError(f"invalid snapshot_id: {self.snapshot_id!r}")
        if not _SOURCE_RE.fullmatch(self.provider):
            raise ValueError(f"invalid provider: {self.provider!r}")
        if not _SHA256_RE.fullmatch(self.sha256):
            raise ValueError("sha256 must be 64 lowercase hex characters")
        if self.snapshot_id != f"{self.provider}-{self.sha256[:16]}":
            raise ValueError("snapshot_id must equal '<provider>-<sha256[:16]>'")
        require_db_int("byte_size", self.byte_size)
        if self.row_count is not None:
            require_db_int("row_count", self.row_count, or_none=True)
        for name in (
            "url",
            "row_count_basis",
            "schema_version",
            "license_note",
            "coverage",
            "adapter_commit",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        validate_adapter_commit(self.adapter_commit)
        if self.row_count is None:
            if not self.row_count_basis.startswith("unavailable:"):
                raise ValueError("row_count is None, so row_count_basis must start 'unavailable:'")
        elif self.row_count_basis != "caller_supplied" and not self.row_count_basis.startswith(
            "computed:"
        ):
            raise ValueError("row_count_basis must be 'caller_supplied' or start 'computed:'")
        try:
            parse_utc_iso_z(self.fetched_at)
        except ValueError as exc:
            raise ValueError(
                "fetched_at must be a canonical UTC ISO-8601 string ending in 'Z' "
                f"(YYYY-MM-DDTHH:MM:SS.ffffffZ), got {self.fetched_at!r}"
            ) from exc

    def to_manifest_dict(self) -> dict[str, object]:
        """The manifest payload: exactly the record fields."""
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def to_manifest_json(self) -> str:
        """Canonical manifest text (sorted keys, 2-space indent, trailing newline)."""
        return json.dumps(self.to_manifest_dict(), sort_keys=True, indent=2) + "\n"

    @classmethod
    def from_manifest_dict(cls, data: Mapping[str, object]) -> Self:
        """Build from a manifest mapping; the key set must be exactly the record fields."""
        expected = {f.name for f in fields(cls)}
        if set(data) != expected:
            raise ValueError(
                f"manifest keys differ: missing={sorted(expected - set(data))}, "
                f"unexpected={sorted(set(data) - expected)}"
            )
        row_count = data["row_count"]
        byte_size = data["byte_size"]
        if row_count is not None and not isinstance(row_count, int):
            raise ValueError("manifest row_count must be an int or null")
        if not isinstance(byte_size, int):
            raise ValueError("manifest byte_size must be an int")
        text: dict[str, str] = {}
        for name in (
            "snapshot_id",
            "provider",
            "url",
            "fetched_at",
            "sha256",
            "row_count_basis",
            "schema_version",
            "license_note",
            "coverage",
            "adapter_commit",
        ):
            value = data[name]
            if not isinstance(value, str):
                raise ValueError(f"manifest {name} must be a string")
            text[name] = value
        return cls(byte_size=byte_size, row_count=row_count, **text)


@dataclass(frozen=True)
class ReleaseFile:
    """One Parquet file of a normalized release."""

    path: str  # relative to normalized/<table>/<version>/
    sha256: str
    byte_size: int
    row_count: int

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True)
class ReleaseRecord:
    """A published normalized release [G p.7 dataset release rule]."""

    release_id: str
    table_name: str
    version: str
    published_at_utc: str
    input_snapshot_ids: tuple[str, ...]
    schema_check: Mapping[str, object]
    duplicate_reconciliation: Mapping[str, object]
    coverage_report_path: str
    coverage_report_sha256: str
    files: tuple[ReleaseFile, ...]
    code_commit: str

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form (also the content of ``release.json``)."""
        return {
            "release_id": self.release_id,
            "table_name": self.table_name,
            "version": self.version,
            "published_at_utc": self.published_at_utc,
            "input_snapshot_ids": list(self.input_snapshot_ids),
            "schema_check": dict(self.schema_check),
            "duplicate_reconciliation": dict(self.duplicate_reconciliation),
            "coverage_report_path": self.coverage_report_path,
            "coverage_report_sha256": self.coverage_report_sha256,
            "files": [f.to_dict() for f in self.files],
            "code_commit": self.code_commit,
        }


@dataclass(frozen=True)
class RegistryEvent:
    """One row of the append-only ``event`` table."""

    event_id: int
    entity_type: str
    entity_id: str
    from_state: str | None
    to_state: str
    payload_json: str
    created_at_utc: str
    code_commit: str

    @property
    def payload(self) -> dict[str, object]:
        """Decoded payload."""
        decoded = json.loads(self.payload_json)
        if not isinstance(decoded, dict):
            raise TypeError("event payload is not a JSON object")
        return decoded


# ---------------------------------------------------------------------------
# DDL (static text; no caller input is ever interpolated)
# ---------------------------------------------------------------------------

_TABLES_DDL: Final = (
    """
    CREATE TABLE IF NOT EXISTS source_snapshot (
        snapshot_id    TEXT PRIMARY KEY,
        provider       TEXT NOT NULL,
        url            TEXT NOT NULL,
        fetched_at     TEXT NOT NULL,
        sha256         TEXT NOT NULL CHECK (length(sha256) = 64),
        byte_size      INTEGER NOT NULL CHECK (byte_size >= 0),
        row_count      INTEGER CHECK (row_count IS NULL OR row_count >= 0),
        row_count_basis TEXT NOT NULL,
        schema_version TEXT NOT NULL,
        license_note   TEXT NOT NULL,
        coverage       TEXT NOT NULL,
        adapter_commit TEXT NOT NULL,
        UNIQUE (provider, sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release (
        release_id                    TEXT PRIMARY KEY,
        table_name                    TEXT NOT NULL,
        version                       TEXT NOT NULL,
        published_at_utc              TEXT NOT NULL,
        schema_check_json             TEXT NOT NULL,
        duplicate_reconciliation_json TEXT NOT NULL,
        coverage_report_path          TEXT NOT NULL,
        coverage_report_sha256        TEXT NOT NULL CHECK (length(coverage_report_sha256) = 64),
        files_json                    TEXT NOT NULL,
        code_commit                   TEXT NOT NULL,
        UNIQUE (table_name, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_input (
        release_id  TEXT NOT NULL REFERENCES release (release_id),
        snapshot_id TEXT NOT NULL REFERENCES source_snapshot (snapshot_id),
        PRIMARY KEY (release_id, snapshot_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS event (
        event_id        INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type     TEXT NOT NULL,
        entity_id       TEXT NOT NULL,
        from_state      TEXT,
        to_state        TEXT NOT NULL,
        payload_json    TEXT NOT NULL,
        created_at_utc  TEXT NOT NULL,
        code_commit     TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS event_entity ON event (entity_type, entity_id, event_id)",
)

# table -> predicate (over NEW.*) that is true when an insert would collide with an existing
# row on any unique key. A colliding insert is aborted instead of replacing the row.
_CONFLICT_PREDICATES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "source_snapshot": (
            "EXISTS (SELECT 1 FROM source_snapshot WHERE snapshot_id = NEW.snapshot_id "
            "OR (provider = NEW.provider AND sha256 = NEW.sha256))"
        ),
        "release": (
            "EXISTS (SELECT 1 FROM release WHERE release_id = NEW.release_id "
            "OR (table_name = NEW.table_name AND version = NEW.version))"
        ),
        "release_input": (
            "EXISTS (SELECT 1 FROM release_input WHERE release_id = NEW.release_id "
            "AND snapshot_id = NEW.snapshot_id)"
        ),
        "event": "EXISTS (SELECT 1 FROM event WHERE event_id = NEW.event_id)",
    }
)


def _trigger_ddl() -> tuple[str, ...]:
    """Build the trigger DDL from the constant table above (no external input)."""
    statements: list[str] = []
    for table, predicate in _CONFLICT_PREDICATES.items():
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'append-only'); END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'append-only'); END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table} "
            f"WHEN {predicate} BEGIN SELECT RAISE(ABORT, 'append-only'); END"
        )
    return tuple(statements)


APPEND_ONLY_TABLES: Final = tuple(_CONFLICT_PREDICATES)
"""Names of every registry table (each is append-only)."""

_SchemaObject = tuple[str, str, str, str | None]  # (type, name, tbl_name, sql)


def _read_schema(conn: sqlite3.Connection) -> frozenset[_SchemaObject]:
    """Every user table, trigger and index of ``conn`` as ``(type, name, tbl_name, sql)``."""
    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE substr(name, 1, 7) <> 'sqlite_'"
    ).fetchall()
    return frozenset(
        (str(r[0]), str(r[1]), str(r[2]), None if r[3] is None else str(r[3])) for r in rows
    )


@cache
def _expected_schema() -> frozenset[_SchemaObject]:
    """The schema this module installs, as SQLite itself stores it (built in memory once)."""
    conn = sqlite3.connect(":memory:")
    try:
        for ddl in (*_TABLES_DDL, *_trigger_ddl()):
            conn.execute(ddl)
        return _read_schema(conn)
    finally:
        conn.close()


def _default_clock() -> datetime:
    return datetime.now(UTC)


class Registry:
    """Append-only SQLite registry.

    Args:
        db_path: SQLite file. Parent directories are created.
        clock: Returns the current time as an aware UTC datetime. Injectable so tests and
            replays are deterministic; the default is the wall clock.
        wal: Use ``journal_mode=WAL`` (readers do not block the writer; adds ``-wal`` and
            ``-shm`` side files; not for network filesystems). ``False`` keeps the default
            rollback journal.
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        clock: Callable[[], datetime] = _default_clock,
        wal: bool = True,
    ) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._depth = 0
        # isolation_level=None: autocommit; transactions are explicit (see transaction()).
        self._conn = sqlite3.connect(self._path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        try:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA recursive_triggers = ON")
            self._conn.execute("PRAGMA synchronous = FULL")
            if wal:
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._init_schema()
        except BaseException:
            self._conn.close()
            raise

    # -- lifecycle ----------------------------------------------------------

    @property
    def path(self) -> Path:
        """Location of the database file."""
        return self._path

    def close(self) -> None:
        """Close the connection."""
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _init_schema(self) -> None:
        """Initialise an empty database, or verify an existing one against the expected DDL.

        Only a database with ``user_version = 0`` and no tables/triggers/indexes is
        initialised. Anything else must have the current version and exactly the expected
        DDL; a dropped, renamed or altered table or trigger raises
        :class:`RegistryIntegrityError` instead of being silently recreated.
        """
        with self.transaction():
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            actual = _read_schema(self._conn)
            if version == 0 and not actual:
                for ddl in (*_TABLES_DDL, *_trigger_ddl()):
                    self._conn.execute(ddl)
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                return
            if version != SCHEMA_VERSION:
                raise RegistryIntegrityError(
                    f"registry {self._path} has schema version {version}, expected {SCHEMA_VERSION}"
                )
            expected = _expected_schema()
            if actual != expected:
                missing_or_altered = sorted(f"{o[0]} {o[1]}" for o in expected - actual)
                unexpected = sorted(f"{o[0]} {o[1]}" for o in actual - expected)
                raise RegistryIntegrityError(
                    f"registry {self._path} schema drift: missing or altered "
                    f"{missing_or_altered}; unexpected {unexpected}"
                )

    # -- transactions -------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a block atomically (``BEGIN IMMEDIATE``); nested use joins the outer one."""
        if self._depth > 0:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        self._conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        finally:
            self._depth = 0

    # -- events -------------------------------------------------------------

    def append_event(
        self,
        *,
        entity_type: str,
        entity_id: str,
        from_state: str | None,
        to_state: str,
        payload: Mapping[str, object],
        code_commit: str,
    ) -> int:
        """Append one event and return its ``event_id``.

        For entity types with a state machine (``trial``) the transition is validated and
        ``from_state`` must equal the entity's latest recorded ``to_state``.

        Raises:
            InvalidTransitionError: on an invalid transition or a stale ``from_state``.
            ValueError: on empty identifiers or a non-JSON-serializable payload.
        """
        for name, value in (
            ("entity_type", entity_type),
            ("entity_id", entity_id),
            ("to_state", to_state),
            ("code_commit", code_commit),
        ):
            if not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if entity_type not in ENTITY_TYPES:
            raise ValueError(
                f"unknown entity_type {entity_type!r}; allowed: {sorted(ENTITY_TYPES)}"
            )
        payload_json = canonical_json(payload)
        created = to_utc_iso_z(self._clock())
        with self.transaction():
            if entity_type in _STATE_MACHINES:
                current = self.current_state(entity_type, entity_id)
                if from_state != current:
                    raise InvalidTransitionError(
                        f"{entity_type} {entity_id!r}: from_state {from_state!r} does not match "
                        f"the recorded current state {current!r}"
                    )
            validate_transition(entity_type, from_state, to_state)
            cursor = self._conn.execute(
                "INSERT INTO event (entity_type, entity_id, from_state, to_state, "
                "payload_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (entity_type, entity_id, from_state, to_state, payload_json, created, code_commit),
            )
            event_id = cursor.lastrowid
        if event_id is None:  # pragma: no cover - sqlite always sets it after INSERT
            raise RuntimeError("INSERT did not return a row id")
        return event_id

    def current_state(self, entity_type: str, entity_id: str) -> str | None:
        """Latest ``to_state`` of an entity, or ``None`` if it has no events."""
        row = self._conn.execute(
            "SELECT to_state FROM event WHERE entity_type = ? AND entity_id = ? "
            "ORDER BY event_id DESC LIMIT 1",
            (entity_type, entity_id),
        ).fetchone()
        return None if row is None else str(row["to_state"])

    def events(
        self, entity_type: str | None = None, entity_id: str | None = None
    ) -> list[RegistryEvent]:
        """Events in append order, optionally filtered by entity type and/or id."""
        rows = self._conn.execute(
            "SELECT event_id, entity_type, entity_id, from_state, to_state, payload_json, "
            "created_at_utc, code_commit FROM event "
            "WHERE (? IS NULL OR entity_type = ?) AND (? IS NULL OR entity_id = ?) "
            "ORDER BY event_id",
            (entity_type, entity_type, entity_id, entity_id),
        ).fetchall()
        return [
            RegistryEvent(
                event_id=int(r["event_id"]),
                entity_type=str(r["entity_type"]),
                entity_id=str(r["entity_id"]),
                from_state=None if r["from_state"] is None else str(r["from_state"]),
                to_state=str(r["to_state"]),
                payload_json=str(r["payload_json"]),
                created_at_utc=str(r["created_at_utc"]),
                code_commit=str(r["code_commit"]),
            )
            for r in rows
        ]

    # -- source snapshots ---------------------------------------------------

    def register_snapshot(
        self, snapshot: SourceSnapshot, *, event_payload: Mapping[str, object]
    ) -> None:
        """Insert the ``source_snapshot`` row and its ``ingested`` event atomically.

        Raises:
            sqlite3.IntegrityError: if the snapshot (or provider+sha256) already exists.
        """
        with self.transaction():
            self._conn.execute(
                "INSERT INTO source_snapshot (snapshot_id, provider, url, fetched_at, sha256, "
                "byte_size, row_count, row_count_basis, schema_version, license_note, coverage, "
                "adapter_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot.snapshot_id,
                    snapshot.provider,
                    snapshot.url,
                    snapshot.fetched_at,
                    snapshot.sha256,
                    snapshot.byte_size,
                    snapshot.row_count,
                    snapshot.row_count_basis,
                    snapshot.schema_version,
                    snapshot.license_note,
                    snapshot.coverage,
                    snapshot.adapter_commit,
                ),
            )
            self.append_event(
                entity_type="source_snapshot",
                entity_id=snapshot.snapshot_id,
                from_state=None,
                to_state="ingested",
                payload=event_payload,
                code_commit=snapshot.adapter_commit,
            )

    def get_snapshot(self, snapshot_id: str) -> SourceSnapshot | None:
        """The registered snapshot, or ``None``."""
        row = self._conn.execute(
            "SELECT snapshot_id, provider, url, fetched_at, sha256, byte_size, row_count, "
            "row_count_basis, schema_version, license_note, coverage, adapter_commit "
            "FROM source_snapshot WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        return None if row is None else _snapshot_from_row(row)

    def list_snapshots(self, provider: str | None = None) -> list[SourceSnapshot]:
        """Snapshots in registration order, optionally for one provider."""
        rows = self._conn.execute(
            "SELECT snapshot_id, provider, url, fetched_at, sha256, byte_size, row_count, "
            "row_count_basis, schema_version, license_note, coverage, adapter_commit "
            "FROM source_snapshot WHERE (? IS NULL OR provider = ?) ORDER BY rowid",
            (provider, provider),
        ).fetchall()
        return [_snapshot_from_row(r) for r in rows]

    # -- releases -----------------------------------------------------------

    def register_release(self, record: ReleaseRecord) -> None:
        """Insert the release, its input links and a ``published`` event atomically.

        Raises:
            sqlite3.IntegrityError: if the release exists or an input snapshot is unknown
                (foreign key).
        """
        with self.transaction():
            self._conn.execute(
                "INSERT INTO release (release_id, table_name, version, published_at_utc, "
                "schema_check_json, duplicate_reconciliation_json, coverage_report_path, "
                "coverage_report_sha256, files_json, code_commit) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.release_id,
                    record.table_name,
                    record.version,
                    record.published_at_utc,
                    canonical_json(record.schema_check),
                    canonical_json(record.duplicate_reconciliation),
                    record.coverage_report_path,
                    record.coverage_report_sha256,
                    canonical_json([f.to_dict() for f in record.files]),
                    record.code_commit,
                ),
            )
            for snapshot_id in record.input_snapshot_ids:
                self._conn.execute(
                    "INSERT INTO release_input (release_id, snapshot_id) VALUES (?, ?)",
                    (record.release_id, snapshot_id),
                )
            self.append_event(
                entity_type="release",
                entity_id=record.release_id,
                from_state=None,
                to_state="published",
                payload={"input_snapshot_ids": list(record.input_snapshot_ids)},
                code_commit=record.code_commit,
            )

    def get_release(self, release_id: str) -> ReleaseRecord | None:
        """The registered release, or ``None``."""
        row = self._conn.execute(
            "SELECT release_id, table_name, version, published_at_utc, schema_check_json, "
            "duplicate_reconciliation_json, coverage_report_path, coverage_report_sha256, "
            "files_json, code_commit FROM release WHERE release_id = ?",
            (release_id,),
        ).fetchone()
        return None if row is None else self._release_from_row(row)

    def list_releases(self, table_name: str | None = None) -> list[ReleaseRecord]:
        """Releases in publication order, optionally for one table."""
        rows = self._conn.execute(
            "SELECT release_id, table_name, version, published_at_utc, schema_check_json, "
            "duplicate_reconciliation_json, coverage_report_path, coverage_report_sha256, "
            "files_json, code_commit FROM release WHERE (? IS NULL OR table_name = ?) "
            "ORDER BY rowid",
            (table_name, table_name),
        ).fetchall()
        return [self._release_from_row(r) for r in rows]

    def release_exists(self, table_name: str, version: str) -> bool:
        """Whether ``(table_name, version)`` is already published."""
        row = self._conn.execute(
            "SELECT 1 FROM release WHERE table_name = ? AND version = ?", (table_name, version)
        ).fetchone()
        return row is not None

    def releases_using_snapshot(self, snapshot_id: str) -> list[str]:
        """IDs of releases that list ``snapshot_id`` among their inputs."""
        rows = self._conn.execute(
            "SELECT release_id FROM release_input WHERE snapshot_id = ? ORDER BY release_id",
            (snapshot_id,),
        ).fetchall()
        return [str(r["release_id"]) for r in rows]

    def _release_from_row(self, row: sqlite3.Row) -> ReleaseRecord:
        release_id = str(row["release_id"])
        inputs = self._conn.execute(
            "SELECT snapshot_id FROM release_input WHERE release_id = ? ORDER BY snapshot_id",
            (release_id,),
        ).fetchall()
        files_raw = json.loads(str(row["files_json"]))
        return ReleaseRecord(
            release_id=release_id,
            table_name=str(row["table_name"]),
            version=str(row["version"]),
            published_at_utc=str(row["published_at_utc"]),
            input_snapshot_ids=tuple(str(i["snapshot_id"]) for i in inputs),
            schema_check=json.loads(str(row["schema_check_json"])),
            duplicate_reconciliation=json.loads(str(row["duplicate_reconciliation_json"])),
            coverage_report_path=str(row["coverage_report_path"]),
            coverage_report_sha256=str(row["coverage_report_sha256"]),
            files=tuple(
                ReleaseFile(
                    path=str(f["path"]),
                    sha256=str(f["sha256"]),
                    byte_size=int(f["byte_size"]),
                    row_count=int(f["row_count"]),
                )
                for f in files_raw
            ),
            code_commit=str(row["code_commit"]),
        )


def _snapshot_from_row(row: sqlite3.Row) -> SourceSnapshot:
    return SourceSnapshot(
        snapshot_id=str(row["snapshot_id"]),
        provider=str(row["provider"]),
        url=str(row["url"]),
        fetched_at=str(row["fetched_at"]),
        sha256=str(row["sha256"]),
        byte_size=int(row["byte_size"]),
        row_count=None if row["row_count"] is None else int(row["row_count"]),
        row_count_basis=str(row["row_count_basis"]),
        schema_version=str(row["schema_version"]),
        license_note=str(row["license_note"]),
        coverage=str(row["coverage"]),
        adapter_commit=str(row["adapter_commit"]),
    )
