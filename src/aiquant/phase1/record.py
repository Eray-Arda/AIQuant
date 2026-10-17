"""The Phase-1 record (P6) and the shortlist freeze (P3).

Design: ``specs/phase1_record_design.md`` (written before this module). Authority:
``docs/plan_phase1.md`` (FROZEN, D147) rows P3/P6; the pre-registered end rule of D153 §7
(clarification 2); D146/PD56; D168 (the bound's scope); D169 (the matched-null design ratified and
unrun); D170 (0014's refusal). [G] = ``docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_
Guide.pdf``.

Everything here is **read-only over ``data/**``**: the campaign records are read as immutable
canonical JSON, the registry is opened ``mode=ro`` with ``PRAGMA query_only=ON``, and the only
writes are the committed artifacts under ``reports/phase1/``. The builder is a pure function of its
input paths: no timestamp, no generating commit, no absolute path and no random value reaches an
artifact, so two runs on identical inputs produce identical bytes (``--command check`` proves it).

The record's missing-value discipline: a value absent from an older campaign record is written
``null`` with an adjacent ``*_reason``; it is never written as 0. Counts and sums are computed only
from stated values, with their derivation named.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.pipeline import READABLE_FIELDS
from aiquant.campaigns.record import record_sha256
from aiquant.holdout.seal import holdout_access_status
from aiquant.search.dsl.grammar import FROZEN_OPERATORS
from aiquant.search.proposer.prompt import START_LIST_FAMILIES
from aiquant.search.spec import FROZEN_STATUS, SearchSpec, load_search_spec

__all__ = [
    "ARTIFACT_NAMES",
    "CAMPAIGNS_WITHOUT_RECORD",
    "CONTROLLER_MARKER",
    "DEFAULT_DATA_ROOT",
    "DEFAULT_EXCEPTIONS",
    "DEFAULT_GATE_C_MANIFEST",
    "DEFAULT_GATE_C_RECORD",
    "DEFAULT_REPORTS_DIR",
    "DEFAULT_SPEC",
    "ENDURING_RULE",
    "PHASE1_RECORD_TYPE",
    "SEALED_HISTORICAL_TEST_LIMITATION",
    "SIGN_OFF_ROLES",
    "CampaignRecord",
    "ExceptionRow",
    "GateCPins",
    "Phase1Artifacts",
    "Phase1RecordError",
    "RegistrySnapshot",
    "build_artifacts",
    "canonical_bytes",
    "check_artifacts",
    "content_assertions",
    "open_registry_read_only",
    "read_gate_c",
    "read_registry",
    "render_markdown",
    "write_artifacts",
]

#: The repository root, resolved from this file (the committed inputs live beside it).
REPO: Final = Path(__file__).resolve().parents[3]
DEFAULT_DATA_ROOT: Final = REPO / "data"
DEFAULT_REPORTS_DIR: Final = REPO / "reports"
DEFAULT_SPEC: Final = REPO / "specs" / "search_spec.yaml"
DEFAULT_GATE_C_RECORD: Final = REPO / "reports" / "gate_c" / "gate_c.json"
DEFAULT_GATE_C_MANIFEST: Final = REPO / "reports" / "gate_c" / "manifest.json"
DEFAULT_EXCEPTIONS: Final = REPO / "docs" / "exceptions.md"

#: The artifacts this module generates (the manifest hashes the first three; the manifest is the
#: fourth and is compared byte-for-byte by ``--command check``).
PHASE1_RECORD_JSON: Final = "phase1_record.json"
PHASE1_RECORD_MD: Final = "phase1_record.md"
SHORTLIST_FREEZE_JSON: Final = "shortlist_freeze.json"
MANIFEST_JSON: Final = "manifest.json"
ARTIFACT_NAMES: Final = (
    PHASE1_RECORD_JSON,
    PHASE1_RECORD_MD,
    SHORTLIST_FREEZE_JSON,
    MANIFEST_JSON,
)

#: The repository-relative output directory (the committed artifacts' home).
REPORTS_SUBDIR: Final = Path("reports") / "phase1"
#: The repository-relative records directory under the read-only data root.
RECORDS_SUBDIR: Final = Path("reports") / "phase1"

#: The written-but-unsigned marker (D134; [G p.34] "agent output is not a sign-off").
CONTROLLER_MARKER: Final = "CONTROLLER-SIGNOFF-REQUIRED"

#: The [G p.36] enduring rule, verbatim.
ENDURING_RULE: Final = (
    "every reported return must connect to a known data version, a permitted decision, an actual "
    "simulated holding and a recorded selection history"
)

#: The [G p.21] limitation, verbatim.
SEALED_HISTORICAL_TEST_LIMITATION: Final = (
    "a sealed historical test controls project access but cannot establish that the model had no "
    "prior knowledge"
)

#: The [G p.34] reviewer roles (Gate C's own order); one person may fill them at different times.
SIGN_OFF_ROLES: Final = (
    "data_reviewer",
    "implementation_reviewer",
    "statistical_reviewer",
    "final_reviewer",
)

#: The three campaigns the chain registered but for which no record exists, with the reason and its
#: source. A registered campaign missing from this mapping refuses the build (completeness guard).
CAMPAIGNS_WITHOUT_RECORD: Final[Mapping[str, Mapping[str, str]]] = {
    "P1-REAL-0001": {
        "reason": (
            "no record artifact was produced: record persistence landed after this campaign "
            "(commit 7ba6ca6); the evidence survives as the registry campaign row, the campaign "
            "receipt and the log"
        ),
        "source": "docs/status.md section 7 (P2 ATTEMPT 1); registry campaign event + receipt",
    },
    "P1-REAL-0002": {
        "reason": (
            "the campaign crashed on its first real evaluation (an untyped KeyError on a delisted "
            "instrument) before any record was written; it is registered with zero attempt rows "
            "and no receipt"
        ),
        "source": "docs/status.md section 7 (P2 ATTEMPT 2); registry campaign event",
    },
    "P1-REAL-0014": {
        "reason": (
            "the campaign refused in round 2 (RESPONSE_MALFORMED: a hypothesis declared no "
            "variants); under the pre-D170 accounting the completed round-1 work was never written "
            "to the registry and no record or receipt exists, so that work is unrecoverable"
        ),
        "source": "docs/decision_log.md D170; docs/status.md section 7",
    },
}

#: Why a campaign has no ``campaign_receipt`` row (the receipt's absence is not a zero).
RECEIPT_ABSENT_REASONS: Final[Mapping[str, str]] = {
    "P1-REAL-0001": "the campaign predates record persistence but its receipt exists (see below)",
    "P1-REAL-0002": "the campaign crashed before the receipt was written",
    "P1-REAL-0003": (
        "the run refused at the PD36 count reconciliation before the receipt write "
        "(the record was already written)"
    ),
    "P1-REAL-0014": "the pre-fix round-2 refusal wrote no record and no receipt (D170)",
}

#: The record type written in the JSON artifact.
PHASE1_RECORD_TYPE: Final = "phase1_record"

#: The attempt-id contract: proposals end ``-A####``; neighborhood slots add ``-N##``.
_ATTEMPT_RE: Final = re.compile(r"^P1-REAL-\d{4}-A\d{4}(?:-N\d{2})?$")
_CAMPAIGN_RE: Final = re.compile(r"^P1-REAL-\d{4}$")
_EXCEPTION_RE: Final = re.compile(r"^\|\s*(E\d+)\s*\|")

#: The field counts of the exceptions register's Markdown table (its header has ten columns; the
#: E1-E3 rows omit the trailing ``closure_evidence`` cell, so nine fields are padded to ten).
_EXCEPTION_FIELDS: Final = 10


class Phase1RecordError(ValueError):
    """The record cannot be built from the inputs; the message carries the refusal code."""


# --------------------------------------------------------------------------- canonical bytes


def canonical_bytes(value: object) -> bytes:
    """The canonical UTF-8 bytes every digest in this module covers (sorted keys, no whitespace)."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _sha256(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True, slots=True)
class CampaignRecord:
    """One campaign's immutable record file."""

    campaign_id: str
    path: Path
    relative_path: str
    raw_bytes: bytes
    sha256: str
    mapping: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class CampaignEvent:
    """One registry campaign-lifecycle event (append-only)."""

    campaign_id: str
    to_state: str
    created_at_utc: str
    code_commit: str


@dataclass(frozen=True, slots=True)
class AttemptRow:
    """One ``trial_attempt`` row (the registry's attempt log)."""

    attempt_id: str
    campaign_id: str
    canonical_hash: str | None
    outcome: str
    evaluation_reused: int
    reuses_evaluation_of: str | None
    return_vector: int


@dataclass(frozen=True, slots=True)
class ReceiptRow:
    """One ``campaign_receipt`` row: the [G p.26] reproducibility receipt's stored manifest."""

    campaign_id: str
    manifest_sha256: str
    snapshot_ids: tuple[str, ...]
    release_ids: tuple[str, ...]
    decision_table: Mapping[str, Any]

    def klines_manifest(self) -> str | None:
        """The klines-manifest digest the receipt pins, or ``None`` when it pins none."""
        for entry in self.snapshot_ids:
            prefix, _, suffix = entry.partition(":")
            if suffix == "klines_manifest":
                return prefix
        return None


@dataclass(frozen=True, slots=True)
class RegistrySnapshot:
    """The read-only registry content the artifact describes (one logical snapshot)."""

    campaign_events: tuple[CampaignEvent, ...]
    attempts: tuple[AttemptRow, ...]
    running_attempt_ids: frozenset[str]
    receipts: tuple[ReceiptRow, ...]
    holdout_receipt_count: int
    holdout_event_count: int
    query_sha256: str

    def campaign_ids(self) -> tuple[str, ...]:
        """The registered campaign ids, in numeric order."""
        ids = {event.campaign_id for event in self.campaign_events}
        return tuple(sorted(ids, key=_campaign_number))

    def attempts_for(self, campaign_id: str) -> tuple[AttemptRow, ...]:
        return tuple(row for row in self.attempts if row.campaign_id == campaign_id)

    def receipt_for(self, campaign_id: str) -> ReceiptRow | None:
        for receipt in self.receipts:
            if receipt.campaign_id == campaign_id:
                return receipt
        return None

    def states_for(self, campaign_id: str) -> tuple[str, ...]:
        return tuple(
            event.to_state for event in self.campaign_events if event.campaign_id == campaign_id
        )


@dataclass(frozen=True, slots=True)
class GateCPins:
    """The certified numbers the record cites, read from the committed Gate C artifacts."""

    record_sha256: str
    manifest_sha256: str
    spec_sha256: str
    spec_status: str
    designs: tuple[tuple[str, str], ...]
    campaigns_reaching_primary_test: int
    certified_neighborhood_size: int
    certified_unique_evaluations_max: int
    content_assertions_passed: bool


@dataclass(frozen=True, slots=True)
class ExceptionRow:
    """One row of the [G p.34] exceptions register."""

    exception_id: str
    opened_on: str
    missing_evidence: str
    claim_prevented: str
    work_still_permitted: str
    fallback: str
    closure_condition: str
    gate_wp: str
    closed_on: str
    closure_evidence: str

    @property
    def is_open(self) -> bool:
        return not self.closed_on.strip()


def _campaign_number(campaign_id: str) -> int:
    return int(campaign_id.rsplit("-", 1)[1])


def _load_mapping(raw: bytes, *, where: str) -> Mapping[str, Any]:
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise Phase1RecordError(f"SCHEMA_ERROR: {where} is not valid JSON: {exc}") from None
    if not isinstance(parsed, dict):
        raise Phase1RecordError(f"SCHEMA_ERROR: {where} is not a JSON object")
    return {str(key): value for key, value in parsed.items()}


def _load_campaign_record(path: Path) -> CampaignRecord:
    campaign_id = path.parent.name
    if _CAMPAIGN_RE.fullmatch(campaign_id) is None:
        raise Phase1RecordError(
            f"SCHEMA_ERROR: {path} sits in a directory that is not a Phase-1 campaign id"
        )
    raw = path.read_bytes()
    mapping = _load_mapping(raw, where=str(path))
    if mapping.get("campaign_id") != campaign_id:
        raise Phase1RecordError(
            f"SCHEMA_ERROR: {path} records campaign_id {mapping.get('campaign_id')!r}, "
            f"not the directory's {campaign_id!r}"
        )
    digest = _sha256_bytes(raw)
    if record_sha256(mapping) != digest:
        raise Phase1RecordError(
            f"RECORD_NOT_CANONICAL: {path} is not the canonical JSON its sha256 describes"
        )
    relative = (Path("data") / RECORDS_SUBDIR / campaign_id / "record.json").as_posix()
    # The artifact cites the logical repository path, never the caller's absolute read root
    # (determinism across checkouts).
    return CampaignRecord(
        campaign_id=campaign_id,
        path=path,
        relative_path=relative,
        raw_bytes=raw,
        sha256=digest,
        mapping=mapping,
    )


def load_campaign_records(data_root: Path) -> tuple[CampaignRecord, ...]:
    """Read every ``P1-REAL-*/record.json`` under ``data_root``.

    Read-only and completeness-checked: an unrecognised campaign directory refuses.
    """
    phase1_root = data_root / RECORDS_SUBDIR
    if not phase1_root.is_dir():
        raise FileNotFoundError(f"the campaign records directory is missing: {phase1_root}")
    validated: list[Path] = []
    for path in phase1_root.glob("*/record.json"):
        if _CAMPAIGN_RE.fullmatch(path.parent.name) is None:
            raise Phase1RecordError(
                f"SCHEMA_ERROR: {path} sits in a directory that is not a Phase-1 campaign id"
            )
        validated.append(path)
    paths = sorted(validated, key=lambda p: _campaign_number(p.parent.name))
    records = tuple(_load_campaign_record(path) for path in paths)
    if not records:
        raise Phase1RecordError("SCHEMA_ERROR: no campaign record was found")
    ids = [record.campaign_id for record in records]
    if len(set(ids)) != len(ids):
        raise Phase1RecordError("SCHEMA_ERROR: two record files share a campaign id")
    return records


def open_registry_read_only(path: Path) -> sqlite3.Connection:
    """Open ``path`` read-only (``mode=ro`` + ``query_only``); a write through it fails."""
    if not path.is_file():
        raise FileNotFoundError(f"the registry is missing: {path}")
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _require_table(connection: sqlite3.Connection, name: str) -> None:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    if row is None:
        raise Phase1RecordError(f"REGISTRY_READ_FAILED: the registry has no {name!r} table")


def read_registry(path: Path) -> RegistrySnapshot:
    """Read the registry's campaign events, attempts, receipts and holdout counters."""
    connection = open_registry_read_only(path)
    try:
        for table in ("event", "trial_attempt", "campaign_receipt", "holdout_access_receipt"):
            _require_table(connection, table)
        events = tuple(
            CampaignEvent(
                campaign_id=str(row["entity_id"]),
                to_state=str(row["to_state"]),
                created_at_utc=str(row["created_at_utc"]),
                code_commit=str(row["code_commit"]),
            )
            for row in connection.execute(
                "SELECT entity_id, to_state, created_at_utc, code_commit FROM event "
                "WHERE entity_type = 'campaign' ORDER BY entity_id, created_at_utc, event_id"
            )
        )
        attempts = tuple(
            AttemptRow(
                attempt_id=str(row["attempt_id"]),
                campaign_id=str(row["campaign_id"]),
                canonical_hash=(
                    None if row["canonical_hash"] is None else str(row["canonical_hash"])
                ),
                outcome=str(row["outcome"]),
                evaluation_reused=int(row["evaluation_reused"]),
                reuses_evaluation_of=(
                    None
                    if row["reuses_evaluation_of"] is None
                    else str(row["reuses_evaluation_of"])
                ),
                return_vector=int(row["return_vector"]),
            )
            for row in connection.execute(
                "SELECT attempt_id, campaign_id, canonical_hash, outcome, evaluation_reused, "
                "reuses_evaluation_of, return_vector FROM trial_attempt ORDER BY attempt_id"
            )
        )
        running = frozenset(
            str(row["entity_id"])
            for row in connection.execute(
                "SELECT entity_id FROM event WHERE entity_type = 'attempt' "
                "AND to_state = 'running' ORDER BY entity_id"
            )
        )
        receipts = tuple(
            ReceiptRow(
                campaign_id=str(row["campaign_id"]),
                manifest_sha256=str(row["manifest_sha256"]),
                snapshot_ids=tuple(str(item) for item in json.loads(str(row["snapshot_ids_json"]))),
                release_ids=tuple(str(item) for item in json.loads(str(row["release_ids_json"]))),
                decision_table={
                    str(key): value
                    for key, value in json.loads(str(row["decision_table_json"])).items()
                },
            )
            for row in connection.execute(
                "SELECT campaign_id, snapshot_ids_json, release_ids_json, decision_table_json, "
                "manifest_sha256 FROM campaign_receipt ORDER BY campaign_id"
            )
        )
        for event in events:
            if _CAMPAIGN_RE.fullmatch(event.campaign_id) is None:
                raise Phase1RecordError(
                    f"SCHEMA_ERROR: the registry holds campaign {event.campaign_id!r}, which is "
                    "not a Phase-1 campaign id"
                )
        for row in attempts:
            if _CAMPAIGN_RE.fullmatch(row.campaign_id) is None:
                raise Phase1RecordError(
                    f"SCHEMA_ERROR: the registry attempt {row.attempt_id!r} names campaign "
                    f"{row.campaign_id!r}, which is not a Phase-1 campaign id"
                )
            _attempt_kind(row.attempt_id)
        holdout_receipts = int(
            connection.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0]
        )
        holdout_events = int(
            connection.execute(
                "SELECT count(*) FROM event WHERE entity_type = 'holdout_access'"
            ).fetchone()[0]
        )
    finally:
        connection.close()
    query_digest = _sha256(
        {
            "attempts": [
                {
                    "attempt_id": row.attempt_id,
                    "campaign_id": row.campaign_id,
                    "canonical_hash": row.canonical_hash,
                    "evaluation_reused": row.evaluation_reused,
                    "outcome": row.outcome,
                    "return_vector": row.return_vector,
                    "reuses_evaluation_of": row.reuses_evaluation_of,
                }
                for row in attempts
            ],
            "campaign_events": [
                {
                    "campaign_id": row.campaign_id,
                    "code_commit": row.code_commit,
                    "created_at_utc": row.created_at_utc,
                    "to_state": row.to_state,
                }
                for row in events
            ],
            "holdout_event_count": holdout_events,
            "holdout_receipt_count": holdout_receipts,
            "receipts": [
                {
                    "campaign_id": row.campaign_id,
                    "decision_table": dict(row.decision_table),
                    "manifest_sha256": row.manifest_sha256,
                    "release_ids": list(row.release_ids),
                    "snapshot_ids": list(row.snapshot_ids),
                }
                for row in receipts
            ],
            "running_attempt_ids": sorted(running),
        }
    )
    return RegistrySnapshot(
        campaign_events=events,
        attempts=attempts,
        running_attempt_ids=running,
        receipts=receipts,
        holdout_receipt_count=holdout_receipts,
        holdout_event_count=holdout_events,
        query_sha256=query_digest,
    )


def _load_frozen_spec(path: Path) -> SearchSpec:
    try:
        spec = load_search_spec(path)
    except OSError as exc:
        raise FileNotFoundError(f"the search spec is missing: {path}") from exc
    status = spec.value("metadata.status")
    if status != FROZEN_STATUS:
        raise Phase1RecordError(
            f"SPEC_NOT_FROZEN: the spec status is {status!r}; {FROZEN_STATUS} is required"
        )
    return spec


def _load_spec(path: Path) -> SearchSpec:
    return _load_frozen_spec(path)


def read_gate_c(record_path: Path, manifest_path: Path) -> GateCPins:
    """Read the committed Gate C record and manifest and verify their certified pins."""
    record_raw = record_path.read_bytes()
    manifest_raw = manifest_path.read_bytes()
    record = _load_mapping(record_raw, where=str(record_path))
    manifest = _load_mapping(manifest_raw, where=str(manifest_path))
    spec = record.get("spec")
    if not isinstance(spec, Mapping):
        raise Phase1RecordError("CERTIFIED_PIN_MISMATCH: the Gate C record has no spec block")
    spec_sha = spec.get("sha256")
    spec_status = spec.get("status")
    manifest_spec_sha = manifest.get("spec_sha256")
    manifest_spec_status = manifest.get("spec_status")
    if manifest_spec_sha != spec_sha:
        raise Phase1RecordError(
            "CERTIFIED_PIN_MISMATCH: the Gate C manifest's spec pin disagrees with the record's"
        )
    if manifest_spec_status != spec_status:
        raise Phase1RecordError(
            "CERTIFIED_PIN_MISMATCH: the Gate C manifest's spec status disagrees with the record's"
        )
    certification = record.get("certification")
    if not isinstance(certification, Mapping):
        raise Phase1RecordError("CERTIFIED_PIN_MISMATCH: no certification block")
    designs_raw = certification.get("designs")
    if not isinstance(designs_raw, list) or not designs_raw:
        raise Phase1RecordError("CERTIFIED_PIN_MISMATCH: no per-design bounds")
    designs: list[tuple[str, str]] = []
    for item in designs_raw:
        if not isinstance(item, Mapping):
            raise Phase1RecordError("CERTIFIED_PIN_MISMATCH: a design row is not a mapping")
        designs.append((str(item.get("design")), str(item.get("bound_upper_95"))))
    budget = record.get("certified_budget")
    if not isinstance(budget, Mapping):
        raise Phase1RecordError("CERTIFIED_PIN_MISMATCH: no certified_budget block")
    determinism = record.get("determinism")
    assertions_passed = isinstance(determinism, Mapping) and (
        determinism.get("content_assertions_passed") is True
    )
    if not assertions_passed:
        raise Phase1RecordError(
            "CERTIFIED_PIN_MISMATCH: the Gate C record's content assertions did not pass"
        )
    return GateCPins(
        record_sha256=_sha256_bytes(record_raw),
        manifest_sha256=_sha256_bytes(manifest_raw),
        spec_sha256=str(spec_sha),
        spec_status=str(spec_status),
        designs=tuple(designs),
        campaigns_reaching_primary_test=int(record.get("campaigns_reaching_primary_test", -1)),
        certified_neighborhood_size=int(budget.get("neighborhood_size", -1)),
        certified_unique_evaluations_max=int(budget.get("unique_evaluations_max", -1)),
        content_assertions_passed=assertions_passed,
    )


def read_exceptions(path: Path) -> tuple[ExceptionRow, ...]:
    """Parse the [G p.34] exceptions register's Markdown table rows."""
    if not path.is_file():
        raise FileNotFoundError(f"the exceptions register is missing: {path}")
    rows: list[ExceptionRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if _EXCEPTION_RE.match(line) is None:
            continue
        fields = [field.strip() for field in line.strip().split("|")[1:-1]]
        if len(fields) > _EXCEPTION_FIELDS or len(fields) < _EXCEPTION_FIELDS - 1:
            raise Phase1RecordError(
                f"SCHEMA_ERROR: exception row {line[:24]!r} has {len(fields)} fields; "
                f"the register's table has {_EXCEPTION_FIELDS}"
            )
        fields.extend([""] * (_EXCEPTION_FIELDS - len(fields)))
        (
            exception_id,
            opened_on,
            missing_evidence,
            claim_prevented,
            work_still_permitted,
            fallback,
            closure_condition,
            gate_wp,
            closed_on,
            closure_evidence,
        ) = fields
        rows.append(
            ExceptionRow(
                exception_id=exception_id,
                opened_on=opened_on,
                missing_evidence=missing_evidence,
                claim_prevented=claim_prevented,
                work_still_permitted=work_still_permitted,
                fallback=fallback,
                closure_condition=closure_condition,
                gate_wp=gate_wp,
                closed_on=closed_on,
                closure_evidence=closure_evidence,
            )
        )
    if not rows:
        raise Phase1RecordError("SCHEMA_ERROR: the exceptions register has no rows")
    return tuple(rows)


# --------------------------------------------------------------------------- derivations


def _attempt_kind(attempt_id: str) -> str:
    if _ATTEMPT_RE.fullmatch(attempt_id) is None:
        raise Phase1RecordError(f"ATTEMPT_ID_UNRECOGNISED: {attempt_id!r}")
    return "neighborhood_slot" if "-N" in attempt_id else "proposal"


def _stage(record: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    stages = record.get("stages")
    if isinstance(stages, list):
        for stage in stages:
            if isinstance(stage, Mapping) and stage.get("name") == name:
                return stage
    return {}


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, str):
        try:
            return Decimal(value)
        except ArithmeticError:
            return None
    return None


def _sum_decimal(records: Sequence[Mapping[str, Any]], key: str) -> tuple[Decimal, int]:
    total = Decimal(0)
    contributing = 0
    for record in records:
        runtime = record.get("runtime_cost")
        if not isinstance(runtime, Mapping):
            continue
        value = _decimal(runtime.get(key))
        if value is not None:
            total += value
            contributing += 1
    return total, contributing


def _render_decimal(value: Decimal) -> str:
    return format(value, "f")


@dataclass(frozen=True, slots=True)
class DataVersionGroup:
    """One pinned panel version: a klines manifest and the world its records walked."""

    label: str
    klines_manifest: str
    world_hash: str | None
    decision_days: str | None
    instruments_eligible: str | None
    instruments_ranked: str | None
    campaigns: tuple[str, ...]
    panel_world_digests: tuple[str, ...]


def _values(record: Mapping[str, Any]) -> Mapping[str, Any]:
    generator = record.get("generator_parameters")
    if not isinstance(generator, Mapping):
        return {}
    values = generator.get("values")
    return values if isinstance(values, Mapping) else {}


def _world_hash(record: Mapping[str, Any]) -> str | None:
    generator = record.get("generator_parameters")
    if not isinstance(generator, Mapping):
        return None
    value = generator.get("tables_hash")
    return None if value is None else str(value)


def _panel_world_digest(record: Mapping[str, Any]) -> str | None:
    cache = record.get("cache")
    if not isinstance(cache, Mapping):
        return None
    value = cache.get("world_digest")
    return None if value is None else str(value)


def _data_version_groups(records: Sequence[CampaignRecord]) -> tuple[DataVersionGroup, ...]:
    grouped: dict[str, list[CampaignRecord]] = {}
    for record in records:
        values = _values(record.mapping)
        klines = values.get("source_klines_manifest")
        if not isinstance(klines, str) or not klines:
            raise Phase1RecordError(
                f"SCHEMA_ERROR: {record.campaign_id} records no source_klines_manifest"
            )
        grouped.setdefault(klines, []).append(record)
    ordered = sorted(grouped.items(), key=lambda kv: _campaign_number(kv[1][0].campaign_id))
    groups: list[DataVersionGroup] = []
    for index, (klines, members) in enumerate(ordered, start=1):
        world_hashes = {_world_hash(member.mapping) for member in members}
        shapes = {
            (
                str(_values(member.mapping).get("decision_days")),
                str(_values(member.mapping).get("instruments_eligible")),
                str(_values(member.mapping).get("instruments_ranked")),
            )
            for member in members
        }
        if len(world_hashes) != 1 or len(shapes) != 1:
            raise Phase1RecordError(
                f"ACCOUNTING_MISMATCH: the records in data version {index} disagree on the world"
            )
        world_hash = next(iter(world_hashes))
        decision_days, eligible, ranked = next(iter(shapes))
        digests = tuple(
            sorted(
                {
                    digest
                    for member in members
                    if (digest := _panel_world_digest(member.mapping)) is not None
                }
            )
        )
        groups.append(
            DataVersionGroup(
                label=f"data_version_{index}",
                klines_manifest=klines,
                world_hash=world_hash,
                decision_days=None if decision_days == "None" else decision_days,
                instruments_eligible=None if eligible == "None" else eligible,
                instruments_ranked=None if ranked == "None" else ranked,
                campaigns=tuple(member.campaign_id for member in members),
                panel_world_digests=digests,
            )
        )
    return tuple(groups)


def _is_running(row: AttemptRow, registry: RegistrySnapshot) -> bool:
    return row.attempt_id in registry.running_attempt_ids and row.canonical_hash is not None


def _attempt_accounting(
    records: Sequence[CampaignRecord], registry: RegistrySnapshot, spec: SearchSpec
) -> dict[str, Any]:
    """The PD36 accounting block (mechanical, with stated definitions)."""
    proposals = [row for row in registry.attempts if _attempt_kind(row.attempt_id) == "proposal"]
    slots = [
        row for row in registry.attempts if _attempt_kind(row.attempt_id) == "neighborhood_slot"
    ]
    running_proposals = [row for row in proposals if _is_running(row, registry)]
    running_slots = [row for row in slots if _is_running(row, registry)]
    proposal_hashes = {row.canonical_hash for row in running_proposals if row.canonical_hash}
    slot_hashes = {row.canonical_hash for row in running_slots if row.canonical_hash}
    groups = _data_version_groups(records)
    final_group = set(groups[-1].campaigns)
    final_proposal_hashes = {
        row.canonical_hash
        for row in running_proposals
        if row.campaign_id in final_group and row.canonical_hash
    }
    final_slot_hashes = {
        row.canonical_hash
        for row in running_slots
        if row.campaign_id in final_group and row.canonical_hash
    }
    pre_proposal_hashes = {
        row.canonical_hash
        for row in running_proposals
        if row.campaign_id not in final_group and row.canonical_hash
    }
    reuse_rows = [row for row in proposals if row.evaluation_reused == 1]
    if any(row.evaluation_reused == 1 for row in slots):
        raise Phase1RecordError("ACCOUNTING_MISMATCH: a neighborhood slot is marked reused")
    record_reuse = sum(
        int((record.mapping.get("reuse") or {}).get("evaluations_reused", 0))
        for record in records
        if isinstance(record.mapping.get("reuse"), Mapping)
    )
    if len(reuse_rows) != record_reuse:
        raise Phase1RecordError(
            f"ACCOUNTING_MISMATCH: the registry holds {len(reuse_rows)} reuse rows and the "
            f"records state {record_reuse}"
        )
    proposal_attempt_rows = sum(
        _int_or_none((record.mapping.get("budget") or {}).get("hypothesis_proposals")) or 0
        for record in records
        if isinstance(record.mapping.get("budget"), Mapping)
    )
    if proposal_attempt_rows != len(proposals):
        raise Phase1RecordError(
            f"ACCOUNTING_MISMATCH: the registry holds {len(proposals)} proposal rows and the "
            f"records state {proposal_attempt_rows}"
        )
    per_campaign: list[dict[str, Any]] = []
    for record in records:
        rows = registry.attempts_for(record.campaign_id)
        campaign_proposals = [row for row in rows if _attempt_kind(row.attempt_id) == "proposal"]
        campaign_slots = [
            row for row in rows if _attempt_kind(row.attempt_id) == "neighborhood_slot"
        ]
        budget = record.mapping.get("budget")
        used = (
            _int_or_none(budget.get("unique_evaluations_used"))
            if isinstance(budget, Mapping)
            else None
        )
        per_campaign.append(
            {
                "campaign_id": record.campaign_id,
                "attempt_rows": len(rows),
                "proposal_attempts": len(campaign_proposals),
                "neighborhood_slots": len(campaign_slots),
                "running_proposals": sum(
                    1 for row in campaign_proposals if _is_running(row, registry)
                ),
                "running_slots": sum(1 for row in campaign_slots if _is_running(row, registry)),
                "distinct_evaluated_proposals": len(
                    {
                        row.canonical_hash
                        for row in campaign_proposals
                        if _is_running(row, registry) and row.canonical_hash
                    }
                ),
                "distinct_evaluated_slots": len(
                    {
                        row.canonical_hash
                        for row in campaign_slots
                        if _is_running(row, registry) and row.canonical_hash
                    }
                ),
                "reuse_hits": sum(1 for row in campaign_proposals if row.evaluation_reused == 1),
                "record_unique_evaluations_used": used,
                "record_unique_evaluations_used_reason": (
                    None if used is not None else "the record states no budget block"
                ),
            }
        )
    budget_sums: dict[str, int] = {}
    for key in (
        "hypothesis_proposals",
        "hypothesis_proposals_admitted",
        "hypothesis_proposals_drawn",
        "hypothesis_proposals_refused_by_ceiling",
        "unique_evaluations_used",
    ):
        budget_sums[key] = sum(
            _int_or_none((record.mapping.get("budget") or {}).get(key)) or 0
            for record in records
            if isinstance(record.mapping.get("budget"), Mapping)
        )
    max_used_campaign = "P1-REAL-0000"
    max_used_value = 0
    max_unique_max = 0
    max_hypotheses_max = 0
    for record in records:
        budget = record.mapping.get("budget")
        if not isinstance(budget, Mapping):
            continue
        used = _int_or_none(budget.get("unique_evaluations_used")) or 0
        if used > max_used_value:
            max_used_value = used
            max_used_campaign = record.campaign_id
        max_unique_max = max(
            max_unique_max, _int_or_none(budget.get("unique_evaluations_max")) or 0
        )
        max_hypotheses_max = max(
            max_hypotheses_max, _int_or_none(budget.get("hypothesis_proposals_max")) or 0
        )
    dedup_sum = 0
    dedup_records = 0
    for record in records:
        if record.campaign_id not in final_group:
            continue
        value = _int_or_none(_stage(record.mapping, "dedup").get("distinct_specifications"))
        if value is not None:
            dedup_sum += value
            dedup_records += 1
    accounting: dict[str, Any] = {
        "pd36_source": (
            "the registry's own predicate: distinct canonical_hash over attempts that recorded a "
            "'running' transition and have a non-null hash (src/aiquant/registry/trials.py "
            "counts().unique_evaluated_specifications), applied across the chain"
        ),
        "registered_campaigns": len(registry.campaign_ids()),
        "records_present": len(records),
        "campaigns_without_record": len(registry.campaign_ids()) - len(records),
        "attempts": {
            "total": len(registry.attempts),
            "proposals": len(proposals),
            "neighborhood_slots": len(slots),
            "outcome_counts": dict(
                sorted(Counter(row.outcome for row in registry.attempts).items())
            ),
            "proposal_outcome_counts": dict(
                sorted(Counter(row.outcome for row in proposals).items())
            ),
            "neighborhood_outcome_counts": dict(
                sorted(Counter(row.outcome for row in slots).items())
            ),
            "running_rows": len(running_proposals) + len(running_slots),
            "running_proposals": len(running_proposals),
            "running_slots": len(running_slots),
            "rows_with_null_canonical_hash": sum(
                1 for row in registry.attempts if row.canonical_hash is None
            ),
        },
        "unique_evaluated_specifications": {
            "proposals": len(proposal_hashes),
            "neighborhood_slots": len(slot_hashes),
            "union": len(proposal_hashes | slot_hashes),
            "overlap": len(proposal_hashes & slot_hashes),
            "complete_tape_group": groups[-1].label,
            "proposals_complete_tape": len(final_proposal_hashes),
            "neighborhood_slots_complete_tape": len(final_slot_hashes),
            "union_complete_tape": len(final_proposal_hashes | final_slot_hashes),
            "proposals_before_complete_tape": len(pre_proposal_hashes),
            "per_campaign": per_campaign,
        },
        "campaign_draws": {
            "registry_proposal_attempt_rows": len(proposals),
            "registry_neighborhood_slot_rows": len(slots),
            "record_budget_sums": budget_sums,
            "records_contributing_budget": sum(
                1 for record in records if isinstance(record.mapping.get("budget"), Mapping)
            ),
        },
        "reuse_hits": {
            "registry_rows": len(reuse_rows),
            "record_sum": record_reuse,
            "per_campaign": [
                {
                    "campaign_id": entry["campaign_id"],
                    "reuse_hits": entry["reuse_hits"],
                }
                for entry in per_campaign
            ],
            "definition": (
                "trial_attempt rows with evaluation_reused = 1 (outcome 'duplicate'); each names "
                "its reuses_evaluation_of prior attempt and consumed no evaluation"
            ),
        },
        "ceiling_arithmetic": {
            "spec_ceilings": {
                "search.hypotheses_max": int(spec.value("search.hypotheses_max")),
                "search.unique_evaluations_max": int(spec.value("search.unique_evaluations_max")),
                "search.expression_depth_max": int(spec.value("search.expression_depth_max")),
                "search.tunable_parameters_max": int(spec.value("search.tunable_parameters_max")),
                "source": "specs/search_spec.yaml (PD56/D146 ruling (1): the pilot maxima)",
            },
            "recorded_campaigns": len(records),
            "campaigns_without_budget_block": [
                campaign_id
                for campaign_id in registry.campaign_ids()
                if campaign_id not in {record.campaign_id for record in records}
            ],
            "campaigns_without_budget_block_reason": (
                "these campaigns have no record and no budget block; their ceiling usage is "
                "unknown, not zero"
            ),
            "unique_evaluations_max_per_campaign": max_unique_max,
            "unique_evaluations_ceiling_over_recorded_campaigns": max_unique_max * len(records),
            "unique_evaluations_used_sum": budget_sums["unique_evaluations_used"],
            "unique_evaluations_used_max_per_campaign": {
                "campaign_id": max_used_campaign,
                "value": max_used_value,
            },
            "hypothesis_proposals_max_per_campaign": max_hypotheses_max,
            "hypothesis_proposals_ceiling_over_recorded_campaigns": max_hypotheses_max
            * len(records),
            "hypothesis_proposals_drawn_sum": budget_sums["hypothesis_proposals_drawn"],
            "hypothesis_proposals_admitted_sum": budget_sums["hypothesis_proposals_admitted"],
            "hypothesis_proposals_refused_by_ceiling_sum": budget_sums[
                "hypothesis_proposals_refused_by_ceiling"
            ],
            "note": (
                "the per-campaign maxima are the frozen pilot ceilings (PD56); the sums are plain "
                "arithmetic over the records' own budget blocks"
            ),
        },
        "controller_headline": {
            "value": "≈41",
            "source": "docs/status.md section 7 (the pre-registered exhaustion entry)",
            "meaning": (
                "the running journal approximation of new distinct proposal specifications "
                "evaluated on the complete tape"
            ),
            "reconciliation": {
                "registry_distinct_evaluated_proposals_whole_chain": len(proposal_hashes),
                "registry_distinct_evaluated_proposals_complete_tape": len(final_proposal_hashes),
                "sum_per_campaign_dedup_distinct_specifications_complete_tape": dedup_sum,
                "records_contributing": dedup_records,
                "explanation": (
                    "the journal's approximately-41 is a rounded running tally of per-campaign "
                    "new distinct proposal specifications; the exact registry predicate counts "
                    "distinct canonical hashes that ran, and a specification re-evaluated after "
                    "a data-version change is a distinct evaluation at new inputs. The three "
                    "numbers state the three counting bases; none is a target."
                ),
            },
        },
    }
    return accounting


def _chain_row(
    record: CampaignRecord,
    registry: RegistrySnapshot,
    version_labels: Mapping[str, str],
) -> dict[str, Any]:
    mapping = record.mapping
    has_rounds = "rounds" in mapping
    has_reuse = "reuse" in mapping
    has_runtime = isinstance(mapping.get("runtime_cost"), Mapping)
    evidence = mapping.get("primary_test_evidence")
    primary = _stage(mapping, "primary_test")
    reaching = _int_or_none(primary.get("reaching"))
    if "primary_test_evidence" in mapping:
        evidence_reason: str | None = None
    elif reaching is not None and reaching > 0:
        evidence_reason = (
            "the record predates the primary_test_evidence field (D167); its p-values existed "
            "only in memory and are not recorded"
        )
    else:
        evidence_reason = "no candidate reached the primary test"
    receipt = registry.receipt_for(record.campaign_id)
    if receipt is None:
        receipt_block: Mapping[str, Any] | None = None
        receipt_reason = RECEIPT_ABSENT_REASONS.get(
            record.campaign_id, "no campaign_receipt row was recorded for this campaign"
        )
    else:
        receipt_block = {
            "manifest_sha256": receipt.manifest_sha256,
            "klines_manifest": receipt.klines_manifest(),
            "world_hash": receipt.decision_table.get("world_hash"),
            "decisions": receipt.decision_table.get("decisions"),
            "instruments_eligible": receipt.decision_table.get("instruments_eligible"),
            "instruments_ranked": receipt.decision_table.get("instruments_ranked"),
        }
        receipt_reason = None
    return {
        "campaign_id": record.campaign_id,
        "record_path": record.relative_path,
        "record_sha256": record.sha256,
        "code_commit": mapping.get("code_commit"),
        "design": mapping.get("design"),
        "design_role": mapping.get("design_role"),
        "world": mapping.get("world"),
        "scale": mapping.get("scale"),
        "spec_sha256": mapping.get("spec_sha256"),
        "proposer_policy_version": mapping.get("proposer_policy_version"),
        "critic_version": mapping.get("critic_version"),
        "budget": mapping.get("budget"),
        "rounds": mapping.get("rounds") if has_rounds else None,
        "rounds_reason": (
            None if has_rounds else "the record predates the rounds block (0003-0006 shape)"
        ),
        "stages": mapping.get("stages", []),
        "promotion": mapping.get("promotion"),
        "reuse": mapping.get("reuse") if has_reuse else None,
        "reuse_reason": (
            None if has_reuse else "the record predates the cross-campaign reuse block"
        ),
        "primary_test_evidence": evidence if "primary_test_evidence" in mapping else None,
        "primary_test_evidence_reason": evidence_reason,
        "runtime_cost": mapping.get("runtime_cost") if has_runtime else None,
        "runtime_cost_reason": (
            None
            if has_runtime
            else (
                "the record predates the runtime_cost block; its campaign/evaluation/model terms "
                "are unknown, not zero"
            )
        ),
        "receipt": receipt_block,
        "receipt_reason": receipt_reason,
        "data_version": version_labels.get(record.campaign_id, "unknown"),
    }


def _missing_campaign_row(campaign_id: str, registry: RegistrySnapshot) -> dict[str, Any]:
    declared = CAMPAIGNS_WITHOUT_RECORD.get(campaign_id)
    if declared is None:
        raise Phase1RecordError(
            f"UNEXPLAINED_MISSING_RECORD: {campaign_id} is registered and has no record, and no "
            "reason is declared"
        )
    receipt = registry.receipt_for(campaign_id)
    return {
        "campaign_id": campaign_id,
        "record": None,
        "reason": declared["reason"],
        "source": declared["source"],
        "registry": {
            "registration_states": list(registry.states_for(campaign_id)),
            "attempt_rows": len(registry.attempts_for(campaign_id)),
            "receipt_manifest_sha256": None if receipt is None else receipt.manifest_sha256,
        },
    }


def _primary_evidence_block(
    records: Sequence[CampaignRecord],
) -> tuple[dict[str, Any], tuple[str, ...]]:
    rows: list[dict[str, Any]] = []
    arrivals: list[dict[str, Any]] = []
    failures: list[str] = []
    total_arrivals = 0
    for record in records:
        mapping = record.mapping
        primary = _stage(mapping, "primary_test")
        reaching = _int_or_none(primary.get("reaching"))
        evidence = mapping.get("primary_test_evidence")
        evidence_rows = evidence if isinstance(evidence, list) else []
        if reaching is None:
            failures.append(f"A2: {record.campaign_id} has no primary_test.reaching value")
            reaching = 0
        total_arrivals += reaching
        if evidence_rows and len(evidence_rows) != reaching:
            failures.append(
                f"A2: {record.campaign_id} reached {reaching} and records "
                f"{len(evidence_rows)} evidence rows"
            )
        for item in evidence_rows:
            if not isinstance(item, Mapping):
                failures.append(f"A2: {record.campaign_id} has a non-mapping evidence row")
                continue
            row = {"campaign_id": record.campaign_id}
            row.update({str(key): value for key, value in item.items()})
            rows.append(row)
        arrivals.append(
            {
                "campaign_id": record.campaign_id,
                "reaching": reaching,
                "family_size_m": primary.get("family_size_m"),
                "evidence_rows": len(evidence_rows),
                "evidence_missing_reason": (
                    None
                    if evidence_rows or reaching == 0
                    else (
                        "the record predates the primary_test_evidence field (D167); "
                        "the three p-values existed only in memory"
                    )
                ),
            }
        )
    p_values = sorted({str(row.get("p_value")) for row in rows if row.get("p_value") is not None})
    holm_values = sorted(
        {str(row.get("holm_adjusted_p")) for row in rows if row.get("holm_adjusted_p") is not None}
    )
    decisions = sorted(
        {str(row.get("decision")) for row in rows if row.get("decision") is not None}
    )
    m_values = sorted(
        {int(row["family_size_m"]) for row in rows if isinstance(row.get("family_size_m"), int)}
    )
    missing_campaigns = [
        {
            "campaign_id": entry["campaign_id"],
            "count": entry["reaching"],
            "reason": entry["evidence_missing_reason"],
        }
        for entry in arrivals
        if entry["evidence_rows"] == 0 and entry["reaching"] > 0
    ]
    block: dict[str, Any] = {
        "source": ("each record's primary_test_evidence (D167) plus stages.primary_test.reaching"),
        "rows": rows,
        "recorded_rows": len(rows),
        "campaigns_with_recorded_rows": sorted({str(row["campaign_id"]) for row in rows}),
        "arrivals": arrivals,
        "arrival_total": total_arrivals,
        "arrivals_without_p_values": missing_campaigns,
        "p_value_set": p_values,
        "holm_adjusted_p_value_set": holm_values,
        "decisions": decisions,
        "family_size_m_values": m_values,
        "family_size_m_range": (None if not m_values else [min(m_values), max(m_values)]),
        "arrival_arithmetic": (
            f"{len(rows)} recorded evidence rows + "
            f"{sum(entry['count'] for entry in missing_campaigns)} arrivals whose p-values "
            f"predate the field = {total_arrivals}"
        ),
    }
    return block, tuple(failures)


def _runtime_block(records: Sequence[CampaignRecord]) -> dict[str, Any]:
    mappings = [record.mapping for record in records]
    with_block = [
        record.campaign_id
        for record in records
        if isinstance(record.mapping.get("runtime_cost"), Mapping)
    ]
    without_block = [
        record.campaign_id for record in records if record.campaign_id not in with_block
    ]
    campaign_seconds, campaign_n = _sum_decimal(mappings, "campaign_seconds")
    evaluation_seconds, evaluation_n = _sum_decimal(mappings, "evaluation_seconds")
    panel_seconds, panel_n = _sum_decimal(mappings, "panel_seconds")
    model_cost, model_n = _sum_decimal(mappings, "model_cost_per_campaign")
    upper_total = Decimal(0)
    upper_n = 0
    proposer = Counter[str]()
    critic = Counter[str]()
    failed_numerator = 0
    failed_denominator = 0
    for mapping in mappings:
        runtime = mapping.get("runtime_cost")
        if not isinstance(runtime, Mapping):
            continue
        bounds = runtime.get("usd_upper_bounds")
        if isinstance(bounds, Mapping):
            value = _decimal(bounds.get("total"))
            if value is not None:
                upper_total += value
                upper_n += 1
        calls = runtime.get("model_calls")
        if isinstance(calls, Mapping):
            for role, counter in (("proposer", proposer), ("critic", critic)):
                block = calls.get(role)
                if not isinstance(block, Mapping):
                    continue
                for key in (
                    "calls",
                    "completion_tokens",
                    "prompt_bytes",
                    "prompt_tokens",
                    "reattempts",
                    "refused_calls",
                ):
                    count = _int_or_none(block.get(key))
                    if count is not None:
                        counter[key] += count
                measured = _decimal(block.get("usd_measured"))
                if measured is not None:
                    counter["usd_measured_micros"] += int(measured * 1_000_000)
        rate = runtime.get("failed_job_rate")
        if isinstance(rate, str) and "/" in rate:
            numerator, _, denominator = rate.partition("/")
            if numerator.isdigit() and denominator.isdigit():
                failed_numerator += int(numerator)
                failed_denominator += int(denominator)
    return {
        "source": "each record's runtime_cost block (measured; exact decimal strings)",
        "records_with_measured_block": with_block,
        "records_without_measured_block": {
            "campaign_ids": without_block,
            "reason": (
                "the record predates the runtime_cost block; these campaigns' runtime and model "
                "cost are unknown, not zero"
            ),
        },
        "terms": {
            "campaign_seconds": {
                "sum": _render_decimal(campaign_seconds),
                "unit": "seconds",
                "records_contributing": campaign_n,
                "derivation": "sum of record.runtime_cost.campaign_seconds",
            },
            "evaluation_seconds": {
                "sum": _render_decimal(evaluation_seconds),
                "unit": "seconds",
                "records_contributing": evaluation_n,
                "derivation": "sum of record.runtime_cost.evaluation_seconds",
            },
            "panel_seconds": {
                "sum": _render_decimal(panel_seconds),
                "unit": "seconds",
                "records_contributing": panel_n,
                "derivation": "sum of record.runtime_cost.panel_seconds",
            },
            "model_cost_usd": {
                "sum": _render_decimal(model_cost),
                "unit": "USD",
                "records_contributing": model_n,
                "derivation": "sum of record.runtime_cost.model_cost_per_campaign",
            },
            "usd_upper_bound_total": {
                "sum": _render_decimal(upper_total),
                "unit": "USD",
                "records_contributing": upper_n,
                "derivation": "sum of record.runtime_cost.usd_upper_bounds.total",
            },
            "model_calls": {
                "proposer": {
                    "calls": proposer["calls"],
                    "completion_tokens": proposer["completion_tokens"],
                    "prompt_bytes": proposer["prompt_bytes"],
                    "prompt_tokens": proposer["prompt_tokens"],
                    "reattempts": proposer["reattempts"],
                    "refused_calls": proposer["refused_calls"],
                    "usd_measured": format(
                        Decimal(proposer["usd_measured_micros"]) / 1_000_000, "f"
                    ),
                },
                "critic": {
                    "calls": critic["calls"],
                    "completion_tokens": critic["completion_tokens"],
                    "prompt_bytes": critic["prompt_bytes"],
                    "prompt_tokens": critic["prompt_tokens"],
                    "reattempts": critic["reattempts"],
                    "refused_calls": critic["refused_calls"],
                    "usd_measured": format(Decimal(critic["usd_measured_micros"]) / 1_000_000, "f"),
                },
            },
            "failed_job_rate": {
                "aggregate": (
                    f"{failed_numerator}/{failed_denominator}" if failed_denominator else None
                ),
                "derivation": (
                    "sum of the recorded fraction numerators over the sum of their denominators"
                ),
                "reason": (
                    None if failed_denominator else "no record carries a failed_job_rate fraction"
                ),
            },
        },
        "rates_not_summed": [
            "seconds_per_evaluation",
            "failed_job_rate per campaign (the aggregate fraction above is stated separately)",
        ],
        "unknown_terms": {
            "host_cost": {
                "value": None,
                "reason": "this_campaign_path_does_not_measure_this_term",
                "records": len(with_block),
            },
            "memory_peak_mib": {
                "value": None,
                "reason": "this_campaign_path_does_not_measure_this_term",
                "records": len(with_block),
            },
            "failed_job_rate": {
                "value": None,
                "reason": "no_evaluation_ran_so_there_is_no_per_evaluation_second",
                "records": 1,
            },
            "seconds_per_evaluation": {
                "value": None,
                "reason": "no_evaluation_ran_so_there_is_no_per_evaluation_second",
                "records": 1,
            },
        },
        "note": "a missing term is stated as unknown; it is never zero",
    }


def _data_version_block(
    records: Sequence[CampaignRecord],
    registry: RegistrySnapshot,
) -> dict[str, Any]:
    groups = _data_version_groups(records)
    group_payloads: list[dict[str, Any]] = []
    for group in groups:
        group_campaigns = set(group.campaigns)
        group_receipts = [
            receipt for receipt in registry.receipts if receipt.campaign_id in group_campaigns
        ]
        receipt_shas = sorted({receipt.manifest_sha256 for receipt in group_receipts})
        release_sets = sorted({tuple(receipt.release_ids) for receipt in group_receipts})
        if len(release_sets) > 1:
            raise Phase1RecordError(
                f"ACCOUNTING_MISMATCH: {group.label}'s receipts disagree on the release ids"
            )
        receipt_klines = sorted(
            {
                klines
                for receipt in group_receipts
                if (klines := receipt.klines_manifest()) is not None
            }
        )
        if any(klines != group.klines_manifest for klines in receipt_klines):
            raise Phase1RecordError(
                f"ACCOUNTING_MISMATCH: {group.label}'s receipt klines pins disagree with the "
                "records'"
            )
        receipt_world_hashes = sorted(
            {
                str(receipt.decision_table.get("world_hash"))
                for receipt in group_receipts
                if receipt.decision_table.get("world_hash") is not None
            }
        )
        if any(world_hash != group.world_hash for world_hash in receipt_world_hashes):
            raise Phase1RecordError(
                f"ACCOUNTING_MISMATCH: {group.label}'s receipt world hashes disagree with the "
                "records'"
            )
        group_payloads.append(
            {
                "label": group.label,
                "klines_manifest": group.klines_manifest,
                "world_hash": group.world_hash,
                "panel_world_digests": list(group.panel_world_digests),
                "decision_days": group.decision_days,
                "instruments_eligible": group.instruments_eligible,
                "instruments_ranked": group.instruments_ranked,
                "campaigns": list(group.campaigns),
                "receipt_manifest_sha256s": receipt_shas,
                "receipt_klines_manifests": receipt_klines,
                "receipt_world_hashes": receipt_world_hashes,
                "release_ids": list(release_sets[0]) if release_sets else None,
            }
        )
    funding = sorted(
        {
            str(_values(record.mapping).get("source_funding_manifest"))
            for record in records
            if _values(record.mapping).get("source_funding_manifest") is not None
        }
    )
    mark = sorted(
        {
            str(_values(record.mapping).get("source_mark_manifest"))
            for record in records
            if _values(record.mapping).get("source_mark_manifest") is not None
        }
    )
    membership = sorted(
        {
            str(_values(record.mapping).get("source_membership_log"))
            for record in records
            if _values(record.mapping).get("source_membership_log") is not None
        }
    )
    receipts_absent = sorted(
        campaign_id
        for campaign_id in registry.campaign_ids()
        if registry.receipt_for(campaign_id) is None
    )
    records_without_receipt = [
        {
            "campaign_id": campaign_id,
            "reason": RECEIPT_ABSENT_REASONS.get(
                campaign_id, "no campaign_receipt row was recorded for this campaign"
            ),
        }
        for campaign_id in receipts_absent
    ]
    receipt_only = [
        {
            "campaign_id": receipt.campaign_id,
            "klines_manifest": receipt.klines_manifest(),
            "manifest_sha256": receipt.manifest_sha256,
        }
        for receipt in registry.receipts
        if receipt.campaign_id not in {record.campaign_id for record in records}
    ]
    transition_between: list[str] = []
    if len(groups) >= 2:
        last_of_first = groups[0].campaigns[-1]
        first_of_second = groups[1].campaigns[0]
        transition_between = [last_of_first, first_of_second]
    return {
        "source": (
            "each record's generator_parameters.values and cache.world_digest plus each "
            "campaign_receipt's snapshot_ids/decision_table"
        ),
        "groups": group_payloads,
        "other_pins": {
            "funding_manifest": funding,
            "mark_manifest": mark,
            "membership_log": membership,
            "search_spec_sha256": sorted(
                {str(record.mapping.get("spec_sha256")) for record in records}
            ),
        },
        "transition": {
            "between": transition_between,
            "note": (
                "the records pin two panel versions; the later one is the complete tape "
                "(D160's daily-entry union). Both are recorded; they are never merged or "
                "silently collapsed."
            ),
        },
        "receipts": {
            "present": len(registry.receipts),
            "absent": records_without_receipt,
            "receipts_without_record": receipt_only,
        },
    }


def _bound_scope_block(
    gate_c: GateCPins,
    records: Sequence[CampaignRecord],
    groups: Sequence[DataVersionGroup],
) -> dict[str, Any]:
    final = groups[-1]
    record_0021 = next(
        (record.mapping for record in records if record.campaign_id == "P1-REAL-0021"), None
    )
    return_days = None
    if record_0021 is not None:
        baseline = record_0021.get("baseline")
        if isinstance(baseline, Mapping):
            grid = baseline.get("grid")
            if isinstance(grid, Mapping):
                return_days = grid.get("campaign_return_days")
    bounds = sorted({bound for _, bound in gate_c.designs})
    return {
        "finding": (
            "the certified one-sided 95% bound does not transfer to Phase 1's operating depth; "
            "it is conditional on zero cost-screen survivors and a two-decision-day tape"
        ),
        "certified_bound": {
            "per_design_upper_95": bounds,
            "designs": [
                {"design": design, "bound_upper_95": bound} for design, bound in gate_c.designs
            ],
            "campaigns_per_design": 100,
            "campaigns_reaching_primary_test": gate_c.campaigns_reaching_primary_test,
            "certified_neighborhood_size": gate_c.certified_neighborhood_size,
            "certified_unique_evaluations_max": gate_c.certified_unique_evaluations_max,
            "source": "reports/gate_c/gate_c.json certification / certified_budget",
        },
        "conditions_not_held_at_phase_1": [
            {
                "condition": "zero cost-screen survivors on the four certification designs",
                "evidence": (
                    f"campaigns_reaching_primary_test = {gate_c.campaigns_reaching_primary_test}; "
                    f"certified neighborhood_size = {gate_c.certified_neighborhood_size}"
                ),
            },
            {
                "condition": "a two-decision-day, four-instrument tape",
                "evidence": (
                    "D168: the certified worlds were 4 instruments x 9 tape days with 2 decision "
                    "days; Phase 1's W-RD carries "
                    f"{final.decision_days} decision days and {return_days} return days over "
                    f"{final.instruments_eligible} eligible instruments"
                ),
            },
        ],
        "phase_1_operating_point": {
            "decision_days": final.decision_days,
            "return_days": return_days,
            "instruments_eligible": final.instruments_eligible,
            "instruments_ranked": final.instruments_ranked,
            "source": "record.generator_parameters.values + record.baseline.grid",
        },
        "ruling": (
            "no Phase-1 promotion claim may cite the certified 2.95% bound; the Phase-1 record "
            "states the bound's actual scope as a documented limitation, never as a substitute "
            "for a control (D168)"
        ),
        "matched_null": {
            "design_path": "specs/matched_null_design.md",
            "design_status": "designed and ratified (D169); NOT run",
            "trigger": "a promotion claim from P3's shortlist freeze onward",
            "promotion_claims": 0,
            "harness_run": False,
            "acceptance": (
                "every principal design's bound <= 5% AND nonzero primary-test coverage at the "
                "claimed depth; a zero-coverage design is inconclusive, never a pass (D168/D169)"
            ),
        },
        "no_promotion_claim_rests_on_a_bound": True,
        "source": "docs/decision_log.md D168/D169; docs/plan_phase1.md PD56",
    }


def _holdout_block(registry: RegistrySnapshot, spec: SearchSpec) -> tuple[dict[str, Any], str]:
    uses_per_pair = int(spec.value("search.historical_holdout_uses"))
    status = holdout_access_status(
        registry.holdout_receipt_count,
        uses_per_pair=uses_per_pair,
        pair_seen=False,
    )
    block = {
        "read": False,
        "p4_statement": (
            "P4's single holdout read does not occur for an empty shortlist; the single-use "
            "reservation remains unused."
        ),
        "reservation": {
            "uses_per_pair": uses_per_pair,
            "used": registry.holdout_receipt_count,
            "status": status.value,
            "source": (
                "specs/search_spec.yaml search.historical_holdout_uses; registry "
                "holdout_access_receipt count"
            ),
        },
        "receipt_count": registry.holdout_receipt_count,
        "event_count": registry.holdout_event_count,
        "seal": {
            "status_source": "aiquant.holdout.seal.holdout_access_status",
            "reader": (
                "aiquant.holdout.seal.SealedReader is the only exposure path, and no read occurred"
            ),
            "source": "src/aiquant/holdout/seal.py",
        },
        "proof": (
            "the registry holds no holdout_access_receipt row and no holdout_access event; "
            "holdout_access_status(used=0, uses_per_pair="
            f"{uses_per_pair}, pair_seen=False) == {status.value}; the sealed reader is the only "
            "exposure path and it was not invoked"
        ),
        "limitation": SEALED_HISTORICAL_TEST_LIMITATION,
    }
    return block, status.value


def _exhaustion_block(records: Sequence[CampaignRecord]) -> dict[str, Any]:
    record = next((record for record in records if record.campaign_id == "P1-REAL-0021"), None)
    if record is None:
        raise Phase1RecordError(
            "ACCOUNTING_MISMATCH: the chain has no P1-REAL-0021 record; the end rule cannot "
            "be quoted"
        )
    mapping = record.mapping
    reuse = mapping.get("reuse")
    if not isinstance(reuse, Mapping):
        raise Phase1RecordError("ACCOUNTING_MISMATCH: P1-REAL-0021 records no reuse block")
    misses = reuse.get("misses")
    misses = misses if isinstance(misses, Mapping) else {}
    budget = mapping.get("budget")
    budget = budget if isinstance(budget, Mapping) else {}
    dedup = _stage(mapping, "dedup")
    evaluation = _stage(mapping, "evaluation")
    rounds = mapping.get("rounds")
    reused = _int_or_none(reuse.get("evaluations_reused"))
    no_prior = _int_or_none(misses.get("no_prior_attempt_of_this_specification"))
    used = _int_or_none(budget.get("unique_evaluations_used"))
    distinct = _int_or_none(dedup.get("distinct_specifications"))
    completed = _int_or_none(evaluation.get("evaluations_completed"))
    if (reused, no_prior, used, distinct, completed) != (8, 0, 0, 0, 0):
        raise Phase1RecordError(
            "ACCOUNTING_MISMATCH: P1-REAL-0021's exhaustion row is not the recorded "
            "(reused=8, no_prior_attempt=0, used=0, distinct=0, completed=0)"
        )
    reuse_list = reuse.get("reused")
    reused_count = len(reuse_list) if isinstance(reuse_list, list) else reused
    return {
        "source": (
            "P1-REAL-0021/record.json (reuse/budget/dedup/evaluation/pipeline_exits) + "
            "docs/status.md section 8 clarification 2 (the pre-registered end rule)"
        ),
        "campaign_id": "P1-REAL-0021",
        "record_path": record.relative_path,
        "record_sha256": record.sha256,
        "end_rule": {
            "source": (
                "docs/status.md section 8 clarification 2 (pre-registered before any campaign "
                "could show it; D153 section 7)"
            ),
            "condition": (
                "zero new unique evaluations on a complete tape with an unthrottled critic: every "
                "proposal either reuses a prior evaluation at identical inputs "
                "(reuse.misses.no_prior_attempt_of_this_specification = 0) or is refused "
                "pre-evaluation"
            ),
        },
        "reuse": dict(reuse),
        "budget": dict(budget),
        "dedup": dict(dedup),
        "evaluation": dict(evaluation),
        "rounds": rounds if isinstance(rounds, Mapping) else None,
        "pipeline_exits": mapping.get("pipeline_exits"),
        "quote": (
            f"no_prior_attempt_of_this_specification: {no_prior}; "
            f"reused: {reused_count}; "
            f"evaluations_reused: {reused}; unique_evaluations_used: {used}; "
            f"distinct_specifications: {distinct}; evaluations_completed: {completed}"
        ),
    }


def _pipeline_exits_block(records: Sequence[CampaignRecord]) -> dict[str, Any]:
    exits: Counter[str] = Counter()
    records_with: list[str] = []
    for record in records:
        block = record.mapping.get("pipeline_exits")
        if not isinstance(block, Mapping):
            continue
        records_with.append(record.campaign_id)
        for key, value in block.items():
            count = _int_or_none(value)
            if count is None:
                raise Phase1RecordError(
                    f"ACCOUNTING_MISMATCH: {record.campaign_id}.pipeline_exits[{key!r}] "
                    "is not an integer"
                )
            exits[str(key)] += count
    return {
        "source": "each record's pipeline_exits breakdown (every proposal classified once)",
        "records_contributing": records_with,
        "counts": dict(sorted(exits.items())),
        "total_classified": sum(exits.values()),
        "note": (
            "a failed evaluation counts to attempted-search accounting and has no return "
            "vector; a duplicate reuses a prior evaluation and consumes no budget"
        ),
    }


def _exceptions_block(rows: Sequence[ExceptionRow], path: Path) -> dict[str, Any]:
    return {
        "source": "docs/exceptions.md (the [G p.34] register)",
        "register_path": "docs/exceptions.md",
        "register_sha256": _sha256_bytes(path.read_bytes()),
        "open_ids": [row.exception_id for row in rows if row.is_open],
        "rows": [
            {
                "id": row.exception_id,
                "open": row.is_open,
                "opened_on": row.opened_on,
                "missing_evidence": row.missing_evidence,
                "claim_prevented": row.claim_prevented,
                "work_still_permitted": row.work_still_permitted,
                "fallback": row.fallback,
                "closure_condition": row.closure_condition,
                "gate_wp": row.gate_wp,
                "closed_on": row.closed_on or None,
                "closure_evidence": row.closure_evidence or None,
            }
            for row in rows
        ],
    }


def _sign_offs() -> tuple[dict[str, Any], ...]:
    checklists = {
        "data_reviewer": (
            "snapshots and mappings: the two pinned panel versions, the funding/mark/membership "
            "pins and every receipt's klines manifest"
        ),
        "implementation_reviewer": (
            "deterministic fixtures: the record's byte-identical regeneration and its content "
            "assertions"
        ),
        "statistical_reviewer": (
            "split, null and inference code: the primary-test evidence, the empty shortlist and "
            "D168's bound scope"
        ),
        "final_reviewer": (
            "holdout access and disposition: the seal is unread, the reservation is unused and "
            "P4 does not occur"
        ),
    }
    return tuple(
        {
            "role": role,
            "checklist": checklists[role],
            "signature_status": CONTROLLER_MARKER,
            "name": None,
            "date": None,
        }
        for role in SIGN_OFF_ROLES
    )


# --------------------------------------------------------------------------- the freeze


def _freeze_content_sha256(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_bytes(payload)).hexdigest()


def _spec_leaf(spec: SearchSpec, dotted: str) -> Mapping[str, Any]:
    node: object = spec.tree
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            raise Phase1RecordError(f"SPEC_NOT_FROZEN: the spec has no {dotted} leaf")
        node = node[part]
    if not isinstance(node, Mapping):
        raise Phase1RecordError(f"SPEC_NOT_FROZEN: {dotted} is not a parameter leaf")
    return node


def _shortlist_freeze(
    records: Sequence[CampaignRecord],
    spec: SearchSpec,
    registry: RegistrySnapshot,
    holdout_status: str,
) -> dict[str, Any]:
    promotion_rows: list[dict[str, Any]] = []
    qualifying: set[str] = set()
    for record in records:
        promotion = record.mapping.get("promotion")
        promotion = promotion if isinstance(promotion, Mapping) else {}
        r_b = _int_or_none(promotion.get("R_b")) or 0
        i_b = _int_or_none(promotion.get("I_b")) or 0
        frozen = (
            _int_or_none(_stage(record.mapping, "freeze_rule").get("frozen_for_validation")) or 0
        )
        families = record.mapping.get("frozen_families")
        if isinstance(families, list):
            qualifying.update(str(family) for family in families)
        promotion_rows.append(
            {
                "campaign_id": record.campaign_id,
                "I_b": i_b,
                "R_b": r_b,
                "freeze_rule_frozen_for_validation": frozen,
            }
        )
    if qualifying:
        raise Phase1RecordError(
            f"ACCOUNTING_MISMATCH: the frozen families {sorted(qualifying)} are non-empty but the "
            "promotion rows must be re-derived"
        )
    cap = int(spec.value("promotion.shortlist_cap_families"))
    rule = str(spec.value("promotion.shortlist_cap_selection_rule"))
    rule_leaf = _spec_leaf(spec, "promotion.shortlist_cap_selection_rule")
    cap_leaf = _spec_leaf(spec, "promotion.shortlist_cap_families")
    uses_per_pair = int(spec.value("search.historical_holdout_uses"))
    payload: dict[str, Any] = {
        "freeze_type": "phase1_shortlist_freeze",
        "schema_version": 1,
        "source": (
            "each record's promotion and stages.freeze_rule blocks + "
            "specs/search_spec.yaml + data/registry.sqlite (read-only)"
        ),
        "freeze_id": "P1-SHORTLIST-0001",
        "chain": {
            "registered_campaigns": list(registry.campaign_ids()),
            "records_checked": [record.campaign_id for record in records],
            "promotion_rows": promotion_rows,
        },
        "selection_rule": {
            "path": "promotion.shortlist_cap_selection_rule",
            "value": rule,
            "source": "specs/search_spec.yaml promotion.shortlist_cap_selection_rule",
            "spec_source": rule_leaf.get("source"),
            "spec_note": rule_leaf.get("note"),
        },
        "shortlist_cap": {
            "path": "promotion.shortlist_cap_families",
            "value": cap,
            "source": "specs/search_spec.yaml promotion.shortlist_cap_families ([G p.28])",
            "spec_source": cap_leaf.get("source"),
        },
        "qualifying_families": [],
        "frozen_selection": [],
        "reason": "no candidate reached `frozen_for_validation` in any campaign",
        "evidence": {
            "records_checked": len(records),
            "R_b_total": sum(row["R_b"] for row in promotion_rows),
            "I_b_total": sum(row["I_b"] for row in promotion_rows),
            "frozen_for_validation_total": sum(
                row["freeze_rule_frozen_for_validation"] for row in promotion_rows
            ),
            "campaigns_without_record": [
                campaign_id
                for campaign_id in registry.campaign_ids()
                if campaign_id not in {record.campaign_id for record in records}
            ],
            "campaigns_without_record_attempt_rows": {
                campaign_id: len(registry.attempts_for(campaign_id))
                for campaign_id in registry.campaign_ids()
                if campaign_id not in {record.campaign_id for record in records}
            },
            "campaigns_without_record_reason": (
                "these campaigns have no record and no R_b field. Zero attempt rows for "
                "P1-REAL-0001 and P1-REAL-0002 mean no specification was evaluated, so no "
                "promotion can have occurred; P1-REAL-0014's pre-fix refusal lost its completed "
                "round-1 work (D170), so its absent promotion is a documentation limitation, not "
                "a measured zero."
            ),
            "source": "each record's promotion and stages.freeze_rule blocks",
        },
        "holdout": {
            "read": False,
            "uses_per_pair": uses_per_pair,
            "used": registry.holdout_receipt_count,
            "status": holdout_status,
            "receipt_count": registry.holdout_receipt_count,
            "statement": (
                "P4's holdout read does not occur for an empty shortlist; the single-use "
                "reservation remains unused."
            ),
        },
    }
    payload["content_sha256_rule"] = (
        "sha256 of the canonical JSON of this mapping with content_sha256 removed"
    )
    payload["content_sha256"] = _freeze_content_sha256(payload)
    return payload


# --------------------------------------------------------------------------- the record


def _chapter_blocks(
    records: Sequence[CampaignRecord],
    registry: RegistrySnapshot,
    spec: SearchSpec,
    gate_c: GateCPins,
    exceptions: Sequence[ExceptionRow],
    exceptions_path: Path,
) -> dict[str, Any]:
    groups = _data_version_groups(records)
    version_labels = {
        campaign_id: group.label for group in groups for campaign_id in group.campaigns
    }
    evidence, evidence_failures = _primary_evidence_block(records)
    holdout, holdout_status = _holdout_block(registry, spec)
    accounting = _attempt_accounting(records, registry, spec)
    chain = [_chain_row(record, registry, version_labels) for record in records]
    older_shape = {
        "rounds_absent": [row["campaign_id"] for row in chain if row["rounds"] is None],
        "runtime_cost_absent": [row["campaign_id"] for row in chain if row["runtime_cost"] is None],
        "reuse_absent": [row["campaign_id"] for row in chain if row["reuse"] is None],
        "primary_test_evidence_absent": [
            row["campaign_id"] for row in chain if row["primary_test_evidence"] is None
        ],
        "note": (
            "older record shapes: each absent block is null with a written reason in its row; "
            "an absent value is never zero"
        ),
    }
    missing = [
        _missing_campaign_row(campaign_id, registry)
        for campaign_id in registry.campaign_ids()
        if campaign_id not in {record.campaign_id for record in records}
    ]
    runtime = _runtime_block(records)
    versions = _data_version_block(records, registry)
    bound = _bound_scope_block(gate_c, records, groups)
    freeze = _shortlist_freeze(records, spec, registry, holdout_status)
    promotion_rows = [
        {
            "campaign_id": row["campaign_id"],
            "I_b": row["I_b"],
            "R_b": row["R_b"],
        }
        for row in freeze["chain"]["promotion_rows"]
    ]
    promotion_total = sum(int(row["R_b"]) for row in promotion_rows)
    record_ids = {record.campaign_id for record in records}
    without_record = [
        campaign_id for campaign_id in registry.campaign_ids() if campaign_id not in record_ids
    ]
    without_record_attempts = {
        campaign_id: len(registry.attempts_for(campaign_id)) for campaign_id in without_record
    }
    verdict = {
        "source": (
            "docs/status.md section 7 (the pre-registered exhaustion entry); [G p.2]; every "
            "record's promotion block"
        ),
        "result": "null_discovery",
        "final_decision": "null_discovery",
        "rationale": (
            "a null result is a legitimate outcome [G p.2]; no candidate survives the frozen "
            "gates, and the shortlist is empty"
        ),
        "promotions": {
            "campaigns_checked": len(promotion_rows),
            "campaigns_with_R_b_gt_0": [
                row["campaign_id"] for row in promotion_rows if int(row["R_b"]) > 0
            ],
            "R_b_total": promotion_total,
            "I_b_total": sum(int(row["I_b"]) for row in promotion_rows),
            "campaigns_without_record": without_record,
            "campaigns_without_record_attempt_rows": without_record_attempts,
            "campaigns_without_record_reason": (
                "these campaigns have no record and therefore no R_b field; the registry's "
                "attempt-row counts are stated. Zero rows for P1-REAL-0001 and P1-REAL-0002 mean "
                "no specification was evaluated, so no promotion can have occurred. "
                "P1-REAL-0014's pre-fix round-2 refusal lost its completed round-1 work from the "
                "registry (D170): the absence of a recorded promotion is a documentation "
                "limitation, not a measured zero."
            ),
        },
        "shortlist": {
            "empty": True,
            "frozen_families": 0,
            "held_families": [],
            "freeze_path": "reports/phase1/shortlist_freeze.json",
        },
        "scope": {
            "world": "W-RD",
            "design": "real_panel",
            "readable_fields": sorted(READABLE_FIELDS),
            "frozen_operators": list(FROZEN_OPERATORS),
            "start_list_families": list(START_LIST_FAMILIES),
            "tape": {
                "decision_days": groups[-1].decision_days,
                "instruments_eligible": groups[-1].instruments_eligible,
                "instruments_ranked": groups[-1].instruments_ranked,
                "klines_manifest": groups[-1].klines_manifest,
                "world_hash": groups[-1].world_hash,
                "source": "record.generator_parameters.values and cache.world_digest",
            },
        },
        "statements": {
            "g2": (
                "A valid final decision can be PASS TO PAPER, REJECT, or INCONCLUSIVE; "
                "insufficient evidence is not converted into a positive result [G p.2]."
            ),
            "g31_negative_result": (
                "An acceptable negative result is a complete scientific outcome: list the "
                "hypotheses evaluated, operational failures, cost burden, error-control evidence, "
                "candidate rejection reasons and total time/spend. Do not replace an empty "
                "shortlist with the least-bad strategy simply to make the project appear "
                "successful [G p.31]."
            ),
        },
    }
    return {
        "verdict": verdict,
        "chain": {
            "source": (
                "data/reports/phase1/<campaign_id>/record.json (each row's record_sha256) plus "
                "data/registry.sqlite read-only (campaign events, trial_attempt, campaign_receipt)"
            ),
            "registered_campaigns": len(registry.campaign_ids()),
            "records_present": len(records),
            "campaigns": chain,
            "older_shape": older_shape,
            "campaigns_without_record": missing,
        },
        "accounting": accounting,
        "primary_test_evidence": evidence,
        "bound_scope_d168": bound,
        "holdout": holdout,
        "runtime_cost": runtime,
        "data_version": versions,
        "exhaustion": _exhaustion_block(records),
        "pipeline_exits": _pipeline_exits_block(records),
        "limitations": {
            "source": "[G p.21] + D168/D169 + D170 + [G p.34]",
            "sealed_historical_test_statement": SEALED_HISTORICAL_TEST_LIMITATION,
            "bound_scope_statement": (
                "the certified per-design bound is conditional on zero cost-screen survivors and "
                "a two-decision-day tape; it does not transfer to Phase 1's operating depth, and "
                "no promotion claim rests on any bound (D168)"
            ),
            "matched_null_harness_status": "designed and ratified; not run (no promotion claim)",
            "independent_review_claimed": False,
            "independent_review_statement": (
                "an independent review before presenting strong performance claims is a Phase-1 "
                "obligation [G p.34]; none is claimed, and the sign-off rows stay reserved for "
                "the user"
            ),
            "campaign_0014_statement": (
                "P1-REAL-0014's completed round-1 work was lost from the registry before the "
                "per-round-write fix (D170); the fix closes the hole for future campaigns and no "
                "search draw is reconstructed"
            ),
        },
        "exceptions": _exceptions_block(exceptions, exceptions_path),
        "sign_offs": list(_sign_offs()),
        "sign_offs_source": "[G p.34] who signs what; the D134 CONTROLLER-SIGNOFF-REQUIRED marker",
        "enduring_rule": ENDURING_RULE,
        "enduring_rule_source": "[G p.36] (quoted verbatim)",
        "guide_basis": [
            {
                "page": "p.2",
                "use": "a null result is a legitimate outcome; evidence is not relaxed",
            },
            {"page": "p.21", "use": "one-time receipt; the sealed-test limitation"},
            {"page": "p.25", "use": "runtime and cost published; scale only within tested limits"},
            {"page": "p.26", "use": "the trial registry and the reproducibility receipt"},
            {"page": "p.28", "use": "pilot budget, stopping rules, shortlist cap, negative packet"},
            {
                "page": "p.31",
                "use": "the acceptable negative result and the final evidence directory",
            },
            {"page": "p.32", "use": "matched-budget null controls before a budget increase"},
            {
                "page": "p.34",
                "use": "gates 1A/1B, narrow exceptions, sign-offs, independent review",
            },
            {"page": "p.36", "use": "the enduring rule, verbatim"},
        ],
        "gate_1a_and_1b": {
            "source": "[G p.34] the compact gate ledger",
            "1a_selection": {
                "required_evidence": (
                    "Complete registry, frozen shortlist, declared baseline and tests [G p.34]"
                ),
                "verdict": "satisfied_with_documented_limitations",
                "evidence": (
                    "21 registered campaigns; 18 records; the three absences are named with "
                    "reasons; the shortlist freeze is committed empty; the records carry the "
                    "declared baseline grid and the frozen tests"
                ),
                "limitation": "P1-REAL-0014's round-1 work is unrecoverable (D170)",
            },
            "1b_final_result": {
                "required_evidence": (
                    "Realistic event replay, one holdout receipt, reproducible decision [G p.34]"
                ),
                "verdict": "not_applicable_no_frozen_shortlist",
                "reason": (
                    "the frozen shortlist is empty, so there is no finalist to replay and P4's "
                    "single holdout read does not occur; the decision is a measured null"
                ),
                "final_decision": "null_discovery",
            },
        },
        "freeze": freeze,
        "evidence_failures": list(evidence_failures),
    }


def content_assertions(
    record: Mapping[str, Any],
    *,
    record_ids: Sequence[str],
    registry: RegistrySnapshot,
    gate_c: GateCPins,
    spec: SearchSpec,
) -> tuple[str, ...]:
    """Every content assertion of the design note (§5); an empty tuple means all passed."""
    failures: list[str] = []
    chain = record.get("chain")
    chain_block = chain if isinstance(chain, Mapping) else {}
    campaigns = chain_block.get("campaigns")
    campaign_rows = campaigns if isinstance(campaigns, list) else []
    artifact_ids = {
        str(row.get("campaign_id")) for row in campaign_rows if isinstance(row, Mapping)
    }
    if artifact_ids != set(record_ids):
        failures.append(
            f"A1: the chain ids {sorted(artifact_ids)} differ from the records on disk "
            f"{sorted(record_ids)}"
        )
    missing = chain_block.get("campaigns_without_record")
    missing_rows = missing if isinstance(missing, list) else []
    registered = set(registry.campaign_ids())
    missing_ids = {str(row.get("campaign_id")) for row in missing_rows if isinstance(row, Mapping)}
    if artifact_ids | missing_ids != registered:
        failures.append(
            f"A1: the registered campaigns {sorted(registered)} are not covered by records "
            f"{sorted(artifact_ids)} plus named absences {sorted(missing_ids)}"
        )
    failures.extend(
        f"A1: an absent campaign carries no reason: {row!r}"
        for row in missing_rows
        if not isinstance(row, Mapping) or not str(row.get("reason", "")).strip()
    )
    evidence = record.get("primary_test_evidence")
    evidence_block = evidence if isinstance(evidence, Mapping) else {}
    artifact_rows = evidence_block.get("rows")
    artifact_row_list = artifact_rows if isinstance(artifact_rows, list) else []
    source_rows: list[tuple[str, str]] = []
    source_p_values: set[str] = set()
    for campaign_id in record_ids:
        campaign_row = next(
            (row for row in campaign_rows if row.get("campaign_id") == campaign_id), None
        )
        if not isinstance(campaign_row, Mapping):
            continue
        rows = campaign_row.get("primary_test_evidence")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, Mapping) and row.get("attempt_id") is not None:
                    source_rows.append((campaign_id, str(row["attempt_id"])))
                    if row.get("p_value") is not None:
                        source_p_values.add(str(row["p_value"]))
    artifact_row_ids = {
        (str(row.get("campaign_id")), str(row.get("attempt_id")))
        for row in artifact_row_list
        if isinstance(row, Mapping)
    }
    if artifact_row_ids != set(source_rows):
        failures.append("A2: the primary-test evidence rows do not match the records' rows")
    if set(evidence_block.get("p_value_set", [])) != source_p_values:
        failures.append("A2: the artifact's p-value set differs from the records' set")
    arrivals = evidence_block.get("arrivals")
    arrival_rows = arrivals if isinstance(arrivals, list) else []
    arrival_total = sum(
        int(row.get("reaching", 0)) for row in arrival_rows if isinstance(row, Mapping)
    )
    if arrival_total != evidence_block.get("arrival_total"):
        failures.append("A2: the arrival total does not equal the sum of the reaching counts")
    if (
        len(artifact_row_list)
        + sum(
            int(row.get("count", 0))
            for row in evidence_block.get("arrivals_without_p_values", [])
            if isinstance(row, Mapping)
        )
        != arrival_total
    ):
        failures.append("A2: the recorded rows plus the pre-field arrivals do not equal the total")
    promotions = (
        record.get("verdict", {}).get("promotions", {})
        if isinstance(record.get("verdict"), Mapping)
        else {}
    )
    if isinstance(promotions, Mapping):
        without = promotions.get("campaigns_without_record", [])
        counts = promotions.get("campaigns_without_record_attempt_rows", {})
        if isinstance(without, list) and isinstance(counts, Mapping):
            failures.extend(
                f"A3: {campaign_id} has no record and its stated attempt-row count is not the "
                "registry's"
                for campaign_id in without
                if counts.get(campaign_id) != len(registry.attempts_for(str(campaign_id)))
            )
        if promotions.get("R_b_total") != 0:
            failures.append("A3: a promotion exists (R_b > 0)")
        if promotions.get("campaigns_with_R_b_gt_0"):
            failures.append("A3: a campaign reports R_b > 0")
        if promotions.get("I_b_total") != 0:
            failures.append("A3: I_b is not zero")
    for row in campaign_rows:
        if not isinstance(row, Mapping):
            continue
        promotion = row.get("promotion")
        if isinstance(promotion, Mapping):
            if _int_or_none(promotion.get("R_b")) not in (0, None):
                failures.append(f"A3: {row.get('campaign_id')} reports R_b != 0")
            if _int_or_none(promotion.get("I_b")) not in (0, None):
                failures.append(f"A3: {row.get('campaign_id')} reports I_b != 0")
        freeze_stage = _stage(row, "freeze_rule")
        if _int_or_none(freeze_stage.get("frozen_for_validation")) not in (0, None):
            failures.append(f"A3: {row.get('campaign_id')} has frozen_for_validation != 0")
        cap_stage = _stage(row, "shortlist_cap")
        if _int_or_none(cap_stage.get("frozen_families")) not in (0, None):
            failures.append(f"A3: {row.get('campaign_id')} has frozen_families != 0")
    freeze = record.get("freeze")
    freeze_block = freeze if isinstance(freeze, Mapping) else {}
    if freeze_block.get("qualifying_families") != [] or freeze_block.get("frozen_selection") != []:
        failures.append("A3: the shortlist freeze is not empty")
    freeze_evidence = freeze_block.get("evidence")
    if isinstance(freeze_evidence, Mapping):
        counts = freeze_evidence.get("campaigns_without_record_attempt_rows")
        if isinstance(counts, Mapping):
            for campaign_id, stated in counts.items():
                if stated != len(registry.attempts_for(str(campaign_id))):
                    failures.append(
                        f"A3: the freeze's attempt-row count for {campaign_id} is not the "
                        "registry's"
                    )
    holdout = record.get("holdout")
    holdout_block = holdout if isinstance(holdout, Mapping) else {}
    if holdout_block.get("read") is not False:
        failures.append("A4: the holdout is marked read")
    if holdout_block.get("receipt_count") != 0:
        failures.append("A4: a holdout receipt exists")
    reservation = holdout_block.get("reservation")
    if not isinstance(reservation, Mapping) or reservation.get("status") != "never_used":
        failures.append("A4: the holdout status is not never_used")
    runtime = record.get("runtime_cost")
    runtime_block = runtime if isinstance(runtime, Mapping) else {}
    terms = runtime_block.get("terms")
    terms_block = terms if isinstance(terms, Mapping) else {}
    chain_runtime_values = [
        row.get("runtime_cost")
        for row in campaign_rows
        if isinstance(row, Mapping) and isinstance(row.get("runtime_cost"), Mapping)
    ]
    for term, key in (
        ("campaign_seconds", "campaign_seconds"),
        ("evaluation_seconds", "evaluation_seconds"),
        ("panel_seconds", "panel_seconds"),
        ("model_cost_usd", "model_cost_per_campaign"),
    ):
        stated = terms_block.get(term)
        if not isinstance(stated, Mapping):
            failures.append(f"A5: runtime term {term} is missing")
            continue
        total = Decimal(0)
        for value in chain_runtime_values:
            if not isinstance(value, Mapping):
                continue
            parsed = _decimal(value.get(key))
            if parsed is not None:
                total += parsed
        if str(stated.get("sum")) != _render_decimal(total):
            failures.append(f"A5: runtime term {term} does not equal the stated per-record sum")
    accounting = record.get("accounting")
    accounting_block = accounting if isinstance(accounting, Mapping) else {}
    attempts = accounting_block.get("attempts")
    attempts_block = attempts if isinstance(attempts, Mapping) else {}
    if attempts_block.get("total") != len(registry.attempts):
        failures.append("A6: the registry's attempt row count does not match the artifact")
    reuse = accounting_block.get("reuse_hits")
    reuse_block = reuse if isinstance(reuse, Mapping) else {}
    if reuse_block.get("registry_rows") != reuse_block.get("record_sum"):
        failures.append("A6: the registry's reuse rows and the records' reuse sums disagree")
    versions = record.get("data_version")
    versions_block = versions if isinstance(versions, Mapping) else {}
    for group in versions_block.get("groups", []):
        if not isinstance(group, Mapping):
            continue
        if group.get("klines_manifest") is None or group.get("world_hash") is None:
            failures.append("A7: a data-version group has no klines manifest or world hash")
            continue
        receipt_klines = group.get("receipt_klines_manifests", [])
        if receipt_klines and receipt_klines != [group.get("klines_manifest")]:
            failures.append("A7: a data-version group's receipt klines pins disagree")
        receipt_world = group.get("receipt_world_hashes", [])
        if receipt_world and receipt_world != [group.get("world_hash")]:
            failures.append("A7: a data-version group's receipt world hashes disagree")
    certified = record.get("certified_pins")
    certified_block = certified if isinstance(certified, Mapping) else {}
    if certified_block.get("spec_sha256") != spec.sha256:
        failures.append("A8: the artifact's spec hash differs from the loaded spec")
    if certified_block.get("gate_c_spec_sha256") != spec.sha256:
        failures.append("A8: the Gate C spec pin differs from the loaded spec")
    if certified_block.get("gate_c_record_sha256") != gate_c.record_sha256:
        failures.append("A8: the Gate C record hash differs from the committed file")
    exhaustion = record.get("exhaustion")
    exhaustion_block = exhaustion if isinstance(exhaustion, Mapping) else {}
    if exhaustion_block.get("campaign_id") != "P1-REAL-0021":
        failures.append("A9: the exhaustion block does not name P1-REAL-0021")
    else:
        reuse = exhaustion_block.get("reuse")
        reuse_block = reuse if isinstance(reuse, Mapping) else {}
        misses = reuse_block.get("misses")
        misses_block = misses if isinstance(misses, Mapping) else {}
        if _int_or_none(reuse_block.get("evaluations_reused")) != 8:
            failures.append("A9: 0021's reuse count is not 8")
        if _int_or_none(misses_block.get("no_prior_attempt_of_this_specification")) != 0:
            failures.append("A9: 0021's no-prior-attempt miss is not 0")
        budget = exhaustion_block.get("budget")
        budget_block = budget if isinstance(budget, Mapping) else {}
        if _int_or_none(budget_block.get("unique_evaluations_used")) != 0:
            failures.append("A9: 0021's unique_evaluations_used is not 0")
    for row in campaign_rows:
        if not isinstance(row, Mapping):
            continue
        for value_key, reason_key in (
            ("rounds", "rounds_reason"),
            ("reuse", "reuse_reason"),
            ("primary_test_evidence", "primary_test_evidence_reason"),
            ("runtime_cost", "runtime_cost_reason"),
            ("receipt", "receipt_reason"),
        ):
            if row.get(value_key) is None and not str(row.get(reason_key, "")).strip():
                failures.append(
                    f"A10: {row.get('campaign_id')} has a null {value_key} without a reason"
                )
    return tuple(failures)


def _manifest(
    *,
    records: Sequence[CampaignRecord],
    registry: RegistrySnapshot,
    spec: SearchSpec,
    spec_path: Path,
    gate_c: GateCPins,
    exceptions_path: Path,
    artifact_ids: Sequence[str],
    artifact_bytes: Mapping[str, bytes],
    content_failures: Sequence[str],
) -> dict[str, Any]:
    return {
        "record_type": "phase1_artifacts",
        "schema_version": 1,
        "generated_from": {
            "data_root": "data (read-only)",
            "campaign_records": {
                record.campaign_id: {
                    "path": record.relative_path,
                    "sha256": record.sha256,
                    "bytes": len(record.raw_bytes),
                }
                for record in records
            },
            "registry": {
                "path": "data/registry.sqlite",
                "read_only": True,
                "query_sha256": registry.query_sha256,
                "attempt_rows": len(registry.attempts),
                "campaign_events": len(registry.campaign_events),
                "campaign_receipts": len(registry.receipts),
                "holdout_access_receipts": registry.holdout_receipt_count,
                "holdout_access_events": registry.holdout_event_count,
            },
            "spec": {
                "path": "specs/search_spec.yaml",
                "status": str(spec.value("metadata.status")),
                "sha256": spec.sha256,
                "file_sha256": _sha256_bytes(spec_path.read_bytes()),
            },
            "gate_c": {
                "record_path": "reports/gate_c/gate_c.json",
                "record_sha256": gate_c.record_sha256,
                "manifest_path": "reports/gate_c/manifest.json",
                "manifest_sha256": gate_c.manifest_sha256,
                "content_assertions_passed": gate_c.content_assertions_passed,
            },
            "exceptions": {
                "path": "docs/exceptions.md",
                "sha256": _sha256_bytes(exceptions_path.read_bytes()),
            },
            "artifact_ids": list(artifact_ids),
            "argument_paths_note": (
                "the caller's data root is a read-only input root and the report directory is the "
                "output root; artifacts cite only repository-relative paths"
            ),
        },
        "artifacts": {
            name: {
                "sha256": _sha256_bytes(raw),
                "bytes": len(raw),
            }
            for name, raw in sorted(artifact_bytes.items())
        },
        "content_assertions": {
            "passed": not content_failures,
            "failures": list(content_failures),
        },
    }


@dataclass(frozen=True, slots=True)
class Phase1Artifacts:
    """The built artifacts, in memory, before any write."""

    record: Mapping[str, Any]
    freeze: Mapping[str, Any]
    files: Mapping[str, bytes]
    content_failures: tuple[str, ...]


def build_artifacts(
    *,
    data_root: Path,
    reports_dir: Path,
    spec_path: Path = DEFAULT_SPEC,
    gate_c_record_path: Path = DEFAULT_GATE_C_RECORD,
    gate_c_manifest_path: Path = DEFAULT_GATE_C_MANIFEST,
    exceptions_path: Path = DEFAULT_EXCEPTIONS,
) -> Phase1Artifacts:
    """Build every Phase-1 artifact in memory from the read-only inputs.

    ``reports_dir`` is accepted for interface symmetry with :func:`write_artifacts`; the builder
    reads nothing from it (the record regenerates from committed inputs, never from its own prior
    output). Nothing is written here.
    """
    del reports_dir
    records = load_campaign_records(data_root)
    registry = read_registry(data_root / "registry.sqlite")
    spec = _load_spec(spec_path)
    gate_c = read_gate_c(gate_c_record_path, gate_c_manifest_path)
    exceptions = read_exceptions(exceptions_path)
    if gate_c.spec_sha256 != spec.sha256:
        raise Phase1RecordError(
            f"CERTIFIED_PIN_MISMATCH: the Gate C record pins spec {gate_c.spec_sha256}, "
            f"the loaded spec hashes to {spec.sha256}"
        )
    if gate_c.spec_status != FROZEN_STATUS:
        raise Phase1RecordError(
            f"CERTIFIED_PIN_MISMATCH: the Gate C record's spec status is {gate_c.spec_status}"
        )
    # The chain's own records must agree on the spec the Gate C record pins.
    for campaign_record in records:
        pinned = campaign_record.mapping.get("spec_sha256")
        if pinned is not None and pinned != spec.sha256:
            raise Phase1RecordError(
                f"CERTIFIED_PIN_MISMATCH: {campaign_record.campaign_id} pins spec {pinned}, "
                f"not {spec.sha256}"
            )
    blocks = _chapter_blocks(
        records,
        registry,
        spec,
        gate_c,
        exceptions,
        exceptions_path,
    )
    record: dict[str, Any] = {
        "record_type": PHASE1_RECORD_TYPE,
        "schema_version": 1,
        "status": "phase_1_complete_null_discovery",
        "verdict": blocks["verdict"],
        "certified_pins": {
            "source": (
                "reports/gate_c/gate_c.json + reports/gate_c/manifest.json + specs/search_spec.yaml"
            ),
            "spec_sha256": spec.sha256,
            "spec_status": str(spec.value("metadata.status")),
            "gate_c_record_sha256": gate_c.record_sha256,
            "gate_c_manifest_sha256": gate_c.manifest_sha256,
            "gate_c_spec_sha256": gate_c.spec_sha256,
            "gate_c_spec_status": gate_c.spec_status,
            "certified_bound_per_design": [
                {"design": design, "bound_upper_95": bound} for design, bound in gate_c.designs
            ],
            "campaigns_reaching_primary_test": gate_c.campaigns_reaching_primary_test,
            "certified_neighborhood_size": gate_c.certified_neighborhood_size,
            "certified_unique_evaluations_max": gate_c.certified_unique_evaluations_max,
        },
        "chain": blocks["chain"],
        "accounting": blocks["accounting"],
        "primary_test_evidence": blocks["primary_test_evidence"],
        "bound_scope_d168": blocks["bound_scope_d168"],
        "holdout": blocks["holdout"],
        "runtime_cost": blocks["runtime_cost"],
        "data_version": blocks["data_version"],
        "exhaustion": blocks["exhaustion"],
        "pipeline_exits": blocks["pipeline_exits"],
        "limitations": blocks["limitations"],
        "exceptions": blocks["exceptions"],
        "sign_offs": blocks["sign_offs"],
        "sign_offs_source": blocks["sign_offs_source"],
        "enduring_rule": blocks["enduring_rule"],
        "enduring_rule_source": blocks["enduring_rule_source"],
        "guide_basis": blocks["guide_basis"],
        "gate_1a_and_1b": blocks["gate_1a_and_1b"],
        "freeze": blocks["freeze"],
        "sources": {
            "campaign_records": "data/reports/phase1/<campaign_id>/record.json",
            "registry": (
                "data/registry.sqlite (read-only: trial_attempt, event, campaign_receipt, "
                "holdout_access_receipt)"
            ),
            "spec": "specs/search_spec.yaml",
            "gate_c_record": "reports/gate_c/gate_c.json",
            "gate_c_manifest": "reports/gate_c/manifest.json",
            "exceptions": "docs/exceptions.md",
            "plan": "docs/plan_phase1.md (FROZEN, D147)",
            "decisions": [
                "D146",
                "D147",
                "D153",
                "D156",
                "D158",
                "D160",
                "D161",
                "D164",
                "D167",
                "D168",
                "D169",
                "D170",
            ],
        },
    }
    failures = list(blocks["evidence_failures"])
    failures.extend(
        content_assertions(
            record,
            record_ids=[record.campaign_id for record in records],
            registry=registry,
            gate_c=gate_c,
            spec=spec,
        )
    )
    record["content_assertions"] = {
        "passed": not failures,
        "failures": failures,
        "assertions": [
            "A1 every record and registered campaign is accounted for",
            "A2 every primary-test evidence row and the p-value set match the records",
            "A3 no promotion and an empty frozen shortlist",
            "A4 no holdout receipt, event or read",
            "A5 the runtime sums equal the stated per-record sums",
            "A6 the registry and record accounting cross-checks hold",
            "A7 the data-version pins are internally consistent",
            "A8 the certified pins match the committed Gate C artifacts and the spec",
            "A9 P1-REAL-0021 is the quoted exhaustion row",
            "A10 every null value carries a reason",
        ],
    }
    if failures:
        joined = "\n  ".join(failures)
        raise Phase1RecordError(f"CONTENT_ASSERTION_FAILED:\n  {joined}")
    freeze = blocks["freeze"]
    record_bytes = (json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    markdown = render_markdown(record, freeze)
    markdown_bytes = markdown.encode("utf-8")
    freeze_bytes = (json.dumps(freeze, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    artifact_bytes: dict[str, bytes] = {
        PHASE1_RECORD_JSON: record_bytes,
        PHASE1_RECORD_MD: markdown_bytes,
        SHORTLIST_FREEZE_JSON: freeze_bytes,
    }
    manifest = _manifest(
        records=records,
        registry=registry,
        spec=spec,
        spec_path=spec_path,
        gate_c=gate_c,
        exceptions_path=exceptions_path,
        artifact_ids=ARTIFACT_NAMES[:-1],
        artifact_bytes=artifact_bytes,
        content_failures=(),
    )
    artifact_bytes[MANIFEST_JSON] = (
        json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    return Phase1Artifacts(
        record=record,
        freeze=freeze,
        files=artifact_bytes,
        content_failures=tuple(failures),
    )


def write_artifacts(artifacts: Phase1Artifacts, reports_dir: Path) -> tuple[Path, ...]:
    """Write the four artifacts under ``reports_dir/phase1/`` (and nowhere else)."""
    directory = reports_dir / REPORTS_SUBDIR.name
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in ARTIFACT_NAMES:
        path = directory / name
        path.write_bytes(artifacts.files[name])
        written.append(path)
    return tuple(written)


def check_artifacts(artifacts: Phase1Artifacts, reports_dir: Path) -> tuple[str, ...]:
    """Compare the built bytes with the committed files; return every mismatch."""
    directory = reports_dir / REPORTS_SUBDIR.name
    mismatches: list[str] = []
    for name in ARTIFACT_NAMES:
        path = directory / name
        if not path.is_file():
            mismatches.append(f"{name}: missing at {path}")
            continue
        if path.read_bytes() != artifacts.files[name]:
            mismatches.append(f"{name}: bytes differ from the regeneration")
    return tuple(mismatches)


# --------------------------------------------------------------------------- markdown


def render_markdown(record: Mapping[str, Any], freeze: Mapping[str, Any]) -> str:
    """Render the human record; every value rendered here exists in ``phase1_record.json``."""
    verdict = record["verdict"]
    chain = record["chain"]
    accounting = record["accounting"]
    evidence = record["primary_test_evidence"]
    bound = record["bound_scope_d168"]
    holdout = record["holdout"]
    runtime = record["runtime_cost"]
    versions = record["data_version"]
    exhaustion = record["exhaustion"]
    limitations = record["limitations"]
    exceptions = record["exceptions"]
    lines: list[str] = []
    lines.append("# Phase 1 record — a measured null discovery")
    lines.append("")
    lines.append(f"status: **{record['status']}**")
    lines.append("")
    lines.append(
        "This record closes Phase 1 with no promotion and an empty shortlist. It is written "
        "unsigned: every sign-off row carries the `CONTROLLER-SIGNOFF-REQUIRED` marker with a "
        "null name and date ([G p.34]; agent output is not a sign-off)."
    )
    lines.append("")
    lines.append("## Verdict")
    lines.append("")
    lines.append(f"- result: **{verdict['result']}**")
    lines.append(f"- final decision: **{verdict['final_decision']}**")
    lines.append(f"- {verdict['rationale']}")
    lines.append(
        f"- campaigns with `R_b > 0`: {len(verdict['promotions']['campaigns_with_R_b_gt_0'])}; "
        f"`R_b` total: {verdict['promotions']['R_b_total']}"
    )
    without = verdict["promotions"]["campaigns_without_record"]
    counts = verdict["promotions"]["campaigns_without_record_attempt_rows"]
    lines.append(
        f"- campaigns without a record: {', '.join(without) or 'none'} "
        f"(attempt rows {counts}); no `R_b` field exists for them. 0001/0002 have zero attempt "
        "rows (no specification evaluated, so no promotion can have occurred); 0014's lost "
        "round-1 work (D170) makes its absent promotion a documentation limitation, not a "
        "measured zero."
    )
    lines.append("- the shortlist is empty (zero frozen families)")
    lines.append("")
    lines.append("### Scope")
    lines.append("")
    scope = verdict["scope"]
    lines.append(f"- world: {scope['world']} / design: {scope['design']}")
    lines.append(f"- readable fields: {', '.join(scope['readable_fields'])}")
    lines.append(f"- frozen operators: {', '.join(scope['frozen_operators'])}")
    lines.append(f"- start-list families: {', '.join(scope['start_list_families'])}")
    tape = scope["tape"]
    lines.append(
        f"- tape: {tape['decision_days']} decision days, "
        f"{tape['instruments_eligible']} eligible instruments before ranking; "
        f"klines manifest `{tape['klines_manifest']}`, world hash `{tape['world_hash']}`"
    )
    lines.append("")
    lines.append("## The chain")
    lines.append("")
    lines.append(
        f"{chain['registered_campaigns']} registered campaigns; {chain['records_present']} "
        f"records read. The absent records are named with their reasons."
    )
    older = chain["older_shape"]
    lines.append(
        f"- older shapes: rounds absent in {', '.join(older['rounds_absent']) or 'none'}; "
        f"runtime_cost absent in {', '.join(older['runtime_cost_absent']) or 'none'}; "
        f"each absent block is null with a written reason, never zero"
    )
    lines.append("")
    lines.append(
        "| campaign | commit | rounds (count/stop) | unique evals used | feasibility → cost → "
        "neighborhood → primary (m) | R_b | record sha256 |"
    )
    lines.append("|---|---|---|---|---|---|---|")
    for row in chain["campaigns"]:
        stages = row["stages"]
        names = {stage.get("name"): stage for stage in stages if isinstance(stage, Mapping)}
        reach = []
        for name, key in (
            ("feasibility_screen", "passed"),
            ("cost_screen", "passed"),
            ("neighborhood_study", "passed"),
            ("primary_test", "reaching"),
        ):
            value = names.get(name, {}).get(key)
            reach.append("-" if value is None else str(value))
        primary_stage = names.get("primary_test", {})
        primary_reaching = primary_stage.get("reaching")
        m = primary_stage.get("family_size_m")
        m_text = (
            f" (m={m})"
            if isinstance(primary_reaching, int) and primary_reaching > 0 and m is not None
            else ""
        )
        reach_text = " → ".join(reach) + m_text
        rounds = row["rounds"]
        rounds_text = (
            "-" if rounds is None else f"{rounds.get('count')} / {rounds.get('stop_reason')}"
        )
        budget = row["budget"] if isinstance(row["budget"], Mapping) else {}
        lines.append(
            f"| {row['campaign_id']} | `{str(row['code_commit'])[:12]}` | {rounds_text} | "
            f"{budget.get('unique_evaluations_used', '-')} | {reach_text} | "
            f"{(row['promotion'] or {}).get('R_b', '-')} | `{row['record_sha256'][:16]}` |"
        )
    lines.append("")
    lines.append("### Campaigns without a record")
    lines.append("")
    lines.append("| campaign | reason | source |")
    lines.append("|---|---|---|")
    lines.extend(
        f"| {row['campaign_id']} | {row['reason']} | {row['source']} |"
        for row in chain["campaigns_without_record"]
    )
    lines.append("")
    lines.append("## Accounting (PD36)")
    lines.append("")
    unique = accounting["unique_evaluated_specifications"]
    lines.append(f"- {accounting['pd36_source']}")
    lines.append(
        f"- proposals: **{unique['proposals']}** unique evaluated specifications "
        f"({unique['proposals_complete_tape']} on the complete tape, "
        f"{unique['proposals_before_complete_tape']} before it)"
    )
    lines.append(
        f"- neighborhood slots: **{unique['neighborhood_slots']}** unique evaluated "
        f"specifications ({unique['neighborhood_slots_complete_tape']} on the complete tape)"
    )
    lines.append(f"- union: **{unique['union']}** (overlap {unique['overlap']})")
    attempts = accounting["attempts"]
    lines.append(
        f"- attempts: {attempts['total']} rows = {attempts['proposals']} proposals + "
        f"{attempts['neighborhood_slots']} neighborhood slots; outcomes "
        f"{attempts['outcome_counts']}"
    )
    reuse = accounting["reuse_hits"]
    lines.append(
        f"- reuse hits: **{reuse['registry_rows']}** rows (`evaluation_reused = 1`), "
        f"matching the records' sum of {reuse['record_sum']}"
    )
    ceiling = accounting["ceiling_arithmetic"]
    lines.append(
        f"- ceiling arithmetic: {ceiling['recorded_campaigns']} recorded campaigns x "
        f"{ceiling['unique_evaluations_max_per_campaign']} = "
        f"{ceiling['unique_evaluations_ceiling_over_recorded_campaigns']} unique-evaluation "
        f"ceiling; used {ceiling['unique_evaluations_used_sum']} (max per campaign "
        f"{ceiling['unique_evaluations_used_max_per_campaign']['value']} at "
        f"{ceiling['unique_evaluations_used_max_per_campaign']['campaign_id']})"
    )
    headline = accounting["controller_headline"]
    lines.append(
        f"- the journal headline `{headline['value']}` ({headline['source']}) is reconciled to "
        f"the exact registry counts in the JSON record"
    )
    lines.append("")
    lines.append("## Primary-test evidence")
    lines.append("")
    lines.append(
        f"{evidence['recorded_rows']} recorded rows; {evidence['arrival_total']} arrivals in "
        f"total ({evidence['arrival_arithmetic']})."
    )
    lines.append("")
    lines.append("| campaign | attempt | family | m | raw p | Holm-adjusted p | decision |")
    lines.append("|---|---|---|---|---|---|---|")
    lines.extend(
        (
            f"| {row['campaign_id']} | {row['attempt_id']} | {row.get('family', '-')} | "
            f"{row.get('family_size_m', '-')} | {row.get('p_value', '-')} | "
            f"{row.get('holm_adjusted_p', '-')} | {row.get('decision', '-')} |"
        )
        for row in evidence["rows"]
    )
    lines.append("")
    lines.append(
        f"p-value set: {', '.join(evidence['p_value_set'])}; "
        f"family-size m values: {evidence['family_size_m_values']}"
    )
    lines.extend(
        (
            f"- {missing['campaign_id']}: {missing['count']} arrivals without p-values — "
            f"{missing['reason']}"
        )
        for missing in evidence["arrivals_without_p_values"]
    )
    lines.append("")
    lines.append("## The bound's scope (D168)")
    lines.append("")
    lines.append(f"- {bound['finding']}")
    lines.append(
        f"- certified per-design upper 95% bound: "
        f"{', '.join(bound['certified_bound']['per_design_upper_95'])} "
        f"(campaigns reaching the primary test: "
        f"{bound['certified_bound']['campaigns_reaching_primary_test']}; "
        f"certified neighborhood size: "
        f"{bound['certified_bound']['certified_neighborhood_size']})"
    )
    lines.extend(
        f"- {condition['condition']}: {condition['evidence']}"
        for condition in bound["conditions_not_held_at_phase_1"]
    )
    lines.append(f"- {bound['ruling']}")
    matched = bound["matched_null"]
    lines.append(
        f"- matched-null design: {matched['design_path']} — {matched['design_status']}; "
        f"trigger: {matched['trigger']} (promotion claims: {matched['promotion_claims']})"
    )
    lines.append(
        f"- no promotion claim rests on any bound: {bound['no_promotion_claim_rests_on_a_bound']}"
    )
    lines.append("")
    lines.append("## The holdout")
    lines.append("")
    lines.append(
        f"- read: {holdout['read']}; receipts: {holdout['receipt_count']}; events: "
        f"{holdout['event_count']}; status: `{holdout['reservation']['status']}` "
        f"(uses per pair {holdout['reservation']['uses_per_pair']}, used "
        f"{holdout['reservation']['used']})"
    )
    lines.append(f"- {holdout['proof']}")
    lines.append(f"- {holdout['p4_statement']}")
    lines.append(f"- limitation: {holdout['limitation']} ([G p.21])")
    lines.append("")
    lines.append("## Runtime and cost ([G pp.25, 32, 33])")
    lines.append("")
    terms = runtime["terms"]
    lines.append(
        f"- campaign seconds: {terms['campaign_seconds']['sum']} over "
        f"{terms['campaign_seconds']['records_contributing']} measured records"
    )
    lines.append(
        f"- evaluation seconds: {terms['evaluation_seconds']['sum']} over "
        f"{terms['evaluation_seconds']['records_contributing']} measured records"
    )
    lines.append(
        f"- panel seconds: {terms['panel_seconds']['sum']} over "
        f"{terms['panel_seconds']['records_contributing']} measured records"
    )
    lines.append(
        f"- model cost: {terms['model_cost_usd']['sum']} USD measured over "
        f"{terms['model_cost_usd']['records_contributing']} records; priced upper bound: "
        f"{terms['usd_upper_bound_total']['sum']} USD"
    )
    lines.append(
        f"- model calls: proposer {terms['model_calls']['proposer']['calls']}, critic "
        f"{terms['model_calls']['critic']['calls']}; aggregate failed-job rate: "
        f"{terms['failed_job_rate']['aggregate']}"
    )
    lines.append(
        f"- records without a measured block: "
        f"{', '.join(runtime['records_without_measured_block']['campaign_ids'])} "
        f"({runtime['records_without_measured_block']['reason']})"
    )
    lines.append(
        "- unknown terms (stated as unknown, never zero): "
        + ", ".join(sorted(runtime["unknown_terms"]))
    )
    lines.append("")
    lines.append("## Data versions")
    lines.append("")
    lines.extend(
        (
            f"- {group['label']}: klines `{group['klines_manifest']}`, world hash "
            f"`{group['world_hash']}`, {group['decision_days']} decision days, "
            f"{group['instruments_eligible']} eligible / {group['instruments_ranked']} ranked; "
            f"campaigns {', '.join(group['campaigns'])}"
        )
        for group in versions["groups"]
    )
    transition = versions["transition"]
    lines.append(f"- transition between {', '.join(transition['between'])}: {transition['note']}")
    receipts = versions["receipts"]
    lines.append(
        f"- receipts: {receipts['present']} present; "
        f"{len(receipts['absent'])} absent (named with reasons in the JSON record)"
    )
    lines.append("")
    lines.append("## Exhaustion (the pre-registered end rule)")
    lines.append("")
    lines.append(f"- {exhaustion['end_rule']['condition']}")
    lines.append(f"- quoted: `{exhaustion['quote']}`")
    lines.append(f"- record: `{exhaustion['record_sha256']}`")
    lines.append("")
    lines.append("## Shortlist freeze (P3)")
    lines.append("")
    lines.append(
        f"- qualifying families: {len(freeze['qualifying_families'])}; frozen selection: "
        f"{len(freeze['frozen_selection'])}; reason: {freeze['reason']}"
    )
    lines.append(f"- rule: `{freeze['selection_rule']['value']}`")
    lines.append(f"- cap: {freeze['shortlist_cap']['value']} families ([G p.28])")
    lines.append(f"- freeze content sha256: `{freeze['content_sha256']}`")
    lines.append(f"- {freeze['holdout']['statement']}")
    lines.append("")
    lines.append("## Limitations and exceptions")
    lines.append("")
    lines.append(
        f"- sealed historical test: {limitations['sealed_historical_test_statement']} ([G p.21])"
    )
    lines.append(f"- bound scope: {limitations['bound_scope_statement']}")
    lines.append(f"- matched-null harness: {limitations['matched_null_harness_status']}")
    lines.append(
        f"- independent review claimed: {limitations['independent_review_claimed']} ([G p.34])"
    )
    lines.append(f"- 0014: {limitations['campaign_0014_statement']}")
    lines.append("")
    lines.append("| exception | claim prevented | closure condition |")
    lines.append("|---|---|---|")
    lines.extend(
        f"| {row['id']} | {row['claim_prevented']} | {row['closure_condition']} |"
        for row in exceptions["rows"]
    )
    lines.append("")
    lines.append("## Sign-offs ([G p.34])")
    lines.append("")
    lines.append("| role | signature_status | name | date | checklist |")
    lines.append("|---|---|---|---|---|")
    lines.extend(
        (
            f"| {row['role']} | {row['signature_status']} | {row['name']} | {row['date']} | "
            f"{row['checklist']} |"
        )
        for row in record["sign_offs"]
    )
    lines.append("")
    lines.append(f"- source: {record['sign_offs_source']}")
    lines.append("")
    lines.append("## Enduring rule ([G p.36])")
    lines.append("")
    lines.append(record["enduring_rule"])
    lines.append("")
    lines.append(f"- source: {record['enduring_rule_source']}")
    lines.append("")
    lines.append("## Determinism and content assertions")
    lines.append("")
    assertions = record["content_assertions"]
    lines.append(f"- content assertions passed: {assertions['passed']}")
    lines.extend(f"  - {assertion}" for assertion in assertions["assertions"])
    lines.append(
        "- the artifacts contain no timestamp, no generating commit, no absolute path and no "
        "random value; `--command check` regenerates every byte and compares it"
    )
    lines.append("")
    return "\n".join(lines)
