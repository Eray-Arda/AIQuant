"""Baseline 2: the cross-sectional momentum rule ([G p.16], PD5, PD22, PD18-analogue legs).

[G p.16]: "cumulative return over the last 30 completed UTC days; rank the eligible perpetual
universe; +0.5 to the top quintile and -0.5 to the bottom quintile, equal within legs, deterministic
tie-break; at least four instruments per leg or the rebalance is unavailable; once-daily rebalance;
deduct realized fees AND funding; retain a no-cost output for arithmetic comparison". The label is
[G p.16]'s own: "a project adaptation, not an exact Liu-Tsyvinski-Wu claim", and [G p.15] forbids
calling any of this a size factor.

Frozen readings used here: PD5 (ties by instrument id ascending, the cut applied after), PD22 (an
incomplete 31-close window skips the instrument, which stays in the benchmark universe), E-PB5-5
(the compounded cumulative return is primary, the arithmetic sum is published beside it), E-PB5-7
(the quintile size is ``floor(0.2 N)``) and D102/PB4's turnover basis
(``sum |target - pretrade|`` on the pre-trade equity denominator).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType

from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    return_window,
    usable_closes,
)
from aiquant.crypto.ledger.costs import CostModel, turnover, turnover_cost
from aiquant.crypto.ledger.errors import InputError
from aiquant.storage.reasons import MissingReason

__all__ = [
    "XSMOM_DENOMINATOR_LABEL",
    "XSMOM_LABEL",
    "XsmomAccount",
    "XsmomAccountDay",
    "XsmomDecision",
    "XsmomLegs",
    "XsmomRank",
    "XsmomRanking",
    "xsmom_account",
    "xsmom_decision",
    "xsmom_legs",
    "xsmom_ranking",
]

#: [G p.16]'s own label; [G p.15] forbids the "size factor" reading of any volume sort.
XSMOM_LABEL = "a project adaptation, not an exact Liu-Tsyvinski-Wu claim ([G p.16])"

#: The xsmom book's denominator ([G p.9]: one denominator per baseline, identical across metrics).
XSMOM_DENOMINATOR_LABEL = "1.0 starting equity ([G p.16]; PD22)"


@dataclass(frozen=True)
class XsmomRank:
    """One ranked instrument of the 30-day cumulative-return sort."""

    rank: int
    instrument_id: str
    cumulative_30d: Fraction
    arithmetic_30d: Fraction

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the rank (exact fractions as strings)."""
        return MappingProxyType(
            {
                "rank": self.rank,
                "instrument_id": self.instrument_id,
                "cumulative_30d": str(self.cumulative_30d),
                "arithmetic_30d": str(self.arithmetic_30d),
            }
        )


@dataclass(frozen=True)
class XsmomRanking:
    """The 30-day cumulative-return ranking at one decision ([G p.16], PD5, PD22)."""

    decision_day: date
    ranked: tuple[XsmomRank, ...]
    skipped: tuple[tuple[str, str], ...]
    ranked_count: int

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the ranking and its PD22 skips."""
        return MappingProxyType(
            {
                "decision_day": self.decision_day.isoformat(),
                "ranked": [dict(item.as_mapping()) for item in self.ranked],
                "skipped": [
                    {"instrument_id": item, "reason": reason} for item, reason in self.skipped
                ],
                "ranked_count": self.ranked_count,
            }
        )


@dataclass(frozen=True)
class XsmomLegs:
    """The [G p.16] quintile legs and the min-4 availability rule."""

    decision_day: date
    per_leg: int
    min_per_leg: int
    top: tuple[str, ...]
    bottom: tuple[str, ...]
    available: bool
    suspension_reason: str | None
    target_weights: Mapping[str, Fraction]
    leg_weight: Fraction

    @property
    def gross_weight(self) -> Fraction:
        """``sum |target|`` (1.0 while available: +0.5 and -0.5, [G p.19])."""
        return sum((abs(value) for value in self.target_weights.values()), Fraction(0))

    @property
    def net_weight(self) -> Fraction:
        """``sum target`` (near zero; never called beta neutrality, [G p.19])."""
        return sum(self.target_weights.values(), Fraction(0))

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the legs."""
        return MappingProxyType(
            {
                "decision_day": self.decision_day.isoformat(),
                "per_leg": self.per_leg,
                "min_per_leg": self.min_per_leg,
                "top_leg": list(self.top),
                "bottom_leg": list(self.bottom),
                "available": self.available,
                "suspension_reason": self.suspension_reason,
                "target_weights": {
                    name: str(value) for name, value in sorted(self.target_weights.items())
                },
                "gross_weight": str(self.gross_weight),
                "net_weight": str(self.net_weight),
            }
        )


@dataclass(frozen=True)
class XsmomDecision:
    """One decision's ranking and legs."""

    decision_day: date
    ranking: XsmomRanking
    legs: XsmomLegs


def xsmom_ranking(inputs: BaselineInputs, decision_day: date) -> XsmomRanking:
    """Rank the eligible universe by its trailing 30-day compounded return ([G p.16], PD5/PD22).

    Ties are broken by instrument id ascending (code point) and the sort is exact, so a tie can
    never be resolved by floating point (PD5, D53's exact-path rule carried into crypto).
    """
    parameters = inputs.parameters_or_raise
    ranked: list[tuple[str, Fraction, Fraction]] = []
    skipped: list[tuple[str, str]] = []
    for instrument_id in inputs.eligible_on(decision_day):
        window = return_window(inputs, instrument_id, decision_day, parameters.xsmom_lookback_days)
        if window.returns is None or window.compounded is None or window.arithmetic is None:
            reason = window.reason_code or MissingReason.UNKNOWN.value
            skipped.append(
                (
                    instrument_id,
                    f"the {parameters.xsmom_closes_required}-close window is incomplete "
                    f"({reason}); skipped (PD22), never ineligible"
                    f" [usable closes: {usable_closes(inputs, instrument_id, decision_day)}]",
                )
            )
            continue
        ranked.append((instrument_id, window.compounded, window.arithmetic))
    # PD5: value descending, then instrument id ascending (code point). -x sorts ascending on the
    # key, the id ascending keeps the tie-break unambiguous.
    ordered = sorted(ranked, key=lambda item: (-item[1], item[0]))
    return XsmomRanking(
        decision_day=decision_day,
        ranked=tuple(
            XsmomRank(
                rank=position + 1,
                instrument_id=item[0],
                cumulative_30d=item[1],
                arithmetic_30d=item[2],
            )
            for position, item in enumerate(ordered)
        ),
        skipped=tuple(skipped),
        ranked_count=len(ordered),
    )


def xsmom_legs(
    ranking: XsmomRanking,
    *,
    min_per_leg: int,
    leg_weight: Fraction,
) -> XsmomLegs:
    """The quintile legs of one ranking ([G p.16]; ``floor(0.2 N)``, E-PB5-7).

    ``N = floor(0.2 * ranked_count)`` per leg (the D32 analogue for quintiles); fewer than
    ``min_per_leg`` instruments per leg makes the rebalance **unavailable** for that decision (no
    new target is produced; existing holdings are reported separately - PB2's min-20 suspension
    fixture owns the existing-holdings question).
    """
    if min_per_leg < 1:
        raise InputError("the per-leg minimum must be at least one instrument")
    count = ranking.ranked_count
    per_leg = (count * 2) // 10
    top = tuple(item.instrument_id for item in ranking.ranked[:per_leg])
    bottom = (
        tuple(item.instrument_id for item in ranking.ranked[count - per_leg :]) if per_leg else ()
    )
    available = count > 0 and per_leg >= min_per_leg
    weights: dict[str, Fraction] = {}
    if available:
        for instrument_id in top:
            weights[instrument_id] = leg_weight / per_leg
        for instrument_id in bottom:
            weights[instrument_id] = -leg_weight / per_leg
    return XsmomLegs(
        decision_day=ranking.decision_day,
        per_leg=per_leg,
        min_per_leg=min_per_leg,
        top=top,
        bottom=bottom,
        available=available,
        suspension_reason=(
            None
            if available
            else (
                f"[G p.16] requires at least {min_per_leg} instruments per leg; the ranked set of "
                f"{count} gives floor(0.2 N) = {per_leg} per leg, so the once-daily rebalance is "
                "UNAVAILABLE for this decision"
            )
        ),
        target_weights=MappingProxyType(weights),
        leg_weight=leg_weight,
    )


def xsmom_decision(inputs: BaselineInputs, decision_day: date) -> XsmomDecision:
    """Rank and build the legs of one decision ([G p.16]).

    Raises:
        InputError: the decision day has no declared eligible set (the universe is never empty).
    """
    parameters = inputs.parameters_or_raise
    ranking = xsmom_ranking(inputs, decision_day)
    legs = xsmom_legs(
        ranking,
        min_per_leg=parameters.xsmom_min_instruments_per_leg,
        leg_weight=parameters.xsmom_leg_weight,
    )
    return XsmomDecision(decision_day=decision_day, ranking=ranking, legs=legs)


@dataclass(frozen=True)
class XsmomAccountDay:
    """One day of the xsmom account: the pre-trade drift, the turnover and the costs."""

    day_utc: date
    pretrade_weights: Mapping[str, Fraction]
    target_weights: Mapping[str, Fraction]
    turnover: Fraction
    growth_factor: Fraction
    gross_pnl_usd: Fraction
    funding_usd: Fraction
    trading_costs_usd: Fraction
    net_return: Fraction
    no_cost_return: Fraction
    gross_exposure_usd: Fraction
    net_exposure_usd: Fraction
    #: The account's own equity path ([G p.20] cumulative equity reconciles with these).
    equity_start_usd: Fraction = Fraction(0)
    equity_end_usd: Fraction = Fraction(0)
    #: PD16/[G p.16] min-4 suspension: the rebalance did not happen; the previous book stands.
    suspended: bool = False
    suspension_reason: str | None = None

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the day (the [G p.16] per-day fields)."""
        return MappingProxyType(
            {
                "day": self.day_utc.isoformat(),
                "suspended": self.suspended,
                "suspension_reason": self.suspension_reason,
                "pretrade_weights": {
                    name: str(value) for name, value in sorted(self.pretrade_weights.items())
                },
                "target_weights": {
                    name: str(value) for name, value in sorted(self.target_weights.items())
                },
                "turnover": str(self.turnover),
                "growth_factor": str(self.growth_factor),
                "gross_pnl_usd": str(self.gross_pnl_usd),
                "funding_usd": str(self.funding_usd),
                "trading_costs_usd": str(self.trading_costs_usd),
                "daily_net_account_return": str(self.net_return),
                "no_cost_daily_net_return": str(self.no_cost_return),
                "gross_exposure_usd": str(self.gross_exposure_usd),
                "net_exposure_usd": str(self.net_exposure_usd),
                "equity_start_usd": str(self.equity_start_usd),
                "equity_end_usd": str(self.equity_end_usd),
            }
        )


@dataclass(frozen=True)
class XsmomAccount:
    """The xsmom account path: the daily records, the cost scenarios and the no-cost variant."""

    days: tuple[XsmomAccountDay, ...]
    starting_equity_usd: Fraction
    denominator_usd: Fraction
    denominator_label: str
    cost_scenarios: Mapping[str, tuple[Fraction, ...]]
    no_cost_returns: tuple[Fraction, ...]
    precision_text: str = ""
    label: str = XSMOM_LABEL

    def as_mapping(self) -> Mapping[str, object]:
        """The [G p.16]/[G p.20] account fields of this book."""
        return MappingProxyType(
            {
                "days": [dict(day.as_mapping()) for day in self.days],
                "starting_equity_usd": str(self.starting_equity_usd),
                "denominator_usd": str(self.denominator_usd),
                "denominator_label": self.denominator_label,
                "cost_scenarios": {
                    name: [str(value) for value in values]
                    for name, values in sorted(self.cost_scenarios.items())
                },
                "no_cost_daily_returns": [str(value) for value in self.no_cost_returns],
                "precision": self.precision_text,
                "label": self.label,
            }
        )


def xsmom_account(
    inputs: BaselineInputs,
    decisions: Sequence[XsmomDecision],
    *,
    starting_equity_usd: Fraction | None = None,
) -> XsmomAccount:
    """The xsmom account path over a sequence of decisions ([G p.16]: once-daily rebalance).

    Each record is one **decision day**: the book set at the previous decision is revalued over the
    intervening day (``w_i(1+r_i)/growth`` - [G p.8]'s "if yesterday's weights were w and today's
    asset returns are r, pre-trade weights reflect the updated portfolio equity"), the decision's
    targets are applied, the turnover ``sum |target - pretrade|`` is charged on the pre-trade equity
    denominator - the equity **at the trade**, i.e. after the marked day's P&L (D102) - and the net
    output deducts fees **and** realized funding ``sum w.E.f`` while the no-cost output is retained
    ([G p.16]). The funding's ``equity`` is the equity the book was **established** at (the record
    start), because that is the equity the held base quantity ``q = w.E/M`` was sized with; the
    turnover's is the equity at the trade.

    A decision whose legs are unavailable (fewer than ``min_per_leg`` per leg) produces **no new
    target**: the book held into the decision (the drifted pre-trade book) stands, nothing is
    traded and no turnover is charged - a liquidation would substitute an intended weight of zero,
    which [G p.17]/PD24 forbids - and the record is flagged ``suspended`` (PB2's suspension fixture
    owns the existing-holdings question).

    Raises:
        InputError: the decision days are not strictly increasing, or a held position's close is
            missing (nothing is forward-filled).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    days = [decision.decision_day for decision in decisions]
    if any(later <= earlier for earlier, later in pairwise(days)):
        raise InputError("the xsmom decisions must be strictly increasing in time")
    starting = ledger.starting_equity_usd if starting_equity_usd is None else starting_equity_usd
    weights: Mapping[str, Fraction] = MappingProxyType({})
    equity = starting
    rows: list[XsmomAccountDay] = []
    for decision in decisions:
        day = decision.decision_day
        marked = day - timedelta(days=1)
        growth, gross_exposure, net_exposure = revalue(inputs, weights, marked)
        pretrade = drifted_weights(inputs, weights, marked)
        # a PD16 suspension produces NO new target: the book HELD INTO the decision stands (the
        # drifted pre-trade book, [G p.8]), no order is created and no turnover is charged
        # ([G p.17]/PD24: realized holdings are never replaced with intended weights - not even the
        # previous undrifted weights, which would substitute a target and trade the day's drift;
        # design section 4.2.4 and the fixture's own XD3 note)
        targets: Mapping[str, Fraction]
        if decision.legs.available:
            targets = MappingProxyType(dict(decision.legs.target_weights))
            suspension_note = None
        else:
            targets = pretrade
            suspension_note = decision.legs.suspension_reason
        trade = turnover(pretrade_weights=pretrade, target_weights=targets)
        # D102: the turnover is charged on the PRE-TRADE equity - the equity at the trade, i.e.
        # after the marked day's P&L (the superseded arithmetic used the record-start equity)
        pretrade_equity = equity * growth
        cost = turnover_cost(
            model=model,
            pretrade_weights=pretrade,
            target_weights=targets,
            equity=pretrade_equity,
        )
        gross_pnl = equity * (growth - 1)
        # the funding is charged on the quantity the held book represents, sized at the record-start
        # equity (the equity at which the book was established)
        # the interval (previous decision, this decision] - the book held through it (a settlement
        # exactly at the previous decision instant was charged by the previous record, before this
        # book existed)
        funding = funding_of_interval(
            inputs,
            weights,
            start_utc=decision_instant_utc(marked),
            end_utc=decision_instant_utc(day),
            equity=equity,
        )
        equity_end = equity + gross_pnl - funding - cost.cost_usd
        rows.append(
            XsmomAccountDay(
                day_utc=day,
                pretrade_weights=pretrade,
                target_weights=targets,
                turnover=trade,
                growth_factor=growth,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=cost.cost_usd,
                net_return=(equity_end - equity) / starting,
                no_cost_return=gross_pnl / starting,
                gross_exposure_usd=gross_exposure,
                net_exposure_usd=net_exposure,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                suspended=not decision.legs.available,
                suspension_reason=suspension_note,
            )
        )
        equity = equity_end
        # class 10: a held position whose instrument the venue TERMINATED was closed at its last
        # observed close (the mark above realizes it with a zero return) and leaves the book: the
        # next day's carried book excludes it, so no exposure, drift or funding is carried on an
        # instrument that no longer trades
        closed = terminated_names(inputs, weights, marked)
        weights = (
            targets
            if not closed
            else MappingProxyType(
                {name: value for name, value in targets.items() if name not in closed}
            )
        )
    scenarios = {
        f"x{multiplier}": scenario_returns(inputs, decisions, starting, multiplier=multiplier)
        for multiplier in ledger.cost_scenario_multipliers
    }
    return XsmomAccount(
        days=tuple(rows),
        starting_equity_usd=starting,
        denominator_usd=starting,
        denominator_label=XSMOM_DENOMINATOR_LABEL,
        cost_scenarios=MappingProxyType(scenarios),
        no_cost_returns=scenario_returns(inputs, decisions, starting, multiplier=0),
        precision_text=parameters.precision.text,
    )


def revalue(
    inputs: BaselineInputs, weights: Mapping[str, Fraction], day: date
) -> tuple[Fraction, Fraction, Fraction]:
    """``(growth, gross exposure, net exposure)`` of a held book over one day ([G p.8]).

    ``growth = 1 + sum w_i r_i`` with ``r_i`` the day's close-to-close return; the exposures are the
    book's ``sum |w|`` and ``sum w`` ([G p.19]: report the realized exposure).

    Raises:
        InputError: a held instrument's close is missing on ``day`` or the day before it.
    """
    growth = Fraction(1)
    gross = Fraction(0)
    net = Fraction(0)
    for instrument_id, weight in weights.items():
        if weight == 0:
            continue
        growth += weight * day_return(inputs, instrument_id, day)
        gross += abs(weight)
        net += weight
    return growth, gross, net


def drifted_weights(
    inputs: BaselineInputs, weights: Mapping[str, Fraction], day: date
) -> Mapping[str, Fraction]:
    """The pre-trade weights of the decision after ``day`` ([G p.8], PB4's turnover basis)."""
    growth, _, _ = revalue(inputs, weights, day)
    if growth == 0:
        raise InputError("a book whose growth factor is zero cannot be reweighted")
    drifted = {
        instrument_id: weight * (1 + day_return(inputs, instrument_id, day)) / growth
        for instrument_id, weight in weights.items()
        if weight != 0
    }
    return MappingProxyType(drifted)


def decision_instant_utc(day: date) -> datetime:
    """The 00:00 UTC decision instant of a decision day (the interval's own boundary)."""
    return datetime.combine(day, time(0, 0), tzinfo=UTC)


def day_return(inputs: BaselineInputs, instrument_id: str, day: date) -> Fraction:
    """The close-to-close return of one **held** position over one UTC day ([G p.16]).

    Both legs are the position's own held marks
    (:func:`~aiquant.crypto.baselines.trend.held_mark`), never a raw bar read: a held position is
    marked at an incomplete day's own last traded close (class-8 decision) and a row-less venue
    day holds the prior mark under the class-9 disambiguation (an unchanged mark inside an
    archived month, a loud refusal for an acquisition hole or when no prior observation exists).
    The venue no-trade reading makes the day's return - and so the position's P&L contribution -
    exactly zero when the venue produced no new information.

    Raises:
        InputError: a leg's mark is unavailable under the held-mark discipline (a held book is
            never valued at an invented price, [G p.14]).
    """
    current, _ = trend_module.held_mark(inputs, instrument_id, day)
    previous, _ = trend_module.held_mark(inputs, instrument_id, day - timedelta(days=1))
    return current / previous - 1


def terminated_names(
    inputs: BaselineInputs, weights: Mapping[str, Fraction], day: date
) -> frozenset[str]:
    """The held names whose instrument the venue TERMINATED on or before ``day`` (class 10).

    The archive of a terminated instrument ends (its last archived period is strictly before the
    day), so the held position is closed at its last observed close and must leave the book: the
    marks already realize the close (the class-9/10 hold gives a zero return on that day), and this
    set is what the account drops from the book it carries forward.
    """
    closed: set[str] = set()
    for instrument_id, weight in weights.items():
        if weight == 0:
            continue
        _, provenance = trend_module.held_mark(inputs, instrument_id, day)
        if provenance.startswith("terminated("):
            closed.add(instrument_id)
    return frozenset(closed)


def funding_of_interval(
    inputs: BaselineInputs,
    weights: Mapping[str, Fraction],
    *,
    start_utc: datetime,
    end_utc: datetime,
    equity: Fraction,
) -> Fraction:
    """The funding charged on the book held inside ``(start, end]`` ([G p.16, p.17]; D98 marks).

    The charge is ``sum_i q_i . M_i . f_i`` (positive = paid away, [G p.17]) with ``q_i`` the base
    quantity the held weight represents: a weight-based book holds ``q_i = w_i . E / M_i`` at the
    settlement's own mark (the frozen weight convention: no separate quantity exists in this
    account, its SCHEMA records contributions as ``w . r``), so ``q_i . M_i . f_i = w_i . E . f_i``
    and the mark cancels **exactly** - the superseded arithmetic charged ``w . E . M . f``, which
    multiplies dollars by a price again and overstates a settlement by the factor ``M`` (on the
    fixture world's ETHUSDT book it charged $10,325.60 where the dimensional charge is ~$1.54).

    The interval is half-open on the left and closed on the right ([G p.17]'s event order: a
    settlement due at an instant settles on the position held **before** that instant's fills). A
    settlement exactly at the previous decision instant therefore belongs to the record that was
    holding the *older* book, never to this one.

    ``equity`` is the equity the book was sized at (the trade's equity, D102): the quantity held
    through the interval was established at that equity.
    """
    total = Fraction(0)
    for instrument_id, weight in weights.items():
        if weight == 0:
            continue
        for row in inputs.funding_rows(instrument_id):
            if not (start_utc < row.calc_time_utc <= end_utc):
                continue
            total += weight * equity * row.rate_decimal
    return total


def scenario_returns(
    inputs: BaselineInputs,
    decisions: Sequence[XsmomDecision],
    starting: Fraction,
    *,
    multiplier: int,
) -> tuple[Fraction, ...]:
    """The daily net returns of one 1x/2x/3x scenario (or the no-cost variant at ``0``).

    The no-cost variant (``multiplier == 0``) is [G p.16]'s "no-cost output for arithmetic
    comparison": the same book and returns with **neither** execution costs **nor** funding, which
    is the pb5 fixture's own reading (``02_xsmom.yaml`` ``no_cost_variant``: "no funding either:
    the no-cost output is a pure arithmetic comparison").
    """
    parameters = inputs.parameters_or_raise
    model = CostModel.from_parameters(parameters.ledger)
    equity = starting
    weights: Mapping[str, Fraction] = MappingProxyType({})
    out: list[Fraction] = []
    for decision in decisions:
        day = decision.decision_day
        marked = day - timedelta(days=1)
        growth, _, _ = revalue(inputs, weights, marked)
        pretrade = drifted_weights(inputs, weights, marked)
        # a suspended decision trades nothing: the book held into the decision (the drifted
        # pre-trade book) stands - the same reading as the primary series; substituting the
        # previous undrifted weights (or the intended weight 0) would trade the day's drift,
        # which [G p.17]/PD24 forbid
        targets = (
            MappingProxyType(dict(decision.legs.target_weights))
            if decision.legs.available
            else pretrade
        )
        cost = (
            turnover_cost(
                model=model,
                pretrade_weights=pretrade,
                target_weights=targets,
                equity=equity * growth,
                multiplier=multiplier,
            ).cost_usd
            if multiplier > 0
            else Fraction(0)
        )
        gross_pnl = equity * (growth - 1)
        funding = (
            Fraction(0)
            if multiplier == 0
            else funding_of_interval(
                inputs,
                weights,
                start_utc=decision_instant_utc(marked),
                end_utc=decision_instant_utc(day),
                equity=equity,
            )
        )
        equity_end = equity + gross_pnl - funding - cost
        out.append((equity_end - equity) / starting)
        equity = equity_end
        # class 10, the same closure as the primary series: a terminated held name leaves the book
        closed = terminated_names(inputs, weights, marked)
        weights = (
            targets
            if not closed
            else MappingProxyType(
                {name: value for name, value in targets.items() if name not in closed}
            )
        )
    return tuple(out)


def compare_readings(ranking: XsmomRanking) -> bool:
    """True iff the compounded and arithmetic readings rank identically (E-PB5-5)."""
    compounded = [item.instrument_id for item in ranking.ranked]
    arithmetic = [
        item.instrument_id
        for item in sorted(
            ranking.ranked, key=lambda item: (-item.arithmetic_30d, item.instrument_id)
        )
    ]
    return compounded == arithmetic
