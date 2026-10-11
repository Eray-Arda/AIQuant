"""Append-only SQLite registry: source snapshots, releases and state-transition events.

Guide basis: [G p.7] (SQLite stores registry metadata; ``source_snapshot`` minimum payload),
[G p.26] ("State transitions are append-only"; the trial transition sequence, the six record
groups, the retry and dedup rules) and [G p.28] (the evaluation ceiling).

Design: ``specs/wp1_design.md`` (the 0A contract) and ``specs/c1_design.md`` (the C1 extension).
Highlights:

* Every table has BEFORE UPDATE and BEFORE DELETE triggers that abort with ``append-only``.
  A BEFORE INSERT guard additionally aborts any insert that would conflict with an existing
  key, because ``INSERT OR REPLACE`` deletes the old row without firing delete triggers
  unless ``recursive_triggers`` is on. Both defences are installed; neither relies on the
  other.
* ``PRAGMA foreign_keys=ON``. ``journal_mode=WAL`` is optional (``wal`` argument).
* All statements are parameterized; DDL is static text.
* Trial transitions come from the data table :data:`TRIAL_TRANSITIONS`.
* **The state machine is enforced in the database** (closes decision D17 / PD47): the 12
  allowed `[G p.26]` edges are seeded into the append-only ``trial_transition_allowed``
  table, and two BEFORE INSERT triggers on ``event`` abort a row whose
  ``(from_state, to_state)`` is not allowed (with the `[G p.26]`-derived refusal class) or
  whose ``from_state`` is not the entity's latest recorded state. ``Registry.append_event``
  keeps its API-level check (defence in depth); a raw SQLite connection now hits the trigger.
* On open, the stored table and trigger DDL is compared with the expected DDL; any drift
  raises :class:`RegistryIntegrityError` (a dropped, renamed or altered trigger would
  silently disable the append-only guarantee). A version-2 database is upgraded by the
  **additive, logged** migration :func:`migrate_v2_to_v3`, which creates new objects only and
  touches no existing row (PD47); any unexpected object refuses.

This module has no dependency on :mod:`aiquant.storage` or :mod:`aiquant.registry.trials`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Final, Self

from aiquant.registry.codes import APPEND_ONLY_TRIGGER_MESSAGE, RefusalCode
from aiquant.utc import parse_utc_iso_z, to_utc_iso_z

__all__ = [
    "APPEND_ONLY_TABLES",
    "ENTITY_TYPES",
    "EVENT_GUARD_TRIGGERS",
    "LIFECYCLE_ENTITY_TYPES",
    "MAX_SOURCE_LENGTH",
    "MIGRATION_LOG_TABLE",
    "PREVIOUS_SCHEMA_VERSION",
    "SCHEMA_VERSION",
    "TRIAL_ALLOWED_EDGES",
    "TRIAL_CHAIN_STAGES",
    "TRIAL_INITIAL_STATE",
    "TRIAL_STATES",
    "TRIAL_TRANSITIONS",
    "TRIAL_TRANSITION_ALLOWED_TABLE",
    "InvalidTransitionError",
    "Registry",
    "RegistryEvent",
    "RegistryIntegrityError",
    "RegistryMigrationError",
    "RegistryMigrationRecord",
    "ReleaseFile",
    "ReleaseRecord",
    "SourceSnapshot",
    "canonical_json",
    "classify_transition",
    "digest_registry",
    "digest_rows",
    "legacy_v2_ddl",
    "migrate_v2_to_v3",
    "require_db_int",
    "validate_adapter_commit",
    "validate_transition",
]

SCHEMA_VERSION: Final = 3
"""Value of ``PRAGMA user_version`` for this DDL.

Version 2 added ``source_snapshot.row_count_basis`` (decision D14). **Version 3** adds the C1
trial tables, the result-array pointers, the seeded ``trial_transition_allowed`` table and the
two ``event`` transition triggers (``specs/c1_design.md``; PD47). A version-1 database is still
refused: it predates a registry that held data, and only the v2 -> v3 step is defined. A
version-2 database is upgraded by :func:`migrate_v2_to_v3`, which is additive and logged.
"""

PREVIOUS_SCHEMA_VERSION: Final = 2
"""The one version this module can migrate *from* (:func:`migrate_v2_to_v3`)."""

TRIAL_TRANSITION_ALLOWED_TABLE: Final = "trial_transition_allowed"
"""The append-only table the ``event`` INSERT trigger consults (seeded from the 12 edges)."""

MIGRATION_LOG_TABLE: Final = "registry_migration_log"
"""Where an applied migration records itself (PD47: "an additive, logged migration")."""


MAX_SOURCE_LENGTH: Final = 64
"""Maximum length of a ``source``/``provider`` key."""

ENTITY_TYPES: Final = frozenset(
    {
        "source_snapshot",
        "release",
        "trial",
        "cache",
        # C1 (plan C1 schema bullet): the closed set grows by exactly these five. Anything else
        # still refuses, and the C1 fixture pins the five names.
        "attempt",
        "hypothesis",
        "campaign",
        "holdout_access",
    }
)
"""The closed set of ``event.entity_type`` values; anything else is rejected.

The C1 extension adds ``attempt``, ``trial`` (already present), ``hypothesis``, ``campaign`` and
``holdout_access``. ``trial`` and ``attempt`` are the two types whose transitions the `[G p.26]`
lifecycle governs (see :data:`TRIAL_TRANSITIONS`).
"""

#: Entity types whose transitions the `[G p.26]` lifecycle governs and the triggers enforce.
LIFECYCLE_ENTITY_TYPES: Final[frozenset[str]] = frozenset({"trial", "attempt"})


_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_SNAPSHOT_ID_RE: Final = re.compile(rf"^[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}-[0-9a-f]{{16}}$")
_SOURCE_RE: Final = re.compile(rf"^[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}$")
_ADAPTER_COMMIT_RE: Final = re.compile(r"^[0-9a-f]{40}(-dirty)?$")
_INT64_LIMIT: Final = 2**63


class InvalidTransitionError(ValueError):
    """A state transition is not allowed by the transition table [G p.26].

    Attributes:
        code: the `[G p.26]`-derived :class:`~aiquant.registry.codes.RefusalCode` of the refusal.
    """

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


class RegistryIntegrityError(RuntimeError):
    """The registry file does not carry the expected schema (version or table/trigger DDL)."""


class RegistryMigrationError(RuntimeError):
    """A v2 -> v3 migration was refused (PD47); ``code`` is the fixture's ``MIGRATION_*`` code.

    Attributes:
        code: one of ``MIGRATION_ROW_MUTATED``, ``MIGRATION_ROW_DELETED``,
            ``MIGRATION_UNEXPECTED_OBJECT``, ``MIGRATION_ALREADY_AT_VERSION``,
            ``MIGRATION_DDL_MISMATCH``.
    """

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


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

TRIAL_CHAIN_STAGES: Final[tuple[tuple[str, ...], ...]] = (
    ("proposed",),
    ("invalid", "duplicate", "queued"),
    ("running",),
    ("failed", "completed"),
    ("screened", "rejected"),
    ("frozen_for_validation",),
    ("rejected", "frozen_for_holdout"),
    ("final_decision",),
)
"""The `[G p.26]` chain transcribed group by group (the C1 fixture's ``stages``).

A slash group is the set of alternatives at one stage; the arrow to the next stage continues from
the alternative that proceeds, so ``queued -> running``, ``completed -> screened/rejected``,
``screened -> frozen_for_validation`` and ``frozen_for_holdout -> final_decision``. ``rejected``
is written twice and is **one** state, holding positions 4 and 6. The literal group-to-group mesh
(18 edges) is **not** adopted: an invalid trial may not run, and a failed run may not be screened.
"""

#: The 12 states in first-appearance order (the fixture's closed vocabulary).
TRIAL_STATES: Final[tuple[str, ...]] = tuple(
    dict.fromkeys(state for group in TRIAL_CHAIN_STAGES for state in group)
)

#: Lowest group index containing each state (``rejected`` -> 4), the fixture's ``first_position``.
TRIAL_FIRST_POSITION: Final[Mapping[str, int]] = MappingProxyType(
    {
        state: next(index for index, group in enumerate(TRIAL_CHAIN_STAGES) if state in group)
        for state in TRIAL_STATES
    }
)

#: The 12 allowed edges, in the fixture's ``allowed_edges`` order (by source, then state order).
TRIAL_ALLOWED_EDGES: Final[tuple[tuple[str, str], ...]] = tuple(
    (from_state, to_state)
    for from_state in TRIAL_STATES
    for to_state in TRIAL_STATES
    if to_state in TRIAL_TRANSITIONS[from_state]
)


def _same_group(from_state: str, to_state: str) -> bool:
    """Whether two states are alternatives inside one slash group of the chain."""
    return any(from_state in group and to_state in group for group in TRIAL_CHAIN_STAGES)


def classify_transition(from_state: str | None, to_state: str) -> RefusalCode | None:
    """Classify one ordered pair against the `[G p.26]` chain (pure, no database).

    The refusal classes are the fixture's (``01_state_machine.yaml`` ``refusal_classes``), applied
    in the fixture's own order: a pair that is *allowed* is checked **before** the backward and
    skip classes, which is what makes ``frozen_for_validation -> rejected`` (an allowed edge whose
    target appears earlier in the chain) allowed rather than backward.

    Args:
        from_state: the recorded state, or ``None`` for an entity's first event.
        to_state: the state the row claims.

    Returns:
        ``None`` when the pair is allowed, otherwise the :class:`RefusalCode`. For the 12 known
        states the fallback ``TRANSITION_NOT_ALLOWED`` is unreachable; it stays so that a pair the
        four classes cannot explain still refuses.
    """
    if to_state not in TRIAL_FIRST_POSITION or (
        from_state is not None and from_state not in TRIAL_FIRST_POSITION
    ):
        return RefusalCode.STATE_UNKNOWN
    if from_state is None:
        return None if to_state == TRIAL_INITIAL_STATE else RefusalCode.TRANSITION_INITIAL_INVALID
    if from_state == to_state:
        return RefusalCode.TRANSITION_SELF_REFUSED
    if _same_group(from_state, to_state):
        return RefusalCode.TRANSITION_SAME_GROUP_REFUSED
    if (from_state, to_state) in TRIAL_ALLOWED_EDGES:
        return None
    if TRIAL_FIRST_POSITION[to_state] < TRIAL_FIRST_POSITION[from_state]:
        return RefusalCode.TRANSITION_BACKWARD_REFUSED
    if TRIAL_FIRST_POSITION[to_state] > TRIAL_FIRST_POSITION[from_state]:
        return RefusalCode.TRANSITION_SKIPS_PREREQUISITE
    # Unreachable for the 12 known states (the four classes above partition every ordered pair),
    # kept so that a pair they cannot explain still refuses -- the fixture's own note on its
    # TRANSITION_NOT_ALLOWED fallback.
    return RefusalCode.TRANSITION_NOT_ALLOWED  # pragma: no cover


_TRIAL_ENTITY_TYPE: Final = "trial"


def validate_transition(entity_type: str, from_state: str | None, to_state: str) -> None:
    """Check one transition against the data-driven table (pure, no database).

    Entity types without a state machine are not validated.

    Raises:
        InvalidTransitionError: if the transition is not allowed; the exception's ``code`` is the
            `[G p.26]`-derived :class:`~aiquant.registry.codes.RefusalCode`.
    """
    if entity_type not in LIFECYCLE_ENTITY_TYPES:
        return
    code = classify_transition(from_state, to_state)
    if code is None:
        return
    if code is RefusalCode.STATE_UNKNOWN:
        offender = (
            from_state
            if from_state is not None and from_state not in TRIAL_FIRST_POSITION
            else to_state
        )
        raise InvalidTransitionError(
            f"{entity_type}: unknown state {offender!r}; the vocabulary is the closed 12-state "
            f"set {list(TRIAL_STATES)}",
            code,
        )
    if code is RefusalCode.TRANSITION_INITIAL_INVALID:
        raise InvalidTransitionError(
            f"{entity_type}: first state must be {TRIAL_INITIAL_STATE!r}, got {to_state!r}", code
        )
    allowed = TRIAL_TRANSITIONS[from_state] if from_state is not None else frozenset()
    raise InvalidTransitionError(
        f"{entity_type}: transition {from_state!r} -> {to_state!r} is not allowed "
        f"({code.value}); allowed from {from_state!r}: {sorted(allowed) or 'none (terminal)'}",
        code,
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
"""The version-2 tables and index: byte-for-byte the 0A schema (PD47 migrates from exactly this)."""

_V3_TABLES_DDL: Final = (
    # -- the six [G p.26] record groups ------------------------------------------------------
    # Every group table carries its join keys as real columns plus the canonical JSON of the
    # group row and of its declared null reasons. The double bookkeeping is deliberate: the C1
    # fixture pins null paths that are not column-shaped (``gate_values[3].verdict``,
    # ``status_transitions[0].from_state``), so only the row object can round-trip them, while
    # the join keys have to be queryable for the count taxonomy.
    """
    CREATE TABLE IF NOT EXISTS hypothesis (
        row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id        TEXT NOT NULL,
        trial_id          TEXT,
        hypothesis_id     TEXT NOT NULL,
        campaign_id       TEXT NOT NULL,
        row_json          TEXT NOT NULL,
        null_reasons_json TEXT NOT NULL,
        created_at_utc    TEXT NOT NULL,
        code_commit       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trial_specification (
        row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id        TEXT NOT NULL,
        trial_id          TEXT,
        campaign_id       TEXT NOT NULL,
        canonical_hash    TEXT CHECK (canonical_hash IS NULL OR length(canonical_hash) = 64),
        row_json          TEXT NOT NULL,
        null_reasons_json TEXT NOT NULL,
        created_at_utc    TEXT NOT NULL,
        code_commit       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trial_data_timing (
        row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id        TEXT NOT NULL,
        trial_id          TEXT,
        campaign_id       TEXT NOT NULL,
        discovery_id      TEXT,
        validation_id     TEXT,
        holdout_id        TEXT,
        row_json          TEXT NOT NULL,
        null_reasons_json TEXT NOT NULL,
        created_at_utc    TEXT NOT NULL,
        code_commit       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS search_provenance (
        row_id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id              TEXT NOT NULL,
        trial_id                TEXT,
        campaign_id             TEXT NOT NULL,
        proposer_policy_version TEXT,
        seed                    INTEGER,
        row_json                TEXT NOT NULL,
        null_reasons_json       TEXT NOT NULL,
        created_at_utc          TEXT NOT NULL,
        code_commit             TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trial_results (
        row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id        TEXT NOT NULL,
        trial_id          TEXT NOT NULL,
        campaign_id       TEXT NOT NULL,
        row_json          TEXT NOT NULL,
        null_reasons_json TEXT NOT NULL,
        created_at_utc    TEXT NOT NULL,
        code_commit       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS governance (
        row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id        TEXT NOT NULL,
        trial_id          TEXT,
        campaign_id       TEXT NOT NULL,
        row_json          TEXT NOT NULL,
        null_reasons_json TEXT NOT NULL,
        created_at_utc    TEXT NOT NULL,
        code_commit       TEXT NOT NULL
    )
    """,
    # -- the attempt log: what the [G p.26] counts are computed from ----------------------------
    """
    CREATE TABLE IF NOT EXISTS trial_attempt (
        attempt_id                TEXT PRIMARY KEY,
        trial_id                  TEXT,
        hypothesis_id             TEXT NOT NULL,
        campaign_id               TEXT NOT NULL,
        canonical_hash  TEXT
                        CHECK (canonical_hash IS NULL OR length(canonical_hash) = 64),
        canonical_hash_reason_code TEXT,
        outcome                   TEXT NOT NULL,
        return_vector             INTEGER NOT NULL CHECK (return_vector IN (0, 1)),
        evaluation_reused         INTEGER NOT NULL CHECK (evaluation_reused IN (0, 1)),
        reuses_evaluation_of      TEXT,
        retry_of                  TEXT,
        predecessor_state         TEXT,
        inputs_changed  INTEGER
                        CHECK (inputs_changed IS NULL OR inputs_changed IN (0, 1)),
        predecessor_canonical_hash TEXT,
        created_at_utc            TEXT NOT NULL,
        code_commit               TEXT NOT NULL,
        CHECK ((canonical_hash IS NULL) = (canonical_hash_reason_code IS NOT NULL)),
        CHECK (return_vector = 0 OR canonical_hash IS NOT NULL),
        CHECK (evaluation_reused = 0 OR outcome = 'duplicate'),
        CHECK (retry_of IS NULL OR predecessor_state = 'failed')
    )
    """,
    # -- result arrays: pointers/checksums here, compressed columns under data/ [G p.26] --------
    """
    CREATE TABLE IF NOT EXISTS result_array (
        array_id         INTEGER PRIMARY KEY AUTOINCREMENT,
        attempt_id       TEXT NOT NULL,
        trial_id         TEXT NOT NULL,
        column_name      TEXT NOT NULL,
        path             TEXT NOT NULL,
        sha256           TEXT NOT NULL CHECK (length(sha256) = 64),
        byte_count       INTEGER NOT NULL CHECK (byte_count >= 0),
        row_count        INTEGER NOT NULL CHECK (row_count >= 0),
        calendar_version TEXT NOT NULL,
        created_at_utc   TEXT NOT NULL,
        code_commit      TEXT NOT NULL,
        UNIQUE (attempt_id, column_name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS result_array_integrity (
        marker_id          INTEGER PRIMARY KEY AUTOINCREMENT,
        array_id           INTEGER NOT NULL,
        trial_id           TEXT NOT NULL,
        code               TEXT NOT NULL,
        trial_marker       TEXT NOT NULL,
        recorded_sha256    TEXT NOT NULL,
        observed_sha256    TEXT,
        recorded_row_count INTEGER NOT NULL,
        observed_row_count INTEGER,
        observed_bytes     INTEGER,
        detected_at_utc    TEXT NOT NULL,
        code_commit        TEXT NOT NULL
    )
    """,
    # -- the sealed boundary's one-time receipts [G p.21, 26] -----------------------------------
    """
    CREATE TABLE IF NOT EXISTS holdout_access_receipt (
        access_id       TEXT PRIMARY KEY,
        access_index    INTEGER NOT NULL CHECK (access_index >= 1),
        holdout_id      TEXT NOT NULL,
        freeze_id       TEXT NOT NULL,
        artefact_path   TEXT NOT NULL,
        artefact_sha256 TEXT NOT NULL CHECK (length(artefact_sha256) = 64),
        artefact_bytes  INTEGER NOT NULL CHECK (artefact_bytes >= 0),
        roles_json      TEXT NOT NULL,
        requested_at    TEXT NOT NULL,
        written_at      TEXT NOT NULL,
        manifest_json   TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
        recorded_at_utc TEXT NOT NULL,
        code_commit     TEXT NOT NULL,
        UNIQUE (holdout_id, freeze_id, access_index)
    )
    """,
    # -- the per-campaign reproducibility receipt [G p.26] --------------------------------------
    """
    CREATE TABLE IF NOT EXISTS campaign_receipt (
        campaign_id           TEXT PRIMARY KEY,
        snapshot_ids_json     TEXT NOT NULL,
        release_ids_json      TEXT NOT NULL,
        uv_lock_sha256        TEXT NOT NULL,
        calendar_version      TEXT NOT NULL,
        schema_mappings_sha256 TEXT NOT NULL,
        spec_sha256           TEXT NOT NULL,
        code_commit           TEXT NOT NULL,
        decision_table_json   TEXT NOT NULL,
        manifest_json         TEXT NOT NULL,
        manifest_sha256       TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
        created_at_utc        TEXT NOT NULL
    )
    """,
    # -- the seeded allowed-transition table and the migration log (PD47) ------------------------
    """
    CREATE TABLE IF NOT EXISTS trial_transition_allowed (
        from_state TEXT NOT NULL,
        to_state   TEXT NOT NULL,
        PRIMARY KEY (from_state, to_state)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS registry_migration_log (
        migration_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        from_version   INTEGER NOT NULL,
        to_version     INTEGER NOT NULL,
        objects_json   TEXT NOT NULL,
        applied_at_utc TEXT NOT NULL,
        code_commit    TEXT NOT NULL
    )
    """,
)
"""The C1 (version 3) additions. Additive only: no pre-existing object is altered."""

_SEED_DDL: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        TRIAL_TRANSITION_ALLOWED_TABLE,
        tuple(
            # closed 12-edge table), never caller text.
            f"INSERT INTO {TRIAL_TRANSITION_ALLOWED_TABLE} (from_state, to_state) "  # noqa: S608
            f"VALUES ('{from_state}', '{to_state}')"
            for from_state, to_state in TRIAL_ALLOWED_EDGES
        ),
    ),
)
"""The one table PD47 seeds: the 12 allowed `[G p.26]` edges (all values are frozen constants)."""

_V2_CONFLICT_PREDICATES: Final[Mapping[str, str]] = MappingProxyType(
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

_V3_CONFLICT_PREDICATES: Final[Mapping[str, str]] = MappingProxyType(
    {
        **_V2_CONFLICT_PREDICATES,
        "hypothesis": "EXISTS (SELECT 1 FROM hypothesis WHERE row_id = NEW.row_id)",
        "trial_specification": (
            "EXISTS (SELECT 1 FROM trial_specification WHERE row_id = NEW.row_id)"
        ),
        "trial_data_timing": "EXISTS (SELECT 1 FROM trial_data_timing WHERE row_id = NEW.row_id)",
        "search_provenance": "EXISTS (SELECT 1 FROM search_provenance WHERE row_id = NEW.row_id)",
        "trial_results": "EXISTS (SELECT 1 FROM trial_results WHERE row_id = NEW.row_id)",
        "governance": "EXISTS (SELECT 1 FROM governance WHERE row_id = NEW.row_id)",
        "trial_attempt": "EXISTS (SELECT 1 FROM trial_attempt WHERE attempt_id = NEW.attempt_id)",
        "result_array": (
            "EXISTS (SELECT 1 FROM result_array WHERE array_id = NEW.array_id "
            "OR (attempt_id = NEW.attempt_id AND column_name = NEW.column_name))"
        ),
        "result_array_integrity": (
            "EXISTS (SELECT 1 FROM result_array_integrity WHERE marker_id = NEW.marker_id)"
        ),
        TRIAL_TRANSITION_ALLOWED_TABLE: (
            "EXISTS (SELECT 1 FROM trial_transition_allowed WHERE from_state = NEW.from_state "
            "AND to_state = NEW.to_state)"
        ),
        "holdout_access_receipt": (
            "EXISTS (SELECT 1 FROM holdout_access_receipt WHERE access_id = NEW.access_id "
            "OR (holdout_id = NEW.holdout_id AND freeze_id = NEW.freeze_id "
            "AND access_index = NEW.access_index))"
        ),
        "campaign_receipt": (
            "EXISTS (SELECT 1 FROM campaign_receipt WHERE campaign_id = NEW.campaign_id)"
        ),
        MIGRATION_LOG_TABLE: (
            "EXISTS (SELECT 1 FROM registry_migration_log WHERE migration_id = NEW.migration_id)"
        ),
    }
)

#: table -> predicate (over NEW.*) that is true when an insert would collide with an existing
#: row on any unique key. A colliding insert is aborted instead of replacing the row.
_CONFLICT_PREDICATES: Final[Mapping[str, str]] = _V3_CONFLICT_PREDICATES

EVENT_GUARD_TRIGGERS: Final = ("event_transition_guard", "event_latest_state_guard")
"""The two BEFORE INSERT triggers that enforce the `[G p.26]` lifecycle inside the database."""


def _sql_state_list() -> str:
    """The closed 12-state vocabulary as a SQL literal list (frozen constants only)."""
    return ", ".join(f"'{state}'" for state in TRIAL_STATES)


def _sql_same_group() -> str:
    """The same-slash-group test as SQL over ``NEW.from_state``/``NEW.to_state``."""
    clauses = [
        f"(NEW.from_state IN ({', '.join(f'{s!r}' for s in group)}) AND "
        f"NEW.to_state IN ({', '.join(f'{s!r}' for s in group)}))"
        for group in TRIAL_CHAIN_STAGES
        if len(group) > 1
    ]
    return " OR ".join(clauses)


def _sql_first_position(column: str) -> str:
    """The ``first_position`` of a state column as a SQL CASE expression."""
    whens = " ".join(f"WHEN '{state}' THEN {TRIAL_FIRST_POSITION[state]}" for state in TRIAL_STATES)
    return f"(CASE {column} {whens} ELSE -1 END)"


def _event_guard_ddl() -> tuple[str, ...]:
    """The two ``event`` BEFORE INSERT triggers, built from the frozen chain constants."""
    allowed = (
        # only other interpolated fragments are the frozen chain constants.
        f"NOT EXISTS (SELECT 1 FROM {TRIAL_TRANSITION_ALLOWED_TABLE} "  # noqa: S608
        "WHERE from_state = NEW.from_state AND to_state = NEW.to_state)"
    )
    when = "WHEN NEW.entity_type IN ('trial', 'attempt')"
    states = _sql_state_list()
    body = ";\n".join(
        (
            f"SELECT RAISE(ABORT, 'STATE_UNKNOWN') WHERE NEW.to_state NOT IN ({states}) "
            f"OR (NEW.from_state IS NOT NULL AND NEW.from_state NOT IN ({states}))",
            "SELECT RAISE(ABORT, 'TRANSITION_INITIAL_INVALID') WHERE NEW.from_state IS NULL "
            f"AND NEW.to_state <> '{TRIAL_INITIAL_STATE}'",
            "SELECT RAISE(ABORT, 'TRANSITION_SELF_REFUSED') WHERE NEW.from_state IS NOT NULL "
            "AND NEW.from_state = NEW.to_state",
            "SELECT RAISE(ABORT, 'TRANSITION_SAME_GROUP_REFUSED') WHERE NEW.from_state IS NOT "
            f"NULL AND ({_sql_same_group()})",
            "SELECT RAISE(ABORT, 'TRANSITION_BACKWARD_REFUSED') WHERE NEW.from_state IS NOT "
            f"NULL AND {allowed} AND {_sql_first_position('NEW.to_state')} < "
            f"{_sql_first_position('NEW.from_state')}",
            "SELECT RAISE(ABORT, 'TRANSITION_SKIPS_PREREQUISITE') WHERE NEW.from_state IS NOT "
            f"NULL AND {allowed} AND {_sql_first_position('NEW.to_state')} > "
            f"{_sql_first_position('NEW.from_state')}",
            "SELECT RAISE(ABORT, 'TRANSITION_NOT_ALLOWED') WHERE NEW.from_state IS NOT NULL "
            f"AND {allowed}",
        )
    )
    # The latest-state guard is scoped to the closed vocabulary on purpose: SQLite does not define
    # the firing order of two BEFORE INSERT triggers, so an unknown state must be reported by the
    # guard that owns the vocabulary (`event_transition_guard`), not masked by an ordering error.
    # A row that is BOTH unknown and out of order is outside the fixture's matrix (which drives
    # every entity to its `from_state` first) and refuses either way.
    latest_scoped = (
        # S608 false positive: states is the frozen 12-state vocabulary, never caller text.
        f"SELECT RAISE(ABORT, 'TRANSITION_NOT_FROM_LATEST') WHERE NEW.to_state IN ({states}) "  # noqa: S608
        f"AND (NEW.from_state IS NULL OR NEW.from_state IN ({states})) AND NEW.from_state IS NOT "
        "(SELECT to_state FROM event WHERE entity_type = NEW.entity_type "
        "AND entity_id = NEW.entity_id ORDER BY event_id DESC LIMIT 1)"
    )
    return (
        f"CREATE TRIGGER IF NOT EXISTS {EVENT_GUARD_TRIGGERS[0]} BEFORE INSERT ON event "
        f"{when}\nBEGIN\n{body};\nEND",
        f"CREATE TRIGGER IF NOT EXISTS {EVENT_GUARD_TRIGGERS[1]} BEFORE INSERT ON event "
        f"{when}\nBEGIN\n{latest_scoped};\nEND",
    )


def _trigger_ddl(
    predicates: Mapping[str, str] = _CONFLICT_PREDICATES, *, event_guards: bool = True
) -> tuple[str, ...]:
    """Build the trigger DDL from a constant predicate table (no external input)."""
    statements: list[str] = []
    for table, predicate in predicates.items():
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{APPEND_ONLY_TRIGGER_MESSAGE}'); END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{APPEND_ONLY_TRIGGER_MESSAGE}'); END"
        )
        statements.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table} "
            f"WHEN {predicate} BEGIN SELECT RAISE(ABORT, '{APPEND_ONLY_TRIGGER_MESSAGE}'); END"
        )
    if event_guards:
        statements.extend(_event_guard_ddl())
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
    """The v3 schema this module installs, as SQLite itself stores it (built in memory once)."""
    conn = sqlite3.connect(":memory:")
    try:
        for ddl in (*_TABLES_DDL, *_V3_TABLES_DDL, *_trigger_ddl()):
            conn.execute(ddl)
        return _read_schema(conn)
    finally:
        conn.close()


def _default_clock() -> datetime:
    return datetime.now(UTC)


@cache
def _expected_v2_schema() -> frozenset[_SchemaObject]:
    """The exact version-2 schema a migration starts from (built in memory once)."""
    conn = sqlite3.connect(":memory:")
    try:
        for ddl in legacy_v2_ddl():
            conn.execute(ddl)
        return _read_schema(conn)
    finally:
        conn.close()


def legacy_v2_ddl() -> tuple[str, ...]:
    """The exact version-2 DDL: the frozen 0A tables, indexes and append-only triggers.

    Exposed so the v2 -> v3 migration and its test both build the **same** old schema: a test that
    re-derived the old DDL would be a second copy that could drift away from what the migration
    actually recognises.

    Returns:
        The statements in creation order.
    """
    return (*_TABLES_DDL, *_trigger_ddl(_V2_CONFLICT_PREDICATES, event_guards=False))


# ---------------------------------------------------------------------------
# Byte-identity digests and the v2 -> v3 migration (PD47, closes D17)
# ---------------------------------------------------------------------------

_V2_DIGEST_TABLES: Final[tuple[tuple[str, str], ...]] = (
    ("source_snapshot", "snapshot_id"),
    ("release", "release_id"),
    ("release_input", "release_id, snapshot_id"),
    ("event", "event_id"),
)
"""The four version-2 tables and their primary-key ordering, in the fixture's stated order."""


def digest_rows(rows: Sequence[str]) -> str:
    """SHA-256 over ``"\\n".join(row texts) + "\\n"``, UTF-8, lowercase hex.

    This is the C1 fixture's ``row_digest_rule`` (``05_migration_invariant.yaml``): a hash of the
    **stored bytes**, not of the values, so a rebuild that re-encodes a row with a different key
    order is detected even though a value-comparing check would pass. The rows are therefore
    taken as text, not as mappings.

    Args:
        rows: the rows' canonical JSON texts, in primary-key order.

    Returns:
        The lowercase hex digest.
    """
    return hashlib.sha256(("\n".join(rows) + "\n").encode()).hexdigest()


def digest_registry(table_digests: Sequence[str]) -> str:
    """SHA-256 over the table digests joined by newline plus a trailing newline.

    Args:
        table_digests: the per-table digests, in the registry's stated table order.

    Returns:
        The lowercase hex digest.
    """
    return hashlib.sha256(("\n".join(table_digests) + "\n").encode()).hexdigest()


def _columns(conn: sqlite3.Connection, table: str) -> frozenset[str]:
    """The column names of ``table``; the name is validated against ``sqlite_master`` first."""
    known = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }
    if table not in known:
        raise ValueError(f"no such table: {table!r}")
    return frozenset(str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall())


def table_rows(
    conn: sqlite3.Connection, table: str, *, order_by: str
) -> tuple[Mapping[str, object], ...]:
    """Every row of ``table`` as a column-name mapping, in ``order_by`` order.

    The table name is checked against ``sqlite_master`` and every ``order_by`` column against the
    table's own columns, so no caller text reaches the statement unchecked.

    Args:
        conn: an open connection.
        table: a table of this registry.
        order_by: a comma-separated column list of that table.

    Returns:
        The rows.
    """
    columns = _columns(conn, table)
    order_cols = [part.strip() for part in order_by.split(",")]
    unknown = [c for c in order_cols if c not in columns]
    if unknown:
        raise ValueError(f"{table}: unknown order_by column(s) {unknown}")
    names = sorted(columns)
    selected = ", ".join(names)

    # against the table's own columns above, so no caller text reaches the statement unchecked;
    # the remaining values are this registry's own column names.
    statement = f"SELECT {selected} FROM {table} ORDER BY {', '.join(order_cols)}"  # noqa: S608
    rows = conn.execute(statement).fetchall()
    return tuple(dict(zip(names, row, strict=True)) for row in rows)


def table_digest(conn: sqlite3.Connection, table: str, *, order_by: str) -> str:
    """The :func:`digest_rows` digest of one table of a live registry.

    Each row is rendered as its canonical JSON first, so the digest depends on the values and on the
    canonical encoding — not on SQLite's internal storage order.
    """
    rows = table_rows(conn, table, order_by=order_by)
    return digest_rows([canonical_json(dict(row)) for row in rows])


def registry_digest(conn: sqlite3.Connection) -> str:
    """The digest of the four version-2 tables (snapshot, release, release_input, event)."""
    return digest_registry(
        [table_digest(conn, table, order_by=order) for table, order in _V2_DIGEST_TABLES]
    )


def check_byte_identity(before: Mapping[str, str], after: Mapping[str, str]) -> None:
    """Assert that no pre-existing row of the four v2 tables moved (PD47).

    Args:
        before: table name -> digest before the migration.
        after: table name -> digest after the migration.

    Raises:
        RegistryMigrationError: with ``MIGRATION_ROW_DELETED`` when a table lost rows, and with
            ``MIGRATION_ROW_MUTATED`` when a table's bytes are not identical.
    """
    for table in before:
        if table not in after:
            raise RegistryMigrationError(
                f"{table} is missing after the migration", RefusalCode.MIGRATION_ROW_DELETED
            )
        if before[table] != after[table]:
            raise RegistryMigrationError(
                f"a pre-existing row of {table} changed: the migration is additive-only and must "
                f"touch no existing row (before {before[table]}, after {after[table]})",
                RefusalCode.MIGRATION_ROW_MUTATED,
            )


def assert_expected_schema(conn: sqlite3.Connection, expected: frozenset[_SchemaObject]) -> None:
    """Compare the live schema with an expected one, refusing on any difference.

    Raises:
        RegistryMigrationError: with ``MIGRATION_UNEXPECTED_OBJECT`` before a migration (an object
            the expected v2 DDL does not describe) and with ``MIGRATION_DDL_MISMATCH`` after one.
    """
    actual = _read_schema(conn)
    if actual == expected:
        return
    missing_or_altered = sorted(f"{o[0]} {o[1]}" for o in expected - actual)
    unexpected = sorted(f"{o[0]} {o[1]}" for o in actual - expected)
    message = f"unexpected {unexpected}; missing or altered {missing_or_altered}"
    if missing_or_altered:
        raise RegistryMigrationError(
            f"the registry does not carry the expected v3 DDL: {message}",
            RefusalCode.MIGRATION_DDL_MISMATCH,
        )
    raise RegistryMigrationError(
        f"the registry holds an object the expected DDL does not describe: {message}",
        RefusalCode.MIGRATION_UNEXPECTED_OBJECT,
    )


def _migration_objects() -> tuple[str, ...]:
    """Every object the migration creates: the new tables, then the new triggers."""

    def created_triggers(predicates: Mapping[str, str], *, guards: bool) -> set[str]:
        ddl = _trigger_ddl(predicates, event_guards=guards)
        return {s.split("IF NOT EXISTS ", 1)[1].split()[0] for s in ddl}

    tables = tuple(
        f"table:{name}" for name in _V3_CONFLICT_PREDICATES if name not in _V2_CONFLICT_PREDICATES
    )
    new_triggers = created_triggers(_V3_CONFLICT_PREDICATES, guards=True) - created_triggers(
        _V2_CONFLICT_PREDICATES, guards=False
    )
    return tables + tuple(f"trigger:{name}" for name in sorted(new_triggers))


@dataclass(frozen=True)
class RegistryMigrationRecord:
    """What an applied v2 -> v3 migration did, as recorded in the migration log."""

    migration_id: int
    from_version: int
    to_version: int
    objects: tuple[str, ...]
    applied_at_utc: str
    code_commit: str
    before_digests: Mapping[str, str]
    after_digests: Mapping[str, str]

    @property
    def rows_unchanged(self) -> bool:
        """Whether every pre-existing row is byte-identical (always ``True`` when it returns)."""
        return dict(self.before_digests) == dict(self.after_digests)


def migrate_v2_to_v3(
    conn: sqlite3.Connection, *, code_commit: str, clock: Callable[[], datetime] = _default_clock
) -> RegistryMigrationRecord:
    """Upgrade a version-2 registry to version 3: additive, logged, no row touched (PD47).

    The migration **creates objects only**. It computes the digest of every pre-existing row of the
    four v2 tables before and after, seeds the 12 allowed `[G p.26]` edges into
    ``trial_transition_allowed``, compares the result with the expected v3 DDL and writes exactly
    one migration-log row. It runs in its own ``BEGIN IMMEDIATE`` transaction when the connection
    is not already in one, so a refusal leaves the registry at version 2 untouched.

    Args:
        conn: an open connection to the registry (autocommit or already in a transaction).
        code_commit: the git SHA of the code performing the migration. Required: the log row is
            evidence, so no placeholder commit is ever invented.
        clock: returns the current time as an aware UTC datetime (injectable for determinism).

    Returns:
        The :class:`RegistryMigrationRecord` that was written to the log.

    Raises:
        RegistryMigrationError: ``MIGRATION_ALREADY_AT_VERSION`` (the registry is already v3),
            ``MIGRATION_UNEXPECTED_OBJECT`` (its v2 schema is not the expected one, so a migration
            would guess), ``MIGRATION_ROW_MUTATED`` / ``MIGRATION_ROW_DELETED`` (byte-identity
            violated) or ``MIGRATION_DDL_MISMATCH`` (the post-migration comparison failed).
        RegistryIntegrityError: the version is neither 2 nor 3 (there is no migration path).
        ValueError: an empty ``code_commit``.
    """
    if not code_commit.strip():
        raise ValueError("code_commit must be a non-empty string; it is the migration's evidence")
    owns_transaction = not conn.in_transaction
    if owns_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version == SCHEMA_VERSION:
            raise RegistryMigrationError(
                f"the registry is already at version {SCHEMA_VERSION}; the migration runs once",
                RefusalCode.MIGRATION_ALREADY_AT_VERSION,
            )
        if version != PREVIOUS_SCHEMA_VERSION:
            raise RegistryIntegrityError(
                f"registry has schema version {version}, expected {PREVIOUS_SCHEMA_VERSION} or "
                f"{SCHEMA_VERSION}; no migration path is defined for it"
            )
        assert_expected_schema(conn, _expected_v2_schema())
        before = {
            table: table_digest(conn, table, order_by=order) for table, order in _V2_DIGEST_TABLES
        }
        for ddl in (*_V3_TABLES_DDL, *_trigger_ddl()):
            conn.execute(ddl)
        for _table, statements in _SEED_DDL:
            for statement in statements:
                conn.execute(statement)
        after = {
            table: table_digest(conn, table, order_by=order) for table, order in _V2_DIGEST_TABLES
        }
        check_byte_identity(before, after)
        # PD47: "the full expected-DDL comparison runs after migration". A missing or altered object
        # here means the migration did not produce what this module expects; either way the registry
        # refuses instead of running with a guard missing.
        assert_expected_schema(conn, _expected_schema())
        objects = _migration_objects()
        applied = to_utc_iso_z(clock())
        cursor = conn.execute(
            # is a bound parameter.
            f"INSERT INTO {MIGRATION_LOG_TABLE} (from_version, to_version, objects_json, "  # noqa: S608
            "applied_at_utc, code_commit) VALUES (?, ?, ?, ?, ?)",
            (
                PREVIOUS_SCHEMA_VERSION,
                SCHEMA_VERSION,
                canonical_json(list(objects)),
                applied,
                code_commit,
            ),
        )
        migration_id = int(cursor.lastrowid or 0)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        if owns_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if owns_transaction and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return RegistryMigrationRecord(
        migration_id=migration_id,
        from_version=PREVIOUS_SCHEMA_VERSION,
        to_version=SCHEMA_VERSION,
        objects=objects,
        applied_at_utc=applied,
        code_commit=code_commit,
        before_digests=before,
        after_digests=after,
    )


class Registry:
    """Append-only SQLite registry.

    Args:
        db_path: SQLite file. Parent directories are created.
        clock: Returns the current time as an aware UTC datetime. Injectable so tests and
            replays are deterministic; the default is the wall clock.
        wal: Use ``journal_mode=WAL`` (readers do not block the writer; adds ``-wal`` and
            ``-shm`` side files; not for network filesystems). ``False`` keeps the default
            rollback journal.
        migration_code_commit: the git SHA recorded in the migration log when a **version-2**
            database is upgraded in place (PD47). It has no default: a log row is evidence, so
            this registry never invents a commit. Ignored for a fresh or already-v3 database.
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        clock: Callable[[], datetime] = _default_clock,
        wal: bool = True,
        migration_code_commit: str | None = None,
    ) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._migration_code_commit = migration_code_commit
        self._migration: RegistryMigrationRecord | None = None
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

    @property
    def migration(self) -> RegistryMigrationRecord | None:
        """The v2 -> v3 migration this open applied, or ``None`` (PD47 logging evidence)."""
        return self._migration

    def now_utc(self) -> datetime:
        """The injected clock's current value (aware UTC).

        Exposed so the C1 row layer (:mod:`aiquant.registry.trials`) stamps its rows from the same
        injectable clock as the events: one clock per registry, so two runs on identical inputs are
        byte-identical.
        """
        return self._clock()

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
        """Initialise an empty database, migrate a version-2 one, or verify the expected DDL.

        Only a database with ``user_version = 0`` and no tables/triggers/indexes is
        initialised. A **version-2** database (the 0A schema, possibly holding data) is upgraded
        by the additive, logged :func:`migrate_v2_to_v3`. Anything else must have the current
        version and exactly the expected DDL; a dropped, renamed or altered table or trigger
        raises :class:`RegistryIntegrityError` instead of being silently recreated.
        """
        with self.transaction():
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            actual = _read_schema(self._conn)
            if version == 0 and not actual:
                for ddl in (*_TABLES_DDL, *_V3_TABLES_DDL, *_trigger_ddl()):
                    self._conn.execute(ddl)
                for _table, statements in _SEED_DDL:
                    for statement in statements:
                        self._conn.execute(statement)
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                return
            if version == PREVIOUS_SCHEMA_VERSION:
                if self._migration_code_commit is None:
                    raise RegistryIntegrityError(
                        f"registry {self._path} is at schema version "
                        f"{PREVIOUS_SCHEMA_VERSION} and must be migrated to "
                        f"{SCHEMA_VERSION} (PD47). Pass migration_code_commit=<git sha> so the "
                        "migration log records real evidence; no placeholder commit is invented."
                    )
                self._migration = migrate_v2_to_v3(
                    self._conn, code_commit=self._migration_code_commit, clock=self._clock
                )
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
            if entity_type in LIFECYCLE_ENTITY_TYPES:
                current = self.current_state(entity_type, entity_id)
                if from_state != current:
                    raise InvalidTransitionError(
                        f"{entity_type} {entity_id!r}: from_state {from_state!r} does not match "
                        f"the recorded current state {current!r}",
                        RefusalCode.TRANSITION_NOT_FROM_LATEST,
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
