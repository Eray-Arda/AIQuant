"""Slow, transparent reference simulator (WP3, Gate A1; [G p.8], [G p.33]).

Every step of the approved conventions (``specs/wp3_conventions.md``, C01-C19) is written out as
one small method, in the order the conventions define. Two number types are available through the
``precision`` argument (decision D21, [G p.7] "decimals or checked precision for the final
ledger"): ``"exact"`` (``fractions.Fraction``, the oracle: no rounding exists) and ``"decimal34"``
(34-digit ``decimal`` arithmetic that counts its Inexact operations, see
:mod:`aiquant.engine.numeric`). One generic body serves both, so the two modes cannot drift apart.
It is deliberately not fast and not clever: it is the oracle the vector engine is compared with.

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
from typing import Any, Generic, TypeVar

from aiquant.engine.errors import (
    TerminatedWithoutEventError,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import check_equity_balance, check_ledger_identity
from aiquant.engine.numeric import (
    Arithmetic,
    CheckedDecimal,
    DecimalArithmetic,
    ExactArithmetic,
    N,
    RunMetadata,
)
from aiquant.engine.scenario import (
    Dividend,
    RecoveryScenario,
    Scenario,
    Session,
    Split,
    TerminalEvent,
    result_labels,
)

Event = dict[str, Any]
_T = TypeVar("_T")

#: Printed in the U1 message so that the cause and the remedy are explicit (review item M5, D22).
NEGATIVE_CASH_HINT = (
    "orders are sized from pre-trade equity without the costs (C03), so a fully invested target "
    "plus costs (or a short debit) can need more cash than exists; declare a cash buffer "
    "explicitly (target weights summing to less than 1) instead of relying on leverage or margin"
)


@dataclass(frozen=True)
class SimulationResult:
    """Output of :func:`simulate`: the labelled, ordered event log of one scenario.

    ``labels`` is computed by the engine from the realised holdings (C17, D19), not copied from
    the input. ``metadata`` is the "checked precision" record of the run (D21).
    """

    scenario: str
    labels: tuple[str, ...]
    events: tuple[Event, ...]
    metadata: RunMetadata


@dataclass
class _Unresolved(Generic[N]):
    """The single position held under an UNRESOLVED_TERMINAL status (C12)."""

    asset: str
    effective_date: str
    shares: N
    last_valid_price: N
    scenarios: tuple[RecoveryScenario, ...]
    previous_equity: dict[str, N] = field(default_factory=dict)


@dataclass(frozen=True)
class _PreTradeMark(Generic[N]):
    """How one asset is valued at the execution open (C06, C10)."""

    valuation_price: N | None
    price_source: str
    stale: bool


def _market_value(shares: N, price: N | None) -> N:
    """``shares x price``; an unpriced asset can only have zero shares and is worth 0 then.

    Zero here means "no position", never "missing price": a non-zero position without a price
    cannot exist (a position is only created by a fill at a quoted open). The returned zero is
    ``shares`` itself, which is a zero of the right number type.
    """
    if shares == 0:
        return shares
    if price is None:
        raise RuntimeError("internal error: non-zero position without a valuation price")
    return shares * price


def _larger(a: N, b: N) -> N:
    return b if b > a else a


class _Simulation(Generic[N]):
    """One run of the reference simulator over one validated scenario."""

    def __init__(self, scenario: Scenario, arithmetic: Arithmetic[N]) -> None:
        self.sc = scenario
        self.ar: Arithmetic[N] = arithmetic
        self.zero: N = arithmetic.zero
        self.ids = scenario.asset_ids
        self.cost_rate: N = arithmetic.convert(scenario.cost_rate.total)
        self.borrow_rate: N = arithmetic.convert(scenario.borrow_rate_daily)
        self.exec_targets = scenario.execution_targets()
        self.events: list[Event] = []

        starting_cash = arithmetic.convert(scenario.starting_cash)
        self.cash: N = starting_cash
        self.shares: dict[str, N] = dict.fromkeys(self.ids, self.zero)
        #: Valuation reference V_i: last valid close on the current split basis (C02, C09, C10).
        self.price: dict[str, N | None] = dict.fromkeys(self.ids)
        self.last_valid_session: dict[str, str | None] = dict.fromkeys(self.ids)
        #: Equity at the previous close; ``None`` after an unresolved terminal event (C12).
        self.prev_equity: N | None = starting_cash
        self.unresolved: _Unresolved[N] | None = None
        #: True once some close of the run held a short position (C17 label rule, D19).
        self.short_held_at_close = False

        # Per-session accumulators for the ledger identity (C19), reset at each session start.
        self.session_dividends: N = self.zero
        self.session_costs: N = self.zero
        self.session_pnl: dict[str, N] = {}
        self.session_executed = False
        self.session_open: dict[str, N] = {}
        # Checked precision: inexact operations of this and of the previous session bound the
        # rounding noise a residual may contain (zero in exact mode, so the checks stay exact).
        self.inexact_at_session_start = arithmetic.inexact_count()
        self.inexact_previous_session = 0
        self.session_scale: N = self.zero

    # ------------------------------------------------------------------ number helpers

    def _n(self, value: Fraction) -> N:
        return self.ar.convert(value)

    def _px(self, value: Fraction | None) -> N | None:
        return None if value is None else self.ar.convert(value)

    def _note_scale(self, *values: N) -> None:
        """Remember the largest magnitude of the session (the scale of the rounding budget)."""
        for value in values:
            self.session_scale = _larger(self.session_scale, abs(value))

    def _budget(self) -> N:
        """Residual explained by the rounding of this and the previous session (0 when exact)."""
        count = (self.ar.inexact_count() - self.inexact_at_session_start) + (
            self.inexact_previous_session
        )
        return self.ar.budget(self.session_scale, count)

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
        if self.cash < -self._budget():
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NEGATIVE_CASH,
                f"cash {self.cash} is negative {where} on {session}; leverage, margin and "
                f"financing are not specified (U1). Cause: {NEGATIVE_CASH_HINT}",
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

    def _equity_at_marks(self) -> N:
        return self.cash + sum(
            (_market_value(self.shares[a], self.price[a]) for a in self._live_ids()), self.zero
        )

    # ------------------------------------------------------------------ run

    def run(self) -> SimulationResult:
        """Process every listed session in order and return the event log."""
        self._emit(
            "initial",
            cash=self.cash,
            positions={a: {"shares": self.zero} for a in self.ids},
            equity=self.cash,
        )
        for session in self.sc.sessions:
            self._reject_unevidenced_termination(session)
            self._start_session()
            self._corporate_actions(session)
            if session.date in self.exec_targets:
                self._execute(session)
            self._close(session)
        events = tuple(self.ar.unwrap(list(self.events)))
        return SimulationResult(
            self.sc.name,
            result_labels(self.sc, short_held_at_close=self.short_held_at_close),
            events,
            self.ar.metadata(),
        )

    def _reject_unevidenced_termination(self, session: Session) -> None:
        """C23 (held case): a terminated quote, a non-zero position at the previous close and no
        terminal event with ``effective_date <= session`` reject the whole run. The targeted case
        is rejected when the scenario is loaded."""
        for asset in self.ids:
            if (
                session.quotes[asset].missing_reason == "terminated"
                and self.shares[asset] != 0
                and not self.sc.has_terminal_event_by(asset, session.date)
            ):
                raise TerminatedWithoutEventError(asset, session.date, "held")

    def _start_session(self) -> None:
        self.session_dividends = self.zero
        self.session_costs = self.zero
        self.session_pnl = dict.fromkeys(self.ids, self.zero)
        self.session_executed = False
        self.session_open = {}
        now = self.ar.inexact_count()
        self.inexact_previous_session = now - self.inexact_at_session_start
        self.inexact_at_session_start = now
        self.session_scale = self.zero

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
        ratio = self._n(split.ratio)
        shares_before = self.shares[asset]
        price_before = self.price[asset]
        shares_after = shares_before * ratio
        price_after = None if price_before is None else price_before / ratio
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
            ratio_new_shares_per_old=ratio,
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
        amount = self._n(dividend.amount_per_share)
        entitled = self.shares[asset]
        cash_flow = entitled * amount
        cash_before = self.cash
        self.cash += cash_flow
        self.session_dividends += cash_flow
        self._note_scale(self.cash, cash_before)
        self._require_cash(day, "after a dividend debit")
        self._emit(
            "corporate_action",
            subtype="dividend",
            session=day,
            asset=asset,
            amount_per_share=amount,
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
        proceeds_per_share = self._n(
            _required(terminal.proceeds_per_share, "proceeds of a resolved terminal event")
        )
        last_valid_price = self.price[asset]
        shares_before = self.shares[asset]
        proceeds = shares_before * proceeds_per_share
        realized = (
            self.zero
            if shares_before == 0
            else shares_before * (proceeds_per_share - _require_price(last_valid_price, asset))
        )
        self.cash += proceeds
        self.shares[asset] = self.zero
        self.price[asset] = None  # the event closes the position: nothing left to value (B5)
        self.session_pnl[asset] += realized
        self._note_scale(self.cash, proceeds)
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
            shares_after=self.zero,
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
            last_valid_price = self.zero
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
        other_mv = sum((_market_value(self.shares[a], self.price[a]) for a in others), self.zero)
        scenarios: dict[str, Event] = {}
        for rec in terminal.recovery_scenarios:
            fraction = self._n(rec.fraction)
            value = shares * fraction * last_valid_price
            scenarios[rec.key] = {
                "recovery_fraction": fraction,
                "position_value": value,
                "realized_pnl_vs_last_valid_price": shares
                * (fraction * last_valid_price - last_valid_price),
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
        opens: dict[str, N | None] = {a: self._px(session.quotes[a].open) for a in live}

        # Pre-trade valuation at the open, or at the last valid close if there is no quote (C10).
        marks: dict[str, _PreTradeMark[N]] = {}
        for a in live:
            open_px = opens[a]
            if open_px is not None:
                marks[a] = _PreTradeMark(open_px, "open", False)
            else:
                marks[a] = _PreTradeMark(
                    self.price[a], "last_valid_close_stale", self.shares[a] != 0
                )
        pre_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        pre_equity = self.cash + sum(pre_mv.values(), self.zero)
        if pre_equity <= 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                f"pre-trade equity {pre_equity} is not positive on {day}; target sizing "
                "(weights of E_pre) is undefined (U1)",
                day,
            )
        pre_weight = {a: pre_mv[a] / pre_equity for a in live}
        self._note_scale(pre_equity, self.cash, *pre_mv.values())

        # P&L from the prior mark to the open on the shares held before trading (C19).
        for a in live:
            open_px = opens[a]
            if open_px is not None and self.shares[a] != 0:
                self.session_pnl[a] += self.shares[a] * (open_px - _require_price(self.price[a], a))

        # Orders: every order is sized from the same E_pre, nothing is renormalised (C03, C13).
        orders: dict[str, Event] = {}
        deltas: dict[str, N] = {}
        signed_notional: dict[str, N] = {}
        weights = {
            a: self._n(target.weights[a]) if a in target.weights else self.zero for a in live
        }
        for a in live:
            quote = session.quotes[a]
            open_px = opens[a]
            weight = weights[a]
            target_notional = weight * pre_equity
            order: Event = {"target_weight": weight, "target_notional": target_notional}
            if open_px is not None:
                target_shares = target_notional / open_px
                intended = target_shares - self.shares[a]
                override = self.sc.unfilled_override(day, a)
                if intended == 0:
                    status, reason, filled = "no_order", None, self.zero
                elif override is not None:
                    status, reason, filled = "unfilled", override.reason_code, self.zero
                else:
                    status, reason, filled = "filled", None, intended
                order.update(
                    target_shares=target_shares,
                    intended_shares_delta=intended,
                    fill_price=open_px,
                    fill_status=status,
                    reason_code=reason,
                    filled_shares_delta=filled,
                    filled_signed_notional=filled * open_px,
                )
                signed_notional[a] = filled * open_px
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
                    filled_shares_delta=self.zero,
                    filled_signed_notional=self.zero,
                )
                signed_notional[a] = self.zero
            deltas[a] = order["filled_shares_delta"]
            orders[a] = order

        traded_notional = sum((abs(v) for v in signed_notional.values()), self.zero)
        costs = self.cost_rate * traded_notional
        turnover_intended = sum((abs(weights[a] - pre_weight[a]) for a in live), self.zero)
        self._note_scale(traded_notional)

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
        self.cash = self.cash - sum(signed_notional.values(), self.zero) - costs
        for a in live:
            self.shares[a] += deltas[a]
        self.session_costs += costs
        self.session_executed = True
        for a in live:
            open_px = opens[a]
            if open_px is not None:
                self.session_open[a] = open_px
        self._require_cash(day, "after execution")

        post_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        post_equity = self.cash + sum(post_mv.values(), self.zero)
        # C19: every post-trade equity equals pre-trade equity minus costs (a real cross-check:
        # cash was updated from the fills, equity from shares and prices).
        check_equity_balance(
            context=f"{day} post-trade",
            equity=pre_equity - costs,
            cash=self.cash,
            market_value_sum=sum(post_mv.values(), self.zero),
            tolerance=self._budget(),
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
        price_used: dict[str, N | None] = {}
        market_value: dict[str, N] = {}
        for a in live:
            quote = session.quotes[a]
            close_px = self._px(quote.close)
            shares = self.shares[a]
            if close_px is not None:
                if shares != 0:
                    # Price P&L from the open (after a fill) or from the prior mark (C19).
                    base = self.session_open[a] if self.session_executed else self.price[a]
                    self.session_pnl[a] += shares * (close_px - _require_price(base, a))
                self.price[a] = close_px
                self.last_valid_session[a] = day
                used: N | None = close_px
                stale = False
            else:
                used = self.price[a]  # carried at the last valid close, never 0 (C10, C22)
                stale = shares != 0
            price_used[a] = used
            market_value[a] = _market_value(shares, used)
            position: Event = {
                "shares": shares,
                "close_price": close_px,
                "price_used": used,
                "stale": stale,
                "market_value": market_value[a],
            }
            if quote.close is None:
                position["missing_reason"] = quote.missing_reason
                position["last_valid_session"] = self.last_valid_session[a]
            positions[a] = position

        # C17 label rule (D19): realised holdings at this close, stale shorts included.
        if any(self.shares[a] < 0 for a in live):
            self.short_held_at_close = True
        short_notional = sum(
            (
                -self.shares[a] * _require_price(price_used[a], a)
                for a in live
                if self.shares[a] < 0
            ),
            self.zero,
        )
        borrow = self.borrow_rate * short_notional
        self.cash -= borrow
        mv_sum = sum(market_value.values(), self.zero)
        gross = sum((abs(v) for v in market_value.values()), self.zero)
        self._note_scale(self.cash, gross, short_notional)
        self._require_cash(day, "after the borrow accrual")
        live_pnl = sum((self.session_pnl[a] for a in live), self.zero)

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
            self._note_scale(equity, previous)
            residual = check_ledger_identity(
                context=day,
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=live_pnl,
                tolerance=self._budget(),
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

    def _close_scenarios(self, day: str, live_mv: N, live_pnl: N, borrow: N) -> dict[str, Event]:
        """C12: equity, return and ledger identity per recovery scenario."""
        unresolved = _required(self.unresolved, "unresolved terminal state")
        scenarios: dict[str, Event] = {}
        for rec in unresolved.scenarios:
            fraction = self._n(rec.fraction)
            position_value = unresolved.shares * fraction * unresolved.last_valid_price
            equity = self.cash + live_mv + position_value
            previous = unresolved.previous_equity[rec.key]
            _require_positive_divisor(previous, day)
            self._note_scale(equity, previous, position_value)
            # The realised loss versus the last valid close is booked in the event session.
            event_pnl = (
                unresolved.shares
                * (fraction * unresolved.last_valid_price - unresolved.last_valid_price)
                if day == unresolved.effective_date
                else self.zero
            )
            price_pnl = live_pnl + event_pnl
            residual = check_ledger_identity(
                context=f"{day} {rec.key}",
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=price_pnl,
                tolerance=self._budget(),
            )
            scenarios[rec.key] = {
                "recovery_fraction": fraction,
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


def _require_price(price: N | None, asset: str) -> N:
    if price is None:
        raise RuntimeError(f"internal error: no valuation price for {asset}")
    return price


def _require_positive_divisor(previous_equity: N, day: str) -> None:
    if previous_equity <= 0:
        raise UnsupportedScenarioError(
            UnsupportedCode.U1_NON_POSITIVE_EQUITY,
            f"previous equity {previous_equity} is not positive on {day}; the period return "
            "E/E_prev - 1 is undefined (U1)",
            day,
        )


def simulate(scenario: Scenario, *, precision: str = "exact") -> SimulationResult:
    """Run the reference simulator over a validated scenario.

    Args:
        scenario: Validated scenario (inputs only).
        precision: ``"exact"`` (``Fraction``, default; the oracle) or ``"decimal34"`` (34-digit
            decimals with ``ROUND_HALF_EVEN``; Inexact operations are counted in
            ``result.metadata``). Event values are ``Fraction`` resp. ``Decimal``.

    Raises:
        ValueError: for an unknown ``precision``.
        TerminatedWithoutEventError: ``TERMINATED_WITHOUT_EVENT``, held case (C23).
        UnsupportedScenarioError: ``U1_*`` (negative cash, non-positive equity) or
            ``U4_UNRESOLVED_SHORT_POSITION`` at run time.
        LedgerIdentityError: if the ledger identity fails beyond the rounding budget of the mode
            (an accounting defect).
        decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow: ``decimal34`` traps.
    """
    if precision == "exact":
        return _Simulation(scenario, ExactArithmetic()).run()
    if precision == "decimal34":
        return _Simulation(scenario, DecimalArithmetic()).run()
    raise ValueError(f"precision must be 'exact' or 'decimal34', got {precision!r}")


__all__ = ["CheckedDecimal", "SimulationResult", "simulate"]
