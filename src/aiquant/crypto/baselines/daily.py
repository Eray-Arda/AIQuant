"""The decision-day driver: the three baselines (and the benchmark) over a decision sequence.

This module is the piece the real-data entry point (`aiquant.crypto.baselines_cli`) drives: given
the PB2 universe per decision day and the panels, it produces, for every decision day and every
baseline, the [G p.16] per-day record (net account return, gross P&L, funding, trading costs,
exposure, turnover) on the baseline's own denominator.

The driver **composes the frozen cores** and re-implements no account rule of its own:

* the trend runs :func:`aiquant.crypto.baselines.trend.trend_execution` at every decision (the PD20
  fill, lot rounding toward zero, the minimum-notional drop, PD24's cancelled remainder, the PD27
  participation cap when the caller supplies the trailing medians) and books each day's post-fill
  part through :func:`~aiquant.crypto.baselines.trend.trend_account`; the positions carried across
  a close into the next fill are marked by
  :func:`~aiquant.crypto.baselines.trend.carry_into_fill`;
* the xsmom runs :func:`aiquant.crypto.baselines.xsmom.xsmom_account` over the decision sequence
  (once-daily rebalance, the drifted pre-trade weights, the D102 pre-trade-equity turnover charge,
  the min-4 suspension keeping the drifted book with no trade and no charge);
* the carry runs :func:`~aiquant.crypto.baselines.carry.carry_open`,
  :func:`~aiquant.crypto.baselines.carry.carry_close` and
  :func:`~aiquant.crypto.baselines.carry.carry_payments` (matched base quantities, both legs
  charged, D98 settlement marks);
* the benchmark runs :func:`aiquant.crypto.baselines.venue_benchmark.venue_benchmark`
  (PD18's one-decision-lagged membership).

Costs follow [G p.18] on every path: the driver charges the **actual traded notional** of each day's
realized delta (never the full re-target notional), so ``trading_costs == rate x turnover x
turnover_equity`` holds by construction; an order that was refused, dropped, unfilled or absent
from the day's book is a per-instrument record with its [G p.7] reason code and changes no holdings
(PD24: a rejected or partial order changes realized holdings; the intended weights are never
substituted).

Timing conventions: the trend record for decision day ``D`` books day ``D``'s own return - the book
set at ``D-1`` marked from its close into ``D``'s 01:00 fill, then the book set at ``D`` marked from
that fill to ``D``'s close (the frozen ``trend_account`` semantics for a once-daily rebalance). The
xsmom record for decision day ``D`` books the interval ending at ``D``'s decision (the frozen
``xsmom_account`` semantics) and the rebalance at ``D``. The [G p.17] identity
``equity_end = equity_start + gross_pnl - funding - trading_costs`` is closed on every record.

The 1x/2x/3x cost scenarios recompute the whole series end to end ([G p.16]) and the no-cost output
is a separate end-to-end pass with **neither costs nor funding** (the ratified reading).
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.exact import exact_number, exact_text, exact_text_map
from aiquant.crypto.baselines.panels import BaselineInputs, SettlementLedger, fill_instant_utc
from aiquant.crypto.baselines.venue_benchmark import VenueBenchmark, venue_benchmark
from aiquant.crypto.ledger.costs import CostModel, execution_cost
from aiquant.crypto.ledger.errors import InputError

__all__ = [
    "BASELINE_NAMES",
    "CARRY_ARMS",
    "DailyBaselineRecord",
    "check_carry_arms",
    "consecutive_days",
    "declared_carry_arms",
    "run_all",
    "run_benchmark",
    "run_carry",
    "run_trend",
    "run_xsmom",
    "spot_leg_matches",
]

BASELINE_NAMES = ("trend", "xsmom", "carry", "venue_benchmark")

#: The no-cost variant's scenario key ([G p.16]: retained for arithmetic comparison).
NO_COST_KEY = "no_cost"

#: The mark-provenance prefix of a TERMINATED instrument (class-10 decision): the venue ended it,
#: so the held position is closed at its last observed close (D52/D55) and dropped from the book.
_TERMINATED_PREFIX = "terminated("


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
    #: This day's net return under each 1x/2x/3x scenario ([G p.16]: no window is selected) and
    #: under the no-cost variant (``NO_COST_KEY``); every series is a full end-to-end recomputation.
    cost_scenarios: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    contributions: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    signed_exposure: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    #: The pre-trade weights the turnover is measured against ([G p.8]/D102: the previous book
    #: drifted to the trade, on the equity at the trade).
    pretrade_weights: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    #: The equity the turnover was measured on ([G p.18]/D102: the pre-trade equity at the trade),
    #: so the report can reconcile ``costs == rate x turnover x equity`` by construction.
    turnover_equity_usd: Fraction = Fraction(0)
    #: The instruments this decision skipped with their [G p.7] reason code (PD22/PD24/PD27): the
    #: report's ``missing_data_decisions`` rows, so a skip names the instrument, never a bare day.
    skipped: tuple[tuple[str, str], ...] = ()
    #: The [G p.7] code of a **decision-level** missing-data event (a min-4 suspension); per
    #: instrument events ride in ``skipped``. ``None``: the note is an annotation only.
    missing_reason: str | None = None
    #: The day's held positions valued at an incomplete day's own last traded close, with the
    #: provenance text ([G p.7], the class-8 decision): the freshest real observation, never a
    #: stale carry. Empty on a day every held position's bar is complete for.
    mark_provenance: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    #: The instruments whose **computed** target was exactly zero and whose held position was
    #: therefore exited at the PD20 open (the desired position is flat; costs are charged on the
    #: traded delta). Distinct from ``skipped``: an uncomputed/skipped instrument holds.
    exits: tuple[str, ...] = ()
    #: The settlements whose D98 mark the venue's tape does not carry (class-13 decision): a
    #: recorded ``(instrument_id, instant ISO, [G p.7] reason code)`` row per skipped settlement,
    #: never a guessed charge. ``settlements_read`` counts the marks the day's funding reads found,
    #: so the report publishes the funding coverage (found / found + holes).
    settlements_read: int = 0
    settlement_holes: tuple[tuple[str, str, str], ...] = ()
    #: The held positions CLOSED this day because the venue terminated their instrument (class-10
    #: decision): ``(instrument_id, last observed day)`` sorted. The position is realized at that
    #: day's close - the D52/D55 last-valid-close convention - with no cost (the venue no longer
    #: trades; the cost model prices executed orders) and is gone from the book afterwards.
    terminations: tuple[tuple[str, str], ...] = ()
    note: str = ""

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the day.

        Every exact value goes through :func:`~aiquant.crypto.baselines.exact.exact_text`: the
        full-span run carries compounded-equity terms with hundreds of thousands of digits (the
        class-7 crash was this method's ``str`` on a 2,376th-day equity), so an exact fraction
        longer than the established limit is published as its digest instead of its text. Values
        under the limit render exactly as before.

        The two **equity** fields go through
        :func:`~aiquant.crypto.baselines.exact.exact_number` instead: above the limit they carry
        the encoded readable form (`{"decimal", "decimal_is_exact", "fraction_chars",
        "fraction_sha256"}`), so the
        record's own account level stays a number a reader can parse (the controller's ruling,
        2026-10-12, option (b)); the digest keeps the record injective.
        """
        return MappingProxyType(
            {
                "day": self.day.isoformat(),
                "equity_start_usd": exact_number(self.equity_start_usd),
                "equity_end_usd": exact_number(self.equity_end_usd),
                "daily_net_account_return": exact_text(self.net_return),
                "no_cost_daily_net_return": exact_text(self.no_cost_return),
                "gross_pnl_usd": exact_text(self.gross_pnl_usd),
                "funding_usd": exact_text(self.funding_usd),
                "trading_costs_usd": exact_text(self.trading_costs_usd),
                "gross_exposure": exact_text(self.gross_exposure),
                "net_exposure": exact_text(self.net_exposure),
                "turnover": exact_text(self.turnover),
                "pretrade_weights": exact_text_map(self.pretrade_weights),
                "turnover_equity_usd": exact_text(self.turnover_equity_usd),
                "cost_scenarios": exact_text_map(self.cost_scenarios),
                "skipped": [
                    {"instrument_id": name, "reason_code": code} for name, code in self.skipped
                ],
                "missing_reason": self.missing_reason,
                "exits": list(self.exits),
                "terminations": [
                    {"instrument_id": name, "last_observed_day": last}
                    for name, last in self.terminations
                ],
                "settlements_read": self.settlements_read,
                "settlement_holes": [
                    {"instrument_id": name, "instant_utc": instant, "reason_code": code}
                    for name, instant, code in self.settlement_holes
                ],
                "mark_provenance": dict(sorted(self.mark_provenance.items())),
                "note": self.note,
            }
        )


def consecutive_days(days: Sequence[date]) -> tuple[date, ...]:
    """The once-daily decision sequence, refused when a day is missing between two decisions.

    The trend's carry-in and the funding interval partition need the immediately preceding
    decision day; a gap would silently drop a day's return (the PB2 membership log is daily).

    Raises:
        InputError: the days are not strictly increasing in single-day steps.
    """
    ordered = tuple(sorted(days))
    if not ordered:
        raise InputError("a baseline run needs at least one decision day")
    for earlier, later in pairwise(ordered):
        if later != earlier + timedelta(days=1):
            raise InputError(
                f"{later.isoformat()}: the decision days must be consecutive (once-daily "
                f"schedule); the previous decision is {earlier.isoformat()}"
            )
    return ordered


def _medians_for_day(
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None, day: date
) -> Mapping[str, Fraction] | None:
    """The PD27 medians of one decision day, or ``None`` for a world without a volume series.

    A day **absent** from a supplied mapping is a sourced-data failure, not "no cap": the empty
    mapping refuses every order of that day (never an uncapped fill), while ``None`` means the world
    declares no hourly volume series at all (the fixture path's own position).
    """
    if participation_medians is None:
        return None
    return participation_medians.get(day, MappingProxyType({}))


# ------------------------------------------------------------------------------------- trend
def _trend_series(
    inputs: BaselineInputs,
    ordered: tuple[date, ...],
    *,
    multiplier: int,
    charge_costs: bool,
    charge_funding: bool,
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None,
    book_cache: MutableMapping[date, trend_module.TrendBookResult] | None = None,
) -> tuple[DailyBaselineRecord, ...]:
    """One full end-to-end trend pass ([G p.16]: the scenarios recompute the whole series).

    Every decision day runs the frozen core: the carried book is marked into the PD20 fill, the
    day's book is built and executed at that fill with the equity at the fill instant, and the
    post-fill part is the frozen ``trend_account`` day. ``multiplier`` scales the fill costs (the
    1x/2x/3x scenarios); ``charge_costs``/``charge_funding`` implement the no-cost variant.

    ``book_cache`` shares the day's **scenario-invariant** state - the PD22/PD11 book (signals,
    inverse-vol weights, the covariance and the volatility scalar, i.e. the day's whole expensive
    computation) - across the four series. The book is a pure function of ``(inputs, day)``: the
    scenarios differ only in what they charge (the fill costs scale, the no-cost variant zeroes
    costs and funding), never in the book they trade, so the shared object is exactly the one each
    series would have built (the byte-identity gate asserts this on the fixture and a real slice).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    starting = ledger.starting_equity_usd
    equity = starting
    previous: trend_module.TrendExecution | None = None
    out: list[DailyBaselineRecord] = []
    for day in ordered:
        # class 13: the day's settlement-read ledger - every D98 mark the charged path reads is
        # counted and every settlement the venue's tape does not carry is recorded (never zero)
        settlement_ledger = SettlementLedger()
        carried = (
            trend_module.carry_into_fill(inputs, previous, day, ledger=settlement_ledger)
            if previous is not None
            else None
        )
        carried_quantities = dict(carried.quantities) if carried is not None else {}
        pre_pnl = carried.gross_pnl_usd if carried is not None else Fraction(0)
        pre_funding = (
            carried.funding_usd if (carried is not None and charge_funding) else Fraction(0)
        )
        equity_at_fill = equity + pre_pnl - pre_funding
        # the book: PD22 skips are records, and a refused construction refuses the run (design
        # section 6: an empty set or fewer than two in-book instruments has no covariance, a
        # non-zero sign on a zero vol has no finite weight - "never a silent carry-forward of the
        # previous book"). The ONE exception is the sample's build-up: design section 4.1.2 says an
        # instrument whose 90-return window is not complete is SKIPPED for that decision (PD22), so
        # while NO eligible instrument is in book and no book has ever been built there is nothing
        # to carry forward and the early decisions are RECORDED warm-up skips (the xsmom min-4
        # suspension's precedent, design section 4.2.4); the strategy starts at the first buildable
        # decision. Every other refusal keeps its design meaning on every decision, warm-up or not.
        signals = trend_module.trend_signals(inputs, day)
        if previous is None and all(signal.status != trend_module.IN_BOOK for signal in signals):
            out.append(_warmup_record(inputs, day, equity=equity, signals=signals))
            continue
        try:
            book = None if book_cache is None else book_cache.get(day)
            if book is None:
                book = trend_module.trend_book(inputs, day, signals=signals)
                if book_cache is not None:
                    book_cache[day] = book
        except InputError as error:
            raise InputError(
                f"{day.isoformat()}: the trend book cannot be built: {error}"
            ) from error
        execution = trend_module.trend_execution(
            inputs,
            book,
            equity_usd=equity_at_fill,
            denominator_usd=starting,
            cost_model=model,
            participation_medians=_medians_for_day(participation_medians, day),
        )
        post = trend_module.trend_account(
            inputs, execution, days=1, settlement_ledger=settlement_ledger
        ).days[0]
        fill_prices = {fill.instrument_id: fill.fill_price_usd for fill in execution.fills}
        # the day's realized book: the executed (lot-rounded) quantities; a carried position whose
        # order was refused, dropped, unfilled or absent from today's book is NOT traded - the
        # pre-trade position stands (PD24, [G p.17]) and is marked by the caller below
        executed = {
            fill.instrument_id: fill.lot_rounded_quantity
            for fill in execution.fills
            if fill.lot_rounded_quantity != 0
        }
        # a COMPUTED zero target means the desired position is FLAT: the instrument exits at the
        # PD20 open (the book's targets ARE its desired positions; controller decision), while an
        # uncomputed/skipped instrument - E-PB5-1's zero-vol flat, a PD22 gap skip, an instrument
        # absent from the book - HOLDS its existing position: absence of a signal is never a signal
        # to exit. An exit needs a fill bar (nothing trades without one): otherwise the position
        # stands, recorded no_trade
        zero_targets = {
            instrument_id
            for instrument_id, weight in book.final_weights.items()
            if trend_module.weight_is_zero(weight) and instrument_id not in book.flat
        }
        exited = {
            instrument_id: carried_quantities[instrument_id]
            for instrument_id in zero_targets
            if carried_quantities.get(instrument_id, Fraction(0)) != 0
            and instrument_id in fill_prices
        }
        standing = {
            instrument_id: quantity
            for instrument_id, quantity in carried_quantities.items()
            if instrument_id not in executed and instrument_id not in exited
        }
        standing_pnl: dict[str, Fraction] = {}
        standing_gross = Fraction(0)
        standing_net = Fraction(0)
        terminations: dict[str, str] = {}
        for instrument_id, quantity in standing.items():
            close, provenance = trend_module.held_mark(inputs, instrument_id, day)
            if provenance.startswith(_TERMINATED_PREFIX):
                # class 10: the venue ENDED the instrument (the archive's last archived period is
                # strictly before this day), so the position is CLOSED at this last observed close
                # - the D52/D55 last-valid-close convention, realized here - and it is dropped from
                # the book carried into tomorrow. No cost is charged: the cost model prices
                # executed orders at a PD20 fill, and the venue no longer trades (there is no fill
                # price, spread or participation to charge; [G p.18]'s "actual traded notional" is
                # zero by construction - a termination is not an execution).
                terminations[instrument_id] = provenance[len(_TERMINATED_PREFIX) : -1]
            fill_price = fill_prices.get(instrument_id)
            if fill_price is None:
                # no PD20 fill bar: the standing position's own day is measured between the two
                # real closes it has ([G p.7]: a missing bar is a recorded no_trade, never a zero)
                fill_price, _ = trend_module.held_mark(
                    inputs, instrument_id, day - timedelta(days=1)
                )
            standing_pnl[instrument_id] = quantity * (close - fill_price)
            standing_gross += abs(quantity * close)
            standing_net += quantity * close
        # [G p.18]: cost = rate x the ACTUAL traded notional, i.e. the realized delta the turnover
        # publishes (never the full re-target notional), charged on the pre-trade equity at the
        # trade (D102); the traded delta is zero wherever nothing was executed
        traded: dict[str, Fraction] = {}
        for instrument_id, quantity in executed.items():
            delta = quantity - carried_quantities.get(instrument_id, Fraction(0))
            if delta != 0:
                traded[instrument_id] = abs(delta) * fill_prices[instrument_id]
        for instrument_id, quantity in exited.items():
            # the computed zero: the whole pre-trade position is traded out at the PD20 open
            traded[instrument_id] = abs(quantity) * fill_prices[instrument_id]
        traded_notional = sum(traded.values(), Fraction(0))
        # the pre-trade and realized weights are marked at the same fill prices, so
        # turnover == sum |realized - pretrade| and costs == rate x turnover x equity exactly
        pretrade: dict[str, Fraction] = {}
        realized_weights: dict[str, Fraction] = {}
        if equity_at_fill != 0:
            for instrument_id, quantity in carried_quantities.items():
                price = fill_prices.get(instrument_id)
                if price is None:
                    # a held book is valued at the freshest real observation (class 8)
                    price, _ = trend_module.held_mark(
                        inputs, instrument_id, day - timedelta(days=1)
                    )
                pretrade[instrument_id] = quantity * price / equity_at_fill
                if instrument_id in standing:
                    realized_weights[instrument_id] = pretrade[instrument_id]
            for instrument_id, quantity in executed.items():
                realized_weights[instrument_id] = (
                    quantity * fill_prices[instrument_id] / equity_at_fill
                )
        turnover = Fraction(0) if equity_at_fill == 0 else traded_notional / equity_at_fill
        components = [
            execution_cost(
                model=model,
                instrument_id=instrument_id,
                fill_notional=notional,
                multiplier=multiplier,
            )
            for instrument_id, notional in sorted(traded.items())
        ]
        costs = (
            sum((item.total for item in components), Fraction(0)) if charge_costs else Fraction(0)
        )
        fee = sum((item.fee for item in components), Fraction(0)) if charge_costs else Fraction(0)
        half_spread = (
            sum((item.half_spread for item in components), Fraction(0))
            if charge_costs
            else Fraction(0)
        )
        slippage = (
            sum((item.slippage_impact for item in components), Fraction(0))
            if charge_costs
            else Fraction(0)
        )
        funding = pre_funding + (post.funding_usd if charge_funding else Fraction(0))
        gross_pnl = pre_pnl + post.gross_pnl_usd + sum(standing_pnl.values(), Fraction(0))
        equity_end = equity + gross_pnl - funding - costs
        contributions: dict[str, Fraction] = {}
        if carried is not None:
            for instrument_id, value in carried.per_instrument_pnl_usd.items():
                contributions[instrument_id] = value / starting
        for instrument_id, value in standing_pnl.items():
            contributions[instrument_id] = contributions.get(instrument_id, Fraction(0)) + (
                value / starting
            )
        for instrument_id, quantity in executed.items():
            close, _ = trend_module.held_mark(inputs, instrument_id, day)
            value = quantity * (close - fill_prices[instrument_id])
            contributions[instrument_id] = contributions.get(instrument_id, Fraction(0)) + (
                value / starting
            )
        # class 8: every held position's day mark is recorded with its provenance, so a stale-mark
        # audit can see where an incomplete day's own last traded close was used
        mark_provenance: dict[str, str] = {}
        for instrument_id in sorted(set(executed) | set(standing)):
            _, provenance = trend_module.held_mark(inputs, instrument_id, day)
            if provenance != "usable_daily_close":
                mark_provenance[instrument_id] = provenance
        skipped = _trend_skips(book, execution, standing)
        noted_unfilled = set(execution.unfilled)
        notes = [
            f"{fill.instrument_id}: {fill.refused_because}"
            for fill in execution.fills
            if fill.refused
        ] + [f"{name}: no PD20 fill bar" for name in execution.unfilled if name not in fill_prices]
        notes += [
            f"{name}: the carried position is not in today's book or its order was not filled; it "
            "stands and is marked to the close (no_trade)"
            for name in sorted(standing)
            if name not in noted_unfilled
            and name not in fill_prices
            and name not in {fill.instrument_id for fill in execution.fills if fill.refused}
        ]
        notes += [
            f"{name}: the computed target is zero; the position is exited at the PD20 open (flat)"
            for name in sorted(exited)
        ]
        notes += [
            f"{name}: the venue TERMINATED the instrument (the archive ends after {last}); the "
            "position is closed at that last observed close, realized with no cost (the venue no "
            "longer trades; D52/D55's last-valid-close convention) and gone from the book"
            for name, last in sorted(terminations.items())
        ]
        if any(fill.capped for fill in execution.fills):
            notes.append(
                "orders capped at 0.1 % of the trailing median hourly quote volume ([G p.18], "
                "PD27); the remainders are cancelled (PD24)"
            )
        out.append(
            DailyBaselineRecord(
                day=day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=(equity_end - equity) / starting,
                no_cost_return=gross_pnl / starting,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=costs,
                fee_usd=fee,
                half_spread_usd=half_spread,
                slippage_impact_usd=slippage,
                gross_exposure=(post.gross_exposure_usd + standing_gross) / starting,
                net_exposure=(post.net_exposure_usd + standing_net) / starting,
                turnover=turnover,
                contributions=MappingProxyType(contributions),
                signed_exposure=MappingProxyType(realized_weights),
                pretrade_weights=MappingProxyType(pretrade),
                turnover_equity_usd=equity_at_fill,
                skipped=skipped,
                exits=tuple(sorted(exited)),
                terminations=tuple(sorted(terminations.items())),
                settlements_read=settlement_ledger.marks_read,
                settlement_holes=settlement_ledger.as_holes(),
                mark_provenance=MappingProxyType(mark_provenance),
                note="; ".join(notes),
            )
        )
        equity = equity_end
        # the book carried into tomorrow: the executed fills plus the standing positions (PD24), so
        # a position whose order never filled is held into the next fill and never vanishes; a
        # TERMINATED instrument's position is the one exception - it was closed at its last
        # observed close today and must not be carried (class 10)
        standing_into_tomorrow = {
            name: quantity for name, quantity in standing.items() if name not in terminations
        }
        if carried is not None and standing_into_tomorrow and previous is not None:
            carried_fills = {fill.instrument_id: fill for fill in previous.fills}
            previous = replace(
                execution,
                fills=tuple(execution.fills)
                + tuple(
                    replace(carried_fills[name], lot_rounded_quantity=quantity)
                    for name, quantity in sorted(standing_into_tomorrow.items())
                    if name in carried_fills
                ),
            )
        else:
            previous = execution
    return tuple(out)


def _warmup_record(
    inputs: BaselineInputs,
    day: date,
    *,
    equity: Fraction,
    signals: Sequence[trend_module.TrendSignal],
) -> DailyBaselineRecord:
    """One warm-up decision of the trend: nothing is traded and every gap is recorded.

    The sample's build-up (before any book can be built) is not a strategy decision: no position
    exists to trade, so the account is unchanged, and every eligible instrument whose 90-return
    window is not complete is recorded with its PD22 skip reason ([G p.7]/design section 4.1.2:
    an instrument is SKIPPED for that decision, never made ineligible and never a zero). The
    decision-level row is flagged (``missing_reason``) the way the xsmom's min-4 suspension is, so
    the report shows the run's real start rather than a silent flat stretch.
    """
    skipped = tuple(
        sorted(
            (signal.instrument_id, _reason_code(signal.skip_reason))
            for signal in signals
            if signal.status != trend_module.IN_BOOK
        )
    )
    return DailyBaselineRecord(
        day=day,
        equity_start_usd=equity,
        equity_end_usd=equity,
        net_return=Fraction(0),
        no_cost_return=Fraction(0),
        gross_pnl_usd=Fraction(0),
        funding_usd=Fraction(0),
        trading_costs_usd=Fraction(0),
        fee_usd=Fraction(0),
        half_spread_usd=Fraction(0),
        slippage_impact_usd=Fraction(0),
        gross_exposure=Fraction(0),
        net_exposure=Fraction(0),
        turnover=Fraction(0),
        turnover_equity_usd=equity,
        cost_scenarios=MappingProxyType(
            {
                **{
                    f"x{multiplier}": Fraction(0)
                    for multiplier in inputs.parameters_or_raise.ledger.cost_scenario_multipliers
                },
                NO_COST_KEY: Fraction(0),
            }
        ),
        skipped=skipped,
        missing_reason="unknown",
        note=(
            "warm-up: no instrument carries a complete "
            f"{inputs.parameters_or_raise.trend_lookback_days}-return window, so no trend book "
            "exists and nothing is traded; the strategy starts at the first buildable decision"
        ),
    )


def _trend_skips(
    book: trend_module.TrendBookResult,
    execution: trend_module.TrendExecution,
    standing: Mapping[str, Fraction],
) -> tuple[tuple[str, str], ...]:
    """Every per-instrument skip/drop of one trend decision with its [G p.7] reason code.

    * a PD22 incomplete-window skip carries the signal's own reason;
    * an order with no PD20 fill bar is unfilled, reason ``no_trade`` (design section 6);
    * an order whose PD27 participation median is not sourced is refused, reason ``unknown``
      (design section 6's own reading);
    * a fill below the minimum notional after rounding is dropped, reason
      ``min_notional_after_rounding`` (design section 6; an intended order only - a zero target
      places no order);
    * a carried position that stood (an uncomputed/skipped instrument, an E-PB5-1 flat target, an
      absent or unfillable one) is not traded: ``no_trade``. A **computed** zero target does not
      appear here: it is an exit (``DailyBaselineRecord.exits``), not a missing value.
    """
    skipped: list[tuple[str, str]] = [
        (signal.instrument_id, _reason_code(signal.skip_reason)) for signal in book.skipped
    ]
    with_fill = {fill.instrument_id for fill in execution.fills}
    refused = {fill.instrument_id for fill in execution.fills if fill.refused}
    skipped.extend((name, "no_trade") for name in execution.unfilled if name not in with_fill)
    skipped.extend((name, "unknown") for name in sorted(refused))
    skipped.extend(
        (fill.instrument_id, "min_notional_after_rounding")
        for fill in execution.fills
        if fill.dropped and fill.desired_quantity != 0
    )
    named = refused | {signal.instrument_id for signal in book.skipped}
    skipped.extend((name, "no_trade") for name in sorted(standing) if name not in named)
    return tuple(sorted(set(skipped)))


def run_trend(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None = None,
) -> tuple[DailyBaselineRecord, ...]:
    """The trend baseline's decision-day series ([G p.16], PD22/PD11/PD20/PD21/PD24/PD27).

    The 1x series is the primary one; the 2x/3x scenarios and the no-cost variant each recompute
    the whole series end to end ([G p.16]: no window is selected) and are attached to every record.

    Raises:
        InputError: the decision days are not consecutive, or a decision's book refuses (design
            section 6: an empty/too-small eligible set or a zero volatility with a non-zero sign is
            a refusal, never a silent carry-forward).
    """
    ordered = consecutive_days(days)
    multipliers = tuple(sorted(inputs.parameters_or_raise.ledger.cost_scenario_multipliers))
    if 1 not in multipliers:
        raise InputError("the frozen cost scenarios must include 1x ([G p.16])")
    # the day's book is scenario-invariant (a pure function of the loaded inputs and the day):
    # the four series share one construction per day instead of rebuilding it four times, which is
    # the day's dominant cost (the covariance/volatility pipeline). The sharing is byte-identical
    # by construction - each series trades the very object it would have built itself.
    book_cache: dict[date, trend_module.TrendBookResult] = {}
    runs = {
        f"x{multiplier}": _trend_series(
            inputs,
            ordered,
            multiplier=multiplier,
            charge_costs=True,
            charge_funding=True,
            participation_medians=participation_medians,
            book_cache=book_cache,
        )
        for multiplier in multipliers
    }
    no_cost = _trend_series(
        inputs,
        ordered,
        multiplier=1,
        charge_costs=False,
        charge_funding=False,
        participation_medians=participation_medians,
        book_cache=book_cache,
    )
    primary = runs["x1"]
    records: list[DailyBaselineRecord] = []
    for index, record in enumerate(primary):
        scenarios = {name: values[index].net_return for name, values in runs.items()}
        scenarios[NO_COST_KEY] = no_cost[index].net_return
        records.append(
            replace(
                record,
                no_cost_return=no_cost[index].net_return,
                cost_scenarios=MappingProxyType(scenarios),
            )
        )
    return tuple(records)


# ------------------------------------------------------------------------------------ xsmom
def run_xsmom(
    inputs: BaselineInputs,
    days: Sequence[date],
) -> tuple[DailyBaselineRecord, ...]:
    """The xsmom baseline's decision-day series ([G p.16]: once-daily rebalance).

    The sequence runs through the frozen :func:`~aiquant.crypto.baselines.xsmom.xsmom_account`
    (the drifted pre-trade weights, the D102 pre-trade-equity turnover charge, funding on the book
    held, the min-4 suspension keeping the previous book); the account's own 1x/2x/3x and no-cost
    series are attached to every record.

    Raises:
        InputError: a decision's ranking reads a day whose closes cannot be valued ([G p.14]).
    """
    ordered = tuple(sorted(days))
    if not ordered:
        raise InputError("a baseline run needs at least one decision day")
    decisions = [xsmom_module.xsmom_decision(inputs, day) for day in ordered]
    account = xsmom_module.xsmom_account(inputs, decisions)
    scenarios = account.cost_scenarios
    out: list[DailyBaselineRecord] = []
    for index, day_row in enumerate(account.days):
        marked = day_row.day_utc - timedelta(days=1)
        contributions: dict[str, Fraction] = {}
        mark_provenance: dict[str, str] = {}
        terminations: dict[str, str] = {}
        for instrument_id, weight in day_row.pretrade_weights.items():
            growth_return = xsmom_module.day_return(inputs, instrument_id, marked)
            contributions[instrument_id] = (
                day_row.equity_start_usd * weight * growth_return / account.denominator_usd
            )
            if weight != 0:
                # the class-8/9/10 mark provenance of the held book's own day, recorded exactly as
                # the trend driver records it, so a stale-mark audit sees where a held position was
                # valued from an incomplete day's own close, held through a venue no-trade day, or
                # closed at its last observed close because the venue terminated the instrument
                _, provenance = trend_module.held_mark(inputs, instrument_id, marked)
                if provenance != "usable_daily_close":
                    mark_provenance[instrument_id] = provenance
                    if provenance.startswith(_TERMINATED_PREFIX):
                        terminations[instrument_id] = provenance[len(_TERMINATED_PREFIX) : -1]
        skipped: tuple[tuple[str, str], ...] = tuple(
            (instrument_id, _reason_code(reason))
            for instrument_id, reason in decisions[index].ranking.skipped
        )
        out.append(
            DailyBaselineRecord(
                day=day_row.day_utc,
                equity_start_usd=day_row.equity_start_usd,
                equity_end_usd=day_row.equity_end_usd,
                net_return=day_row.net_return,
                no_cost_return=account.no_cost_returns[index],
                gross_pnl_usd=day_row.gross_pnl_usd,
                funding_usd=day_row.funding_usd,
                trading_costs_usd=day_row.trading_costs_usd,
                fee_usd=day_row.trading_costs_usd,
                half_spread_usd=Fraction(0),
                slippage_impact_usd=Fraction(0),
                gross_exposure=day_row.gross_exposure_usd,
                net_exposure=day_row.net_exposure_usd,
                turnover=day_row.turnover,
                turnover_equity_usd=day_row.equity_start_usd * day_row.growth_factor,
                cost_scenarios=MappingProxyType(
                    {name: values[index] for name, values in scenarios.items()}
                ),
                contributions=MappingProxyType(contributions),
                mark_provenance=MappingProxyType(mark_provenance),
                terminations=tuple(sorted(terminations.items())),
                signed_exposure=MappingProxyType(dict(day_row.target_weights)),
                pretrade_weights=day_row.pretrade_weights,
                skipped=skipped,
                # a min-4 suspension is a decision-level event: nothing is traded that day
                missing_reason="no_trade" if day_row.suspended else None,
                note=day_row.suspension_reason or "",
            )
        )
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


# ------------------------------------------------------------------------------------ carry
def _carry_series(
    inputs: BaselineInputs,
    ordered: tuple[date, ...],
    *,
    arms: Mapping[str, str],
    multiplier: int,
    charge_costs: bool,
    charge_funding: bool,
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None,
) -> tuple[DailyBaselineRecord, ...]:
    """One full end-to-end carry pass ([G p.16]; PD19/PD16 v2/D98/D99/PD24/PD27).

    The position is opened at the PD20 fill only when the trailing 168-hour realized funding sum is
    positive, held through its settlements (charged ``q.M.f`` at the D98 mark on the position held),
    and closed at the next PD20 fill when the condition turns non-positive. An arm whose PD27
    participation volume is not sourced is **refused** for that decision (no position is opened at
    an uncapped size) and the refusal is recorded.
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = CostModel.from_parameters(ledger)
    # the carry's account level is the committed capital it deploys (PD16 v2: 1.15E, the same
    # denominator as its returns), so the equity path and the published ratios share one base
    committed = ledger.starting_equity_usd * parameters.carry_design_capital_fraction
    equity = committed
    out: list[DailyBaselineRecord] = []
    open_states: dict[str, carry_module.CarryOpen] = {}
    # the funding partition uses FILL instants: the pair opened at day D's 01:00 fill is charged
    # every settlement in (fill(D-1), fill(D)] on the position held at that instant, so a settlement
    # exactly at the closing fill still belongs to the pair and one before the opening fill does not
    previous_fill = None
    for day in ordered:
        # class 13: the day's settlement-read ledger (the carry charges q.M.f at the D98 marks it
        # reads; a settlement the venue's tape does not carry is recorded, never charged guessed)
        settlement_ledger = SettlementLedger()
        instant = fill_instant_utc(trend_module.decision_instant_utc(day))
        gross_pnl = Fraction(0)
        funding = Fraction(0)
        costs = Fraction(0)
        fee = Fraction(0)
        traded_notional = Fraction(0)
        contributions: dict[str, Fraction] = {}
        deployed = Fraction(0)
        notes: list[str] = []
        skips: list[tuple[str, str]] = []
        for perp_id, spot_id in sorted(arms.items()):
            day_medians = _medians_for_day(participation_medians, day)
            state = open_states.get(perp_id)
            if state is not None:
                payments = carry_module.carry_payments(
                    inputs,
                    state,
                    start_utc=state.fill_instant_utc if previous_fill is None else previous_fill,
                    until_utc=instant,
                    ledger=settlement_ledger,
                )
                if charge_funding:
                    funding += sum((payment.charged_d98_usd for payment in payments), Fraction(0))
                deployed += state.committed_capital_deployed_usd
            condition = carry_module.carry_condition(
                inputs, perp_id, instant, ledger=settlement_ledger
            )
            if condition.condition_met and state is None:
                if day_medians is not None and perp_id not in day_medians:
                    notes.append(
                        f"{perp_id}: refused: no PD27 trailing median hourly quote volume is "
                        "sourced, so the order is never filled uncapped"
                    )
                    skips.append((perp_id, "unknown"))
                    continue
                without_bar = _legs_without_fill_bar(inputs, perp_id, spot_id, instant)
                if without_bar:
                    # design section 6: an order without a fill bar is unfilled (no_trade), never
                    # filled at an invented price, and the run continues with the arm flat
                    notes.append(
                        f"{perp_id}: not opened: "
                        f"{carry_module.missing_legs_text(without_bar)} has no PD20 fill bar at "
                        f"{instant.isoformat()} (no_trade; PD24)"
                    )
                    skips.append((perp_id, "no_trade"))
                    continue
                state = carry_module.carry_open(
                    inputs,
                    instrument_id=perp_id,
                    spot_instrument_id=spot_id,
                    decision_day=day,
                    cost_model=model,
                    participation_medians=day_medians,
                )
                open_states[perp_id] = state
                if charge_costs:
                    costs += state.entry_costs_usd * multiplier
                fee += state.entry_costs_usd * multiplier if charge_costs else Fraction(0)
                traded_notional += state.spot_notional_usd + state.perp_notional_usd
                contributions[perp_id] = (
                    -state.entry_costs_usd * multiplier if charge_costs else Fraction(0)
                )
                deployed += state.committed_capital_deployed_usd
                notes.append(f"{perp_id}: opened on the PD19 condition")
                if state.capped:
                    notes.append(
                        f"{perp_id}: the entry order was capped at 0.1 % of the trailing median "
                        "hourly quote volume ([G p.18], PD27); the remainder was cancelled (PD24)"
                    )
            elif not condition.condition_met and state is not None:
                if day_medians is not None and perp_id not in day_medians:
                    # design section 6: the order is refused, never filled uncapped; the pair
                    # stays open (reported) and the next decision re-targets from it
                    notes.append(
                        f"{perp_id}: the close is refused: no PD27 trailing median hourly quote "
                        "volume is sourced; the pair stays open (unknown)"
                    )
                    skips.append((perp_id, "unknown"))
                    continue
                without_bar = _legs_without_fill_bar(inputs, perp_id, spot_id, instant)
                if without_bar:
                    # [G p.16]/design section 4.3: a leg that cannot execute leaves the residual
                    # position reported and never silently substituted; the pair stays open
                    notes.append(
                        f"{perp_id}: the pair stays open: "
                        f"{carry_module.missing_legs_text(without_bar)} has no PD20 exit bar at "
                        f"{instant.isoformat()} (no_trade; PD24)"
                    )
                    skips.append((perp_id, "no_trade"))
                    continue
                close = carry_module.carry_close(
                    inputs,
                    state,
                    exit_day=day,
                    cost_model=model,
                    participation_medians=day_medians,
                )
                quantity = close.closed_quantity
                traded_notional += close.spot_exit_notional_usd + close.perp_exit_notional_usd
                spot_pnl = quantity * (close.exit_spot_price_usd - state.spot_fill_price_usd)
                perp_pnl = -quantity * (close.exit_perp_price_usd - state.perp_fill_price_usd)
                gross_pnl += spot_pnl + perp_pnl
                if charge_costs:
                    costs += close.exit_costs_usd * multiplier
                fee += close.exit_costs_usd * multiplier if charge_costs else Fraction(0)
                contributions[spot_id] = contributions.get(spot_id, Fraction(0)) + spot_pnl
                contributions[perp_id] = (
                    contributions.get(perp_id, Fraction(0))
                    + perp_pnl
                    - (close.exit_costs_usd * multiplier if charge_costs else Fraction(0))
                )
                deployed = max(deployed - state.committed_capital_deployed_usd, Fraction(0))
                if close.residual_quantity != 0:
                    # PD24: the remainder of the close is cancelled inside the cap; the residual
                    # matched pair stays open (reported, never substituted) and the next decision
                    # re-targets from the realized position
                    state = state.resized(close.residual_quantity)
                    open_states[perp_id] = state
                    deployed += state.committed_capital_deployed_usd
                    notes.append(
                        f"{perp_id}: {close.residual_quantity} of the matched quantity could not "
                        "be closed inside the participation cap and stays open (PD24: the "
                        "remainder is cancelled, never filled above the cap)"
                    )
                else:
                    del open_states[perp_id]
                notes.append(f"{perp_id}: closed (the PD19 condition turned non-positive)")
            elif state is not None:
                notes.append(f"{perp_id}: held")
            else:
                notes.append(f"{perp_id}: flat (the PD19 condition is not positive)")
        equity_end = equity + gross_pnl - funding - costs
        out.append(
            DailyBaselineRecord(
                day=day,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                net_return=(equity_end - equity) / committed,
                no_cost_return=gross_pnl / committed,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=costs,
                fee_usd=fee,
                half_spread_usd=Fraction(0),
                slippage_impact_usd=Fraction(0),
                gross_exposure=deployed / committed,
                net_exposure=deployed / committed,
                # [G p.16]/PD16 v2: the turnover is the traded fraction of the committed capital
                # (the same denominator as the returns); zero only when nothing was traded
                turnover=traded_notional / committed,
                turnover_equity_usd=committed,
                contributions=MappingProxyType(
                    {name: value / committed for name, value in contributions.items()}
                ),
                signed_exposure=MappingProxyType({}),
                skipped=tuple(sorted(set(skips))),
                settlements_read=settlement_ledger.marks_read,
                settlement_holes=settlement_ledger.as_holes(),
                note="; ".join(notes),
            )
        )
        equity = equity_end
        previous_fill = instant
    return tuple(out)


def _legs_without_fill_bar(
    inputs: BaselineInputs, perp_id: str, spot_id: str, instant: datetime
) -> list[str]:
    """The legs of one arm with no hourly bar at the PD20 fill instant (design section 6)."""
    return [name for name in (perp_id, spot_id) if inputs.hourly_bar(name, instant) is None]


def run_carry(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None = None,
) -> tuple[DailyBaselineRecord, ...]:
    """The carry baseline's daily series ([G p.16], PD19, PD16 v2/D84, D98, D99, PD24, PD27).

    The 1x series is the primary one (on the committed-capital denominator 1.15E, with the deployed
    capital published beside it); the 2x/3x scenarios and the no-cost variant (neither costs nor
    funding) recompute the whole series end to end.
    """
    ordered = tuple(sorted(days))
    multipliers = tuple(sorted(inputs.parameters_or_raise.ledger.cost_scenario_multipliers))
    runs = {
        f"x{multiplier}": _carry_series(
            inputs,
            ordered,
            arms=arms,
            multiplier=multiplier,
            charge_costs=True,
            charge_funding=True,
            participation_medians=participation_medians,
        )
        for multiplier in multipliers
    }
    no_cost = _carry_series(
        inputs,
        ordered,
        arms=arms,
        multiplier=1,
        charge_costs=False,
        charge_funding=False,
        participation_medians=participation_medians,
    )
    primary = runs["x1"]
    records: list[DailyBaselineRecord] = []
    for index, record in enumerate(primary):
        scenarios = {name: values[index].net_return for name, values in runs.items()}
        scenarios[NO_COST_KEY] = no_cost[index].net_return
        records.append(
            replace(
                record,
                no_cost_return=no_cost[index].net_return,
                cost_scenarios=MappingProxyType(scenarios),
            )
        )
    return tuple(records)


# -------------------------------------------------------------------------------- benchmark
def run_benchmark(inputs: BaselineInputs, days: Sequence[date]) -> tuple[DailyBaselineRecord, ...]:
    """The venue benchmark's comparison-day series ([G p.15], PD18).

    The membership lags one decision and is equal weight within it; the benchmark is a comparator,
    so its records carry returns only (no costs, no funding, [G p.15]) and its denominator is 1.0.
    Its 1x/2x/3x scenarios are the same series: an execution cost of zero is invariant under the
    scenario multiplier, and the records say so rather than leaving the field empty.
    """
    comparison_days = tuple(
        day for day in sorted(days) if day - timedelta(days=1) in inputs.eligibility
    )
    if not comparison_days:
        return ()
    benchmark: VenueBenchmark = venue_benchmark(inputs, comparison_days)
    multipliers = tuple(sorted(inputs.parameters_or_raise.ledger.cost_scenario_multipliers))
    # the benchmark's own computed membership turnover ([G p.18]/design section 4.4.3; the module
    # computes it from the drifted book - the first comparison instant has no rebalance row and is
    # genuinely zero-traded)
    turnover_by_day = {item.comparison_day: item.turnover for item in benchmark.turnover}
    out: list[DailyBaselineRecord] = []
    equity = Fraction(1)
    for day_row in benchmark.days:
        # a return-space comparator: the dollar P&L is the return on the running equity, so the
        # per-day record closes the same identity the other baselines close
        equity_end = equity * (1 + day_row.benchmark_return)
        scenarios = {f"x{multiplier}": day_row.benchmark_return for multiplier in multipliers}
        scenarios[NO_COST_KEY] = day_row.benchmark_return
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
                turnover=turnover_by_day.get(day_row.comparison_day, Fraction(0)),
                turnover_equity_usd=Fraction(1),
                cost_scenarios=MappingProxyType(scenarios),
                contributions=MappingProxyType(dict(day_row.contributions)),
                # the weights are the valued members' equal weights (1/m), never 1/n with the
                # unvalued members counted as zeros
                signed_exposure=MappingProxyType(
                    dict.fromkeys(
                        day_row.contributions,
                        Fraction(1, day_row.valued_n) if day_row.valued_n else Fraction(0),
                    )
                ),
                skipped=day_row.excluded,
                note=(
                    f"lagged membership n={day_row.n}, valued m={day_row.valued_n} (PD18)"
                    + (
                        f"; {len(day_row.excluded)} member(s) could not be valued and are excluded "
                        "([G p.7]/[G p.14])"
                        if day_row.excluded
                        else ""
                    )
                ),
            )
        )
        equity = equity_end
    return tuple(out)


def run_all(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str] | None = None,
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None = None,
) -> Mapping[str, tuple[DailyBaselineRecord, ...]]:
    """Every baseline's series over the same decision days (the report's input).

    ``arms`` maps a perpetual to its matched spot leg (the carry's BTC/ETH arms, [G p.16]). A world
    that **declares** an arm (a perpetual carrying exactly one spot leg) whose arm the caller
    omitted is a refusal: the carry baseline is never silently dropped from a run whose denominators
    still name it. ``participation_medians`` carries the PD27 trailing median hourly quote volume
    per instrument at each decision; the real-data path always supplies it, a world without an
    hourly volume series does not (the fixture path's declared position).

    Raises:
        InputError: the world declares a carry arm the run did not pass, or the run passes an arm
            the world does not declare.
    """
    ordered = tuple(sorted(days))
    passed = check_carry_arms(inputs, arms)
    out: dict[str, tuple[DailyBaselineRecord, ...]] = {
        "trend": run_trend(inputs, ordered, participation_medians=participation_medians),
        "xsmom": run_xsmom(inputs, ordered),
        "venue_benchmark": run_benchmark(inputs, ordered),
    }
    if passed:
        out["carry"] = run_carry(
            inputs, ordered, arms=passed, participation_medians=participation_medians
        )
    return MappingProxyType(out)


#: The carry arms of [G p.16] ("matched long-spot/short-perpetual positions in BTC and ETH where
#: both histories and contract specifications exist").
CARRY_ARMS: tuple[str, ...] = ("binance_usdm:BTCUSDT", "binance_usdm:ETHUSDT")


def check_carry_arms(inputs: BaselineInputs, arms: Mapping[str, str] | None) -> Mapping[str, str]:
    """The [G p.16] arm rule :func:`run_all` applies, exposed for callers that dispatch the books.

    The real path's fork pool runs the books itself (so it does not go through :func:`run_all`) and
    must apply exactly the same validation: every declared arm is passed, and no undeclared one is
    invented. Returns the passed arms.

    Raises:
        InputError: an arm the world declares was omitted, or an arm the world does not declare
            was passed.
    """
    declared = declared_carry_arms(inputs)
    passed = MappingProxyType(dict(arms or {}))
    omitted = sorted(set(declared) - set(passed))
    if omitted:
        raise InputError(
            f"the world declares the carry arm(s) {omitted} but the run passed none: the carry "
            "baseline is never silently omitted ([G p.16]; PD16 v2)"
        )
    undeclared = sorted(set(passed) - set(declared))
    if undeclared:
        raise InputError(
            f"the run passes the carry arm(s) {undeclared}, which the world does not declare "
            "(no matching spot leg): an arm is never invented"
        )
    return passed


def spot_leg_matches(perp_symbol: str, instrument_id: str) -> bool:
    """True iff ``instrument_id`` is the spot leg of a perpetual with base symbol ``perp_symbol``.

    The declared convention ([G p.16]'s fixture and pb3 ids) is ``...:<SYMBOL>_SPOT`` (the bare
    ``...:<SYMBOL>`` is accepted too), matched **exactly**: a longer spot symbol never collides by
    prefix, so a spot snapshot's thousands of instruments can never make an arm ambiguous.
    """
    name = instrument_id.split(":")[-1]
    return name in (f"{perp_symbol}_SPOT", perp_symbol)


def declared_carry_arms(inputs: BaselineInputs) -> Mapping[str, str]:
    """The carry arms the world declares: a [G p.16] arm with exactly one matching spot leg.

    An arm is ``perpetual id -> spot instrument id`` for each :data:`CARRY_ARMS` entry whose
    perpetual terms exist and for which exactly one declared spot instrument matches the same base
    symbol (:func:`spot_leg_matches`). A world declaring several matching spot legs is ambiguous
    and refuses (never a guess); a world declaring none simply declares no arm (the fixture worlds
    without a spot leg do).
    """
    out: dict[str, str] = {}
    for perp_id in CARRY_ARMS:
        terms = inputs.terms.get(perp_id)
        if terms is None:
            continue
        spot = sorted(
            name
            for name, row in inputs.terms.items()
            if row.is_spot and spot_leg_matches(terms.symbol, name)
        )
        if len(spot) > 1:
            raise InputError(
                f"{perp_id}: {len(spot)} spot legs match base {terms.symbol} ({spot}): the carry "
                "arm is never guessed"
            )
        if len(spot) == 1:
            out[perp_id] = spot[0]
    return MappingProxyType(out)
