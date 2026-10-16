"""The account walk: one day's events, the equity identity and the three return series.

Design: ``specs/c3_design.md`` section 3 (stage 9). The day's events follow `[G p.17]`'s suggested
order - observe the available data, settle the events due on the existing book, mark equity, compute
targets, create the orders, fill them after the defined delay, book fees and funding, mark
again  -  and the identity holds **exactly** at every event:

``equity_d = equity_{d-1} + gross_pnl_d - costs_d - funding_d`` with
``gross_pnl_d = Σ q_old (fill_d - close_{d-1}) + Σ q_new (close_d - fill_d)`` (R7), where the carry
leg is what the ``E_pretrade`` of R6 is built from. ``cash = equity - unrealized`` (the collateral
wallet), ``realized_d = Σ q_old (fill_d - fill_{d-1})`` and the reconciliation residual is stored,
not merely checked.

The **no-cost** variant (R10) is the same walk with neither costs nor funding: it therefore has its
own equity path and its own sizing, which the fixture's ``no_cost`` rows pin. The **gross** line is
the net path's price P&L before costs and funding.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction

from aiquant.crypto.ledger.costs import CostModel
from aiquant.search.dsl import Missing, MissingReason
from aiquant.search.eval.errors import EvaluationInputError, MissingObservationError
from aiquant.search.eval.execution import CostBreakdown, FundingCharge, SizedOrder
from aiquant.search.eval.execution import cost_breakdown as _cost_breakdown
from aiquant.search.eval.execution import day_funding_charges as _day_funding_charges
from aiquant.search.eval.execution import size_orders as _size_orders
from aiquant.search.eval.portfolio import Legs
from aiquant.search.eval.world import (
    InstrumentTerms,
    WorldTables,
    decision_instant_text,
    fill_instant_text,
)

__all__ = ["AccountRun", "DayRecord", "TerminalExit", "run_account"]


@dataclass(frozen=True, slots=True)
class TerminalExit:
    """One held position the venue's tape ended under: closed at its last observed close.

    The class-10 decision of the PB5 books (``crypto/baselines/daily.py``: "The position is
    realized at that day's close - the D52/D55 last-valid-close convention - with no cost (the
    venue no longer trades; the cost model prices executed orders) and is gone from the book
    afterwards"), read from the M2 tables alone because the daily contract carries no termination
    cell (``specs/p2_design.md`` §12 E-P2-4).
    """

    instrument_id: str
    quantity: Fraction
    last_observed_day: str
    price: Fraction

    @property
    def provenance(self) -> str:
        """The PB5 books' own label for this resolution (class 10)."""
        return f"terminated({self.last_observed_day})"


@dataclass(frozen=True, slots=True)
class DayRecord:
    """One return day's complete record: every event, every component, the identity residual."""

    day_iso: str
    decision_iso: str
    held_before: Mapping[str, Fraction]
    held_after: Mapping[str, Fraction]
    orders: tuple[SizedOrder, ...]
    pretrade_equity: Fraction
    carry_leg: Fraction
    post_fill_leg: Fraction
    gross_pnl: Fraction
    unrealized_pnl: Fraction
    realized_pnl: Fraction
    cash_wallet: Fraction
    equity_start: Fraction
    equity_end: Fraction
    costs: CostBreakdown
    funding_charges: tuple[FundingCharge, ...]
    funding_charged: Fraction
    gross_exposure: Fraction
    net_exposure: Fraction
    turnover: Fraction
    pretrade_weights: Mapping[str, Fraction]
    target_weights: Mapping[str, Fraction]
    long_contribution: Fraction
    short_contribution: Fraction
    identity_residual: Fraction
    #: The held positions CLOSED this day because the venue ended their instrument (class-10
    #: decision), sorted by instrument: realized at the last observed close, no cost, gone from the
    #: book afterwards. Empty on every synthetic/certified path (their worlds terminate nothing).
    terminations: tuple[TerminalExit, ...] = ()
    #: The provenance of every held mark that is **not** an ordinary usable close, sorted by
    #: instrument: ``daily_close`` for a held name carried with no PD20/D83 fill price today (the
    #: class-8/9 reading when the instrument is live),
    #: ``incomplete_day_last_close(hours=…,reason=…)`` for a held position marked on a day whose
    #: bar is incomplete (the PB5 books' class-8 string, ``trend.py::held_mark``: a fresh, real
    #: observation, never an old one carried forward), and ``terminated(<last day>)`` for a
    #: class-10 close. Empty on every synthetic/certified path.
    marks: tuple[tuple[str, str], ...] = ()
    #: The day's orders that were not filled because the venue published no PD20/D83 bar at the
    #: fill instant: ``(instrument, "no_trade")`` per name, sorted. An unfilled order leaves the
    #: position where it was (the PB5 books' rule: the gap is recorded, never an invented price and
    #: never a whole-evaluation refusal). Empty on every synthetic/certified path.
    unfilled: tuple[tuple[str, str], ...] = ()

    @property
    def traded_notional(self) -> Fraction:
        """``Σ |Δq| · P_fill`` over the day's orders ([G p.18]: the actually traded notional)."""
        return sum((order.traded_notional for order in self.orders), Fraction(0))

    def holdings_text(self) -> str:
        """A deterministic text of the day's holdings (used by the two-run hash equality test)."""
        held = " ".join(f"{name}={value}" for name, value in sorted(self.held_after.items()))
        return f"{self.day_iso} {held}"


@dataclass(frozen=True, slots=True)
class AccountRun:
    """One walk's outcome: the day records and the three daily return series."""

    days: tuple[DayRecord, ...]
    starting_equity: Fraction
    net_returns: tuple[Fraction, ...]
    gross_returns: tuple[Fraction, ...]
    no_cost_returns: tuple[Fraction, ...]
    equity_path: tuple[Fraction, ...]
    gross_equity_path: tuple[Fraction, ...]
    no_cost_equity_path: tuple[Fraction, ...]

    @property
    def cumulative_return(self) -> Fraction:
        """The end-equity ratio over the starting equity ([G p.20]'s cumulative return)."""
        return self.equity_path[-1] / self.starting_equity - 1

    def identity_residuals(self) -> tuple[Fraction, ...]:
        """Every day's stored identity residual (all exactly zero by construction)."""
        return tuple(day.identity_residual for day in self.days)

    def holdings_text(self) -> str:
        """A deterministic text of the whole holdings path (for the two-run hash equality test)."""
        return "\n".join(day.holdings_text() for day in self.days)


def run_account(
    world: WorldTables,
    *,
    legs_by_decision: Sequence[Legs],
    return_days: Sequence[str],
    starting_equity: Fraction,
    cost_model: CostModel,
    min_notional: Fraction,
    cost_multiplier: int = 1,
    with_costs: bool = True,
    with_funding: bool = True,
    previous_closes: Mapping[int, Mapping[str, Fraction]] | None = None,
) -> AccountRun:
    """Walk the account over the return days and produce the three series.

    Args:
        world: the loaded, region-gated world.
        legs_by_decision: one :class:`~aiquant.search.eval.portfolio.Legs` per return day, in order.
        return_days: the account days (ISO dates), one per legs entry.
        starting_equity: the PD21 level (a level only: every reported series is a ratio).
        cost_model: the frozen cost model (PD10).
        min_notional: the minimum notional (the declared metadata value).
        cost_multiplier: the PD10 scenario multiple (1 by default; 2/3 as sensitivity).
        with_costs: charge the fills' costs.
        with_funding: charge the realized funding settlements.
        previous_closes: an override of the daily closes by day index (the injection test's own
            world already carries them, so this exists for callers that rebuild prices separately).

    Raises:
        EvaluationInputError: a day's declarations contradict themselves (a missing close for a held
            book, a legs list of the wrong length, a decision day without its previous bar).
        MissingObservationError: a required observation is absent (never valued at zero).
    """
    if len(legs_by_decision) != len(return_days):
        raise EvaluationInputError(
            f"{len(legs_by_decision)} decisions but {len(return_days)} return days"
        )
    closes = previous_closes or {}
    day_index = {date_iso: index for index, date_iso in world.day_dates.items()}
    # the declared contract terms, hoisted out of both walks' day loops: the mapping is a pure
    # function of the world (the declared instrument set and its metadata), and rebuilding it per
    # day is a set union over every daily and membership row plus a sort (specs/p2_design.md §19)
    terms = {name: world.terms(name) for name in world.instrument_ids()}
    # the no-cost walk runs independently (R10): its own equity path and therefore its own sizing
    no_cost_records = _walk(
        world,
        legs_by_decision=legs_by_decision,
        return_days=return_days,
        starting_equity=starting_equity,
        cost_model=cost_model,
        min_notional=min_notional,
        cost_multiplier=cost_multiplier,
        with_costs=False,
        with_funding=False,
        day_index=day_index,
        closes=closes,
        terms=terms,
    )
    net_records = _walk(
        world,
        legs_by_decision=legs_by_decision,
        return_days=return_days,
        starting_equity=starting_equity,
        cost_model=cost_model,
        min_notional=min_notional,
        cost_multiplier=cost_multiplier,
        with_costs=with_costs,
        with_funding=with_funding,
        day_index=day_index,
        closes=closes,
        terms=terms,
    )
    net_equities = tuple(record.equity_end for record in net_records)
    no_cost_equities = tuple(record.equity_end for record in no_cost_records)
    net_returns = _returns(net_records, starting_equity, net_equities)
    gross_returns = tuple(
        record.gross_pnl / (record.equity_start if record.equity_start else starting_equity)
        for record in net_records
    )
    no_cost_returns = _returns(no_cost_records, starting_equity, no_cost_equities)
    return AccountRun(
        days=tuple(net_records),
        starting_equity=starting_equity,
        net_returns=net_returns,
        gross_returns=gross_returns,
        no_cost_returns=no_cost_returns,
        equity_path=net_equities,
        gross_equity_path=tuple(record.equity_start + record.gross_pnl for record in net_records),
        no_cost_equity_path=no_cost_equities,
    )


def _returns(
    records: Sequence[DayRecord], starting_equity: Fraction, equities: Sequence[Fraction]
) -> tuple[Fraction, ...]:
    """The `[G p.20]` headline daily returns: ``equity_d / equity_{d-1} - 1``."""
    out: list[Fraction] = []
    previous = starting_equity
    for equity in equities:
        out.append(equity / previous - 1)
        previous = equity
    if len(out) != len(records):  # pragma: no cover - the two lists are built together
        raise EvaluationInputError("the return series and the day records disagree in length")
    return tuple(out)


def _walk(
    world: WorldTables,
    *,
    legs_by_decision: Sequence[Legs],
    return_days: Sequence[str],
    starting_equity: Fraction,
    cost_model: CostModel,
    min_notional: Fraction,
    cost_multiplier: int,
    with_costs: bool,
    with_funding: bool,
    day_index: Mapping[str, int],
    closes: Mapping[int, Mapping[str, Fraction]],
    terms: Mapping[str, InstrumentTerms],
) -> list[DayRecord]:
    """One end-to-end walk (the net path or the no-cost path)."""
    records: list[DayRecord] = []
    holdings: dict[str, Fraction] = {}
    previous_fill: dict[str, Fraction] = {}
    targets: Mapping[str, Fraction] = {}
    equity = starting_equity
    for legs, day_iso in zip(legs_by_decision, return_days, strict=True):
        decision_iso = decision_instant_text(day_iso)
        try:
            index = day_index[day_iso]
        except KeyError as exc:
            raise EvaluationInputError(f"{day_iso}: not a day of this world") from exc
        previous_day_iso = _previous_day_iso(world, index)
        # the region-named read of everything this day touches
        world.daily_day(previous_day_iso)
        world.daily_day(day_iso)
        world.hourly_day(day_iso)
        world.funding_day(day_iso)
        holds = {name: value for name, value in holdings.items() if value != 0}
        traded_names = {
            order.instrument_id
            for order in legs.targets
            if order.target_weight is not None
            and (order.target_weight != 0 or holds.get(order.instrument_id, Fraction(0)) != 0)
        }
        fill_prices, unfilled = _fill_prices(
            world, day_iso=day_iso, decision_iso=decision_iso, names=sorted(traded_names)
        )
        marks: dict[str, str] = {}
        closes_before = _closed_values(
            world,
            index=index - 1,
            day_iso=previous_day_iso,
            instrument_ids=sorted(holds),
            closes=closes,
            marks=marks,
        )
        # A held name the cross-section no longer carries (its cell is excluded, so it has no
        # target and no PD20/D83 fill price) is marked — and, when the venue has ENDED its
        # instrument, realized — by the declared class-8/9/10 readings (see _carry_marks).
        carry_marks, terminal_exits = _carry_marks(
            world,
            index=index,
            day_iso=day_iso,
            holds=holds,
            fill_prices=fill_prices,
            marks=marks,
        )

        # The day's opening price of every name the book touches: the PD20/D83 fill price when one
        # was read (every traded name), else the held name's own mark -- the class-8/9 close, or the
        # class-10 exit price. One uniform carry leg follows over the day's **opening** book:
        # Σ q_open (P_open - close_before).
        held_before = dict(holds)
        opening_marks: dict[str, Fraction] = {**carry_marks, **fill_prices}
        for exit_ in terminal_exits:
            opening_marks[exit_.instrument_id] = exit_.price
        # the realized names leave the book before the day's orders are sized (nothing to trade)
        for exit_ in terminal_exits:
            del holds[exit_.instrument_id]
        carry_leg = sum(
            (
                quantity * (opening_marks[name] - closes_before[name])
                for name, quantity in held_before.items()
            ),
            Fraction(0),
        )
        pretrade_equity = equity + carry_leg
        orders = _size_orders(
            target_orders=legs.targets,
            holdings=holds,
            equity_pretrade=pretrade_equity,
            fill_price_of=fill_prices,
            terms=terms,
            min_notional=min_notional,
            unfilled=unfilled,
        )
        new_holdings = dict(holds)
        for order in orders:
            new_holdings[order.instrument_id] = order.held_qty + order.traded_qty
        new_holdings = {name: value for name, value in new_holdings.items() if value != 0}
        costs = (
            _cost_breakdown(cost_model, orders, multiplier=cost_multiplier)
            if with_costs
            else CostBreakdown(
                total=Fraction(0),
                taker_5bp=Fraction(0),
                half_spread_2bp=Fraction(0),
                impact_3bp=Fraction(0),
            )
        )
        charges = _day_funding_charges(
            world,
            day_iso=day_iso,
            decision_iso=decision_iso,
            holdings_before=holds,
            holdings_after=new_holdings,
        )
        funding_charged = (
            sum((charge.charged for charge in charges), Fraction(0))
            if with_funding
            else Fraction(0)
        )
        closes_after = _closed_values(
            world,
            index=index,
            day_iso=day_iso,
            instrument_ids=sorted(new_holdings),
            closes=closes,
            marks=marks,
        )
        post_fill_leg = sum(
            (
                quantity * (closes_after[name] - opening_marks[name])
                for name, quantity in new_holdings.items()
            ),
            Fraction(0),
        )
        gross_pnl = carry_leg + post_fill_leg
        unrealized = post_fill_leg
        # realized = Σ q_open (P_open - P_previous_open) over the day's opening book: the rolling
        # convention the fixture pins for traded names (P_previous_open = their previous fill), read
        # uniformly here so that a target-less held name's own move is realized at the mark it is
        # carried to, and a terminated name's whole move to its last observed close is realized.
        realized = sum(
            (
                quantity * (opening_marks[name] - previous_fill.get(name, opening_marks[name]))
                for name, quantity in held_before.items()
            ),
            Fraction(0),
        )
        charged_costs = costs.total if with_costs else Fraction(0)
        equity_end = equity + gross_pnl - charged_costs - funding_charged
        residual = equity_end - (equity + gross_pnl - costs.total - funding_charged)
        gross_exposure = sum(
            (abs(quantity * closes_after[name]) for name, quantity in new_holdings.items()),
            Fraction(0),
        )
        net_exposure = sum(
            (quantity * closes_after[name] for name, quantity in new_holdings.items()),
            Fraction(0),
        )
        # the drift the turnover uses is PB5's: the book revalued over the day before the decision
        pretrade_weights = _pretrade_weights(world, targets, index=index - 1, closes=closes)
        turnover = _turnover(pretrade_weights, legs.target_weights)
        # The side attribution reads the day's OPENING book with the day's opening prices, so a name
        # carried to a mark (or realized at its last close) keeps its whole day's P&L on the side it
        # was held on. The declared invariant ([G p.20]: "market direction cannot hide a failing
        # leg"; pinned by the C3 oracle as long_only_total + short_only_total = Σ gross_pnl) then
        # holds on a termination day too.
        long_contribution, short_contribution = _side_contributions(
            holds=held_before,
            new_holdings=new_holdings,
            closes_before=closes_before,
            closes_after=closes_after,
            fill_prices=opening_marks,
        )
        records.append(
            DayRecord(
                day_iso=day_iso,
                decision_iso=decision_iso,
                held_before=held_before,
                held_after=new_holdings,
                orders=orders,
                pretrade_equity=pretrade_equity,
                carry_leg=carry_leg,
                post_fill_leg=post_fill_leg,
                gross_pnl=gross_pnl,
                unrealized_pnl=unrealized,
                realized_pnl=realized,
                cash_wallet=equity_end - unrealized,
                equity_start=equity,
                equity_end=equity_end,
                costs=costs,
                funding_charges=charges,
                funding_charged=funding_charged,
                gross_exposure=gross_exposure,
                net_exposure=net_exposure,
                turnover=turnover,
                pretrade_weights=pretrade_weights,
                target_weights=dict(legs.target_weights),
                long_contribution=long_contribution,
                short_contribution=short_contribution,
                identity_residual=residual,
                terminations=tuple(sorted(terminal_exits, key=lambda exit_: exit_.instrument_id)),
                marks=tuple(sorted(marks.items())),
                unfilled=tuple(sorted((name, "no_trade") for name in unfilled)),
            )
        )
        holdings = new_holdings
        previous_fill = {}
        for name in new_holdings:
            previous_fill[name] = opening_marks[name]
        targets = dict(legs.target_weights)
        equity = equity_end
    return records


def _previous_day_iso(world: WorldTables, index: int) -> str:
    """The ISO date of the day before ``index``.

    Raises:
        EvaluationInputError: the world does not declare the previous day (a world that omits a day
            inside its own span cannot value a carried book).
    """
    dates = world.day_dates
    if index - 1 not in dates:
        raise EvaluationInputError(
            f"day {index} has no declared previous day; a carried book cannot be valued"
        )
    return dates[index - 1]


def _carry_marks(
    world: WorldTables,
    *,
    index: int,
    day_iso: str,
    holds: Mapping[str, Fraction],
    fill_prices: Mapping[str, Fraction],
    marks: dict[str, str],
) -> tuple[Mapping[str, Fraction], tuple[TerminalExit, ...]]:
    """The day's opening mark of every held name that has no PD20/D83 fill price, and the exits.

    A held name the cross-section no longer carries has no target, so no fill is simulated for it
    and no fill bar is read — but the book still holds it, and the carry leg must mark it. The
    declared readings are the PB5 books' class-8/9/10 decisions (``crypto/baselines/trend.py``
    :func:`held_mark` and ``crypto/baselines/daily.py``), applied to the M2 tables:

    * **class 10 — the venue ENDED the instrument** (no daily row on ``day_iso`` or later: a
      delisted contract's ranked rows simply stop; the M2 contract carries no termination cell,
      E-P2-4): the position is **closed at its last observed close** — the D52/D55 last-valid-close
      convention — realized with **no cost** (the venue no longer trades, so there is no fill,
      spread or participation to charge; [G p.18]'s traded notional is zero by construction) and
      **gone from the book afterwards**. Recorded as a :class:`TerminalExit` with the books' own
      ``terminated(<last day>)`` provenance.
    * **class 8/9 — the instrument is live but today's row is not in the cross-section** (the mask
      or the score excluded it): a held position is marked at a **fresh, real observation**, never
      an old mark carried forward (D68). The observation is the day's close through
      :meth:`~aiquant.search.eval.world.WorldTables.held_mark_at_day`, which also marks an
      **incomplete** day at its own published close with the books' own
      ``incomplete_day_last_close(hours=…,reason=…)`` provenance (PD23's complete-day rule governs
      signals, fills and eligibility, never this mark).
    * **an acquisition hole — no row today and the tape continues**: there is no observation to
      mark at, so the walk **refuses** (``outage``: a data gap is never masked by a stale price).

    The marks feed the walk's **one** opening-price mapping (a fill price wins where a fill exists),
    so the class-8/9 names are carried at a fresh close and the class-10 names are carried to their
    exit price; the day's carry leg, realized leg and side attribution all read that same mapping
    and the day's opening book, and nothing else is special-cased.

    Args:
        marks: the day's provenance map, extended in place with every mark this call read (the
            carried ``daily_close`` marks and the class-10 exits). The caller publishes it in the
            day record.

    Returns:
        ``(values, exits)`` — one mark per held name without a fill price, and the class-10 exits.

    Raises:
        MissingObservationError: a held name has no fill bar and no usable close today, and its
            instrument is not terminated (an acquisition hole / a day the world does not price).
        EvaluationInputError: the world does not declare a held instrument at all.
    """
    values: dict[str, Fraction] = {}
    exits: list[TerminalExit] = []
    for name in sorted(holds):
        if name in fill_prices:
            continue
        if world.tape_has_ended(name, day_iso):
            last = world.last_observation(name)
            if isinstance(last, Missing):
                raise MissingObservationError(
                    f"{name}: held on {day_iso} and the venue's tape ends with no real observation "
                    f"(reason {last.reason.value}); the terminal position has no last close to be "
                    "realized at (never an invented price)",
                    reason=MissingReason(last.reason.value),
                )
            close, last_observed_day = last
            exit_ = TerminalExit(
                instrument_id=name,
                quantity=holds[name],
                last_observed_day=last_observed_day,
                price=close,
            )
            exits.append(exit_)
            marks[name] = exit_.provenance
            continue
        held = world.held_mark_at_day(name, index)
        if isinstance(held, Missing):
            raise MissingObservationError(
                f"{name}: held on {day_iso}, not traded today and the world does not price it "
                f"(reason {held.reason.value}); a held position is never marked from an "
                "unobserved day",
                reason=MissingReason(held.reason.value),
            )
        value, provenance = held
        values[name] = value
        marks[name] = provenance
    return values, tuple(exits)


def _fill_prices(
    world: WorldTables, *, day_iso: str, decision_iso: str, names: Sequence[str]
) -> tuple[Mapping[str, Fraction], tuple[str, ...]]:
    """The PD20/D83 fill price of every name that trades today (never the signal price).

    A name with no order at all needs no fill bar, and the world is not asked for one: the pricing
    read is the trade's own input, not a decoration. A name that **does** carry a target but whose
    fill bar the venue never published is returned in the unfilled set instead: the order is not
    filled that day (the PB5 books' rule — "an order with no PD20 fill bar is unfilled, reason
    ``no_trade``", ``crypto/baselines/daily.py`` design section 6/PD24 — the position stands and
    the gap is recorded), never priced at the signal price and never a whole-evaluation refusal.
    """
    prices: dict[str, Fraction] = {}
    unfilled: list[str] = []
    expected = fill_instant_text(day_iso)
    for name in names:
        bar = world.fill_bar_if_any(name, decision_iso)
        if bar is None:
            unfilled.append(name)
            continue
        if bar.open_time_iso != expected:
            raise EvaluationInputError(
                f"{name}: the fill bar opens at {bar.open_time_iso}, not the PD20 instant "
                f"{expected}"
            )
        prices[name] = bar.open
    return prices, tuple(unfilled)


def _closed_values(
    world: WorldTables,
    *,
    index: int,
    day_iso: str,
    instrument_ids: Sequence[str],
    closes: Mapping[int, Mapping[str, Fraction]],
    marks: dict[str, str],
) -> Mapping[str, Fraction]:
    """The close of every name a valuation needs (never an invented price).

    The names here are the book's held positions, so the read is the **held mark**
    (:meth:`~aiquant.search.eval.world.WorldTables.held_mark_at_day`): an incomplete day marks at
    its own published close with the books' own provenance (class 8; PD23's complete-day rule
    governs signals and fills, never the mark of a position already held). Only the non-ordinary
    marks are published in ``marks`` — a plain usable close is the certified path's whole story and
    needs no receipt.
    """
    values: dict[str, Fraction] = {}
    for name in instrument_ids:
        override = closes.get(index, {}).get(name)
        if override is not None:
            values[name] = override
            continue
        held = world.held_mark_at_day(name, index)
        if isinstance(held, Missing):
            raise MissingObservationError(
                f"{day_iso}: {name} day {index}: no usable close (reason "
                f"{held.reason.value}); a held position is never marked from an unobserved day",
                reason=MissingReason(held.reason.value),
            )
        value, provenance = held
        values[name] = value
        if provenance != "daily_close":
            marks[name] = provenance
    return values


def _pretrade_weights(
    world: WorldTables,
    targets: Mapping[str, Fraction],
    *,
    index: int,
    closes: Mapping[int, Mapping[str, Fraction]],
) -> Mapping[str, Fraction]:
    """The previous targets drifted by the day's returns and normalised (R12's pretrade weights).

    The names are the previous book's targets — positions the walk held — so their closes are the
    **held marks** (class 8: an incomplete day marks at its own published close); the series is the
    same one the day's carry leg used.
    """
    from aiquant.search.eval.portfolio import drifting_weights

    if not targets:
        return {}
    day_returns: dict[str, Fraction] = {}
    for name in targets:
        current = closes.get(index, {}).get(name)
        previous = closes.get(index - 1, {}).get(name)
        if current is None:
            current = _held_mark_value(world, name, index)
        if previous is None:
            previous = _held_mark_value(world, name, index - 1)
        day_returns[name] = current / previous - 1
    return drifting_weights(targets, day_returns)


def _held_mark_value(world: WorldTables, name: str, index: int) -> Fraction:
    """One held position's mark of a day index as a value (the class-8 reading).

    Raises:
        MissingObservationError: the day carries no observation to mark at (never a stale mark).
    """
    held = world.held_mark_at_day(name, index)
    if isinstance(held, Missing):
        raise MissingObservationError(
            f"{name} day {index}: no usable close to mark a held position (reason "
            f"{held.reason.value})",
            reason=MissingReason(held.reason.value),
        )
    return held[0]


def _turnover(
    pretrade_weights: Mapping[str, Fraction], targets: Mapping[str, Fraction]
) -> Fraction:
    """``Σ|target - pretrade|`` with the pretrade weights of R12."""
    from aiquant.search.eval.portfolio import turnover_of

    return turnover_of(pretrade_weights, targets)


def _side_contributions(
    *,
    holds: Mapping[str, Fraction],
    new_holdings: Mapping[str, Fraction],
    closes_before: Mapping[str, Fraction],
    closes_after: Mapping[str, Fraction],
    fill_prices: Mapping[str, Fraction],
) -> tuple[Fraction, Fraction]:
    """The long-only and short-only contributions, attributed by **side** (the fixture's reading).

    A name that is long at any point of the day contributes its whole day's P&L to the long side; a
    name that is short at any point contributes to the short side. A leg change therefore puts both
    the exited and the entered name in the same side's day, which is what `[G p.20]`'s "so market
    direction cannot hide a failing leg" needs.
    """
    long_total = Fraction(0)
    short_total = Fraction(0)
    names = sorted(set(holds) | set(new_holdings))
    for name in names:
        old = holds.get(name, Fraction(0))
        new = new_holdings.get(name, Fraction(0))
        if old == 0 and new == 0:
            continue
        fill = fill_prices.get(name)
        contribution = Fraction(0)
        if old != 0:
            if fill is None or name not in closes_before:
                raise EvaluationInputError(f"{name}: a carried position cannot be valued")
            contribution += old * (fill - closes_before[name])
        if new != 0:
            if fill is None or name not in closes_after:
                raise EvaluationInputError(f"{name}: a held position cannot be marked")
            contribution += new * (closes_after[name] - fill)
        if max(old, new) > 0:
            long_total += contribution
        if min(old, new) < 0:
            short_total += contribution
    return long_total, short_total


def day_instants(day_iso: str) -> tuple[str, str]:
    """The decision and fill instants of one return day (``00:00`` and ``01:00`` UTC)."""
    return decision_instant_text(day_iso), fill_instant_text(day_iso)


def iso_date_after(day_iso: str) -> str:
    """The ISO date after one day (24/7 venue: consecutive calendar days)."""
    return (date.fromisoformat(day_iso) + timedelta(days=1)).isoformat()
