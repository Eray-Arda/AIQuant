"""The C1 trial registry layer: record groups, attempts, result arrays, counts, budget, receipts.

Guide basis: [G p.26] (the six record groups and their verbatim required fields; "Give every
proposal
an ``attempt_id`` before compilation"; "Give every distinct executable specification a ``trial_id``
and canonical hash"; append-only transitions; retries; "Exact duplicates can reuse a cached
evaluation, but every attempt remains in the log"; "Store result arrays in compressed columnar files
and pointers/checksums in the database"; "report attempt, unique evaluation and statistically
analyzable trial counts separately"; "Each campaign produces a manifest resolving every dependency
and a machine-readable decision table"), [G p.28] ("The scheduler refuses further evaluations
when the
budget is exhausted") and [G p.35] (``unique_evaluations_max: 1000``).

Design: ``specs/c1_design.md``. This module sits **on top of** :mod:`aiquant.registry.sqlite_events`
(the schema and its enforcement stay there) and adds:

* :func:`validate_group_row` — the round-trip guarantee of the six record groups: every field of the
  group's verbatim cell is present, and the set of dotted null paths equals the declared reason
  paths
  **exactly** (missing is never zero).
* :func:`record_attempt` — the attempt log the four `[G p.26]` counts are computed from, including
  the retry rules (the predecessor must be ``failed`` and the ``inputs_changed`` declaration must
  agree with the canonical hashes in both directions).
* :class:`ResultArrayStore` — compressed Parquet under a caller-supplied root, addressed only
  through
  the pointer/checksum row; a torn or mismatched array raises
  :class:`ResultsUnreadableError` and is recorded, never silently skipped.
* :func:`counts` — the four counts published **separately**, plus the informational evaluator-run
  count so the cost of retries stays visible (the ceiling is a unique-evaluation count, not a run
  counter).
* :class:`BudgetLedger` — "budget used", the **authorization reservation** (the ceiling is charged
  at first authorization, so several pending authorizations can never exceed it) and the refusal
  above the ceiling, which is read from the search spec and is **never** a runtime argument.
* :class:`CampaignReceipt` — the per-campaign reproducibility receipt.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import polars as pl

from aiquant.registry.codes import (
    NULL_REASONS,
    RESULTS_UNREADABLE_MARKER,
    RefusalCode,
)
from aiquant.registry.sqlite_events import (
    TRIAL_STATES,
    InvalidTransitionError,
    Registry,
    canonical_json,
)
from aiquant.search.spec import SearchSpec
from aiquant.utc import to_utc_iso_z

__all__ = [
    "ARRAY_COLUMNS",
    "RECORD_GROUPS",
    "ArrayIntegrity",
    "ArrayPointer",
    "AttemptRecord",
    "BudgetDecision",
    "BudgetLedger",
    "CampaignReceipt",
    "Counts",
    "HypothesisRecord",
    "RecordGroup",
    "RecordGroupError",
    "RecordRowError",
    "RegistryBudgetError",
    "ResultArrayStore",
    "ResultsUnreadableError",
    "RetryError",
    "TrialSpecificationRecord",
    "array_integrity",
    "budget_decision",
    "canonical_mapping_sha256",
    "counts",
    "get_campaign_receipt",
    "insert_group_row",
    "null_paths",
    "record_attempt",
    "record_campaign",
    "record_campaign_receipt",
    "record_hypothesis",
    "record_result_array",
    "record_trial_specification",
    "uv_lock_sha256",
    "validate_group_row",
    "validate_retry",
]

#: The two result columns a trial stores (`[G p.26]` "Full daily gross/net returns").
ARRAY_COLUMNS: Final = ("gross_return", "net_return")


# ---------------------------------------------------------------------------
# The six record groups ([G p.26], verbatim cells)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordGroup:
    """One `[G p.26]` record group: its verbatim cell, its table and its required fields."""

    index: int
    guide_group_name: str
    planned_table: str
    guide_verbatim: str
    required_fields: tuple[str, ...]


RECORD_GROUPS: Final[tuple[RecordGroup, ...]] = (
    RecordGroup(
        index=1,
        guide_group_name="Identity and rationale",
        planned_table="hypothesis",
        guide_verbatim=(
            "Attempt/trial/hypothesis/campaign IDs, parent IDs, family, mechanism, expected sign, "
            "falsification condition"
        ),
        required_fields=(
            "attempt_id",
            "trial_id",
            "hypothesis_id",
            "campaign_id",
            "parent_ids",
            "family",
            "mechanism",
            "expected_sign",
            "falsification_condition",
        ),
    ),
    RecordGroup(
        index=2,
        guide_group_name="Specification",
        planned_table="trial_specification",
        guide_verbatim=(
            "Original proposal, canonical DSL, parameters, portfolio rule, code commit, "
            "compiler version"
        ),
        required_fields=(
            "original_proposal",
            "canonical_dsl",
            "parameters",
            "portfolio_rule",
            "code_commit",
            "compiler_version",
        ),
    ),
    RecordGroup(
        index=3,
        guide_group_name="Data and timing",
        planned_table="trial_data_timing",
        guide_verbatim=(
            "Snapshot IDs, universe version, feature availability policy, "
            "discovery/validation/holdout IDs"
        ),
        required_fields=(
            "snapshot_ids",
            "universe_version",
            "feature_availability_policy",
            "discovery_id",
            "validation_id",
            "holdout_id",
        ),
    ),
    RecordGroup(
        index=4,
        guide_group_name="Search provenance",
        planned_table="search_provenance",
        guide_verbatim=(
            "Model/version, prompt hash, response, seed, feedback exposed, retrieval snapshot, "
            "elapsed time and cost"
        ),
        required_fields=(
            "model_version",
            "prompt_hash",
            "response",
            "seed",
            "feedback_exposed",
            "retrieval_snapshot",
            "elapsed_time_seconds",
            "cost",
        ),
    ),
    RecordGroup(
        index=5,
        guide_group_name="Results",
        planned_table="trial_results",
        guide_verbatim=(
            "Full daily gross/net returns, costs, funding, turnover, exposures, diagnostics, "
            "gate values and rejection reasons"
        ),
        required_fields=(
            "daily_gross_returns",
            "daily_net_returns",
            "costs",
            "funding",
            "turnover",
            "exposures",
            "diagnostics",
            "gate_values",
            "rejection_reasons",
        ),
    ),
    RecordGroup(
        index=6,
        guide_group_name="Governance",
        planned_table="governance",
        guide_verbatim=(
            "Status transitions, approvals by role, exceptions, error logs, holdout-access "
            "receipt, final decision"
        ),
        required_fields=(
            "status_transitions",
            "approvals_by_role",
            "exceptions",
            "error_logs",
            "holdout_access_receipt",
            "final_decision",
        ),
    ),
)
"""The six record groups in the `[G p.26]` table's order.

Table names follow ``docs/plan_phase0c.md`` C1 (the C1 fixture's ``planned_table``).
"""

#: group index -> ((column, row key), ...) for the queryable columns beyond the join keys.
_EXTRA_COLUMNS: Final[Mapping[int, tuple[tuple[str, str], ...]]] = {
    1: (("trial_id", "trial_id"), ("hypothesis_id", "hypothesis_id")),
    2: (),
    3: (
        ("discovery_id", "discovery_id"),
        ("validation_id", "validation_id"),
        ("holdout_id", "holdout_id"),
    ),
    4: (("proposer_policy_version", "proposer_policy_version"), ("seed", "seed")),
    5: (),
    6: (),
}


class RecordGroupError(ValueError):
    """A record-group row is not a complete round trip; ``code`` names the defect family."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def null_paths(value: object, prefix: str = "") -> tuple[str, ...]:
    """Every dotted path at which ``value`` is ``None`` (list indices as ``[i]``).

    This is the fixture's own null walk (`verify_oracle.py`): a ``None`` is reported at its own
    path, mappings recurse by key and lists recurse by index.

    Args:
        value: any JSON-shaped value.
        prefix: the path accumulated so far (used by the recursion).

    Returns:
        The paths, in walk order.
    """
    if value is None:
        return (prefix,)
    if isinstance(value, Mapping):
        return tuple(
            path
            for key, child in value.items()
            for path in null_paths(child, f"{prefix}.{key}" if prefix else str(key))
        )
    if isinstance(value, (list, tuple)):
        return tuple(
            path
            for index, child in enumerate(value)
            for path in null_paths(child, f"{prefix}[{index}]")
        )
    return ()


def validate_group_row(
    group: RecordGroup, row: Mapping[str, object], null_reasons: Mapping[str, str]
) -> None:
    """Check one record-group row against its `[G p.26]` cell and the null-reason vocabulary.

    The check is the fixture's round trip: every required field is a key of the row, the set of
    dotted
    null paths equals the declared reason paths **exactly** (not a containment: a declared reason
    for a present value is refused too), and every reason code is in the closed vocabulary.

    Args:
        group: the record group the row belongs to.
        row: the group row as a mapping (JSON-shaped).
        null_reasons: dotted path -> reason code for every absent value.

    Raises:
        RecordGroupError: a missing required field, a null without a reason, a reason without a
            null, or an unknown reason code.
    """
    missing = [name for name in group.required_fields if name not in row]
    if missing:
        raise RecordGroupError(
            f"group {group.index} ({group.guide_group_name}) misses required field(s) {missing}",
            "required_field_missing",
        )
    observed = sorted(null_paths(row))
    declared = sorted(null_reasons)
    if observed != declared:
        unreasoned = [p for p in observed if p not in null_reasons]
        dangling = [p for p in declared if p not in observed]
        raise RecordGroupError(
            f"group {group.index}: null paths {observed} != declared {declared} "
            f"(unreasoned {unreasoned}, not null {dangling})",
            "null_reason_mismatch",
        )
    for path, code in null_reasons.items():
        if code not in NULL_REASONS:
            raise RecordGroupError(
                f"group {group.index}: unknown reason code {code!r} at {path!r}; allowed: "
                f"{sorted(NULL_REASONS)}",
                "unknown_reason_code",
            )


def _group_by_index(index: int) -> RecordGroup:
    for group in RECORD_GROUPS:
        if group.index == index:
            return group
    raise RecordGroupError(f"no record group with index {index}", "unknown_group")


def insert_group_row(
    registry: Registry,
    *,
    group_index: int,
    attempt_id: str,
    campaign_id: str,
    row: Mapping[str, object],
    null_reasons: Mapping[str, str],
    code_commit: str,
    trial_id: str | None = None,
    hypothesis_id: str | None = None,
) -> int:
    """Validate and append one record-group row; returns its ``row_id``.

    The row is stored twice on purpose: as canonical JSON (the exact object, which is what makes the
    dotted null paths round-trip) and as queryable join columns. The join keys the group's cell does
    not carry (``campaign_id``; ``trial_id`` for groups 2-6) are arguments, and are checked against
    the row whenever the row also carries them.

    Raises:
        RecordGroupError: the row is not a complete round trip, or a join key contradicts the row.
    """
    group = _group_by_index(group_index)
    validate_group_row(group, row, null_reasons)
    if not attempt_id.strip() or not campaign_id.strip():
        raise RecordGroupError("attempt_id and campaign_id must be non-empty", "join_key_missing")
    row_campaign = row.get("campaign_id")
    if group.index == 1 and row_campaign != campaign_id:
        raise RecordGroupError(
            f"group 1: the supplied campaign_id {campaign_id!r} contradicts the row's "
            f"{row_campaign!r}",
            "join_key_contradiction",
        )
    row_attempt = row.get("attempt_id")
    if group.index == 1 and row_attempt != attempt_id:
        raise RecordGroupError(
            f"group 1: the supplied attempt_id {attempt_id!r} contradicts the row's "
            f"{row_attempt!r}",
            "join_key_contradiction",
        )
    effective_trial_id = trial_id
    effective_hypothesis_id = hypothesis_id
    extra: dict[str, object] = {}
    for column, key in _EXTRA_COLUMNS[group.index]:
        value = row.get(key)
        if column == "trial_id":
            effective_trial_id = value if isinstance(value, str) else trial_id
        elif column == "hypothesis_id":
            effective_hypothesis_id = value if isinstance(value, str) else hypothesis_id
        else:
            extra[column] = value
    # Only group 1's row carries a trial_id, so this can only fire if a future group gains one;
    # it stays as the guard that keeps the two sources of that key from disagreeing.
    contested = group.index != 1 and trial_id is not None and effective_trial_id != trial_id
    if contested:  # pragma: no cover
        raise RecordGroupError(
            f"group {group.index}: trial_id {trial_id!r} contradicts the row's "
            f"{effective_trial_id!r}",
            "join_key_contradiction",
        )
    columns = [
        "attempt_id",
        "campaign_id",
        "row_json",
        "null_reasons_json",
        "created_at_utc",
        "code_commit",
    ]
    values: list[object] = [
        attempt_id,
        campaign_id,
        canonical_json(dict(row)),
        canonical_json(dict(null_reasons)),
        to_utc_iso_z(registry.now_utc()),
        code_commit,
    ]
    if group.index in (1, 2, 3, 4, 5, 6):
        # Every group table carries the trial id (the Results table requires it: a stored return
        # vector belongs to a specification).
        columns.append("trial_id")
        values.append(effective_trial_id)
    if group.index == 1:
        columns.append("hypothesis_id")
        values.append(effective_hypothesis_id)
    for column, value in extra.items():
        columns.append(column)
        values.append(value)
    placeholders = ", ".join("?" for _ in columns)
    with registry.transaction():
        cursor = registry._conn.execute(
            f"INSERT INTO {group.planned_table} ({', '.join(columns)}) "  # noqa: S608
            f"VALUES ({placeholders})",
            tuple(values),
        )
        row_id = cursor.lastrowid
    return int(row_id or 0)


# ---------------------------------------------------------------------------
# Attempts, retries and the count taxonomy
# ---------------------------------------------------------------------------


class RetryError(ValueError):
    """A retry link is missing or contradicts the recorded hashes.

    ``code`` is one of the fixture's ``RETRY_*`` codes.
    """

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AttemptRecord:
    """One attempt row: every proposal gets an ``attempt_id`` before compilation `[G p.26]`."""

    attempt_id: str
    hypothesis_id: str
    campaign_id: str
    outcome: str
    canonical_hash: str | None = None
    canonical_hash_reason_code: str | None = None
    trial_id: str | None = None
    return_vector: bool = False
    evaluation_reused: bool = False
    reuses_evaluation_of: str | None = None
    is_retry: bool = False
    retry_of: str | None = None
    predecessor_state: str | None = None
    inputs_changed: bool | None = None
    predecessor_canonical_hash: str | None = None

    def __post_init__(self) -> None:
        if not self.attempt_id.strip():
            raise ValueError("attempt_id must be a non-empty string")
        if self.outcome not in TRIAL_STATES:
            raise ValueError(
                f"outcome {self.outcome!r} is not one of the 12 [G p.26] states "
                f"{list(TRIAL_STATES)}"
            )
        if (self.trial_id is None) != (self.canonical_hash is None):
            raise ValueError(
                "a trial_id and a canonical hash are given together ([G p.26] 'Give every distinct "
                "executable specification a trial_id and canonical hash'); a compilation failure "
                "has neither"
            )
        if (self.canonical_hash is None) != (self.canonical_hash_reason_code is not None):
            raise ValueError("a missing canonical hash carries exactly one reason code")
        if self.return_vector and self.canonical_hash is None:
            raise ValueError(
                "an attempt cannot own a return vector without a canonical specification "
                "([G p.26] 'Failed compilation ... has no return vector')"
            )
        if self.evaluation_reused and self.outcome != "duplicate":
            raise ValueError("only a duplicate attempt may reuse a cached evaluation [G p.26]")
        if self.reuses_evaluation_of is not None and not self.evaluation_reused:
            raise ValueError("reuses_evaluation_of is set but the attempt did not reuse a cache")
        if self.retry_of is not None and self.predecessor_state != "failed":
            raise ValueError(
                "a retry links to a predecessor in the failed state (specs/c1_design.md R3)"
            )
        if self.is_retry and self.retry_of is None:
            raise RetryError(
                "a retry must link to its predecessor ([G p.26] 'A retry links to its "
                "predecessor')",
                RefusalCode.RETRY_NO_PREDECESSOR,
            )
        if not self.is_retry and self.retry_of is not None:
            raise ValueError("retry_of is set but the attempt does not declare itself a retry")
        if self.retry_of is None and self.inputs_changed is not None:
            raise ValueError("inputs_changed is a retry declaration and needs a predecessor")


@dataclass(frozen=True)
class PredecessorView:
    """The parts of a predecessor attempt a retry declaration is checked against."""

    attempt_id: str
    outcome: str
    canonical_hash: str | None


def validate_retry(
    *,
    is_retry: bool,
    retry_of: str | None,
    inputs_changed: bool | None,
    canonical_hash: str | None,
    predecessor_canonical_hash: str | None,
    predecessor: PredecessorView | None,
) -> None:
    """Check a retry link against its predecessor `[G p.26]` (readings R3).

    A retry links to its predecessor and declares whether inputs changed. The declaration must agree
    with the canonical hashes **in both directions**, and the predecessor must be in ``failed``
    (reopening a family is a new campaign with inherited selection history, `[G p.28]`, not a retry
    of a live trial).

    Args:
        is_retry: whether the attempt declares itself a retry.
        retry_of: the predecessor attempt id, if any.
        inputs_changed: the declaration; ``None`` for a non-retry.
        canonical_hash: the attempt's canonical hash (``None`` after a compilation failure).
        predecessor_canonical_hash: the predecessor hash recorded with the retry.
        predecessor: the predecessor's recorded view, or ``None`` when it does not exist.

    Raises:
        RetryError: with ``RETRY_NO_PREDECESSOR``, ``RETRY_PREDECESSOR_NOT_FAILED`` or
            ``RETRY_INPUTS_CLAIM_CONTRADICTED``.
    """
    if not is_retry:
        if retry_of is not None:
            raise RetryError(
                "retry_of is set but the attempt does not declare itself a retry",
                RefusalCode.RETRY_NO_PREDECESSOR,
            )
        return
    if retry_of is None:
        raise RetryError(
            "a retry event with no predecessor link is refused ([G p.26] 'A retry links to its "
            "predecessor')",
            RefusalCode.RETRY_NO_PREDECESSOR,
        )
    if predecessor is None or predecessor.attempt_id != retry_of:
        raise RetryError(
            f"retry_of {retry_of!r} names no recorded attempt: a retry links to a predecessor that "
            "exists",
            RefusalCode.RETRY_NO_PREDECESSOR,
        )
    if predecessor.outcome != "failed":
        raise RetryError(
            f"the predecessor {retry_of!r} is in {predecessor.outcome!r}, not 'failed'; the retry "
            "mechanism is the [G p.26] answer to 'Do not overwrite a failed run with a successful "
            "retry' (specs/c1_design.md R3)",
            RefusalCode.RETRY_PREDECESSOR_NOT_FAILED,
        )
    if predecessor_canonical_hash != predecessor.canonical_hash:
        raise RetryError(
            f"the recorded predecessor hash {predecessor_canonical_hash!r} is not the "
            f"predecessor's "
            f"recorded canonical hash {predecessor.canonical_hash!r}",
            RefusalCode.RETRY_INPUTS_CLAIM_CONTRADICTED,
        )
    if inputs_changed is None:
        raise RetryError(
            "a retry declares whether inputs changed ([G p.26])",
            RefusalCode.RETRY_INPUTS_CLAIM_CONTRADICTED,
        )
    hash_changed = canonical_hash != predecessor.canonical_hash
    if inputs_changed is not hash_changed:
        raise RetryError(
            f"the retry declares inputs_changed={inputs_changed} while "
            f"canonical_hash(retry)={canonical_hash!r} and "
            f"canonical_hash(predecessor)={predecessor.canonical_hash!r} say "
            f"{'changed' if hash_changed else 'unchanged'}; the declaration contradicts the "
            "recorded hashes",
            RefusalCode.RETRY_INPUTS_CLAIM_CONTRADICTED,
        )


def record_campaign(registry: Registry, *, campaign_id: str, code_commit: str) -> int:
    """Record a campaign row (`[G p.26]` "a campaign_id above the search").

    Returns the event id of the campaign's creation row.
    """
    if not campaign_id.strip():
        raise ValueError("campaign_id must be a non-empty string")
    return registry.append_event(
        entity_type="campaign",
        entity_id=campaign_id,
        from_state=None,
        to_state="recorded",
        payload={},
        code_commit=code_commit,
    )


def _predecessor_view(registry: Registry, attempt_id: str) -> PredecessorView | None:
    row = registry._conn.execute(
        "SELECT attempt_id, outcome, canonical_hash FROM trial_attempt WHERE attempt_id = ?",
        (attempt_id,),
    ).fetchone()
    if row is None:
        return None
    return PredecessorView(
        attempt_id=str(row["attempt_id"]),
        outcome=str(row["outcome"]),
        canonical_hash=None if row["canonical_hash"] is None else str(row["canonical_hash"]),
    )


def record_attempt(
    registry: Registry, record: AttemptRecord, *, state_sequence: Sequence[str], code_commit: str
) -> int:
    """Append one attempt row and its lifecycle events; returns the attempt's event count.

    The attempt's transitions are appended as ``entity_type='attempt'`` events, so the same database
    triggers that guard a trial guard an attempt, and ``'running' in the sequence`` is a plain query
    (the counts below derive the run count from it, as the C1 fixture's own recount does).

    Args:
        registry: the open registry.
        record: the attempt row.
        state_sequence: the states the attempt passed through, starting with ``proposed`` (the
            creation event is prepended as ``None -> proposed`` when it is absent).
        code_commit: the code commit recorded on every event.

    Returns:
        The number of events appended (the sequence length, including the creation event).

    Raises:
        RetryError: the retry link is missing or contradicts the recorded hashes.
        InvalidTransitionError: a step of the sequence is not an allowed `[G p.26]` transition.
        sqlite3.IntegrityError: the attempt row already exists.
    """
    if not state_sequence:
        raise ValueError("state_sequence must not be empty")
    predecessor = (
        _predecessor_view(registry, record.retry_of) if record.retry_of is not None else None
    )
    validate_retry(
        is_retry=record.is_retry,
        retry_of=record.retry_of,
        inputs_changed=record.inputs_changed,
        canonical_hash=record.canonical_hash,
        predecessor_canonical_hash=record.predecessor_canonical_hash,
        predecessor=predecessor,
    )
    states = list(state_sequence)
    if states[0] != "proposed":
        raise InvalidTransitionError(
            f"an attempt starts at the initial state, not {states[0]!r}",
            RefusalCode.TRANSITION_INITIAL_INVALID,
        )
    with registry.transaction():
        registry._conn.execute(
            "INSERT INTO trial_attempt (attempt_id, trial_id, hypothesis_id, campaign_id, "
            "canonical_hash, canonical_hash_reason_code, outcome, return_vector, "
            "evaluation_reused, "
            "reuses_evaluation_of, retry_of, predecessor_state, inputs_changed, "
            "predecessor_canonical_hash, created_at_utc, code_commit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.attempt_id,
                record.trial_id,
                record.hypothesis_id,
                record.campaign_id,
                record.canonical_hash,
                record.canonical_hash_reason_code,
                record.outcome,
                int(record.return_vector),
                int(record.evaluation_reused),
                record.reuses_evaluation_of,
                record.retry_of,
                record.predecessor_state,
                None if record.inputs_changed is None else int(record.inputs_changed),
                record.predecessor_canonical_hash,
                to_utc_iso_z(registry.now_utc()),
                code_commit,
            ),
        )
        previous: str | None = None
        for state in states:
            registry.append_event(
                entity_type="attempt",
                entity_id=record.attempt_id,
                from_state=previous,
                to_state=state,
                payload={"canonical_hash": record.canonical_hash, "trial_id": record.trial_id},
                code_commit=code_commit,
            )
            previous = state
    return len(states)


# ---------------------------------------------------------------------------
# The hypothesis and specification rows ([G p.26] groups 1 and 2)
# ---------------------------------------------------------------------------

#: The keys a hypothesis row must carry ([G p.26] "Identity and rationale", as the proposal type
#: states it: the family, the card, the declared variant and its declarations). ``family`` is the
#: key the console's Trials panel reads; ``card`` is the [G p.28] hypothesis card.
HYPOTHESIS_REQUIRED_KEYS: Final = (
    "family",
    "card",
    "variant_name",
    "declared_windows_days",
    "declared_parameters",
)

#: The keys a specification row must carry ([G p.26] "Specification": the canonical DSL is the
#: proposal's source verbatim; the family and the declared values make the row self-describing).
SPECIFICATION_REQUIRED_KEYS: Final = (
    "canonical_dsl",
    "family",
    "variant_name",
    "declared_windows_days",
    "declared_parameters",
)

_HEX64_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_FRACTION_TEXT_RE: Final = re.compile(r"^-?[0-9]+(?:/[1-9][0-9]*)?$")


class RecordRowError(ValueError):
    """A hypothesis or specification row is not a complete, exact row; ``code`` names the defect."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def _require_identity(attempt_id: str, campaign_id: str, trial_id: str | None) -> None:
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise RecordRowError("attempt_id must be a non-empty string", "join_key_missing")
    if not isinstance(campaign_id, str) or not campaign_id.strip():
        raise RecordRowError("campaign_id must be a non-empty string", "join_key_missing")
    if trial_id is not None and (not isinstance(trial_id, str) or not trial_id.strip()):
        raise RecordRowError("trial_id must be a non-empty string or None", "join_key_missing")


def _require_non_empty_text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RecordRowError(f"{key} must be a non-empty string", "required_field_missing")
    return value


def _validate_declarations(row: Mapping[str, object]) -> None:
    """Check the declared windows/parameters are exact integers and exact fraction text."""
    windows = row.get("declared_windows_days")
    if not isinstance(windows, (list, tuple)):
        raise RecordRowError(
            "declared_windows_days must be a list/tuple of integers", "required_field_missing"
        )
    for window in windows:
        if isinstance(window, bool) or not isinstance(window, int):
            raise RecordRowError(
                f"declared_windows_days carries {window!r}, not an integer",
                "required_field_missing",
            )
    parameters = row.get("declared_parameters")
    if not isinstance(parameters, Mapping):
        raise RecordRowError(
            "declared_parameters must be a name -> fraction-text mapping", "required_field_missing"
        )
    for name, value in parameters.items():
        if not isinstance(name, str) or not name.strip():
            raise RecordRowError(
                "declared_parameters names must be non-empty strings", "required_field_missing"
            )
        if not isinstance(value, str) or _FRACTION_TEXT_RE.fullmatch(value) is None:
            raise RecordRowError(
                f"declared_parameters[{name!r}] is {value!r}, not exact fraction text "
                "(aiquant.runs.numbers.fraction_text: 'n/d' or 'n'); floats are never accepted",
                "required_field_missing",
            )


def _validate_card(row: Mapping[str, object]) -> None:
    """Check the [G p.28] card shape: field -> ``{value, null_reason}``, one of them null."""
    card = row.get("card")
    if not isinstance(card, Mapping) or not card:
        raise RecordRowError("card must be a non-empty field -> entry mapping", "invalid_card")
    for card_field, entry in card.items():
        if not isinstance(card_field, str) or not card_field.strip():
            raise RecordRowError("card field names must be non-empty strings", "invalid_card")
        if not isinstance(entry, Mapping) or set(entry) != {"value", "null_reason"}:
            raise RecordRowError(
                f"card[{card_field!r}] must be an object with exactly 'value' and 'null_reason'",
                "invalid_card",
            )
        value = entry["value"]
        reason = entry["null_reason"]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise RecordRowError(
                f"card[{card_field!r}].value must be a non-empty string or null", "invalid_card"
            )
        if reason is not None and (not isinstance(reason, str) or not reason.strip()):
            raise RecordRowError(
                f"card[{card_field!r}].null_reason must be a non-empty string or null",
                "invalid_card",
            )
        if (value is None) != (reason is not None):
            raise RecordRowError(
                f"card[{card_field!r}] states value={value!r} and null_reason={reason!r}; a null "
                "carries exactly one reason and a stated value carries none (missing is never "
                "zero and never silent)",
                "invalid_card",
            )


def _require_required_keys(row: Mapping[str, object], required: Sequence[str]) -> None:
    missing = [key for key in required if key not in row]
    if missing:
        raise RecordRowError(f"the row misses required key(s) {missing}", "required_field_missing")


def _validate_null_reasons(row: Mapping[str, object], null_reasons: Mapping[str, str]) -> None:
    """Every null path reasoned, and no reason without a null."""
    for path, reason in null_reasons.items():
        if not isinstance(path, str) or not path:
            raise RecordRowError(
                "null-reason paths must be non-empty strings", "null_reason_mismatch"
            )
        if not isinstance(reason, str) or not reason.strip():
            raise RecordRowError(
                f"the null reason at {path!r} must be a non-empty string", "null_reason_mismatch"
            )
    # The card's ``null_reason`` slot is structural: it is itself the reason for a null ``value``,
    # and the card states it as null beside every present value (``{value, null_reason}``). Those
    # two slots are the row's reason vocabulary, not missing measurements, so only the card's
    # ``value`` slots participate in the round trip. Every other null in the row must be declared.
    observed = sorted(
        path
        for path in null_paths(dict(row))
        if not (path.startswith("card.") and path.endswith(".null_reason"))
    )
    declared = sorted(null_reasons)
    if observed != declared:
        unreasoned = [path for path in observed if path not in null_reasons]
        dangling = [path for path in declared if path not in observed]
        raise RecordRowError(
            f"null paths {observed} != declared {declared} "
            f"(unreasoned {unreasoned}, not null {dangling}); missing is never zero and every "
            "missing value carries a reason",
            "null_reason_mismatch",
        )


def _validate_canonical_hash(canonical_hash: str | None, row: Mapping[str, object]) -> None:
    if canonical_hash is not None and _HEX64_RE.fullmatch(canonical_hash) is None:
        raise RecordRowError(
            f"canonical_hash {canonical_hash!r} is not a bare 64-hex digest; the registry stores "
            "the bare form (C1's frozen schema)",
            "invalid_canonical_hash",
        )
    refusal_code = row.get("refusal_code")
    if canonical_hash is None:
        if not isinstance(refusal_code, str) or not refusal_code.strip():
            raise RecordRowError(
                "a specification row without a canonical hash carries the refusal code that "
                "explains the failed compilation ([G p.26]: a failed compilation has no return "
                "vector, not no reason)",
                "refusal_code_missing",
            )
    elif refusal_code is not None:
        raise RecordRowError(
            "a compiled specification row carries a canonical hash and no refusal_code",
            "invalid_canonical_hash",
        )
    compiled = row.get("compiled")
    if compiled is not None and not isinstance(compiled, bool):
        raise RecordRowError("compiled, when stated, must be a bool", "invalid_canonical_hash")
    if compiled is False and canonical_hash is not None:
        raise RecordRowError(
            "compiled=false contradicts a present canonical_hash", "invalid_canonical_hash"
        )
    if compiled is True and canonical_hash is None:
        raise RecordRowError(
            "compiled=true contradicts a null canonical_hash", "invalid_canonical_hash"
        )


@dataclass(frozen=True)
class HypothesisRecord:
    """One ``hypothesis`` row ([G p.26] group 1), with its exact JSON and declared null reasons.

    ``row_json`` must carry :data:`HYPOTHESIS_REQUIRED_KEYS`; ``family`` is the key the console's
    Trials panel reads and ``card`` is the [G p.28] hypothesis card (field -> ``{value,
    null_reason}``). ``null_reasons_json`` is the dotted-path -> reason map for every null in the
    row, exactly (the C1 round-trip rule: a reason for a present value is refused too).
    """

    attempt_id: str
    hypothesis_id: str
    campaign_id: str
    row_json: Mapping[str, object]
    null_reasons_json: Mapping[str, str]
    trial_id: str | None = None

    def __post_init__(self) -> None:
        _require_identity(self.attempt_id, self.campaign_id, self.trial_id)
        if not isinstance(self.hypothesis_id, str) or not self.hypothesis_id.strip():
            raise RecordRowError("hypothesis_id must be a non-empty string", "join_key_missing")
        if not isinstance(self.row_json, Mapping):
            raise RecordRowError("row_json must be a mapping", "required_field_missing")
        if not isinstance(self.null_reasons_json, Mapping):
            raise RecordRowError("null_reasons_json must be a mapping", "null_reason_mismatch")
        row = dict(self.row_json)
        reasons = {str(key): str(value) for key, value in self.null_reasons_json.items()}
        _require_required_keys(row, HYPOTHESIS_REQUIRED_KEYS)
        _require_non_empty_text(row, "family")
        _require_non_empty_text(row, "variant_name")
        _validate_card(row)
        _validate_declarations(row)
        _validate_null_reasons(row, reasons)
        object.__setattr__(self, "row_json", row)
        object.__setattr__(self, "null_reasons_json", reasons)


@dataclass(frozen=True)
class TrialSpecificationRecord:
    """One ``trial_specification`` row ([G p.26] group 2).

    ``canonical_dsl`` is the proposal's source **verbatim**. ``canonical_hash`` is the bare 64-hex
    digest when the candidate compiled and ``None`` when it did not; a null hash requires a
    non-empty ``refusal_code`` in ``row_json`` (the failed compilation's own code).
    """

    attempt_id: str
    campaign_id: str
    row_json: Mapping[str, object]
    null_reasons_json: Mapping[str, str]
    canonical_hash: str | None = None
    trial_id: str | None = None

    def __post_init__(self) -> None:
        _require_identity(self.attempt_id, self.campaign_id, self.trial_id)
        if not isinstance(self.row_json, Mapping):
            raise RecordRowError("row_json must be a mapping", "required_field_missing")
        if not isinstance(self.null_reasons_json, Mapping):
            raise RecordRowError("null_reasons_json must be a mapping", "null_reason_mismatch")
        row = dict(self.row_json)
        reasons = {str(key): str(value) for key, value in self.null_reasons_json.items()}
        _require_required_keys(row, SPECIFICATION_REQUIRED_KEYS)
        _require_non_empty_text(row, "family")
        _require_non_empty_text(row, "variant_name")
        _require_non_empty_text(row, "canonical_dsl")
        _validate_declarations(row)
        _validate_canonical_hash(self.canonical_hash, row)
        _validate_null_reasons(row, reasons)
        object.__setattr__(self, "row_json", row)
        object.__setattr__(self, "null_reasons_json", reasons)


def _require_code_commit(code_commit: str) -> None:
    if not isinstance(code_commit, str) or not code_commit.strip():
        raise RecordRowError("code_commit must be a non-empty string", "join_key_missing")


def record_hypothesis(registry: Registry, record: HypothesisRecord, *, code_commit: str) -> int:
    """Append one ``hypothesis`` row; returns its ``row_id``.

    Append-only by the schema's own triggers: there is no update or delete path here, and the
    registry refuses both on the table. The row is stored as canonical JSON (sorted keys, compact)
    plus its queryable join columns, exactly like :func:`insert_group_row` stores group 1.

    Raises:
        RecordRowError: the row is not a complete round trip or ``code_commit`` is empty (raised at
            construction for a malformed record).
    """
    _require_code_commit(code_commit)
    with registry.transaction():
        cursor = registry._conn.execute(
            "INSERT INTO hypothesis (attempt_id, trial_id, hypothesis_id, campaign_id, row_json, "
            "null_reasons_json, created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.attempt_id,
                record.trial_id,
                record.hypothesis_id,
                record.campaign_id,
                canonical_json(dict(record.row_json)),
                canonical_json(dict(record.null_reasons_json)),
                to_utc_iso_z(registry.now_utc()),
                code_commit,
            ),
        )
        row_id = cursor.lastrowid
    return int(row_id or 0)


def record_trial_specification(
    registry: Registry, record: TrialSpecificationRecord, *, code_commit: str
) -> int:
    """Append one ``trial_specification`` row; returns its ``row_id``.

    ``canonical_hash`` is stored bare (64 lowercase hex) or ``NULL`` for a failed compilation, whose
    refusal code lives in ``row_json``. The source is stored verbatim - never compiled, evaluated or
    rewritten here.

    Raises:
        RecordRowError: the row is not a complete round trip or ``code_commit`` is empty (raised at
            construction for a malformed record).
    """
    _require_code_commit(code_commit)
    with registry.transaction():
        cursor = registry._conn.execute(
            "INSERT INTO trial_specification (attempt_id, trial_id, campaign_id, canonical_hash, "
            "row_json, null_reasons_json, created_at_utc, code_commit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.attempt_id,
                record.trial_id,
                record.campaign_id,
                record.canonical_hash,
                canonical_json(dict(record.row_json)),
                canonical_json(dict(record.null_reasons_json)),
                to_utc_iso_z(registry.now_utc()),
                code_commit,
            ),
        )
        row_id = cursor.lastrowid
    return int(row_id or 0)


@dataclass(frozen=True)
class Counts:
    """The `[G p.26]` counts, published separately, plus the informational run count."""

    campaign_id: str
    attempts: int
    unique_evaluated_specifications: int
    statistically_analyzable_trials: int
    campaigns: int
    evaluation_runs: int
    results_unreadable_trials: int

    @property
    def published_separately(self) -> tuple[int, int, int, int]:
        """The four counts the guide requires to be reported separately, in its order."""
        return (
            self.attempts,
            self.unique_evaluated_specifications,
            self.statistically_analyzable_trials,
            self.campaigns,
        )


_RAN_SQL: Final = (
    "EXISTS (SELECT 1 FROM event e WHERE e.entity_type = 'attempt' "
    "AND e.entity_id = a.attempt_id AND e.to_state = 'running')"
)

#: The governance state one evaluation authorization records on the **campaign** entity. The C1
#: ``ENTITY_TYPES`` set is closed and the schema is frozen, so the reservation is an append-only
#: campaign-scoped governance event ([G p.26] Governance: "status transitions, ..."), not a new
#: entity type or table. The payload carries the authorized canonical hash.
_AUTHORIZED_STATE: Final = "evaluation_authorized"


def _evaluated_hashes(registry: Registry, campaign_id: str) -> set[str]:
    """Distinct canonical hashes that actually ran: the attempts with a ``running`` event."""
    rows = registry._conn.execute(
        f"SELECT DISTINCT a.canonical_hash FROM trial_attempt a "  # noqa: S608
        f"WHERE a.campaign_id = ? AND a.canonical_hash IS NOT NULL AND {_RAN_SQL}",
        (campaign_id,),
    ).fetchall()
    return {str(row[0]) for row in rows}


def _authorized_hashes(registry: Registry, campaign_id: str) -> set[str]:
    """Distinct canonical hashes the ledger has authorized (reserved) for this campaign."""
    rows = registry._conn.execute(
        "SELECT payload_json FROM event WHERE entity_type = 'campaign' AND entity_id = ? "
        "AND to_state = ?",
        (campaign_id, _AUTHORIZED_STATE),
    ).fetchall()
    hashes: set[str] = set()
    for row in rows:
        payload: object = json.loads(str(row[0]))
        canonical_hash = payload.get("canonical_hash") if isinstance(payload, Mapping) else None
        if isinstance(canonical_hash, str):
            hashes.add(canonical_hash)
    return hashes


def counts(registry: Registry, campaign_id: str) -> Counts:
    """Recount the taxonomy for one campaign from the registry alone.

    * ``attempts`` — every attempt row, duplicates and failed and invalid proposals included
      (`[G p.26]` "every attempt remains in the log"; `[G p.28]` "Record rejected, duplicate and
      failed proposals as well as valid runs").
    * ``unique_evaluated_specifications`` — distinct canonical hashes among the attempts that were
      handed to the evaluator (they recorded a ``running`` transition and have a canonical hash).
    * ``statistically_analyzable_trials`` — distinct trial ids among the attempts that own a stored
      return vector and ran, excluding trials marked ``results_unreadable`` (a trial whose array
      cannot be read is reported, never counted as analyzable and never counted as a zero).
    * ``campaigns`` — the recorded campaign rows for this id.
    * ``evaluation_runs`` — attempts that ran (published beside the four so the cost of retries
      stays visible: the ceiling counts unique evaluations, not runs).

    Raises:
        KeyError: the campaign is not recorded (an undefined count is an error, never 0).
    """
    if get_campaign_row(registry, campaign_id) is None:
        raise KeyError(
            f"campaign {campaign_id!r} is not recorded; its counts are undefined, not zero"
        )
    raw = registry._conn
    attempts = int(
        raw.execute(
            "SELECT count(*) FROM trial_attempt WHERE campaign_id = ?", (campaign_id,)
        ).fetchone()[0]
    )
    unique = int(
        raw.execute(
            f"SELECT count(DISTINCT a.canonical_hash) FROM trial_attempt a "  # noqa: S608
            f"WHERE a.campaign_id = ? AND a.canonical_hash IS NOT NULL AND {_RAN_SQL}",
            (campaign_id,),
        ).fetchone()[0]
    )
    unreadable = int(
        raw.execute(
            "SELECT count(DISTINCT i.trial_id) FROM result_array_integrity i "
            "WHERE i.trial_id IN (SELECT trial_id FROM trial_attempt WHERE campaign_id = ?)",
            (campaign_id,),
        ).fetchone()[0]
    )
    analyzable = int(
        raw.execute(
            f"SELECT count(DISTINCT a.trial_id) FROM trial_attempt a "  # noqa: S608
            "WHERE a.campaign_id = ? AND a.return_vector = 1 AND a.trial_id IS NOT NULL "
            f"AND {_RAN_SQL} AND a.trial_id NOT IN (SELECT trial_id FROM result_array_integrity)",
            (campaign_id,),
        ).fetchone()[0]
    )
    runs = int(
        raw.execute(
            f"SELECT count(*) FROM trial_attempt a WHERE a.campaign_id = ? AND "  # noqa: S608
            f"{_RAN_SQL}",
            (campaign_id,),
        ).fetchone()[0]
    )
    campaigns = int(
        raw.execute(
            "SELECT count(DISTINCT entity_id) FROM event WHERE entity_type = 'campaign' "
            "AND entity_id = ?",
            (campaign_id,),
        ).fetchone()[0]
    )
    return Counts(
        campaign_id=campaign_id,
        attempts=attempts,
        unique_evaluated_specifications=unique,
        statistically_analyzable_trials=analyzable,
        campaigns=campaigns,
        evaluation_runs=runs,
        results_unreadable_trials=unreadable,
    )


def get_campaign_row(registry: Registry, campaign_id: str) -> int | None:
    """The ``event_id`` of the campaign's recorded row, or ``None``."""
    row = registry._conn.execute(
        "SELECT event_id FROM event WHERE entity_type = 'campaign' AND entity_id = ? "
        "ORDER BY event_id LIMIT 1",
        (campaign_id,),
    ).fetchone()
    return None if row is None else int(row["event_id"])


def budget_used(registry: Registry, campaign_id: str) -> int:
    """The campaign's unique-evaluation count: distinct canonical hashes actually evaluated.

    This is the same quantity as ``counts(...).unique_evaluated_specifications``; the registry
    answers "budget used" `[G p.28]`.
    """
    return counts(registry, campaign_id).unique_evaluated_specifications


# ---------------------------------------------------------------------------
# Budget accounting [G p.28, 35]
# ---------------------------------------------------------------------------


class RegistryBudgetError(ValueError):
    """The evaluation would exceed the campaign ceiling; ``code`` is ``BUDGET_CEILING_EXCEEDED``."""

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class BudgetDecision:
    """One budget question: the counts, the projection, the ceiling and the verdict (R4)."""

    unique_evaluations_used: int
    pending_authorizations: int
    requested_unique_evaluations: int
    projected: int
    ceiling: int
    verdict: str
    code: RefusalCode | None

    @property
    def allowed(self) -> bool:
        """Whether the requested evaluation may run."""
        return self.code is None


def budget_decision(
    *,
    unique_evaluations_used: int,
    pending_authorizations: int,
    requested_unique_evaluations: int,
    ceiling: int,
) -> BudgetDecision:
    """Apply the `[G p.28]` ceiling rule: refuse when the projection exceeds the ceiling.

    The ceiling is inclusive (``projected == ceiling`` is allowed) and the projection is
    ``used + pending + requested``: distinct canonical hashes already **evaluated** (``used``),
    already **authorized but not yet run** (``pending``), plus the incoming hash (``requested``,
    which is 0 for an already-evaluated or already-authorized hash — an exact duplicate stays
    free, R4). The arithmetic is monotone: pending reservations can never take the same last slot.

    Raises:
        ValueError: a negative count, or a non-positive ceiling.
    """
    if (
        unique_evaluations_used < 0
        or pending_authorizations < 0
        or requested_unique_evaluations < 0
    ):
        raise ValueError("budget counts must be >= 0")
    if ceiling <= 0:
        raise ValueError(f"the ceiling must be positive, got {ceiling}")
    projected = unique_evaluations_used + pending_authorizations + requested_unique_evaluations
    if projected <= ceiling:
        return BudgetDecision(
            unique_evaluations_used=unique_evaluations_used,
            pending_authorizations=pending_authorizations,
            requested_unique_evaluations=requested_unique_evaluations,
            projected=projected,
            ceiling=ceiling,
            verdict="allowed",
            code=None,
        )
    return BudgetDecision(
        unique_evaluations_used=unique_evaluations_used,
        pending_authorizations=pending_authorizations,
        requested_unique_evaluations=requested_unique_evaluations,
        projected=projected,
        ceiling=ceiling,
        verdict="refused",
        code=RefusalCode.BUDGET_CEILING_EXCEEDED,
    )


class BudgetLedger:
    """The campaign's evaluation budget.

    The ceiling is read from the **search spec** (`search.unique_evaluations_max`, `[G p.35]`) and
    is not a constructor argument, so no runtime caller can raise or lower it (plan C1 bullet:
    "the ceiling is a spec value, not a runtime argument").

    The accounting is the R4 distinct-hash rule with an **authorization reservation**: the ceiling
    counts distinct canonical hashes at the moment of first **authorization** — the act immediately
    preceding an evaluation. ``authorize(hash)`` consumes one evaluation iff the hash is neither in
    ``used`` (it ran) nor in the pending set (it was already authorized); a cache-hit duplicate adds
    0 either way, and a merely *proposed* hash (no authorization, no run) adds nothing until it is
    authorized. The reservation is recorded as an append-only campaign-scoped governance event in
    the same transaction as the decision, so several pending authorizations can never take the same
    last slot. ``used``, ``proposed``, ``authorized`` and ``pending`` are published separately, and
    the projection is the monotone ``used + pending + requested``.
    """

    def __init__(self, registry: Registry, campaign_id: str, spec: SearchSpec) -> None:
        self._registry = registry
        self._campaign_id = campaign_id
        try:
            ceiling = spec.value("search.unique_evaluations_max")
        except KeyError:
            raise ValueError(
                "the search spec has no search.unique_evaluations_max; the ceiling is a spec value "
                "and is never supplied at runtime"
            ) from None
        if not isinstance(ceiling, int) or isinstance(ceiling, bool) or ceiling <= 0:
            raise ValueError(
                f"search.unique_evaluations_max must be a positive int, got {ceiling!r}"
            )
        self._ceiling = ceiling

    @property
    def ceiling(self) -> int:
        """The `[G p.35]` ceiling, read from the spec."""
        return self._ceiling

    @property
    def used(self) -> int:
        """Unique evaluations already consumed: distinct canonical hashes that actually ran.

        A hash counts only once it has an attempt with a ``running`` event; a proposal that was
        never run is not an evaluation and adds nothing ([G p.28] counts distinct *evaluations*).
        """
        return budget_used(self._registry, self._campaign_id)

    @property
    def proposed(self) -> int:
        """Distinct canonical hashes proposed for the campaign, run or not.

        Published beside ``used`` (see the class docstring): a never-run proposal is visible as a
        proposal instead of masquerading as a consumed evaluation — or as a free one.
        """
        row = self._registry._conn.execute(
            "SELECT count(DISTINCT canonical_hash) FROM trial_attempt "
            "WHERE campaign_id = ? AND canonical_hash IS NOT NULL",
            (self._campaign_id,),
        ).fetchone()
        return int(row[0])

    @property
    def authorized(self) -> int:
        """Distinct canonical hashes authorized so far (the reservation log), monotone."""
        return len(_authorized_hashes(self._registry, self._campaign_id))

    @property
    def pending(self) -> int:
        """Authorized hashes that have not run yet: the reservations the projection adds.

        An authorized hash moves from ``pending`` to ``used`` when it runs, so ``used + pending``
        never decreases; ``authorized`` minus ``pending`` is the subset that has already run.
        """
        authorized = _authorized_hashes(self._registry, self._campaign_id)
        evaluated = _evaluated_hashes(self._registry, self._campaign_id)
        return len(authorized - evaluated)

    @property
    def remaining(self) -> int:
        """``ceiling - used - pending``: the evaluations still releasable."""
        return self._ceiling - self.used - self.pending

    def _requested(self, canonical_hash: str) -> int:
        """1 unless this exact hash is already evaluated or already authorized (then it adds 0).

        Membership is the **evaluated-or-reserved** set, not the proposed set: a hash that was
        proposed but never authorized or run is a new unique evaluation when it is authorized.
        """
        evaluated = _evaluated_hashes(self._registry, self._campaign_id)
        if canonical_hash in evaluated:
            return 0
        return 0 if canonical_hash in _authorized_hashes(self._registry, self._campaign_id) else 1

    def decision(self, canonical_hash: str) -> BudgetDecision:
        """The decision for submitting ``canonical_hash`` now (0 added when it is a duplicate).

        The counts are read inside one transaction, so the decision is taken from a single registry
        state ([G p.28] "The scheduler refuses further evaluations when the budget is exhausted").
        """
        with self._registry.transaction():
            used = self.used
            pending = self.pending
            requested = self._requested(canonical_hash)
        return budget_decision(
            unique_evaluations_used=used,
            pending_authorizations=pending,
            requested_unique_evaluations=requested,
            ceiling=self._ceiling,
        )

    def authorize(self, canonical_hash: str, *, code_commit: str) -> BudgetDecision:
        """Authorize one evaluation, recording the reservation together with the decision.

        The hash consumes one evaluation iff it is neither evaluated nor already authorized; an
        exact duplicate of either kind adds 0. The counts are read, the projection checked and the
        governance event appended inside one transaction, so multiple pending authorizations can
        never take the same last slot and eval 1,001 refuses at ceiling 1,000.

        Args:
            canonical_hash: the canonical hash about to be evaluated.
            code_commit: the code commit recorded on the reservation event.

        Returns:
            The allowed decision.

        Raises:
            RegistryBudgetError: the projection exceeds the ceiling; nothing is recorded.
        """
        with self._registry.transaction():
            used = self.used
            pending = self.pending
            requested = self._requested(canonical_hash)
            decision = budget_decision(
                unique_evaluations_used=used,
                pending_authorizations=pending,
                requested_unique_evaluations=requested,
                ceiling=self._ceiling,
            )
            if not decision.allowed:
                raise RegistryBudgetError(
                    f"the evaluation would raise the campaign's authorized count to "
                    f"{decision.projected}, above the [G p.35] ceiling {decision.ceiling} "
                    f"(used {decision.unique_evaluations_used}, pending "
                    f"{decision.pending_authorizations}, distinct hashes added "
                    f"{decision.requested_unique_evaluations})",
                    RefusalCode.BUDGET_CEILING_EXCEEDED,
                )
            if requested == 1:
                self._registry.append_event(
                    entity_type="campaign",
                    entity_id=self._campaign_id,
                    from_state=None,
                    to_state=_AUTHORIZED_STATE,
                    payload={"canonical_hash": canonical_hash},
                    code_commit=code_commit,
                )
        return decision


# ---------------------------------------------------------------------------
# Result arrays: compressed columns under data/, pointers/checksums in the DB
# ---------------------------------------------------------------------------


class ResultsUnreadableError(RuntimeError):
    """A stored result array does not match its pointer; ``code`` is ``RESULTS_UNREADABLE``."""

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ArrayIntegrity:
    """The verdict of comparing a stored array with its pointer."""

    ok: bool
    code: RefusalCode | None
    trial_marker: str | None
    observed_sha256: str
    observed_bytes: int
    observed_row_count: int | None


def array_integrity(
    *,
    recorded_sha256: str,
    recorded_row_count: int,
    observed_sha256: str,
    observed_bytes: int,
    observed_row_count: int | None = None,
) -> ArrayIntegrity:
    """Compare a stored array's observed bytes and row count with its recorded pointer.

    A mismatch in the checksum **or** in the row count marks the trial ``results_unreadable`` and
    raises; it is never silently skipped (`[G p.26]` pointers/checksums; `[G p.7]` a stale cache
    fails visibly). The row count is only compared when it is known.
    """
    mismatch = observed_sha256 != recorded_sha256 or (
        observed_row_count is not None and observed_row_count != recorded_row_count
    )
    if mismatch:
        return ArrayIntegrity(
            ok=False,
            code=RefusalCode.RESULTS_UNREADABLE,
            trial_marker=RESULTS_UNREADABLE_MARKER,
            observed_sha256=observed_sha256,
            observed_bytes=observed_bytes,
            observed_row_count=observed_row_count,
        )
    return ArrayIntegrity(
        ok=True,
        code=None,
        trial_marker=None,
        observed_sha256=observed_sha256,
        observed_bytes=observed_bytes,
        observed_row_count=observed_row_count,
    )


@dataclass(frozen=True)
class ArrayPointer:
    """One row of ``result_array``: how a trial's stored series is addressed."""

    array_id: int
    attempt_id: str
    trial_id: str
    column_name: str
    path: str
    sha256: str
    byte_count: int
    row_count: int
    calendar_version: str

    def as_database_pointer(self) -> dict[str, object]:
        """The pointer object a record-group row embeds (`[G p.26]` Results cell)."""
        return {
            "path": self.path,
            "sha256": self.sha256,
            "row_count": self.row_count,
            "column": self.column_name,
            "calendar_version": self.calendar_version,
        }


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class ResultArrayStore:
    """Per-trial daily return series as compressed Parquet under a caller-supplied root.

    There is deliberately **no delete or overwrite path**: `[G p.26]` keeps every evaluated
    candidate's returns while its family can still be analyzed, not only the winners. Recording the
    same ``(attempt_id, column_name)`` twice is refused by the append-only insert guard.
    """

    def __init__(self, registry: Registry, root: Path) -> None:
        self._registry = registry
        self._root = Path(root)

    @property
    def root(self) -> Path:
        """The directory result arrays are written under."""
        return self._root

    def path_for(self, campaign_id: str, attempt_id: str, column_name: str) -> Path:
        """The deterministic path of one array.

        ``<root>/<campaign>/<attempt>_<column>.parquet``.
        """
        return self._root / campaign_id / f"{attempt_id}_{column_name}.parquet"

    def record(
        self,
        *,
        attempt_id: str,
        trial_id: str,
        campaign_id: str,
        column_name: str,
        dates: Sequence[str],
        values: Sequence[str],
        calendar_version: str,
        code_commit: str,
    ) -> ArrayPointer:
        """Write one compressed array and store its pointer; returns the pointer.

        Args:
            attempt_id: the attempt that owns the array.
            trial_id: the specification the attempt evaluated.
            campaign_id: the owning campaign (part of the path).
            column_name: ``gross_return`` or ``net_return``.
            dates: the calendar dates, quoted ``YYYY-MM-DD``.
            values: exact decimal strings, one per date (no float ever reaches the file).
            calendar_version: the calendar version the dates belong to.
            code_commit: the commit recorded on the pointer row.

        Raises:
            ValueError: the lengths differ, or a date or value is not a non-empty string.
            sqlite3.IntegrityError: the pointer already exists (append-only).
        """
        if column_name not in ARRAY_COLUMNS:
            raise ValueError(
                f"column_name must be one of {list(ARRAY_COLUMNS)}, got {column_name!r}"
            )
        if len(dates) != len(values):
            raise ValueError(f"{len(dates)} dates but {len(values)} values")
        if not dates:
            raise ValueError("an empty array is not stored; a missing series is null with a reason")
        for date in dates:
            if not isinstance(date, str) or not date:
                raise ValueError(f"dates must be non-empty strings, got {date!r}")
        for value in values:
            if not isinstance(value, str) or not value:
                raise ValueError(
                    f"values must be exact decimal strings, got {value!r} (no float is stored)"
                )
        path = self.path_for(campaign_id, attempt_id, column_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        frame = pl.DataFrame({"date": list(dates), "value": list(values)})
        frame.write_parquet(path, compression="zstd")
        digest, size = _sha256_file(path)
        with self._registry.transaction():
            cursor = self._registry._conn.execute(
                "INSERT INTO result_array (attempt_id, trial_id, column_name, path, sha256, "
                "byte_count, row_count, calendar_version, created_at_utc, code_commit) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attempt_id,
                    trial_id,
                    column_name,
                    str(path),
                    digest,
                    size,
                    len(dates),
                    calendar_version,
                    to_utc_iso_z(self._registry.now_utc()),
                    code_commit,
                ),
            )
            array_id = int(cursor.lastrowid or 0)
        return ArrayPointer(
            array_id=array_id,
            attempt_id=attempt_id,
            trial_id=trial_id,
            column_name=column_name,
            path=str(path),
            sha256=digest,
            byte_count=size,
            row_count=len(dates),
            calendar_version=calendar_version,
        )

    def get(self, array_id: int) -> ArrayPointer | None:
        """The pointer with this id, or ``None``."""
        row = self._registry._conn.execute(
            "SELECT array_id, attempt_id, trial_id, column_name, path, sha256, byte_count, "
            "row_count, calendar_version FROM result_array WHERE array_id = ?",
            (array_id,),
        ).fetchone()
        return None if row is None else _pointer_from_row(row)

    def find(self, attempt_id: str, column_name: str) -> ArrayPointer | None:
        """The pointer for one attempt's column, or ``None``."""
        row = self._registry._conn.execute(
            "SELECT array_id, attempt_id, trial_id, column_name, path, sha256, byte_count, "
            "row_count, calendar_version FROM result_array "
            "WHERE attempt_id = ? AND column_name = ?",
            (attempt_id, column_name),
        ).fetchone()
        return None if row is None else _pointer_from_row(row)

    def verify(self, pointer: ArrayPointer, *, code_commit: str) -> ArrayIntegrity:
        """Verify a stored array against its pointer, recording and raising on a mismatch.

        Raises:
            ResultsUnreadableError: the array is torn, truncated, re-encoded or has a different row
                count; the trial is marked ``results_unreadable`` in an appended
                ``result_array_integrity`` row before the error is raised.
        """
        path = Path(pointer.path)
        if not path.is_file():
            integrity = array_integrity(
                recorded_sha256=pointer.sha256,
                recorded_row_count=pointer.row_count,
                observed_sha256="",
                observed_bytes=0,
                observed_row_count=None,
            )
        else:
            digest, size = _sha256_file(path)
            observed_rows = pl.read_parquet(path).height if digest == pointer.sha256 else None
            integrity = array_integrity(
                recorded_sha256=pointer.sha256,
                recorded_row_count=pointer.row_count,
                observed_sha256=digest,
                observed_bytes=size,
                observed_row_count=observed_rows,
            )
        if integrity.ok:
            return integrity
        with self._registry.transaction():
            self._registry._conn.execute(
                "INSERT INTO result_array_integrity (array_id, trial_id, code, trial_marker, "
                "recorded_sha256, observed_sha256, recorded_row_count, observed_row_count, "
                "observed_bytes, detected_at_utc, code_commit) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pointer.array_id,
                    pointer.trial_id,
                    str(integrity.code),
                    str(integrity.trial_marker),
                    pointer.sha256,
                    integrity.observed_sha256,
                    pointer.row_count,
                    integrity.observed_row_count,
                    integrity.observed_bytes,
                    to_utc_iso_z(self._registry.now_utc()),
                    code_commit,
                ),
            )
        raise ResultsUnreadableError(
            f"the result array {pointer.path!r} of trial {pointer.trial_id!r} does not match its "
            f"pointer (recorded sha256 {pointer.sha256}, observed {integrity.observed_sha256}); "
            f"the trial is marked {RESULTS_UNREADABLE_MARKER}",
            RefusalCode.RESULTS_UNREADABLE,
        )

    def read(self, pointer: ArrayPointer, *, code_commit: str) -> tuple[tuple[str, str], ...]:
        """Verify then return the ``(date, value)`` rows of a stored array."""
        self.verify(pointer, code_commit=code_commit)
        frame = pl.read_parquet(pointer.path)
        return tuple(zip(frame["date"].to_list(), frame["value"].to_list(), strict=True))


def _pointer_from_row(row: sqlite3.Row) -> ArrayPointer:
    return ArrayPointer(
        array_id=int(row["array_id"]),
        attempt_id=str(row["attempt_id"]),
        trial_id=str(row["trial_id"]),
        column_name=str(row["column_name"]),
        path=str(row["path"]),
        sha256=str(row["sha256"]),
        byte_count=int(row["byte_count"]),
        row_count=int(row["row_count"]),
        calendar_version=str(row["calendar_version"]),
    )


def record_result_array(
    store: ResultArrayStore,
    *,
    attempt_id: str,
    trial_id: str,
    campaign_id: str,
    dates: Sequence[str],
    gross_returns: Sequence[str],
    net_returns: Sequence[str],
    calendar_version: str,
    code_commit: str,
) -> Mapping[str, ArrayPointer]:
    """Write both `[G p.26]` return columns of one attempt and return their pointers by column."""
    return {
        column: store.record(
            attempt_id=attempt_id,
            trial_id=trial_id,
            campaign_id=campaign_id,
            column_name=column,
            dates=dates,
            values=values,
            calendar_version=calendar_version,
            code_commit=code_commit,
        )
        for column, values in (
            ("gross_return", gross_returns),
            ("net_return", net_returns),
        )
    }


# ---------------------------------------------------------------------------
# The per-campaign reproducibility receipt [G p.26]
# ---------------------------------------------------------------------------


def uv_lock_sha256(path: Path) -> str:
    """SHA-256 of ``uv.lock`` (the environment lockfile the receipt records)."""
    digest, _size = _sha256_file(Path(path))
    return digest


def canonical_mapping_sha256(value: Mapping[str, object]) -> str:
    """SHA-256 of the canonical JSON of a mapping (used for the source schema mappings)."""
    return hashlib.sha256(canonical_json(dict(value)).encode()).hexdigest()


@dataclass(frozen=True)
class CampaignReceipt:
    """A campaign's dependency manifest plus its machine-readable decision table.

    The manifest is the hashed evidence. The recording time is **not** part of it: it is a column of
    the receipt row, so re-running the same campaign reproduces the same manifest hash
    (`[G p.26]` "Re-running a deterministic fixture should reproduce its hash").
    """

    campaign_id: str
    snapshot_ids: tuple[str, ...]
    release_ids: tuple[str, ...]
    uv_lock_sha256: str
    calendar_version: str
    schema_mappings_sha256: str
    spec_sha256: str
    code_commit: str
    decision_table: Mapping[str, object] = field(default_factory=dict)

    def manifest(self) -> dict[str, object]:
        """The manifest object: every dependency, resolved."""
        return {
            "calendar_version": self.calendar_version,
            "campaign_id": self.campaign_id,
            "code_commit": self.code_commit,
            "decision_table": dict(self.decision_table),
            "release_ids": list(self.release_ids),
            "schema_mappings_sha256": self.schema_mappings_sha256,
            "snapshot_ids": list(self.snapshot_ids),
            "spec_sha256": self.spec_sha256,
            "uv_lock_sha256": self.uv_lock_sha256,
        }

    def manifest_sha256(self) -> str:
        """SHA-256 of the canonical JSON of the manifest (lowercase hex)."""
        return hashlib.sha256(canonical_json(self.manifest()).encode()).hexdigest()


def record_campaign_receipt(
    registry: Registry, receipt: CampaignReceipt, *, code_commit: str
) -> str:
    """Append the campaign's receipt row and return the manifest digest.

    Raises:
        sqlite3.IntegrityError: the campaign already has a receipt (append-only).
    """
    manifest = receipt.manifest()
    digest = receipt.manifest_sha256()
    with registry.transaction():
        registry._conn.execute(
            "INSERT INTO campaign_receipt (campaign_id, snapshot_ids_json, release_ids_json, "
            "uv_lock_sha256, calendar_version, schema_mappings_sha256, spec_sha256, code_commit, "
            "decision_table_json, manifest_json, manifest_sha256, created_at_utc) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                receipt.campaign_id,
                canonical_json(list(receipt.snapshot_ids)),
                canonical_json(list(receipt.release_ids)),
                receipt.uv_lock_sha256,
                receipt.calendar_version,
                receipt.schema_mappings_sha256,
                receipt.spec_sha256,
                receipt.code_commit,
                canonical_json(dict(receipt.decision_table)),
                canonical_json(manifest),
                digest,
                to_utc_iso_z(registry.now_utc()),
            ),
        )
    return digest


def get_campaign_receipt(registry: Registry, campaign_id: str) -> CampaignReceipt | None:
    """The recorded receipt of a campaign, or ``None``."""
    row = registry._conn.execute(
        "SELECT campaign_id, snapshot_ids_json, release_ids_json, uv_lock_sha256, "
        "calendar_version, schema_mappings_sha256, spec_sha256, code_commit, decision_table_json "
        "FROM campaign_receipt WHERE campaign_id = ?",
        (campaign_id,),
    ).fetchone()
    if row is None:
        return None
    return CampaignReceipt(
        campaign_id=str(row["campaign_id"]),
        snapshot_ids=tuple(json.loads(str(row["snapshot_ids_json"]))),
        release_ids=tuple(json.loads(str(row["release_ids_json"]))),
        uv_lock_sha256=str(row["uv_lock_sha256"]),
        calendar_version=str(row["calendar_version"]),
        schema_mappings_sha256=str(row["schema_mappings_sha256"]),
        spec_sha256=str(row["spec_sha256"]),
        code_commit=str(row["code_commit"]),
        decision_table=json.loads(str(row["decision_table_json"])),
    )


def iter_result_arrays(registry: Registry, campaign_id: str) -> Iterable[ArrayPointer]:
    """Every stored array of a campaign's attempts, in insertion order."""
    rows = registry._conn.execute(
        "SELECT array_id, attempt_id, trial_id, column_name, path, sha256, byte_count, row_count, "
        "calendar_version FROM result_array WHERE attempt_id IN "
        "(SELECT attempt_id FROM trial_attempt WHERE campaign_id = ?) ORDER BY array_id",
        (campaign_id,),
    ).fetchall()
    return tuple(_pointer_from_row(row) for row in rows)
