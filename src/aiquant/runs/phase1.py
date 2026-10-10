"""Phase 1 of the runner: per-month counts and signal distributions. No return code path.

``run_phase1`` is the only entry point. For every decision date it builds the WP8 universe and the
typed gate, the exact month-end TR histories and daily close observations, runs the momentum and the
low-volatility formation WITH the gate, and records the published counts ([G p.9]: "Publish both the
eligible count and the fraction excluded each month") and the signal distributions ([G p.10]: "Plot
signal distributions and eligible counts before performance plots"), the stale-mark and terminal
counts of the following holding month (D68, D55) and the open-case counts (U-R12, D74/U26, U23).

Structural guarantees (tests enforce them):

* this module and everything it imports never use ``holding_period_returns``,
  ``academic_holding_result``, ``StaleMark``, ``TerminalEvent`` or an engine module, and no result
  type has a field that holds a return; the stages run in the fixed order of :data:`PHASE1_STAGES`;
* eligibility, ranking and legs are exact (``Fraction``, D53); the factor layer is the one tested
  against the WP9 / WP10 oracles.

``Phase1Parameters.from_spec`` reads the parameters from the FROZEN calibration spec
(``max_gap_sessions`` from ``history.lowvol_max_gap_sessions``, D37) and cross-checks every other
value the factor code hard-codes against the spec (a mismatch is a ``RunnerError`` before any data
is read).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import pairwise
from typing import Final

from aiquant.calendar import nyse
from aiquant.equity.calibration import CalibrationSpec, require_frozen
from aiquant.equity.liquidity import TRAILING_SESSIONS
from aiquant.equity.universe import (
    DOLLAR_VOLUME_MINIMUM_USD,
    PRICE_BAND_HALF_WIDTH_USD,
    PRICE_MINIMUM_USD,
    MonthUniverse,
)
from aiquant.factors.discontinuity import (
    EXCLUSION_CODE,
    EXCLUSION_DETAIL,
    EXCLUSION_REASON_CODE,
    HOLDING_FLAG_CODE,
    HOLDING_WINDOW_SPEC,
    LOWVOL_WINDOW_CLOSES,
    MOMENTUM_WINDOW_SPEC,
    PAIR_MEMBERSHIP_SPEC,
    PAIRS_SPEC,
    RATIO_FACTOR,
    REPORT_LISTS_FLAGGED_CASES,
    SPLIT_EXPLANATION_SPEC,
    STAGE_SPEC,
    DiscontinuityOutcome,
    DiscontinuityReadings,
    FlaggedSeries,
    MomentumWindow,
    PairConvention,
    UsableClose,
    WindowEdge,
    evaluate_window,
    flagged_series,
    lowvol_window_sessions,
    momentum_window,
)
from aiquant.factors.lowvol import (
    ANNUALISATION_SESSIONS,
    MIN_VALID_OBSERVATIONS,
    REQUIRED_CLOSES,
    WINDOW_RETURN_SLOTS,
    CloseObservation,
    LowVolDetail,
    LowVolFormation,
    LowVolResult,
    compute_lowvol,
    form_lowvol_portfolio_from_results,
)
from aiquant.factors.momentum import (
    RETURN_COUNT,
    ExclusionDetail,
    MomentumFormation,
    SignalResult,
    form_momentum_portfolio,
)
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.factors.portfolios import (
    LEG_FRACTION_DENOMINATOR,
    MIN_NAMES_PER_LEG,
    MIN_TOTAL_NAMES,
    LegName,
    RebalanceOutcome,
    Wp8Gate,
)
from aiquant.factors.tr_index import MissingMonth, PriceBasis
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.gate import build_wp8_gate
from aiquant.runs.histories import daily_observations, iter_security_rows, month_end_history
from aiquant.runs.holding import (
    BarIndex,
    HoldingDiscontinuity,
    classify_holding_discontinuity,
    classify_holding_month,
    no_valid_formation_close,
)
from aiquant.runs.numbers import summarize_exact
from aiquant.runs.open_cases import FlatPeriodPrecount, flat_period_precounts
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
    DiscontinuityMonth,
    DiscontinuityNameRecord,
    DiscontinuityPairRecord,
    FactorMonth,
    MonthResult,
    Phase1Result,
    SignalExclusions,
)
from aiquant.runs.world import RunnerWorld, month_universe

__all__ = ["PHASE1_STAGES", "Phase1Parameters", "run_phase1"]

#: The stages of phase 1 in the order they run; none of them is a return or performance stage.
PHASE1_STAGES: Final = (
    "universe",
    "gate",
    "histories",
    "formations",
    "counts_and_distributions",
    "holding_month_counts",
    "open_case_precounts",
)

Progress = Callable[[str], None]


def _fraction(text: object) -> Fraction:
    return Fraction(str(text))


@dataclass(frozen=True)
class Phase1Parameters:
    """The frozen-spec parameters of a phase-1 run and the values cross-checked against the code.

    ``checked`` maps each spec path to the value found (for the report header).
    """

    max_gap_sessions: int
    spec_sha256: str
    spec_status: str
    checked: Mapping[str, str]
    #: The FROZEN D81 readings of the price-discontinuity rule (D79), read from the spec.
    discontinuity: DiscontinuityReadings

    @classmethod
    def from_spec(cls, spec: CalibrationSpec) -> Phase1Parameters:
        """Read the parameters from a FROZEN spec and cross-check the code constants.

        Raises:
            CalibrationSpecNotFrozenError: the spec is not ``FROZEN_v2`` (D66, D81).
            RunnerError: a value of the spec differs from the constant the code uses.
        """
        require_frozen(spec)
        max_gap = spec.value("history.lowvol_max_gap_sessions")
        if isinstance(max_gap, bool) or not isinstance(max_gap, int) or max_gap < 0:
            raise RunnerError(
                f"history.lowvol_max_gap_sessions must be an int >= 0, got {max_gap!r}"
            )
        expected: dict[str, Fraction] = {
            "history.lowvol_min_valid_observations": Fraction(MIN_VALID_OBSERVATIONS),
            "history.lowvol_window_return_slots": Fraction(WINDOW_RETURN_SLOTS),
            "history.lowvol_required_closes": Fraction(REQUIRED_CLOSES),
            "history.lowvol_annualization_sessions": Fraction(ANNUALISATION_SESSIONS),
            "history.momentum_valid_monthly_returns": Fraction(RETURN_COUNT),
            "history.price_discontinuity.ratio": RATIO_FACTOR,
            "ranking_and_legs.min_total_names": Fraction(MIN_TOTAL_NAMES),
            "ranking_and_legs.min_names_per_leg": Fraction(MIN_NAMES_PER_LEG),
            "ranking_and_legs.leg_fraction": Fraction(1, LEG_FRACTION_DENOMINATOR),
            "screen.dollar_volume_window_sessions": Fraction(TRAILING_SESSIONS),
            "screen.dollar_volume_required_usable_sessions": Fraction(TRAILING_SESSIONS),
            "screen.price_minimum_usd": PRICE_MINIMUM_USD,
            "screen.band_half_width_usd_per_unit_factor": PRICE_BAND_HALF_WIDTH_USD,
            "screen.dollar_volume_minimum_usd": DOLLAR_VOLUME_MINIMUM_USD,
        }
        checked: dict[str, str] = {"history.lowvol_max_gap_sessions": str(max_gap)}
        for path, constant in expected.items():
            found = spec.value(path)
            if _fraction(found) != constant:
                raise RunnerError(
                    f"the frozen spec says {path} = {found!r} but the code uses {constant}: the "
                    "factor code does not read this value from the spec, so they must agree"
                )
            checked[path] = str(found)
        expected_text: dict[str, str] = {
            "history.price_discontinuity.momentum_window": MOMENTUM_WINDOW_SPEC,
            "history.price_discontinuity.pairs": PAIRS_SPEC,
            "history.price_discontinuity.pair_window_membership": PAIR_MEMBERSHIP_SPEC,
            "history.price_discontinuity.split_explanation": SPLIT_EXPLANATION_SPEC,
            "history.price_discontinuity.exclusion_reason_code": EXCLUSION_REASON_CODE,
            "history.price_discontinuity.exclusion_detail": EXCLUSION_DETAIL,
            "history.price_discontinuity.exclusion_code": EXCLUSION_CODE,
            "history.price_discontinuity.stage": STAGE_SPEC,
            "history.price_discontinuity.holding_flag": HOLDING_FLAG_CODE,
            "history.price_discontinuity.holding_window": HOLDING_WINDOW_SPEC,
        }
        for path_text, constant_text in expected_text.items():
            found_text = spec.value(path_text)
            if str(found_text) != constant_text:
                raise RunnerError(
                    f"the frozen spec says {path_text} = {found_text!r} but the code uses "
                    f"{constant_text!r}: the D79 readings are frozen (D81), so they must agree"
                )
            checked[path_text] = str(found_text)
        reporting = spec.value("history.price_discontinuity.report_lists_flagged_cases")
        if reporting is not REPORT_LISTS_FLAGGED_CASES:
            raise RunnerError(
                "history.price_discontinuity.report_lists_flagged_cases must be "
                f"{REPORT_LISTS_FLAGGED_CASES!r} (D79 (c), D81), got {reporting!r}"
            )
        checked["history.price_discontinuity.report_lists_flagged_cases"] = str(reporting)
        if LOWVOL_WINDOW_CLOSES != REQUIRED_CLOSES:
            raise RunnerError(
                f"the discontinuity low-vol window uses {LOWVOL_WINDOW_CLOSES} closes but the "
                f"low-vol signal uses {REQUIRED_CLOSES}"
            )
        return cls(
            max_gap_sessions=max_gap,
            spec_sha256=spec.sha256,
            spec_status=str(spec.value("metadata.status")),
            checked=dict(sorted(checked.items())),
            discontinuity=DiscontinuityReadings(
                momentum_window=MomentumWindow(
                    str(spec.value("history.price_discontinuity.momentum_window"))
                ),
                pairs=PairConvention(str(spec.value("history.price_discontinuity.pairs"))),
                edge=WindowEdge(
                    str(spec.value("history.price_discontinuity.pair_window_membership"))
                ),
            ),
        )


def _validate_dates(world: RunnerWorld, dates: Sequence[date]) -> tuple[date, ...]:
    ordered = tuple(dates)
    if not ordered:
        raise RunnerError("a run needs at least one decision date")
    if any(a >= b for a, b in pairwise(ordered)):
        raise RunnerError("decision dates must be strictly ascending")
    for day in ordered:
        if not (world.export_first_date <= day <= world.export_last_date):
            raise RunnerError(f"decision date {day} is outside the data window")
        if month_end_session(month_ordinal(day.year, day.month)) != day:
            raise RunnerError(f"decision date {day} is not the last NYSE session of its month")
    return ordered


def _momentum_month(
    formation: MomentumFormation,
) -> tuple[SignalExclusions, tuple[str, ...], list[Fraction]]:
    reasons: dict[str, int] = {}
    details: dict[str, int] = {}
    for result in formation.signal_exclusions:
        if result.reason is not None:
            reasons[result.reason.value] = reasons.get(result.reason.value, 0) + 1
        if result.detail is not None:
            details[result.detail.value] = details.get(result.detail.value, 0) + 1
    exclusions = SignalExclusions(
        count=len(formation.signal_exclusions),
        by_reason_code=dict(sorted(reasons.items())),
        by_detail=dict(sorted(details.items())),
        ids=tuple(r.security_id for r in formation.signal_exclusions),
    )
    ranked = tuple(sorted(r.security_id for r in formation.signals if r.eligible))
    values = [r.signal for r in formation.signals if r.signal is not None]
    return exclusions, ranked, values


def _lowvol_month(
    formation: LowVolFormation,
) -> tuple[SignalExclusions, tuple[str, ...], list[Fraction]]:
    reasons: dict[str, int] = {}
    details: dict[str, int] = {}
    for result in formation.signal_exclusions:
        if result.reason_code is not None:
            reasons[result.reason_code.value] = reasons.get(result.reason_code.value, 0) + 1
        for detail in result.details:
            details[detail.value] = details.get(detail.value, 0) + 1
    exclusions = SignalExclusions(
        count=len(formation.signal_exclusions),
        by_reason_code=dict(sorted(reasons.items())),
        by_detail=dict(sorted(details.items())),
        ids=tuple(r.security_id for r in formation.signal_exclusions),
    )
    ranked = tuple(sorted(r.security_id for r in formation.results if r.eligible))
    values = [r.variance_annualised for r in formation.results if r.variance_annualised is not None]
    return exclusions, ranked, values


def _legs(formation: MomentumFormation | LowVolFormation) -> tuple[str, ...] | None:
    rebalance = formation.rebalance
    if not rebalance.available or rebalance.winners is None or rebalance.losers is None:
        return None
    return (*rebalance.winners, *rebalance.losers)


def _positions(rebalance: RebalanceOutcome) -> dict[str, LegName] | None:
    """The ranking legs by name of an available rebalance (``None`` when unavailable)."""
    if not rebalance.available:
        return None
    return {ranked.id: ranked.leg for ranked in rebalance.ranking}


def _usable_closes(observations: Mapping[date, CloseObservation]) -> tuple[UsableClose, ...]:
    """The usable closes of one security (R3a): a positive exact close, ascending by session.

    A stale bar (Volume 0, D64) is still a usable close; a missing quote or a non-positive close is
    never a price and is skipped (a pair may span it under the consecutive-usable reading).
    """
    out: list[UsableClose] = []
    for session, observation in observations.items():
        close = observation.close_split_adjusted
        if close is not None and close > 0:
            out.append(UsableClose(session, close))
    return tuple(out)


def _pair_records(
    outcome: DiscontinuityOutcome, *, unexplained_only: bool = False
) -> tuple[DiscontinuityPairRecord, ...]:
    """The published pairs of one evaluation (the decisive ones only when asked)."""
    return tuple(
        DiscontinuityPairRecord(
            prev_session=evaluation.pair.prev_session,
            session=evaluation.pair.session,
            ratio=evaluation.pair.ratio,
            adjacent_sessions=evaluation.pair.adjacent_sessions,
            explained=evaluation.pair.explained,
            decisive=evaluation.decisive,
        )
        for evaluation in outcome.evaluations
        if not unexplained_only or evaluation.decisive
    )


def _momentum_record(
    outcome: DiscontinuityOutcome, result: SignalResult[Fraction]
) -> DiscontinuityNameRecord:
    """The per-name D79 (a) record of the momentum factor (all failures listed, D81)."""
    history = result.missing_month_ends
    failed: tuple[str, ...] = (ExclusionDetail.MISSING_RETURN_IN_WINDOW.value,) if history else ()
    if result.discontinuity is not None:
        failed = (*failed, EXCLUSION_CODE)
    return DiscontinuityNameRecord(
        security_id=result.security_id,
        window_first_session=outcome.window_first_session,
        window_last_session=outcome.window_last_session,
        pairs=_pair_records(outcome),
        unexplained_pairs=_pair_records(outcome, unexplained_only=True),
        failed_tests=failed,
        history_reason_code=history[0].reason if history else None,
    )


def _lowvol_record(outcome: DiscontinuityOutcome, result: LowVolResult) -> DiscontinuityNameRecord:
    """The per-name D79 (a) record of the low-volatility factor (all failures listed, D81)."""
    history = tuple(
        detail.value
        for detail in result.details
        if detail is not LowVolDetail.PRICE_DISCONTINUITY_UNVERIFIED
    )
    failed: tuple[str, ...] = history
    if result.discontinuity is not None:
        failed = (*failed, EXCLUSION_CODE)
    if result.discontinuity is not None:
        history_reason = result.history_reason_code
    elif not result.eligible:
        history_reason = result.reason_code
    else:
        history_reason = None
    return DiscontinuityNameRecord(
        security_id=result.security_id,
        window_first_session=outcome.window_first_session,
        window_last_session=outcome.window_last_session,
        pairs=_pair_records(outcome),
        unexplained_pairs=_pair_records(outcome, unexplained_only=True),
        failed_tests=failed,
        history_reason_code=history_reason,
    )


def _discontinuity_records(
    factor: str,
    formation: MomentumFormation | LowVolFormation,
    outcomes: Mapping[str, DiscontinuityOutcome],
) -> tuple[DiscontinuityNameRecord, ...]:
    """The per-name D79 (a) records of one factor-date, ascending by id (D81: all failures)."""
    if factor == FACTOR_MOMENTUM:
        if not isinstance(formation, MomentumFormation):
            raise InvariantViolationError("the momentum factor must hold a MomentumFormation")
        by_id = {r.security_id: r for r in formation.signals}
        return tuple(_momentum_record(outcomes[name], by_id[name]) for name in sorted(outcomes))
    if not isinstance(formation, LowVolFormation):
        raise InvariantViolationError("the low-volatility factor must hold a LowVolFormation")
    lowvol_by_id = {r.security_id: r for r in formation.results}
    return tuple(_lowvol_record(outcomes[name], lowvol_by_id[name]) for name in sorted(outcomes))


def _discontinuity_month(
    window_first_session: date,
    window_last_session: date,
    records: tuple[DiscontinuityNameRecord, ...],
) -> DiscontinuityMonth:
    """The published D79 (a) block of one factor-date, ascending by id."""
    return DiscontinuityMonth(
        window_first_session=window_first_session,
        window_last_session=window_last_session,
        names=tuple(sorted(records, key=lambda record: record.security_id)),
    )


def run_phase1(
    world: RunnerWorld,
    decision_dates: Sequence[date],
    parameters: Phase1Parameters,
    *,
    progress: Progress | None = None,
) -> Phase1Result:
    """Counts and signal distributions for every decision date (phase 1, no performance).

    Args:
        world: the typed inputs (real or synthetic).
        decision_dates: strictly ascending month-end sessions inside the data window.
        parameters: from the FROZEN spec (:meth:`Phase1Parameters.from_spec`).
        progress: optional callback receiving one line per stage (for the CLI).

    Raises:
        RunnerError: bad dates or parameters.
        InvariantViolationError: a member of ``U`` without bars or without raw-close evidence.
        FactorError: any rejection of the factor layer (the run stops).
    """
    log = progress or (lambda _line: None)
    started = time.monotonic()
    dates = _validate_dates(world, decision_dates)
    stages: list[str] = []

    universes: list[MonthUniverse] = [month_universe(world, day) for day in dates]
    stages.append(PHASE1_STAGES[0])
    log(f"universe: {len(dates)} months in {time.monotonic() - started:.1f}s")

    gates: list[Wp8Gate] = [build_wp8_gate(u, parameters.spec_sha256) for u in universes]
    stages.append(PHASE1_STAGES[1])

    formation_months = [month_ordinal(d.year, d.month) for d in dates]
    key_of = {name: key for key, name in world.name_of.items()}
    unscreened: list[frozenset[str]] = [
        frozenset(g.universe_ids) - frozenset(g.pre_exclusions) for g in gates
    ]
    member_names = sorted({name for gate in gates for name in gate.universe_ids})
    months_of: dict[str, list[int]] = {}
    for i, names in enumerate(unscreened):
        for name in names:
            months_of.setdefault(name, []).append(i)
    first_month = month_ordinal(world.export_first_date.year, world.export_first_date.month)
    history_months = range(first_month, formation_months[-1] + 1)
    sessions = nyse.sessions(world.export_first_date, world.export_last_date)
    histories: dict[str, dict[int, Fraction | MissingMonth]] = {}
    lowvol_results: list[dict[str, LowVolResult]] = [{} for _ in dates]
    #: The flagged pairs of every member's whole series, built once per name (the window lookup of
    #: one decision never reads a pair after that window, so this is not a look-ahead).
    close_series: dict[str, FlaggedSeries] = {}
    for key, rows in iter_security_rows(world.bars, [key_of[n] for n in member_names]):
        name = world.name_of[key]
        histories[name] = month_end_history(
            name, rows, list(history_months), history_start=world.export_first_date
        )
        if name in months_of:
            observations = daily_observations(rows, sessions, history_start=world.export_first_date)
            close_series[name] = flagged_series(_usable_closes(observations))
            for i in months_of[name]:
                lowvol_results[i][name] = compute_lowvol(
                    name,
                    observations,
                    dates[i],
                    max_gap_sessions=parameters.max_gap_sessions,
                    price_basis=PriceBasis.SPLIT_ADJUSTED,
                )
    absent = [name for name in member_names if name not in histories]
    if absent:
        raise InvariantViolationError(
            f"{len(absent)} members of U have no bars (first {absent[:3]}): nothing is defaulted"
        )
    stages.append(PHASE1_STAGES[2])
    log(f"histories and low-vol results: {time.monotonic() - started:.1f}s")

    # D79 (a): the price-discontinuity windows of every post-screen name, per factor and date.
    momentum_windows = [
        momentum_window(f, parameters.discontinuity.momentum_window) for f in formation_months
    ]
    lowvol_windows = [lowvol_window_sessions(day) for day in dates]
    windows: dict[str, list[tuple[date, date]]] = {
        FACTOR_MOMENTUM: momentum_windows,
        FACTOR_LOWVOL: lowvol_windows,
    }
    outcomes: dict[str, list[dict[str, DiscontinuityOutcome]]] = {
        FACTOR_MOMENTUM: [],
        FACTOR_LOWVOL: [],
    }
    for i, day in enumerate(dates):
        per_factor_outcomes: dict[str, dict[str, DiscontinuityOutcome]] = {
            FACTOR_MOMENTUM: {},
            FACTOR_LOWVOL: {},
        }
        for name in sorted(unscreened[i]):
            series = close_series.get(name)
            if series is None:
                raise InvariantViolationError(
                    f"{name} passed the WP8 screens at {day} but has no close series: nothing is "
                    "defaulted"
                )
            splits = world.accepted_split_events.get(name, ())
            for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
                first, last = windows[factor][i]
                per_factor_outcomes[factor][name] = evaluate_window(
                    name,
                    series,
                    window_first_session=first,
                    window_last_session=last,
                    as_of=day,
                    readings=parameters.discontinuity,
                    splits=splits,
                )
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
            outcomes[factor].append(per_factor_outcomes[factor])

    def _flagged(factor: str, i: int) -> dict[str, DiscontinuityOutcome]:
        return {name: outcome for name, outcome in outcomes[factor][i].items() if outcome.flagged}

    momentum_formations = [
        form_momentum_portfolio(
            histories,
            gate.universe_ids,
            f,
            gate=gate,
            discontinuity=_flagged(FACTOR_MOMENTUM, i),
        )
        for i, (gate, f) in enumerate(zip(gates, formation_months, strict=True))
    ]
    lowvol_formations = [
        form_lowvol_portfolio_from_results(
            lowvol_results[i].values(),
            gates[i].universe_ids,
            formation_months[i],
            max_gap_sessions=parameters.max_gap_sessions,
            gate=gates[i],
            discontinuity=_flagged(FACTOR_LOWVOL, i),
        )
        for i in range(len(dates))
    ]
    stages.append(PHASE1_STAGES[3])
    log(f"formations: {time.monotonic() - started:.1f}s")

    index = BarIndex(world.bars)
    month_signal: dict[str, list[tuple[SignalExclusions, tuple[str, ...], list[Fraction]]]] = {
        FACTOR_MOMENTUM: [_momentum_month(f) for f in momentum_formations],
        FACTOR_LOWVOL: [_lowvol_month(f) for f in lowvol_formations],
    }
    formations: dict[str, Sequence[MomentumFormation | LowVolFormation]] = {
        FACTOR_MOMENTUM: momentum_formations,
        FACTOR_LOWVOL: lowvol_formations,
    }
    stages.append(PHASE1_STAGES[4])

    holding = {
        factor: [
            classify_holding_month(
                _legs(formation), formation.holding_month, world.export_last_date, index
            )
            for formation in per_factor
        ]
        for factor, per_factor in formations.items()
    }
    # D79 (b): the holding-month flag of every factor-month (no return is computed here).
    holding_discontinuity: dict[str, list[HoldingDiscontinuity]] = {
        factor: [
            classify_holding_discontinuity(
                _positions(formation.rebalance),
                dates[i],
                formation.holding_month,
                world.export_last_date,
                close_series,
                world.accepted_split_events,
                parameters.discontinuity,
            )
            for i, formation in enumerate(per_factor)
        ]
        for factor, per_factor in formations.items()
    }
    stages.append(PHASE1_STAGES[5])

    precounts: dict[str, dict[date, FlatPeriodPrecount]] = {}
    for factor, per_factor in formations.items():
        legs = [_legs(formation) for formation in per_factor]
        precounts[factor] = flat_period_precounts(
            dates,
            [leg is not None for leg in legs],
            [() if leg is None else leg for leg in legs],
            index,
            world.accepted_splits,
            world.export_last_date,
        )
    stages.append(PHASE1_STAGES[6])

    months: list[MonthResult] = []
    for i, day in enumerate(dates):
        built: dict[str, FactorMonth] = {}
        for factor, per_factor in formations.items():
            formation = per_factor[i]
            exclusions, ranked, values = month_signal[factor][i]
            if len(ranked) != formation.eligible_count:
                raise InvariantViolationError(
                    f"{factor} {day}: ranked names {len(ranked)} != eligible count "
                    f"{formation.eligible_count}"
                )
            first, last = windows[factor][i]
            records = _discontinuity_records(factor, formation, outcomes[factor][i])
            built[factor] = FactorMonth(
                factor=factor,
                formation=formation,
                eligible_count=formation.eligible_count,
                leg_size=formation.rebalance.leg_size,
                fraction_excluded=formation.fraction_excluded,
                signal_exclusions=exclusions,
                ranked_names=ranked,
                distribution=summarize_exact(values),
                holding=holding[factor][i],
                no_valid_formation_close=no_valid_formation_close(ranked, day, index),
                flat_period=precounts[factor].get(day),
                discontinuity=_discontinuity_month(first, last, records),
                holding_discontinuity=holding_discontinuity[factor][i],
            )
        months.append(
            MonthResult(
                decision_date=day,
                formation_month=formation_months[i],
                holding_month=formation_months[i] + 1,
                universe=universes[i],
                gate=gates[i],
                momentum=built[FACTOR_MOMENTUM],
                lowvol=built[FACTOR_LOWVOL],
            )
        )
    log(f"phase 1 complete: {time.monotonic() - started:.1f}s")
    return Phase1Result(
        spec_sha256=parameters.spec_sha256,
        max_gap_sessions=parameters.max_gap_sessions,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        months=tuple(months),
        stages=tuple(stages),
        readings=parameters.discontinuity,
    )
