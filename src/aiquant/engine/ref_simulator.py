"""Slow, transparent reference simulator (WP3, Gate A1; [G p.8], [G p.33]).

Every step of the approved conventions (``specs/wp3_conventions.md``, C01-C19) is written out as
one small method, in the order the conventions define, using exact ``fractions.Fraction``
arithmetic (see ``specs/wp3_design.md`` section 3 for why not ``Decimal``). It is deliberately
not fast and not clever: it is the oracle the vector engine is compared with.

The event log has the names and structure of ``expected.events`` in the fixture schema, except
that a computed node ``{value, derivation}`` is the bare ``Fraction`` and reason codes are plain
strings. The simulator reads only the validated :class:`~aiquant.engine.scenario.Scenario`
(inputs); it never sees ``expected``.

Processing order inside one listed session (C01):

1. corporate actions: splits, then dividends, then terminal events;
2. execution, if the session is the next listed one after a decision date;
3. close: marks, borrow, equity, period return, ledger identity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, TypeVar

from aiquant.engine.errors import UnsupportedCode, UnsupportedScenarioError
from aiquant.engine.ledger import check_equity_balance, check_ledger_identity
from aiquant.engine.scenario import (
    Dividend,
    RecoveryScenario,
    Scenario,
    Session,
    Split,
    TerminalEvent,
)

Event = dict[str, Any]
_T = TypeVar("_T")

ZERO = Fraction(0)
ONE = Fraction(1)


@dataclass(frozen=True)
class SimulationResult:
    """Output of :func:`simulate`: the labelled, ordered event log of one scenario."""

    scenario: str
    labels: tuple[str, ...]
    events: tuple[Event, ...]


@dataclass
class _Unresolved:
    """The single position held under an UNRESOLVED_TERMINAL status (C12)."""

    asset: str
    effective_date: str
    shares: Fraction
    last_valid_price: Fraction
    scenarios: tuple[RecoveryScenario, ...]
    previous_equity: dict[str, Fraction] = field(default_factory=dict)


@dataclass(frozen=True)
class _PreTradeMark:
    """How one asset is valued at the execution open (C06, C10)."""

    valuation_price: Fraction | None
    price_source: str
    stale: bool


def _market_value(shares: Fraction, price: Fraction | None) -> Fraction:
    """``shares x price``; an unpriced asset can only have zero shares and is worth 0 then.

    Zero here means "no position", never "missing price": a non-zero position without a price
    cannot exist (a position is only created by a fill at a quoted open).
    """
    if shares == 0:
        return ZERO
    if price is None:
        raise RuntimeError("internal error: non-zero position without a valuation price")
    return shares * price


class _Simulation:
    """One run of the reference simulator over one validated scenario."""

    def __init__(self, scenario: Scenario) -> None:
        self.sc = scenario
        self.ids = scenario.asset_ids
        self.cost_rate = scenario.cost_rate.total
        self.exec_targets = scenario.execution_targets()
        self.events: list[Event] = []

        self.cash: Fraction = scenario.starting_cash
        self.shares: dict[str, Fraction] = dict.fromkeys(self.ids, ZERO)
        #: Valuation reference V_i: last valid close on the current split basis (C02, C09, C10).
        self.price: dict[str, Fraction | None] = dict.fromkeys(self.ids)
        self.last_valid_session: dict[str, str | None] = dict.fromkeys(self.ids)
        #: Equity at the previous close; ``None`` after an unresolved terminal event (C12).
        self.prev_equity: Fraction | None = scenario.starting_cash
        self.unresolved: _Unresolved | None = None

        # Per-session accumulators for the ledger identity (C19), reset at each session start.
        self.session_dividends = ZERO
        self.session_costs = ZERO
        self.session_pnl: dict[str, Fraction] = {}
        self.session_executed = False
        self.session_open: dict[str, Fraction] = {}

    # ------------------------------------------------------------------ helpers

    def _live_ids(self) -> tuple[str, ...]:
        """Assets with a headline position: everything except an unresolved terminal asset."""
        if self.unresolved is None:
            return self.ids
        return tuple(a for a in self.ids if a != self.unresolved.asset)

    def _emit(self, event_type: str, **fields: Any) -> Event:
        event: Event = {"seq": len(self.events), "type": event_type, **fields}
        self.events.append(event)
        return event

    def _require_cash(self, session: str, where: str) -> None:
        """U1: behaviour with negative cash (leverage, margin, financing) is unspecified."""
        if self.cash < 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NEGATIVE_CASH,
                f"cash {self.cash} is negative {where} on {session}; leverage, margin and "
                "financing are not specified (U1)",
                session,
            )

    def _snapshot(self, ids: tuple[str, ...]) -> dict[str, Event]:
        """Positions valued at the prior marks (the valuation reference prices), C01."""
        return {
            a: {
                "shares": self.shares[a],
                "valuation_price": self.price[a],
                "market_value": _market_value(self.shares[a], self.price[a]),
            }
            for a in ids
        }

    def _equity_at_marks(self) -> Fraction:
        return self.cash + sum(
            (_market_value(self.shares[a], self.price[a]) for a in self._live_ids()), ZERO
        )

    # ------------------------------------------------------------------ run

    def run(self) -> SimulationResult:
        """Process every listed session in order and return the event log."""
        self._emit(
            "initial",
            cash=self.cash,
            positions={a: {"shares": ZERO} for a in self.ids},
            equity=self.cash,
        )
        for session in self.sc.sessions:
            self._start_session()
            self._corporate_actions(session)
            if session.date in self.exec_targets:
                self._execute(session)
            self._close(session)
        return SimulationResult(self.sc.name, self.sc.labels, tuple(self.events))

    def _start_session(self) -> None:
        self.session_dividends = ZERO
        self.session_costs = ZERO
        self.session_pnl = dict.fromkeys(self.ids, ZERO)
        self.session_executed = False
        self.session_open = {}

    # ------------------------------------------------------------------ step 1: corporate actions

    def _corporate_actions(self, session: Session) -> None:
        """C01 step 1: splits, then dividends, then terminal events, each in input order."""
        for split in self.sc.splits:
            if split.effective_date == session.date:
                self._apply_split(session.date, split)
        for dividend in self.sc.dividends:
            if dividend.ex_date == session.date:
                self._apply_dividend(session.date, dividend)
        for terminal in self.sc.terminal_events:
            if terminal.effective_date == session.date:
                if terminal.proceeds_per_share is None:
                    self._apply_terminal_unresolved(session.date, terminal)
                else:
                    self._apply_terminal_resolved(session.date, terminal)

    def _apply_split(self, day: str, split: Split) -> None:
        """C09: shares x ratio, valuation reference price / ratio, equity unchanged."""
        asset = split.asset
        shares_before = self.shares[asset]
        price_before = self.price[asset]
        shares_after = shares_before * split.ratio
        price_after = None if price_before is None else price_before / split.ratio
        self.shares[asset] = shares_after
        self.price[asset] = price_after
        equity = self._equity_at_marks()
        previous = _required(
            self.prev_equity, "previous equity (a split cannot follow an unresolved event)"
        )
        self._emit(
            "corporate_action",
            subtype="split",
            session=day,
            asset=asset,
            ratio_new_shares_per_old=split.ratio,
            shares_before=shares_before,
            shares_after=shares_after,
            valuation_price_before=price_before,
            valuation_price_after=price_after,
            positions=self._snapshot(self.ids),
            cash=self.cash,
            equity=equity,
            equity_change_vs_prior_close=equity - previous,
        )

    def _apply_dividend(self, day: str, dividend: Dividend) -> None:
        """C07: ex-date credit on the shares held at the previous close; shorts pay."""
        asset = dividend.asset
        entitled = self.shares[asset]
        cash_flow = entitled * dividend.amount_per_share
        cash_before = self.cash
        self.cash += cash_flow
        self.session_dividends += cash_flow
        self._require_cash(day, "after a dividend debit")
        self._emit(
            "corporate_action",
            subtype="dividend",
            session=day,
            asset=asset,
            amount_per_share=dividend.amount_per_share,
            entitled_shares=entitled,
            cash_flow=cash_flow,
            cash_before=cash_before,
            cash_after=self.cash,
            positions=self._snapshot(self.ids),
            equity_at_prior_marks=self._equity_at_marks(),
        )

    def _apply_terminal_resolved(self, day: str, terminal: TerminalEvent) -> None:
        """C11: close the position at the documented proceeds, cash at session start, no cost."""
        asset = terminal.asset
        proceeds_per_share = terminal.proceeds_per_share
        proceeds_per_share = _required(proceeds_per_share, "proceeds of a resolved terminal event")
        last_valid_price = self.price[asset]
        shares_before = self.shares[asset]
        proceeds = shares_before * proceeds_per_share
        realized = (
            ZERO
            if shares_before == 0
            else shares_before * (proceeds_per_share - _require_price(last_valid_price, asset))
        )
        self.cash += proceeds
        self.shares[asset] = ZERO
        self.price[asset] = None  # the event closes the position: nothing left to value (B5)
        self.session_pnl[asset] += realized
        self._require_cash(day, "after terminal proceeds")
        self._emit(
            "corporate_action",
            subtype="terminal_resolved",
            session=day,
            asset=asset,
            reason_code="terminated",
            proceeds_per_share=proceeds_per_share,
            last_valid_price=last_valid_price,
            shares_before=shares_before,
            shares_after=ZERO,
            proceeds=proceeds,
            realized_pnl_vs_last_valid_price=realized,
            cash_after=self.cash,
            positions=self._snapshot(self.ids),
            equity=self._equity_at_marks(),
        )

    def _apply_terminal_unresolved(self, day: str, terminal: TerminalEvent) -> None:
        """C12: retain the position, credit nothing, report recovery scenarios."""
        asset = terminal.asset
        shares = self.shares[asset]
        if shares < 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U4_UNRESOLVED_SHORT_POSITION,
                f"{asset} is held short ({shares}) at an unresolved terminal event; the "
                "scenario conventions cover long positions only (builder decision B8)",
                day,
            )
        last_valid_price = self.price[asset]
        if last_valid_price is None:
            if shares != 0:
                raise RuntimeError("internal error: non-zero position without a price")
            last_valid_price = ZERO
        previous_equity = _required(self.prev_equity, "previous equity")
        self.unresolved = _Unresolved(
            asset=asset,
            effective_date=day,
            shares=shares,
            last_valid_price=last_valid_price,
            scenarios=terminal.recovery_scenarios,
            previous_equity=dict.fromkeys(
                (s.key for s in terminal.recovery_scenarios), previous_equity
            ),
        )
        others = self._live_ids()
        other_mv = sum((_market_value(self.shares[a], self.price[a]) for a in others), ZERO)
        scenarios: dict[str, Event] = {}
        for rec in terminal.recovery_scenarios:
            value = shares * rec.fraction * last_valid_price
            scenarios[rec.key] = {
                "recovery_fraction": rec.fraction,
                "position_value": value,
                "realized_pnl_vs_last_valid_price": shares
                * (rec.fraction * last_valid_price - last_valid_price),
                "equity_at_prior_marks": self.cash + other_mv + value,
            }
        self._emit(
            "corporate_action",
            subtype="terminal_unresolved",
            session=day,
            asset=asset,
            reason_code="terminated",
            status="UNRESOLVED_TERMINAL",
            proceeds_per_share=None,
            last_valid_price=last_valid_price,
            shares_retained=shares,
            unresolved_exposure_at_last_valid_price=shares * last_valid_price,
            cash=self.cash,
            other_positions=self._snapshot(others),
            scenarios=scenarios,
        )
        self.prev_equity = None  # no single headline equity from here on (C12)

    # ------------------------------------------------------------------ step 2: execution

    def _execute(self, session: Session) -> None:
        """C01 step 2: mark at the open, size from E_pre, fill at the open, charge costs."""
        day = session.date
        target = self.exec_targets[day]
        decision_date = self.sc.decision_date_of(day)
        live = self._live_ids()

        # Pre-trade valuation at the open, or at the last valid close if there is no quote (C10).
        marks: dict[str, _PreTradeMark] = {}
        for a in live:
            quote = session.quotes[a]
            if quote.open is not None:
                marks[a] = _PreTradeMark(quote.open, "open", False)
            else:
                marks[a] = _PreTradeMark(
                    self.price[a], "last_valid_close_stale", self.shares[a] != 0
                )
        pre_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        pre_equity = self.cash + sum(pre_mv.values(), ZERO)
        if pre_equity <= 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                f"pre-trade equity {pre_equity} is not positive on {day}; target sizing "
                "(weights of E_pre) is undefined (U1)",
                day,
            )
        pre_weight = {a: pre_mv[a] / pre_equity for a in live}

        # P&L from the prior mark to the open on the shares held before trading (C19).
        for a in live:
            quote = session.quotes[a]
            if quote.open is not None and self.shares[a] != 0:
                self.session_pnl[a] += self.shares[a] * (
                    quote.open - _require_price(self.price[a], a)
                )

        # Orders: every order is sized from the same E_pre, nothing is renormalised (C03, C13).
        orders: dict[str, Event] = {}
        deltas: dict[str, Fraction] = {}
        signed_notional: dict[str, Fraction] = {}
        for a in live:
            quote = session.quotes[a]
            weight = target.weights.get(a, ZERO)
            target_notional = weight * pre_equity
            order: Event = {"target_weight": weight, "target_notional": target_notional}
            if quote.open is not None:
                target_shares = target_notional / quote.open
                intended = target_shares - self.shares[a]
                override = self.sc.unfilled_override(day, a)
                if intended == 0:
                    status, reason, filled = "no_order", None, ZERO
                elif override is not None:
                    status, reason, filled = "unfilled", override.reason_code, ZERO
                else:
                    status, reason, filled = "filled", None, intended
                order.update(
                    target_shares=target_shares,
                    intended_shares_delta=intended,
                    fill_price=quote.open,
                    fill_status=status,
                    reason_code=reason,
                    filled_shares_delta=filled,
                    filled_signed_notional=filled * quote.open,
                )
                signed_notional[a] = filled * quote.open
            else:
                # No quote: no trade is possible (C10 item 3). An order is blocked only if one
                # would be needed, i.e. the target differs from the carried market value.
                needed = target_notional != pre_mv[a]
                order.update(
                    target_shares=None,
                    intended_shares_delta=None,
                    fill_price=None,
                    fill_status="blocked" if needed else "no_order",
                    reason_code=quote.missing_reason if needed else None,
                    filled_shares_delta=ZERO,
                    filled_signed_notional=ZERO,
                )
                signed_notional[a] = ZERO
            deltas[a] = order["filled_shares_delta"]
            orders[a] = order

        traded_notional = sum((abs(v) for v in signed_notional.values()), ZERO)
        costs = self.cost_rate * traded_notional
        turnover_intended = sum(
            (abs(target.weights.get(a, ZERO) - pre_weight[a]) for a in live), ZERO
        )

        pre_trade = {
            "cash": self.cash,
            "positions": {
                a: {
                    "shares": self.shares[a],
                    "market_value": pre_mv[a],
                    "weight": pre_weight[a],
                    "valuation_price": marks[a].valuation_price,
                    "price_source": marks[a].price_source,
                    "stale": marks[a].stale,
                }
                for a in live
            },
            "cash_weight": self.cash / pre_equity,
            "equity": pre_equity,
        }

        # Fills at the open; buying or selling exchanges cash for shares at the same price.
        self.cash = self.cash - sum(signed_notional.values(), ZERO) - costs
        for a in live:
            self.shares[a] += deltas[a]
        self.session_costs += costs
        self.session_executed = True
        for a in live:
            open_price = session.quotes[a].open
            if open_price is not None:
                self.session_open[a] = open_price
        self._require_cash(day, "after execution")

        post_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        post_equity = self.cash + sum(post_mv.values(), ZERO)
        # C19: every post-trade equity equals pre-trade equity minus costs (a real cross-check:
        # cash was updated from the fills, equity from shares and prices).
        check_equity_balance(
            context=f"{day} post-trade",
            equity=pre_equity - costs,
            cash=self.cash,
            market_value_sum=sum(post_mv.values(), ZERO),
            tolerance=ZERO,
        )
        self._emit(
            "execution",
            session=day,
            decision_date=decision_date,
            decision_info_cutoff=f"close of {decision_date}",
            pre_trade=pre_trade,
            orders=orders,
            traded_notional=traded_notional,
            turnover_realized=traded_notional / pre_equity,
            turnover_intended=turnover_intended,
            costs=costs,
            post_trade={
                "cash": self.cash,
                "positions": {
                    a: {"shares": self.shares[a], "market_value": post_mv[a]} for a in live
                },
                "equity": post_equity,
            },
        )

    # ------------------------------------------------------------------ step 3: close

    def _close(self, session: Session) -> None:
        """C01 step 3: close marks, borrow accrual, equity, period return, ledger identity."""
        day = session.date
        live = self._live_ids()
        positions: dict[str, Event] = {}
        price_used: dict[str, Fraction | None] = {}
        market_value: dict[str, Fraction] = {}
        for a in live:
            quote = session.quotes[a]
            shares = self.shares[a]
            if quote.close is not None:
                if shares != 0:
                    # Price P&L from the open (after a fill) or from the prior mark (C19).
                    base = self.session_open[a] if self.session_executed else self.price[a]
                    self.session_pnl[a] += shares * (quote.close - _require_price(base, a))
                self.price[a] = quote.close
                self.last_valid_session[a] = day
                used: Fraction | None = quote.close
                stale = False
            else:
                used = self.price[a]  # carried at the last valid close, never 0 (C10, C22)
                stale = shares != 0
            price_used[a] = used
            market_value[a] = _market_value(shares, used)
            position: Event = {
                "shares": shares,
                "close_price": quote.close,
                "price_used": used,
                "stale": stale,
                "market_value": market_value[a],
            }
            if quote.close is None:
                position["missing_reason"] = quote.missing_reason
                position["last_valid_session"] = self.last_valid_session[a]
            positions[a] = position

        short_notional = sum(
            (
                -self.shares[a] * _require_price(price_used[a], a)
                for a in live
                if self.shares[a] < 0
            ),
            ZERO,
        )
        borrow = self.sc.borrow_rate_daily * short_notional
        self.cash -= borrow
        self._require_cash(day, "after the borrow accrual")
        mv_sum = sum(market_value.values(), ZERO)
        live_pnl = sum((self.session_pnl[a] for a in live), ZERO)

        common: Event = {
            "session": day,
            "positions": positions,
            "short_notional": short_notional,
            "borrow_accrual": borrow,
            "cash": self.cash,
        }
        if self.unresolved is None:
            previous = _required(self.prev_equity, "previous equity")
            equity = self.cash + mv_sum
            _require_positive_divisor(previous, day)
            residual = check_ledger_identity(
                context=day,
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=live_pnl,
                tolerance=ZERO,
            )
            self._emit(
                "close",
                **common,
                previous_equity=previous,
                equity=equity,
                period_return=equity / previous - 1,
                ledger_identity={
                    "equity_change": equity - previous,
                    "dividends": self.session_dividends,
                    "costs": self.session_costs,
                    "borrow": borrow,
                    "price_pnl": live_pnl,
                    "price_pnl_by_asset": {a: self.session_pnl[a] for a in self.ids},
                    "residual": residual,
                },
            )
            self.prev_equity = equity
        else:
            self._emit(
                "close",
                **common,
                status="UNRESOLVED_TERMINAL",
                equity=None,
                equity_missing_reason="terminated",
                scenarios=self._close_scenarios(day, mv_sum, live_pnl, borrow),
            )

    def _close_scenarios(
        self, day: str, live_mv: Fraction, live_pnl: Fraction, borrow: Fraction
    ) -> dict[str, Event]:
        """C12: equity, return and ledger identity per recovery scenario."""
        unresolved = _required(self.unresolved, "unresolved terminal state")
        scenarios: dict[str, Event] = {}
        for rec in unresolved.scenarios:
            position_value = unresolved.shares * rec.fraction * unresolved.last_valid_price
            equity = self.cash + live_mv + position_value
            previous = unresolved.previous_equity[rec.key]
            _require_positive_divisor(previous, day)
            # The realised loss versus the last valid close is booked in the event session.
            event_pnl = (
                unresolved.shares
                * (rec.fraction * unresolved.last_valid_price - unresolved.last_valid_price)
                if day == unresolved.effective_date
                else ZERO
            )
            price_pnl = live_pnl + event_pnl
            residual = check_ledger_identity(
                context=f"{day} {rec.key}",
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=price_pnl,
                tolerance=ZERO,
            )
            scenarios[rec.key] = {
                "recovery_fraction": rec.fraction,
                "unresolved_position": {
                    unresolved.asset: {"shares": unresolved.shares, "market_value": position_value}
                },
                "equity": equity,
                "previous_equity": previous,
                "period_return": equity / previous - 1,
                "ledger_identity": {
                    "equity_change": equity - previous,
                    "dividends": self.session_dividends,
                    "costs": self.session_costs,
                    "borrow": borrow,
                    "price_pnl": price_pnl,
                    "residual": residual,
                },
            }
            unresolved.previous_equity[rec.key] = equity
        return scenarios


def _required(value: _T | None, what: str) -> _T:
    """Return ``value``; ``None`` is an internal invariant violation, never a data case."""
    if value is None:
        raise RuntimeError(f"internal error: {what} is missing")
    return value


def _require_price(price: Fraction | None, asset: str) -> Fraction:
    if price is None:
        raise RuntimeError(f"internal error: no valuation price for {asset}")
    return price


def _require_positive_divisor(previous_equity: Fraction, day: str) -> None:
    if previous_equity <= 0:
        raise UnsupportedScenarioError(
            UnsupportedCode.U1_NON_POSITIVE_EQUITY,
            f"previous equity {previous_equity} is not positive on {day}; the period return "
            "E/E_prev - 1 is undefined (U1)",
            day,
        )


def simulate(scenario: Scenario) -> SimulationResult:
    """Run the reference simulator over a validated scenario.

    Raises:
        UnsupportedScenarioError: ``U1_*`` (negative cash, non-positive equity) or
            ``U4_UNRESOLVED_SHORT_POSITION`` at run time.
        LedgerIdentityError: if the exact ledger identity fails (an accounting defect).
    """
    return _Simulation(scenario).run()
