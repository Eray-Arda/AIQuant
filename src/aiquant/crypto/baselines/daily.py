"""The decision-day driver: the three baselines (and the benchmark) over a decision sequence.

This module is the piece the real-data entry point (`aiquant.crypto.baselines_cli`) drives: given
the PB2 universe per decision day and the panels, it produces, for every decision day and every
baseline, the [G p.16] per-day record (net account return, gross P&L, funding, trading costs,
exposure, turnover) on the baseline's own denominator. It composes the rules from :mod:`.trend`,
:mod:`.xsmom`, :mod:`.carry` and :mod:`.venue_benchmark` and the cost primitives of the PB4-owned
:mod:`aiquant.crypto.ledger.costs`; it re-implements no rule.

Timing convention (PD20/D83, the same one the fixtures freeze): a decision at day ``D`` 00:00 UTC is
filled in the hourly bar opening one hour later; the book therefore earns the returns of day ``D``
onwards, and the record of day ``D`` reports the day's decision: the previous book revalued over day
``D - 1``, the new targets, the turnover charged on the pre-trade equity (D102) and the funding of
the settlements inside the held interval. The [G p.17] identity is closed on every record:
``equity_end = equity_start + gross_pnl - funding - trading_costs``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.panels import BaselineInputs, settlement_mark_read
from aiquant.crypto.baselines.venue_benchmark import VenueBenchmark, venue_benchmark
from aiquant.crypto.ledger.costs import CostModel
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.radical import Weight

__all__ = [
    "BASELINE_NAMES",
    "DailyBaselineRecord",
    "run_all",
    "run_benchmark",
    "run_carry",
    "run_trend",
    "run_xsmom",
]

BASELINE_NAMES = ("trend", "xsmom", "carry", "venue_benchmark")


@dataclass(frozen=True)
class DailyBaselineRecord:
    """One decision day of one baseline ([G p.16]'s per-day fields)."""

    day: date
    equity_start_usd: Fraction
    equity_end_usd: Fraction
    net_return: Fraction
    no_cost_return: Fraction
    gross_pnl_usd: Fraction
    funding_usd: Fraction
    trading_costs_usd: Fraction
    fee_usd: Fraction
    half_spread_usd: Fraction
    slippage_impact_usd: Fraction
    gross_exposure: Fraction
    net_exposure: Fraction
    turnover: Fraction
    contributions: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    signed_exposure: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    #: The instruments this decision skipped with their [G p.7] reason code (PD22): the report's
    #: ``missing_data_decisions`` rows, so a skip names the instrument and never a bare day.
    skipped: tuple[tuple[str, str], ...] = ()
    note: str = ""

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the day."""
        return MappingProxyType(
            {
                "day": self.day.isoformat(),
                "equity_start_usd": str(self.equity_start_usd),
                "equity_end_usd": str(self.equity_end_usd),
                "daily_net_account_return": str(self.net_return),
                "no_cost_daily_net_return": str(self.no_cost_return),
                "gross_pnl_usd": str(self.gross_pnl_usd),
                "funding_usd": str(self.funding_usd),
                "trading_costs_usd": str(self.trading_costs_usd),
                "gross_exposure": str(self.gross_exposure),
                "net_exposure": str(self.net_exposure),
                "turnover": str(self.turnover),
                "skipped": [
                    {"instrument_id": name, "reason_code": code} for name, code in self.skipped
                ],
                "note": self.note,
            }
        )


def _weights_as_fractions(
    weights: Mapping[str, Weight], parameters: object
) -> Mapping[str, Fraction]:
    """The target weights as exact Fractions at the declared precision (D113(b))."""
    from aiquant.crypto.baselines.panels import BaselineParameters

    if not isinstance(parameters, BaselineParameters):
        raise InputError("the driver needs the frozen parameters")
    precision = parameters.precision
    return MappingProxyType({name: precision.quantize(value) for name, value in weights.items()})


def _revalue(
    inputs: BaselineInputs, weights: Mapping[str, Fraction], day: date
) -> tuple[Fraction, dict[str, Fraction]]:
    """``(growth, per-instrument contributions)`` of a book over one day ([G p.8])."""
    growth = Fraction(1)
    contributions: dict[str, Fraction] = {}
    for instrument_id, weight in weights.items():
        if weight == 0:
            continue
        value = xsmom_module.day_return(inputs, instrument_id, day)
        contributions[instrument_id] = weight * value
        growth += weight * value
    return growth, contributions


def _funding_of_interval(
    inputs: BaselineInputs,
    weights: Mapping[str, Fraction],
    *,
    start_utc: object,
    end_utc: object,
    equity: Fraction,
) -> Fraction:
    """The funding charged on the book held inside ``(start, end)`` ([G p.17]; D98 marks).

    Positive = paid away: ``sum_t sum_i w_i . E . M_i(t) . f_i(t)`` over the settlements of the
    interval, on the position actually held.
    """
    from datetime import datetime

    if not isinstance(start_utc, datetime) or not isinstance(end_utc, datetime):
        raise InputError("the funding interval needs two instants")
    total = Fraction(0)
    for instrument_id, weight in weights.items():
        if weight == 0:
            continue
        for row in inputs.funding_rows(instrument_id):
            if not (start_utc < row.calc_time_utc <= end_utc):
                continue
            mark = settlement_mark_read(inputs, instrument_id, row.calc_time_utc)
            total += weight * equity * mark.venue_mark_usd * row.rate_decimal
    return total


def _decision_instant(day: date) -> datetime:
    """The 00:00 UTC decision instant of a day."""
    return datetime.combine(day, time(0, 0), tzinfo=UTC)


def run_trend(inputs: BaselineInputs, days: Sequence[date]) -> tuple[DailyBaselineRecord, ...]:
    """The trend baseline's decision-day series ([G p.16], PD22/PD11/PD20).

    At every decision day the 90-return signs and the inverse-vol book are recomputed (the rule
    is a daily rule); the book earns the intervening day's returns; the turnover of a change is
    charged at 10 bp of the pre-trade equity (PD10, D102). A decision with no complete book (the
    first days of a sample) is recorded with the previous book unchanged and a note, never with an
    invented weight.

    Raises:
        InputError: a day's closes needed to mark a held book are missing ([G p.14]).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    equity = ledger.starting_equity_usd
    starting = equity
    weights: Mapping[str, Fraction] = MappingProxyType({})
    out: list[DailyBaselineRecord] = []
    ordered = sorted(days)
    for day in ordered:
        marked = day - timedelta(days=1)
        growth, contributions = _revalue(inputs, weights, marked)
        gross_pnl = equity * (growth - 1)
        funding = _funding_of_interval(
            inputs,
            weights,
            start_utc=_decision_instant(marked),
            end_utc=_decision_instant(day),
            equity=equity,
        )
        note = ""
        skipped: tuple[tuple[str, str], ...] = ()
        try:
            book = trend_module.trend_book(inputs, day)
            targets = _weights_as_fractions(book.final_weights, parameters)
            skipped = tuple(
                (signal.instrument_id, _reason_code(signal.skip_reason)) for signal in book.skipped
            )
        except InputError as error:
            targets = weights
            note = f"no new book at this decision ({error})"
        turnover = (
            _turnover_cost(model=model, weights=weights, targets=targets, equity=equity)
            if note == ""
            else _Breakdown()
        )
        equity_end = equity + gross_pnl - funding - turnover.total
        out.append(
            DailyBaselineRecord(
                day=day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=(equity_end - equity) / starting,
                no_cost_return=(equity + gross_pnl - funding - equity) / starting,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=turnover.total,
                fee_usd=turnover.fee,
                half_spread_usd=turnover.half_spread,
                slippage_impact_usd=turnover.slippage,
                gross_exposure=sum((abs(value) for value in targets.values()), Fraction(0)),
                net_exposure=sum(targets.values(), Fraction(0)),
                turnover=turnover.turnover,
                contributions=MappingProxyType(contributions),
                signed_exposure=MappingProxyType(dict(targets)),
                skipped=skipped,
                note=note,
            )
        )
        equity = equity_end
        weights = targets
    return tuple(out)


def _reason_code(text: str | None) -> str:
    """The [G p.7] code a skip's reason names, defaulting to ``unknown`` (never a silent zero)."""
    if text:
        for code in (
            "pre_listing",
            "no_trade",
            "outage",
            "late_publication",
            "schema_error",
            "terminated",
        ):
            if code in text:
                return code
    return "unknown"


def run_xsmom(inputs: BaselineInputs, days: Sequence[date]) -> tuple[DailyBaselineRecord, ...]:
    """The xsmom baseline's decision-day series ([G p.16]: once-daily rebalance).

    The targets are the quintile legs of the day's ranking; a suspended decision keeps the previous
    book and is noted (never a substituted target).

    Raises:
        InputError: a day's closes needed to mark a held book are missing ([G p.14]).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    equity = ledger.starting_equity_usd
    starting = equity
    weights: Mapping[str, Fraction] = MappingProxyType({})
    out: list[DailyBaselineRecord] = []
    for day in sorted(days):
        marked = day - timedelta(days=1)
        growth, contributions = _revalue(inputs, weights, marked)
        gross_pnl = equity * (growth - 1)
        funding = _funding_of_interval(
            inputs,
            weights,
            start_utc=_decision_instant(marked),
            end_utc=_decision_instant(day),
            equity=equity,
        )
        decision = xsmom_module.xsmom_decision(inputs, day)
        note = "" if decision.legs.available else (decision.legs.suspension_reason or "")
        targets = (
            MappingProxyType(dict(decision.legs.target_weights))
            if decision.legs.available
            else weights
        )
        breakdown = _turnover_cost(model=model, weights=weights, targets=targets, equity=equity)
        equity_end = equity + gross_pnl - funding - breakdown.total
        out.append(
            DailyBaselineRecord(
                day=day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=(equity_end - equity) / starting,
                no_cost_return=(equity + gross_pnl - funding - equity) / starting,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=breakdown.total,
                fee_usd=breakdown.fee,
                half_spread_usd=breakdown.half_spread,
                slippage_impact_usd=breakdown.slippage,
                gross_exposure=sum((abs(value) for value in targets.values()), Fraction(0)),
                net_exposure=sum(targets.values(), Fraction(0)),
                turnover=breakdown.turnover,
                contributions=MappingProxyType(contributions),
                signed_exposure=MappingProxyType(dict(targets)),
                skipped=tuple(
                    (instrument_id, _reason_code(reason))
                    for instrument_id, reason in decision.ranking.skipped
                ),
                note=note,
            )
        )
        equity = equity_end
        weights = targets
    return tuple(out)


@dataclass(frozen=True)
class _Breakdown:
    """One rebalance's cost decomposition ([G p.18]: fee + half-spread + impact)."""

    turnover: Fraction = Fraction(0)
    fee: Fraction = Fraction(0)
    half_spread: Fraction = Fraction(0)
    slippage: Fraction = Fraction(0)

    @property
    def total(self) -> Fraction:
        """The three components' sum."""
        return self.fee + self.half_spread + self.slippage


def _turnover_cost(
    *,
    model: CostModel,
    weights: Mapping[str, Fraction],
    targets: Mapping[str, Fraction],
    equity: Fraction,
) -> _Breakdown:
    """The turnover and its component split at 10 bp per side of traded notional (PD10)."""
    names = set(weights) | set(targets)
    turnover = sum(
        (abs(targets.get(name, Fraction(0)) - weights.get(name, Fraction(0))) for name in names),
        Fraction(0),
    )
    notional = turnover * equity
    fee = model.taker_fee_bp_per_side * notional / 10_000
    half_spread = model.half_spread_bp_per_side * notional / 10_000
    slippage = model.slippage_impact_bp_per_side * notional / 10_000
    return _Breakdown(turnover=turnover, fee=fee, half_spread=half_spread, slippage=slippage)


def run_carry(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
) -> tuple[DailyBaselineRecord, ...]:
    """The carry baseline's daily series ([G p.16], PD19, PD16 v2/D84, D98).

    Every decision day reads the trailing 168-hour realized-funding condition of each arm (PD19):
    a positive sum with no open position opens the matched pair at the PD20 instant, a non-positive
    sum with an open position closes it, and the settlements strictly inside the held interval are
    charged on the position actually held (``q.M.f`` at the D98 mark, [G p.17]). The window's price
    P&L is realised at the close; every record is on the committed-capital denominator (1.15E, PD16
    v2) and publishes the deployed capital beside it (D99 E-2).

    Raises:
        InputError: an arm needs a fill or exit bar that is missing (nothing is filled at an
            invented price; PD24).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    starting = ledger.starting_equity_usd
    committed = starting * parameters.carry_design_capital_fraction
    equity = starting
    out: list[DailyBaselineRecord] = []
    open_states: dict[str, carry_module.CarryOpen] = {}
    previous_instant = _decision_instant(min(days)) - timedelta(days=1) if days else None
    for day in sorted(days):
        instant = _decision_instant(day)
        gross_pnl = Fraction(0)
        funding = Fraction(0)
        costs = Fraction(0)
        fee = Fraction(0)
        contributions: dict[str, Fraction] = {}
        deployed = Fraction(0)
        note_parts: list[str] = []
        for perp_id, spot_id in sorted(arms.items()):
            state = open_states.get(perp_id)
            if state is not None:
                funding += _pair_funding(inputs, state, start_utc=previous_instant, end_utc=instant)
                deployed += state.committed_capital_deployed_usd
            condition = carry_module.carry_condition(inputs, perp_id, instant)
            if condition.condition_met and state is None:
                state = carry_module.carry_open(
                    inputs,
                    instrument_id=perp_id,
                    spot_instrument_id=spot_id,
                    decision_day=day,
                    cost_model=model,
                )
                open_states[perp_id] = state
                costs += state.entry_costs_usd
                fee += state.entry_costs_usd
                contributions[perp_id] = -state.entry_costs_usd
                deployed += state.committed_capital_deployed_usd
                note_parts.append(f"{perp_id}: opened on the PD19 condition")
            elif not condition.condition_met and state is not None:
                close = carry_module.carry_close(inputs, state, exit_day=day, cost_model=model)
                quantity = state.matched_quantity
                spot_pnl = quantity * (close.exit_spot_price_usd - state.spot_fill_price_usd)
                perp_pnl = -quantity * (close.exit_perp_price_usd - state.perp_fill_price_usd)
                gross_pnl += spot_pnl + perp_pnl
                costs += close.exit_costs_usd
                fee += close.exit_costs_usd
                contributions[spot_id] = contributions.get(spot_id, Fraction(0)) + spot_pnl
                contributions[perp_id] = (
                    contributions.get(perp_id, Fraction(0)) + perp_pnl - close.exit_costs_usd
                )
                deployed = max(deployed - state.committed_capital_deployed_usd, Fraction(0))
                del open_states[perp_id]
                note_parts.append(f"{perp_id}: closed (the PD19 condition turned non-positive)")
            elif state is not None:
                note_parts.append(f"{perp_id}: held")
            else:
                note_parts.append(f"{perp_id}: flat (the PD19 condition is not positive)")
        equity_end = equity + gross_pnl - funding - costs
        out.append(
            DailyBaselineRecord(
                day=day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=(equity_end - equity) / committed,
                no_cost_return=(equity + gross_pnl - funding - equity) / committed,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=costs,
                fee_usd=fee,
                half_spread_usd=Fraction(0),
                slippage_impact_usd=Fraction(0),
                gross_exposure=deployed / committed,
                net_exposure=deployed / committed,
                turnover=Fraction(0),
                contributions=MappingProxyType(
                    {name: value / committed for name, value in contributions.items()}
                ),
                signed_exposure=MappingProxyType({}),
                note="; ".join(note_parts),
            )
        )
        equity = equity_end
        previous_instant = instant
    return tuple(out)


def _pair_funding(
    inputs: BaselineInputs,
    state: carry_module.CarryOpen,
    *,
    start_utc: object,
    end_utc: object,
) -> Fraction:
    """The settlements of a held pair inside ``(start, end]`` (D98 marks; positive = paid away)."""
    from datetime import datetime

    if not isinstance(start_utc, datetime) or not isinstance(end_utc, datetime):
        raise InputError("the funding interval needs two instants")
    total = Fraction(0)
    for row in inputs.funding_rows(state.instrument_id):
        if not (start_utc < row.calc_time_utc <= end_utc):
            continue
        mark = settlement_mark_read(inputs, state.instrument_id, row.calc_time_utc)
        total += state.perp_position * mark.venue_mark_usd * row.rate_decimal
    return total


def run_benchmark(inputs: BaselineInputs, days: Sequence[date]) -> tuple[DailyBaselineRecord, ...]:
    """The venue benchmark's comparison-day series ([G p.15], PD18).

    The membership lags one decision and is equal weight within it; the benchmark is a comparator,
    so its records carry returns only (no costs, no funding, [G p.15]) and its denominator is 1.0.
    A comparison day whose PRECEDING decision is not in the eligibility table is skipped: the lagged
    membership does not exist for it and is never guessed (PD18, R-1).
    """
    comparison_days = tuple(
        day for day in sorted(days) if day - timedelta(days=1) in inputs.eligibility
    )
    if not comparison_days:
        return ()
    benchmark: VenueBenchmark = venue_benchmark(inputs, comparison_days)
    out: list[DailyBaselineRecord] = []
    equity = Fraction(1)
    for day_row in benchmark.days:
        # a return-space comparator: the dollar P&L is the return on the running equity, so the
        # per-day record closes the same identity the other baselines close
        equity_end = equity * (1 + day_row.benchmark_return)
        out.append(
            DailyBaselineRecord(
                day=day_row.comparison_day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=day_row.benchmark_return,
                no_cost_return=day_row.benchmark_return,
                gross_pnl_usd=equity * day_row.benchmark_return,
                funding_usd=Fraction(0),
                trading_costs_usd=Fraction(0),
                fee_usd=Fraction(0),
                half_spread_usd=Fraction(0),
                slippage_impact_usd=Fraction(0),
                gross_exposure=Fraction(1),
                net_exposure=Fraction(1),
                turnover=Fraction(0),
                contributions=MappingProxyType(dict(day_row.contributions)),
                signed_exposure=MappingProxyType(
                    dict.fromkeys(
                        day_row.contributions, Fraction(1, day_row.n) if day_row.n else Fraction(0)
                    )
                ),
                note=f"lagged membership n={day_row.n} (PD18)",
            )
        )
        equity = equity_end
    return tuple(out)


def run_all(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str] | None = None,
) -> Mapping[str, tuple[DailyBaselineRecord, ...]]:
    """Every baseline's series over the same decision days (the report's input).

    ``arms`` maps a perpetual to its matched spot leg (the carry's BTC/ETH arms); without it the
    carry is not run.
    """
    ordered = tuple(sorted(days))
    out: dict[str, tuple[DailyBaselineRecord, ...]] = {
        "trend": run_trend(inputs, ordered),
        "xsmom": run_xsmom(inputs, ordered),
        "venue_benchmark": run_benchmark(inputs, ordered),
    }
    if arms:
        out["carry"] = run_carry(inputs, ordered, arms=arms)
    return MappingProxyType(out)
