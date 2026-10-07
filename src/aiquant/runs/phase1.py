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
from aiquant.factors.lowvol import (
    ANNUALISATION_SESSIONS,
    MIN_VALID_OBSERVATIONS,
    REQUIRED_CLOSES,
    WINDOW_RETURN_SLOTS,
    LowVolFormation,
    LowVolResult,
    compute_lowvol,
    form_lowvol_portfolio_from_results,
)
from aiquant.factors.momentum import RETURN_COUNT, MomentumFormation, form_momentum_portfolio
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.factors.portfolios import (
    LEG_FRACTION_DENOMINATOR,
    MIN_NAMES_PER_LEG,
    MIN_TOTAL_NAMES,
    Wp8Gate,
)
from aiquant.factors.tr_index import MissingMonth, PriceBasis
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.gate import build_wp8_gate
from aiquant.runs.histories import daily_observations, iter_security_rows, month_end_history
from aiquant.runs.holding import BarIndex, classify_holding_month, no_valid_formation_close
from aiquant.runs.numbers import summarize_exact
from aiquant.runs.open_cases import FlatPeriodPrecount, flat_period_precounts
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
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

    @classmethod
    def from_spec(cls, spec: CalibrationSpec) -> Phase1Parameters:
        """Read the parameters from a FROZEN spec and cross-check the code constants.

        Raises:
            CalibrationSpecNotFrozenError: the spec is not ``FROZEN_v1`` (D66).
            RunnerError: a value of the spec differs from the constant the factor code uses.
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
        return cls(
            max_gap_sessions=max_gap,
            spec_sha256=spec.sha256,
            spec_status=str(spec.value("metadata.status")),
            checked=dict(sorted(checked.items())),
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
    sessions = nyse.sessions(world.export_first_date, dates[-1])
    histories: dict[str, dict[int, Fraction | MissingMonth]] = {}
    lowvol_results: list[dict[str, LowVolResult]] = [{} for _ in dates]
    for key, rows in iter_security_rows(world.bars, [key_of[n] for n in member_names]):
        name = world.name_of[key]
        histories[name] = month_end_history(
            name, rows, list(history_months), history_start=world.export_first_date
        )
        if name in months_of:
            observations = daily_observations(rows, sessions, history_start=world.export_first_date)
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

    momentum_formations = [
        form_momentum_portfolio(histories, gate.universe_ids, f, gate=gate)
        for gate, f in zip(gates, formation_months, strict=True)
    ]
    lowvol_formations = [
        form_lowvol_portfolio_from_results(
            lowvol_results[i].values(),
            gates[i].universe_ids,
            formation_months[i],
            max_gap_sessions=parameters.max_gap_sessions,
            gate=gates[i],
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
    )
