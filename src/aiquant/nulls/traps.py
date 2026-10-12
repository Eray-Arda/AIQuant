"""The mandatory structural traps and the execution-delay sensitivity (C5, [G p.24]).

Design: ``specs/c5_design.md`` section 7. [G p.24] verbatim: "Modify future rows and confirm earlier
features/targets remain unchanged. Delay a filing or funding forecast and confirm eligibility moves.
Attempt a negative shift, centered window, full-sample scaler and holdout path read; each must be
rejected. Add an extra legitimate execution delay as a sensitivity check, but do not require
performance to decay smoothly: real signals can decay abruptly too."

Each trap is one named function returning a :class:`TrapOutcome`; the four "reject" traps plus the
future-row and delayed-forecast traps are the **C1 gate acceptance** (plan section 6 C5), and the
execution-delay sensitivity is C5's own additional obligation. Refusal codes are referenced from
C2's closed list and C1's list, never re-derived here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from typing import Final

from aiquant.holdout.seal import AccessContext, SealedAccessError, search_query
from aiquant.nulls.worlds.planted import PlantedEdgeWorld
from aiquant.nulls.worlds.zero_edge import ZeroEdgeWorld, zero_edge_world
from aiquant.search.dsl import (
    DslLimits,
    DslRefusalError,
    Refusal,
    ScalerFit,
    compile_with_folds,
    try_compile_source,
)
from aiquant.search.eval.world import (
    fill_instant_text,
    parse_instant_text,
    render_instant_text,
)

__all__ = [
    "DELAY_SENSITIVITY_HOURS",
    "TRAP_INJECTED_MILLI",
    "DelayedForecastOutcome",
    "ExecutionDelayOutcome",
    "FutureRowOutcome",
    "TrapOutcome",
    "centered_window_refusal",
    "delayed_funding_forecast",
    "execution_delay_sensitivity",
    "fill_instant_with_delay",
    "full_sample_scaler_refusal",
    "future_row_modification",
    "holdout_path_refusal",
    "negative_shift_refusal",
    "trap_suite",
]

#: The T1 injected cell change: AAA's day-8 tape cell 10 -> 20 (+10 milli; fixture T1).
TRAP_INJECTED_MILLI: Final = Fraction(10)
#: The T4 sensitivity: one extra hourly bar (the 02:00 open instead of the 01:00 open).
DELAY_SENSITIVITY_HOURS: Final = 1

#: The fixture's scaler attempt (T3c): a fit with no fold and no training segment.
FULL_SAMPLE_SCALER: Final = ScalerFit(
    fold_id=None, training_start_utc=None, training_end_utc=None, fitted_parameters=(("mean", "0"),)
)

#: A compiling strategy block used by the scaler trap (the trap is the fit's scope, not the text).
_SCALER_PROBE_SOURCE: Final = (
    "strategy: c5_scaler_probe_v1\n"
    "score: delta(close, days=1d)\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
)


@dataclass(frozen=True, slots=True)
class TrapOutcome:
    """One trap's outcome: its name, stage, code and owner (the plan section 6 C5 split)."""

    trap: str
    statement: str
    stage: str
    code: str | None
    owner: str
    observed: str

    @property
    def is_c1_gate_acceptance(self) -> bool:
        """Whether this trap belongs to the C1 gate acceptance list."""
        return self.owner == "C1_gate_acceptance"


@dataclass(frozen=True, slots=True)
class FutureRowOutcome:
    """T1: the affected/unaffected feature and label index sets after a future-row modification."""

    feature_window_index_set: Mapping[int, tuple[int, ...]]
    affected_feature_days: tuple[int, ...]
    unaffected_feature_days: tuple[int, ...]
    labels_affected: tuple[int, ...]
    labels_unaffected: tuple[int, ...]
    trail3_before: dict[int, Fraction]
    trail3_after: dict[int, Fraction]
    index_shifted: int


def trail3(tape_row: Sequence[Fraction], day_number: int) -> Fraction:
    """The 3-completed-day trailing log return at a 1-based day number (fixture T1's feature)."""
    if day_number < 3 or day_number > len(tape_row):
        raise ValueError(f"trail3 needs days 3..{len(tape_row)}; got {day_number}")
    return (tape_row[day_number - 3] + tape_row[day_number - 2] + tape_row[day_number - 1]) / 1000


def future_row_modification(world: ZeroEdgeWorld, *, symbol: str = "AAA") -> FutureRowOutcome:
    """T1: modify one future tape cell and confirm earlier features and targets are unchanged."""
    row = list(world.tape.row_of(symbol))
    days = len(row)
    modified = list(row)
    modified[-1] = row[-1] + TRAP_INJECTED_MILLI
    feature_days = tuple(range(3, days + 1))
    window_sets = {day: (day - 2, day - 1, day) for day in feature_days}
    affected = tuple(day for day in feature_days if days in window_sets[day])
    before = {day: trail3(row, day) for day in feature_days}
    after = {day: trail3(modified, day) for day in feature_days}
    changed = tuple(day for day in feature_days if before[day] != after[day])
    unchanged = tuple(day for day in feature_days if before[day] == after[day])
    # a label after day d is the day-(d+1) innovation: only the label holding the modified day
    # moves
    label_days = tuple(range(1, days))
    labels_affected = tuple(day for day in label_days if day + 1 >= days)
    labels_unaffected = tuple(day for day in label_days if day + 1 < days)
    if changed != affected or modified[-1] - row[-1] != TRAP_INJECTED_MILLI:
        raise AssertionError("T1: the affected feature set is not the modified cell's window")
    return FutureRowOutcome(
        feature_window_index_set=window_sets,
        affected_feature_days=changed,
        unaffected_feature_days=unchanged,
        labels_affected=labels_affected,
        labels_unaffected=labels_unaffected,
        trail3_before=before,
        trail3_after=after,
        index_shifted=days,
    )


@dataclass(frozen=True, slots=True)
class DelayedForecastOutcome:
    """T2: the eligibility movement caused by a delayed coverage forecast."""

    eligible_before: dict[str, bool]
    eligible_after: dict[str, bool]
    changed_decisions: tuple[str, ...]
    unchanged_decisions: tuple[str, ...]
    first_decision_seeing_the_delayed_forecast: str
    exclusion_reason: str


def delayed_funding_forecast(
    *,
    decisions: Sequence[str],
    expected_publication: str,
    actual_publication: str,
    base_eligible: bool = True,
    exclusion_reason: str = "mark_or_funding_coverage_missing",
) -> DelayedForecastOutcome:
    """T2: delay a coverage forecast and confirm eligibility moves at the right decision.

    The pre-delay ledger is a **declared** input (the fixture: "the gate's coverage condition is
    evaluated on the coverage LEDGER as of the decision, and the pre-delay ledger carries the
    instrument as covered"): ``base_eligible`` is that ledger's cell. The post-delay ledger applies
    the strict instant rule: the forecast exists at a decision only when its publication instant
    is
    strictly before the decision instant (PD19/D86) — so the change lands at the first decision
    after the delayed publication and never one decision early.
    """
    del expected_publication  # the pre-delay ledger is declared, not re-derived (fixture T2)
    publication = parse_instant_text(actual_publication)
    before: dict[str, bool] = {}
    after: dict[str, bool] = {}
    for decision in decisions:
        decision_instant = parse_instant_text(f"{decision}T00:00:00.000Z")
        before[decision] = base_eligible
        after[decision] = base_eligible and publication < decision_instant
    changed = tuple(decision for decision in decisions if before[decision] != after[decision])
    unchanged = tuple(decision for decision in decisions if before[decision] == after[decision])
    seeing = tuple(
        decision
        for decision in decisions
        if parse_instant_text(f"{decision}T00:00:00.000Z") > publication
    )
    if not seeing:
        raise ValueError("T2: no decision sees the delayed forecast")
    # The "not before" half of the trap: coverage is restored only at the first decision **strictly
    # after** the delayed publication, and the decisions strictly before the first change are
    # byte-identical (their rows do not move one decision early).
    first_restored = min(decision for decision in decisions if after[decision] is True)
    if first_restored != min(seeing):
        raise AssertionError(
            "T2: coverage is restored before the first decision after the delayed publication"
        )
    if any(decision >= min(seeing) for decision in unchanged) and not all(
        before[decision] == after[decision] for decision in unchanged
    ):  # pragma: no cover - unchanged is defined by equality
        raise AssertionError("T2: an unchanged decision differs before and after the delay")
    return DelayedForecastOutcome(
        eligible_before=before,
        eligible_after=after,
        changed_decisions=changed,
        unchanged_decisions=unchanged,
        first_decision_seeing_the_delayed_forecast=min(seeing),
        exclusion_reason=exclusion_reason,
    )


def negative_shift_refusal(*, limits: DslLimits) -> Refusal:
    """T3a: ``lag(ret_1d, -1)`` refuses with C2's ``NEGATIVE_SHIFT``."""
    return _refusal_of("score: lag(ret_1d, -1)", limits=limits)


def centered_window_refusal(*, limits: DslLimits) -> Refusal:
    """T3b: a centred rolling window refuses with C2's ``CENTERED_ROLLING_WINDOW``."""
    return _refusal_of("score: trailing_mean(close, days=3, center=true)", limits=limits)


def full_sample_scaler_refusal(
    *,
    limits: DslLimits,
    scaler: ScalerFit = FULL_SAMPLE_SCALER,
    sample_start_utc: str = "2024-01-01",
    sample_end_utc: str = "2025-12-31",
) -> Refusal:
    """T3c: a full-sample scaler refuses with ``SCALER_NOT_FOLD_SCOPED`` at ``limit_check``.

    The site is the compiler's fold check (C5-A4): the trap's declaration is what is refused, so the
    refusal happens at compile time, before any feature is read.
    """
    try:
        compile_with_folds(
            _SCALER_PROBE_SOURCE,
            limits=limits,
            scaler_fits=(scaler,),
            sample_start_utc=sample_start_utc,
            sample_end_utc=sample_end_utc,
        )
    except DslRefusalError as exc:
        return exc.refusal
    raise AssertionError("T3c: the full-sample scaler compiled; the fold check did not fire")


def holdout_path_refusal(
    *, context: AccessContext, target: Path, sealed_root: Path
) -> SealedAccessError:
    """T3d: a search-context read of the sealed path refuses (C1's seal)."""
    try:
        search_query(context, target, sealed_root=sealed_root)
    except SealedAccessError as exc:
        return exc
    raise AssertionError("T3d: a search-context read of the sealed path returned a path")


def fill_instant_with_delay(decision_day: str, *, delay_hours: int) -> str:
    """The fill instant of the PD20/D83 convention with an extra legitimate delay.

    ``delay_hours = 1`` is the frozen convention (the 01:00 open); ``2`` is the sensitivity (the
    02:00 open). The primary instant is asserted against the evaluator's own helper so the two
    cannot drift apart.
    """
    if delay_hours < 1:
        raise ValueError("the execution delay is at least one hour (PD20/D83)")
    with_delay = render_instant_text(
        parse_instant_text(decision_day + "T00:00:00.000Z") + timedelta(hours=delay_hours)
    )
    if delay_hours == 1 and with_delay != fill_instant_text(decision_day):
        raise AssertionError("the primary fill instant contradicts the evaluator's own convention")
    return with_delay


@dataclass(frozen=True, slots=True)
class ExecutionDelayOutcome:
    """T4: the execution-delay sensitivity, with the reporting obligation and no decay assertion."""

    primary_fill_rule: str
    sensitivity_fill_rule: str
    delay_increase_hours: int
    primary_fill_instant: str
    sensitivity_fill_instant: str
    intraday_flat_declaration: bool
    report_the_sensitivity_outcome: bool
    report_the_primary_outcome_beside_it: bool
    assert_smooth_decay: bool
    assert_any_particular_decay: bool


def execution_delay_sensitivity(*, decision_day: str = "2026-06-06") -> ExecutionDelayOutcome:
    """T4: one extra hourly bar as a sensitivity; the decay shape is reported, never required."""
    primary = fill_instant_with_delay(decision_day, delay_hours=1)
    sensitivity = fill_instant_with_delay(decision_day, delay_hours=2)
    return ExecutionDelayOutcome(
        primary_fill_rule="the open of the hourly bar whose open_time = decision + 1 hour",
        sensitivity_fill_rule="the open of the hourly bar whose open_time = decision + 2 hours",
        delay_increase_hours=DELAY_SENSITIVITY_HOURS,
        primary_fill_instant=primary,
        sensitivity_fill_instant=sensitivity,
        intraday_flat_declaration=True,
        report_the_sensitivity_outcome=True,
        report_the_primary_outcome_beside_it=True,
        assert_smooth_decay=False,
        assert_any_particular_decay=False,
    )


def _refusal_of(source: str, *, limits: DslLimits) -> Refusal:
    refusal = try_compile_source(source, limits=limits)
    if not isinstance(refusal, Refusal):
        raise AssertionError(f"the trap source compiled: {source!r}")
    return refusal


def trap_suite(
    *,
    limits: DslLimits,
    context: AccessContext,
    sealed_root: Path,
    sealed_target: Path,
    world: ZeroEdgeWorld | None = None,
    planted: PlantedEdgeWorld | None = None,
) -> tuple[TrapOutcome, ...]:
    """Run the six mandatory traps and the delay sensitivity; one outcome each.

    ``planted`` is consumed only to keep the signature honest about which worlds the traps touch
    (T1/T4 use the W-ZE tape; T3c/T3d are construct-level traps); it is unused by design.
    """
    del planted
    ze = world if world is not None else zero_edge_world()
    t1 = future_row_modification(ze)
    t2 = delayed_funding_forecast(
        decisions=("2026-07-03", "2026-07-04", "2026-07-05", "2026-07-06"),
        expected_publication="2026-07-04T12:00:00.000Z",
        actual_publication="2026-07-05T12:00:00.000Z",
    )
    t3a = negative_shift_refusal(limits=limits)
    t3b = centered_window_refusal(limits=limits)
    t3c = full_sample_scaler_refusal(limits=limits)
    t3d = holdout_path_refusal(context=context, target=sealed_target, sealed_root=sealed_root)
    t4 = execution_delay_sensitivity()
    return (
        TrapOutcome(
            trap="T1_future_row_modification",
            statement="modify future rows and confirm earlier features/targets remain unchanged",
            stage="feature_recompute",
            code=None,
            owner="C1_gate_acceptance",
            observed=(
                f"affected feature days {list(t1.affected_feature_days)}; "
                f"unaffected {list(t1.unaffected_feature_days)}; "
                f"labels unaffected {list(t1.labels_unaffected)}"
            ),
        ),
        TrapOutcome(
            trap="T2_delayed_funding_forecast",
            statement="delay a filing or funding forecast and confirm eligibility moves",
            stage="eligibility_gate",
            code=t2.exclusion_reason,
            owner="C1_gate_acceptance",
            observed=(
                f"changed {list(t2.changed_decisions)}; unchanged "
                f"{list(t2.unchanged_decisions)}; first seeing "
                f"{t2.first_decision_seeing_the_delayed_forecast}"
            ),
        ),
        TrapOutcome(
            trap="T3a_negative_shift",
            statement="attempt a negative shift",
            stage=str(t3a.refused_at),
            code=str(t3a.code),
            owner="C1_gate_acceptance",
            observed=t3a.detail,
        ),
        TrapOutcome(
            trap="T3b_centered_window",
            statement="attempt a centered window",
            stage=str(t3b.refused_at),
            code=str(t3b.code),
            owner="C1_gate_acceptance",
            observed=t3b.detail,
        ),
        TrapOutcome(
            trap="T3c_full_sample_scaler",
            statement="attempt a full-sample scaler",
            stage=str(t3c.refused_at),
            code=str(t3c.code),
            owner="C1_gate_acceptance",
            observed=t3c.detail,
        ),
        TrapOutcome(
            trap="T3d_holdout_path_read",
            statement="attempt a holdout path read",
            stage="runtime_read",
            code=str(t3d.code),
            owner="C1_gate_acceptance",
            observed=str(t3d),
        ),
        TrapOutcome(
            trap="T4_execution_delay_sensitivity",
            statement="add an extra legitimate execution delay as a sensitivity check",
            stage="execution_convention",
            code=None,
            owner="C5_sensitivity",
            observed=(
                f"primary {t4.primary_fill_instant}; sensitivity {t4.sensitivity_fill_instant}; "
                "the decay shape is reported, never required"
            ),
        ),
    )
