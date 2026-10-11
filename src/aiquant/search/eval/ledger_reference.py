"""The slow event ledger: engine agreement on identical bars, fills and costs ([G p.19]).

Design: ``specs/c3_design.md`` section 11. `[G p.19]`: "Run the fixed baselines on identical bars
and fills in a slow event reference and the fast engine. Under identical assumptions, position
changes, funding and fees should reconcile exactly apart from declared rounding ... Unexplained
P&L residuals block promotion."

This ledger is the fixture's ``06_engine_agreement.yaml`` side B: a wallet, positions with their
average entry basis, cumulative realized P&L, fees, funding and traded notional, walked event by
event in `[G p.17]`'s suggested order (settle the events due on the existing book, mark equity, then
fill). It **shares the frozen cost and funding implementations** with the pipeline —
:class:`aiquant.crypto.ledger.costs.CostModel` for the fee and
:func:`aiquant.crypto.ledger.funding.funding_charged` for the settlement cash flow — and shares
**no** pipeline arithmetic, so a cost or funding bug cannot hide in a module both sides use.

The parity test drives the pipeline's own fills (the same bars, the same quantities, the same fill
instants) and requires the daily account equities, positions, fees and funding to agree **exactly**;
[G p.19]'s $0.01 small-fixture tolerance is therefore not needed, which is the stronger claim a
hand-built fixture can make.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction

from aiquant.crypto.ledger.costs import CostModel, lot_round_toward_zero
from aiquant.crypto.ledger.funding import funding_charged
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.execution import SizedOrder

__all__ = [
    "LedgerEvent",
    "ReferenceEventLedger",
    "SettlementGroup",
    "funding_charge",
    "lot_rounded",
    "walk_ledger",
]


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    """One event row of the slow ledger (`[G p.17]`'s state components, kept separately)."""

    instant_iso: str
    kind: str
    positions: Mapping[str, Fraction]
    wallet: Fraction
    unrealized: Fraction
    equity: Fraction
    fees_cum: Fraction
    funding_cum: Fraction
    realized_cum: Fraction
    traded_notional_cum: Fraction


@dataclass(frozen=True, slots=True)
class SettlementGroup:
    """One settlement instant's charges: ``(instrument, quantity, mark, rate)`` per instrument."""

    instant_iso: str
    charges: tuple[tuple[str, Fraction, Fraction, Fraction], ...]


def funding_charge(*, quantity: Fraction, mark: Fraction, rate: Fraction) -> Fraction:
    """The `[G p.17]` settlement charge (positive = paid away) via the frozen implementation.

    :func:`aiquant.crypto.ledger.funding.funding_charged` computes ``q * M * f``; the ledger books
    it as ``wallet -= charge`` so a positive charge leaves the wallet.
    """
    return funding_charged(quantity=quantity, settlement_mark_price=mark, rate=rate)


def lot_rounded(quantity: Fraction, lot_step: Fraction) -> Fraction:
    """The PD9 toward-zero lot rounding, through the frozen implementation (no second copy)."""
    return lot_round_toward_zero(quantity, lot_step).rounded


@dataclass
class ReferenceEventLedger:
    """The event-driven ledger: exact fractions, one state component per `[G p.17]` field."""

    starting_wallet: Fraction
    cost_model: CostModel
    cost_multiplier: int = 1
    wallet: Fraction = field(default=Fraction(0), init=False)
    positions: dict[str, Fraction] = field(default_factory=dict, init=False)
    entries: dict[str, Fraction] = field(default_factory=dict, init=False)
    realized_cum: Fraction = field(default=Fraction(0), init=False)
    fees_cum: Fraction = field(default=Fraction(0), init=False)
    funding_cum: Fraction = field(default=Fraction(0), init=False)
    traded_notional_cum: Fraction = field(default=Fraction(0), init=False)
    events: list[LedgerEvent] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.wallet = self.starting_wallet
        self.events = []

    # -- events -------------------------------------------------------------------------------
    def settle(self, group: SettlementGroup) -> LedgerEvent:
        """Book one settlement instant's charges on the position actually held (R8/[G p.17])."""
        for _instrument_id, quantity, mark, rate in group.charges:
            charge = funding_charge(quantity=quantity, mark=mark, rate=rate)
            self.wallet -= charge
            self.funding_cum += charge
        return self._record(instant_iso=group.instant_iso, kind="settle", marks=None)

    def fill(self, *, instant_iso: str, order: SizedOrder) -> LedgerEvent:
        """Execute one order: realize the move off the old basis, charge the fee ([G p.17]).

        The venue convention (D121: add-re-average / reduce-realize / flip-close-and-reopen): an
        add re-averages the basis, a reduction realizes the closed part off the unchanged basis, and
        a **flip** closes the old side at the trade price and opens the new one at it, so the new
        side never inherits a basis the old side traded at.
        """
        previous = self.positions.get(order.instrument_id, Fraction(0))
        entry = self.entries.get(order.instrument_id)
        quantity = order.held_qty + order.traded_qty
        if previous != 0 and order.traded_qty != 0 and entry is not None:
            same_side = (previous > 0 and quantity >= 0) or (previous < 0 and quantity <= 0)
            if same_side and abs(quantity) < abs(previous):
                closed = previous - quantity
                realized = closed * (order.fill_price - entry)
                self.wallet += realized
                self.realized_cum += realized
            elif not same_side:
                realized = previous * (order.fill_price - entry)
                self.wallet += realized
                self.realized_cum += realized
        if order.traded_qty != 0:
            fill_cost = self.cost_model.fill_cost(
                instrument_id=order.instrument_id,
                fill_notional=order.traded_notional,
                multiplier=self.cost_multiplier,
            )
            self.wallet -= fill_cost.total
            self.fees_cum += fill_cost.total
            self.traded_notional_cum += order.traded_notional
        if quantity == 0:
            self.positions.pop(order.instrument_id, None)
            self.entries.pop(order.instrument_id, None)
        else:
            flipped = previous != 0 and quantity != 0 and (previous > 0) != (quantity > 0)
            if previous != 0 and entry is not None and order.traded_qty != 0 and not flipped:
                # add-re-average / reduce-realize: the kept part is the overlap of the two sides
                kept = min(abs(previous), abs(quantity))
                self.entries[order.instrument_id] = (
                    entry * kept + order.fill_price * (abs(quantity) - kept)
                ) / abs(quantity)
            else:
                # a fresh open (previous == 0) or a flip (D121): the new side's basis is its own
                # trade price; the old side was closed at that same price above
                self.entries[order.instrument_id] = order.fill_price
            self.positions[order.instrument_id] = quantity
        return self._record(instant_iso=instant_iso, kind="fill", marks=None)

    def mark(self, *, instant_iso: str, marks: Mapping[str, Fraction]) -> LedgerEvent:
        """Mark the book at the closing prices and record the state at the instant."""
        return self._record(instant_iso=instant_iso, kind="mark", marks=marks)

    def _record(
        self, *, instant_iso: str, kind: str, marks: Mapping[str, Fraction] | None
    ) -> LedgerEvent:
        """Append the state row, valuing every held contract at its mark.

        Raises:
            EvaluationInputError: a held contract has no mark at the instant (never valued at zero).
        """
        unrealized = Fraction(0)
        if marks is not None:
            for instrument_id, quantity in self.positions.items():
                if quantity == 0:
                    continue
                mark = marks.get(instrument_id)
                if mark is None:
                    raise EvaluationInputError(
                        f"{instrument_id} is held at {instant_iso} without a mark; a held contract "
                        "is never valued at zero"
                    )
                unrealized += quantity * (mark - self.entries[instrument_id])
        event = LedgerEvent(
            instant_iso=instant_iso,
            kind=kind,
            positions=dict(self.positions),
            wallet=self.wallet,
            unrealized=unrealized,
            equity=self.wallet + unrealized,
            fees_cum=self.fees_cum,
            funding_cum=self.funding_cum,
            realized_cum=self.realized_cum,
            traded_notional_cum=self.traded_notional_cum,
        )
        self.events.append(event)
        return event

    def equity_at(self, marks: Mapping[str, Fraction]) -> Fraction:
        """The equity under the given marks (wallet plus unrealized)."""
        unrealized = Fraction(0)
        for instrument_id, quantity in self.positions.items():
            if quantity != 0:
                unrealized += quantity * (marks[instrument_id] - self.entries[instrument_id])
        return self.wallet + unrealized


def walk_ledger(
    *,
    days: Sequence[str],
    starting_wallet: Fraction,
    cost_model: CostModel,
    orders_by_day: Sequence[Sequence[SizedOrder]],
    closes_by_day: Sequence[Mapping[str, Fraction]],
    settlements_by_day: Sequence[Sequence[SettlementGroup]] = (),
    cost_multiplier: int = 1,
) -> ReferenceEventLedger:
    """Walk the event ledger over a run, seeded with the pipeline's own orders.

    Each day's timeline is the union of the settlement instants (00:00/08:00/16:00) and the fill
    instant (01:00), in time order with settle-before-fill at equal instants, ending with the
    closing mark at 23:59:59.999 — the fixture's own event sequence. Its quantities come from
    the pipeline's orders (the declared fills of the parity contract).
    """
    ledger = ReferenceEventLedger(
        starting_wallet=starting_wallet, cost_model=cost_model, cost_multiplier=cost_multiplier
    )
    for day_index, day_iso in enumerate(days):
        groups = settlements_by_day[day_index] if settlements_by_day else ()
        orders = orders_by_day[day_index]
        timeline: list[tuple[str, str, object]] = [
            (group.instant_iso, "settle", group) for group in groups
        ]
        timeline.extend(
            (f"{day_iso}T01:00:00.000Z", "fill", order) for order in orders if order.traded_qty != 0
        )
        timeline.append((f"{day_iso}T23:59:59.999Z", "mark", None))
        order_of_kind = {"settle": 0, "mark": 1, "fill": 2}
        timeline.sort(key=lambda item: (item[0], order_of_kind[item[1]]))
        for instant_iso, kind, payload in timeline:
            if kind == "settle":
                assert isinstance(payload, SettlementGroup)  # noqa: S101 - built above
                ledger.settle(payload)
            elif kind == "fill":
                assert isinstance(payload, SizedOrder)  # noqa: S101 - built above
                ledger.fill(instant_iso=instant_iso, order=payload)
            else:
                ledger.mark(instant_iso=instant_iso, marks=closes_by_day[day_index])
    return ledger
