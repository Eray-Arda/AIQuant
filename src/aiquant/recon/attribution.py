"""The [G p.12] fixed-order outlier attribution and the matched-input slow-reference diagnostic.

[G p.12]: "For each outlier month, attribute the difference in a fixed order: data availability,
universe membership, corporate action or terminal return, signal value, rank/breakpoint, weight,
execution date, then cost. Re-run a matched-input small universe in a slow reference implementation.
This is more informative than tuning a lookback until correlation rises."

The order is :data:`ATTRIBUTION_ORDER` and it is enforced **structurally**, not by convention:
:func:`attribute_month` is a fold over that tuple and it stops at the first step that claims the
month, so the returned record holds exactly the steps that were consulted. A later step can never
decide a month whose earlier step claimed it, and no caller can pass a different order —
:func:`attribute_month` takes no order argument and :data:`ATTRIBUTION_ORDER` is a tuple.

The evidence of each step is produced by the pipeline (the committed runner reports), never by
prose: the step records the raw field values it read (statuses, reason codes, detail codes, event
ids, counts, sessions, cost labels) alongside its verdict.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Final

from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario

__all__ = [
    "ATTRIBUTION_ORDER",
    "CORPORATE_ACTION_OR_TERMINAL_RETURN",
    "COST",
    "DATA_AVAILABILITY",
    "EXECUTION_DATE",
    "MATCHED_INPUTS_UNAVAILABLE",
    "RANK_OR_BREAKPOINT",
    "SIGNAL",
    "UNIVERSE_MEMBERSHIP",
    "WEIGHT",
    "MonthAttribution",
    "MonthEvidence",
    "SmallUniverseDiagnostic",
    "StepOutcome",
    "attribute_month",
    "attribute_months",
    "rank_review_months",
    "small_universe_diagnostic",
]

#: The fixed order of [G p.12], verbatim and complete. Do not reorder.
DATA_AVAILABILITY: Final = "DATA_AVAILABILITY"
UNIVERSE_MEMBERSHIP: Final = "UNIVERSE_MEMBERSHIP"
CORPORATE_ACTION_OR_TERMINAL_RETURN: Final = "CORPORATE_ACTION_OR_TERMINAL_RETURN"
SIGNAL: Final = "SIGNAL"
RANK_OR_BREAKPOINT: Final = "RANK_OR_BREAKPOINT"
WEIGHT: Final = "WEIGHT"
EXECUTION_DATE: Final = "EXECUTION_DATE"
COST: Final = "COST"

ATTRIBUTION_ORDER: Final[tuple[str, ...]] = (
    DATA_AVAILABILITY,
    UNIVERSE_MEMBERSHIP,
    CORPORATE_ACTION_OR_TERMINAL_RETURN,
    SIGNAL,
    RANK_OR_BREAKPOINT,
    WEIGHT,
    EXECUTION_DATE,
    COST,
)

#: The refusal of the matched-input diagnostic when its inputs are not supplied.
MATCHED_INPUTS_UNAVAILABLE: Final = "MATCHED_INPUTS_UNAVAILABLE"

#: The detail codes that name a universe/leg-count constraint (phase 1/2a vocabulary).
_BELOW_MINIMUM_DETAILS: Final[frozenset[str]] = frozenset(
    {"BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"}
)
#: The statuses that mean "this factor-month has no return".
_UNAVAILABLE_STATUSES: Final[frozenset[str]] = frozenset({"MISSING", "holding_month_beyond_data"})
#: The segment tag of a flat segment (D69/U19); a decision inside it is an execution-date matter.
_FLAT_SEGMENT_TAG: Final = "FLAT_UNAVAILABLE"


@dataclass(frozen=True)
class MonthEvidence:
    """The raw pipeline evidence of one factor-month, as the committed reports publish it.

    Every field is read from a report; nothing here is derived and nothing is a judgement. The
    phase-2a fields come from ``reports/runner/performance.json`` and the account fields from
    ``reports/runner/account_performance.json``; either side may be absent (``None``), which is
    itself evidence.
    """

    month: str
    factor: str
    #: phase 2a (the ACADEMIC gross path)
    candidate_status: str | None = None
    candidate_reason_code: str | None = None
    candidate_details: tuple[str, ...] = ()
    candidate_present: bool = True
    terminal_event_count: int = 0
    terminal_event_ids: tuple[str, ...] = ()
    stale_mark_count: int = 0
    stale_mark_ids: tuple[str, ...] = ()
    holding_flag: str | None = None
    eligible_count: int | None = None
    leg_size: int | None = None
    affected_weight_count: int = 0
    #: the magnitude of the unresolved terminal exposure (U-R8): the gap between the highest and
    #: the lowest D55 track of the month, or ``None`` when the month has no scenario pair.
    recovery_spread: Fraction | None = None
    #: the recovery fractions of the side-by-side D55 scenarios, in report order (no headline).
    recovery_fractions: tuple[str, ...] = ()
    #: phase 2b (the ACCOUNT path)
    account_present: bool = False
    account_available: bool | None = None
    #: the account rows' own run status (``complete`` / ``unavailable`` / ``mixed``; D74/D77, D131),
    #: the evidence :attr:`account_available` is derived from.
    account_run_status: str | None = None
    account_reason_code: str | None = None
    account_details: tuple[str, ...] = ()
    account_segment_tag: str | None = None
    account_execution_session: str | None = None
    account_raise_codes: tuple[str, ...] = ()
    cost_scenario: str | None = None
    execution_cost: Fraction | None = None

    @property
    def key(self) -> tuple[str, str]:
        """``(month, factor)``: the identity of the month across both published reports."""
        return self.month, self.factor


@dataclass(frozen=True)
class StepOutcome:
    """One step of the fixed order: its verdict and the raw evidence it read."""

    step: str
    status: str
    reason: str
    evidence: Mapping[str, Any]


@dataclass(frozen=True)
class MonthAttribution:
    """The attribution of one outlier month by the fixed order (steps consulted, in order)."""

    month: str
    factor: str
    dominant_cause: str | None
    dominant_reason: str
    steps: tuple[StepOutcome, ...]

    @property
    def steps_evaluated(self) -> int:
        """How many steps of the order were consulted before the fold stopped."""
        return len(self.steps)

    @property
    def is_attributed(self) -> bool:
        """Whether some step of the fixed order claimed the month."""
        return self.dominant_cause is not None

    def consulted(self, step: str) -> bool:
        """Whether ``step`` appears among the consulted steps (false for every later step)."""
        return any(outcome.step == step for outcome in self.steps)


def _claim(step: str, reason: str, **evidence: Any) -> tuple[str, Mapping[str, Any]]:
    return reason, {"step": step, **evidence}


StepRule = Callable[[MonthEvidence], "tuple[str, Mapping[str, Any]] | None"]


def _data_availability(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 1: the month is absent from the comparison, or a side is missing/unavailable."""
    if not evidence.candidate_present:
        return _claim(
            DATA_AVAILABILITY,
            "the factor-month is absent from the phase-2a report",
            candidate_present=False,
        )
    if evidence.candidate_status in _UNAVAILABLE_STATUSES:
        return _claim(
            DATA_AVAILABILITY,
            f"the academic path has no return (status {evidence.candidate_status})",
            candidate_status=evidence.candidate_status,
            candidate_reason_code=evidence.candidate_reason_code,
            candidate_details=list(evidence.candidate_details),
        )
    if evidence.account_present and evidence.account_available is False:
        return _claim(
            DATA_AVAILABILITY,
            "the account path is unavailable for this factor-month",
            account_available=False,
            account_run_status=evidence.account_run_status,
            account_reason_code=evidence.account_reason_code,
            account_details=list(evidence.account_details),
            account_raise_codes=list(evidence.account_raise_codes),
        )
    return None


def _universe_membership(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 2: the universe or leg-count constraint withheld the rebalance."""
    codes = sorted(set(evidence.candidate_details) & _BELOW_MINIMUM_DETAILS)
    codes += [code for code in evidence.account_details if code in _BELOW_MINIMUM_DETAILS]
    if codes:
        return _claim(
            UNIVERSE_MEMBERSHIP,
            "the universe/leg-count constraint withheld the rebalance",
            detail_codes=sorted(set(codes)),
            eligible_count=evidence.eligible_count,
            leg_size=evidence.leg_size,
        )
    if evidence.eligible_count == 0 or evidence.leg_size == 0:
        return _claim(
            UNIVERSE_MEMBERSHIP,
            "the eligible count or the leg size is zero",
            eligible_count=evidence.eligible_count,
            leg_size=evidence.leg_size,
        )
    return None


def _corporate_action(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 3: an unresolved terminal exposure makes the month scenario-dependent (U-R8, D55)."""
    if evidence.terminal_event_count > 0:
        return _claim(
            CORPORATE_ACTION_OR_TERMINAL_RETURN,
            "an unresolved terminal exposure: the month is reported as the three D55 recovery "
            "scenarios side by side and no headline is selected",
            terminal_event_count=evidence.terminal_event_count,
            terminal_event_ids=list(evidence.terminal_event_ids),
            recovery_fractions=list(evidence.recovery_fractions),
            recovery_spread=(
                None if evidence.recovery_spread is None else str(evidence.recovery_spread)
            ),
        )
    return None


def _signal(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 4: the D79 (b) holding flag or a stale mark (D68, D78 U-R5/U-R6)."""
    if evidence.holding_flag is not None:
        return _claim(
            SIGNAL,
            "the D79 (b) holding flag is set for this holding month",
            holding_flag=evidence.holding_flag,
            stale_mark_count=evidence.stale_mark_count,
        )
    if evidence.stale_mark_count > 0:
        return _claim(
            SIGNAL,
            "the holding month carries stale marks (D68, D78 U-R5/U-R6)",
            stale_mark_count=evidence.stale_mark_count,
            stale_mark_ids=list(evidence.stale_mark_ids),
        )
    return None


def _rank_or_breakpoint(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 5: the rank/breakpoint constraint (the strict ``floor(0.2 N)`` leg size)."""
    leg_size = evidence.leg_size
    eligible = evidence.eligible_count
    if leg_size is None or eligible is None:
        return None
    if leg_size == int(eligible * 2 / 10):
        return None
    return _claim(
        RANK_OR_BREAKPOINT,
        "the published leg size differs from the strict floor(0.2 * eligible) breakpoint",
        eligible_count=eligible,
        leg_size=leg_size,
        expected_leg_size=int(eligible * 2 / 10),
    )


def _weight(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 6: affected leg weights were published for this month."""
    if evidence.affected_weight_count > 0:
        return _claim(
            WEIGHT,
            "the month publishes affected leg weights",
            affected_weight_count=evidence.affected_weight_count,
        )
    return None


def _execution_date(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 7: the decision sits in a flat segment, so the account had no position to execute.

    ``holding_month_beyond_data`` is deliberately NOT handled here: the holding month is not
    complete in the data, which step 1 (data availability) claims first, and a later step must never
    decide a month an earlier one already claimed.
    """
    if evidence.account_segment_tag == _FLAT_SEGMENT_TAG:
        return _claim(
            EXECUTION_DATE,
            "the decision sits in a flat segment: the account has no position to execute (U21)",
            account_segment_tag=evidence.account_segment_tag,
            account_execution_session=evidence.account_execution_session,
        )
    return None


def _cost(evidence: MonthEvidence) -> tuple[str, Mapping[str, Any]] | None:
    """Step 8: the cost scenario / charged execution cost explains the month."""
    if evidence.execution_cost is not None and evidence.execution_cost != 0:
        return _claim(
            COST,
            "execution costs were charged in this month",
            cost_scenario=evidence.cost_scenario,
            execution_cost=str(evidence.execution_cost),
        )
    return None


#: The step rules in the fixed order. The fold reads them in :data:`ATTRIBUTION_ORDER`, so this
#: mapping is a lookup, never an ordering: the order lives in exactly one place.
_STEP_RULES: Final[Mapping[str, StepRule]] = {
    DATA_AVAILABILITY: _data_availability,
    UNIVERSE_MEMBERSHIP: _universe_membership,
    CORPORATE_ACTION_OR_TERMINAL_RETURN: _corporate_action,
    SIGNAL: _signal,
    RANK_OR_BREAKPOINT: _rank_or_breakpoint,
    WEIGHT: _weight,
    EXECUTION_DATE: _execution_date,
    COST: _cost,
}

_ABSTAIN_REASONS: Final[Mapping[str, str]] = {
    DATA_AVAILABILITY: "the month is present and every published side is available",
    UNIVERSE_MEMBERSHIP: "no universe or leg-count constraint is recorded",
    CORPORATE_ACTION_OR_TERMINAL_RETURN: "no terminal event is recorded",
    SIGNAL: "no holding flag and no stale mark is recorded",
    RANK_OR_BREAKPOINT: "no breakpoint deviation is recorded",
    WEIGHT: "no affected leg weight is published",
    EXECUTION_DATE: "the decision is not in a flat segment and the holding month is complete",
    COST: "no execution cost is recorded",
}


def attribute_month(evidence: MonthEvidence) -> MonthAttribution:
    """Attribute one outlier month by the fixed order of [G p.12].

    The fold stops at the first claiming step, so :attr:`MonthAttribution.steps` holds exactly the
    steps that were consulted and a later step can never decide a month an earlier one claimed.
    There is no order argument: the order is :data:`ATTRIBUTION_ORDER`, and a step that does not
    claim the month is recorded as ``abstained`` with the reason it abstained.
    """
    outcomes: list[StepOutcome] = []
    dominant: str | None = None
    dominant_reason = "no step of the fixed order claims this month"
    for step in ATTRIBUTION_ORDER:
        rule = _STEP_RULES[step]
        verdict = rule(evidence)
        if verdict is None:
            outcomes.append(StepOutcome(step, "abstained", _ABSTAIN_REASONS[step], {}))
            continue
        reason, raw = verdict
        outcomes.append(StepOutcome(step, "claimed", reason, raw))
        dominant = step
        dominant_reason = reason
        break
    return MonthAttribution(
        month=evidence.month,
        factor=evidence.factor,
        dominant_cause=dominant,
        dominant_reason=dominant_reason,
        steps=tuple(outcomes),
    )


def attribute_months(evidences: Sequence[MonthEvidence]) -> tuple[MonthAttribution, ...]:
    """Attribute a sequence of outlier months, preserving the input order (no re-ranking here)."""
    return tuple(attribute_month(evidence) for evidence in evidences)


def rank_review_months(
    evidences: Sequence[MonthEvidence], *, count: int
) -> tuple[MonthEvidence, ...]:
    """The ``count`` largest result-driven outliers, deterministically ordered.

    The ranking quantity is the **unresolved-terminal-exposure spread** of U-R8 — the difference
    between the ``rho = 1.0`` and ``rho = 0.0`` D55 tracks of the same month — descending, with ties
    broken by earlier month and then by factor. A month with no scenario pair sorts last. This is a
    **declared diagnostic decomposition** ([G p.12]) and it is NOT a benchmark disagreement; the
    packet labels the two separately.
    """
    ordered = sorted(
        evidences,
        key=lambda item: (
            -(item.recovery_spread or Fraction(0)),
            item.month,
            item.factor,
        ),
    )
    return tuple(ordered[:count])


# --- the matched-input small-universe re-run (a diagnostic, never a tuning loop) -----------
@dataclass(frozen=True)
class SmallUniverseDiagnostic:
    """The outcome of the matched-input small-universe re-run through the slow reference engine."""

    status: str
    code: str | None
    reason: str
    asset_count: int | None
    session_count: int | None
    final_equity: Fraction | None
    max_abs_ledger_residual: Fraction | None
    labels: tuple[str, ...]


def small_universe_diagnostic(scenario: Scenario | None) -> SmallUniverseDiagnostic:
    """Re-run a matched-input small universe through the WP3 slow reference implementation.

    [G p.12] asks for this re-run as a DIAGNOSTIC: it isolates whether a difference is the engine or
    the inputs, and it is explicitly "more informative than tuning a lookback until correlation
    rises". This function is therefore pure and single-shot: it runs once, it returns the run's own
    numbers, and it never feeds a value back into the packet. When the matched inputs are not
    supplied (``None``) it refuses with :data:`MATCHED_INPUTS_UNAVAILABLE` rather than inventing a
    universe.
    """
    if scenario is None:
        return SmallUniverseDiagnostic(
            status="not_computable",
            code=MATCHED_INPUTS_UNAVAILABLE,
            reason="the matched inputs of the small universe are not available to this run",
            asset_count=None,
            session_count=None,
            final_equity=None,
            max_abs_ledger_residual=None,
            labels=(),
        )
    result = simulate(scenario, precision="exact")
    equities: list[Fraction] = []
    residuals: list[Fraction] = []
    for event in result.events:
        if event.get("type") != "close":
            continue
        equity = event.get("equity")
        if isinstance(equity, Fraction):
            equities.append(equity)
        identity = event.get("ledger_identity")
        if isinstance(identity, Mapping):
            residual = identity.get("residual")
            if isinstance(residual, Fraction):
                residuals.append(abs(residual))
    return SmallUniverseDiagnostic(
        status="computed",
        code=None,
        reason="the WP3 slow reference implementation re-ran the matched-input small universe",
        asset_count=len(scenario.assets),
        session_count=len(scenario.sessions),
        final_equity=equities[-1] if equities else None,
        max_abs_ledger_residual=max(residuals) if residuals else None,
        labels=tuple(result.labels),
    )
