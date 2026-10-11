"""The slow per-event reference: the [G p.17] perpetual ledger, one event at a time, exactly.

This is the reference implementation of the perpetual ledger. It walks the declared program's event
sequence in order, holds the eight [G p.17] state components separately, asserts the ledger identity
at every event and publishes the persisted sequence. All arithmetic is exact
(:class:`~fractions.Fraction`): the only rounding in a run is the *declared* venue rounding — lot
rounding toward zero to the instrument's step (PD9), the participation cap (PD27) and the
minimum-notional test after rounding. Nothing is a float, so "reconcile exactly apart from declared
rounding" ([G p.19]) is a statement about the two engines, not a hope about this one.

Event order ([G p.17], verbatim): observe available data; settle events due on existing positions
according to venue rules; mark equity; compute targets at scheduled decisions; apply risk limits;
create orders; simulate fills after the declared delay; book fees; and mark again.

Within a timestamp the two plausible orderings are explicit inputs
(:class:`~aiquant.crypto.ledger.inputs.WithinTimestampOrdering`): a settlement sees the position
before or after an execution in the same hour. The class-(i) sensitivity ([G p.17]: "compute both
plausible orderings and report the sensitivity") is **measured** by each engine rather than assumed:
neither engine statically owns the within-timestamp order, so the measurement itself can be compared
across the two implementations. The class-(ii) question (which mark a settlement uses) is the
D98/D86 ``SettlementMarkConvention``. A class-(iii) liquidation check needs PB4's margin model (D99
E-1); the hooks live in :mod:`aiquant.crypto.ledger.risk`.

This module must not be imported by :mod:`aiquant.crypto.ledger.engine` (plan_phase0b PB3); the
independence of the two implementations is enforced by an AST/import scan test.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from fractions import Fraction
from types import MappingProxyType
from typing import Any

from aiquant.crypto.ledger import funding as funding_math
from aiquant.crypto.ledger import identity as identity_check
from aiquant.crypto.ledger.errors import LedgerError, MissingObservationError, ProgramError
from aiquant.crypto.ledger.inputs import (
    LedgerConvention,
    LedgerEvent,
    LedgerParameters,
    LedgerRun,
    MarketWorld,
    OrderKind,
    OrderSizing,
    Program,
    Rebalance,
    RunRejection,
    WithinTimestampOrdering,
    floor_to_hour,
    format_instant,
    order_kind_for,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "LedgerState",
    "Notional",
    "Position",
    "ReferenceLedger",
    "SimulationAccount",
    "fill_arithmetic",
    "run_program",
    "size_order",
]

_F = Fraction


@dataclass(frozen=True)
class Position:
    """One held contract: the signed base quantity and its volume-weighted average entry price."""

    quantity: Fraction
    entry_price: Fraction


@dataclass(frozen=True)
class LedgerState:
    """The [G p.17] separate state components of one account at one instant (immutable)."""

    wallet: Fraction
    positions: Mapping[str, Position]
    realized_pnl_cum: Fraction
    fees_cum: Fraction
    funding_charged_cum: Fraction
    traded_notional_cum: Fraction
    next_index: int
    convention: LedgerConvention

    @property
    def positions_only(self) -> Mapping[str, Fraction]:
        """The signed quantities of the held contracts (flat positions are dropped)."""
        return MappingProxyType(
            {name: position.quantity for name, position in self.positions.items()}
        )

    @property
    def entries_only(self) -> Mapping[str, Fraction | None]:
        """The average entry price of every instrument the account has touched."""
        return MappingProxyType(
            {name: position.entry_price for name, position in self.positions.items()}
        )

    def unrealized(self, marks: Mapping[str, Fraction]) -> Fraction:
        """``sum q.(mark - entry)`` over the held contracts ([G p.17]).

        Raises:
            KeyError: a held instrument has no mark at the instant (never valued at zero).
        """
        total = _F(0)
        for name, position in self.positions.items():
            if position.quantity != 0:
                total += position.quantity * (marks[name] - position.entry_price)
        return total

    def equity(self, marks: Mapping[str, Fraction]) -> Fraction:
        """The account equity ([G p.17]; R-1 perpetual wallet convention / spot convention)."""
        if self.convention is LedgerConvention.SPOT:
            market_value = _F(0)
            for name, position in self.positions.items():
                if position.quantity != 0:
                    market_value += position.quantity * marks[name]
            return self.wallet + market_value
        return self.wallet + self.unrealized(marks)


@dataclass(frozen=True)
class Notional:
    """A sizing step's exact outcome for one instrument (PD9/PD24/PD27; R-4/D99)."""

    instrument_id: str
    target_weight: Fraction
    equity_at_fill_instant: Fraction
    reference_price: Fraction
    desired_notional: Fraction
    dq_raw: Fraction
    participation_median_quote_volume: Fraction | None
    cap_notional: Fraction | None
    capped: bool
    dq_after_cap: Fraction
    lot_step: Fraction
    dq_after_lot_rounding: Fraction
    rounding_remainder_notional: Fraction
    min_notional: Fraction
    filled_notional: Fraction
    dropped: bool
    dropped_because: str | None

    def as_order_sizing(self) -> OrderSizing:
        """The published sizing record of the event extra."""
        return OrderSizing(
            instrument_id=self.instrument_id,
            target_weight=self.target_weight,
            equity_at_fill_instant=self.equity_at_fill_instant,
            reference_price=self.reference_price,
            desired_notional=self.desired_notional,
            dq_raw=self.dq_raw,
            participation_median_quote_volume=self.participation_median_quote_volume,
            cap_notional=self.cap_notional,
            capped=self.capped,
            dq_after_cap=self.dq_after_cap,
            lot_step=self.lot_step,
            dq_after_lot_rounding=self.dq_after_lot_rounding,
            rounding_remainder_notional=self.rounding_remainder_notional,
            min_notional=self.min_notional,
            filled_notional=self.filled_notional,
            dropped=self.dropped,
            dropped_because=self.dropped_because,
        )


@dataclass(frozen=True)
class SimulationAccount:
    """The account a reference program runs on: the world, its parameters and the program.

    The cost *rate* comes from the frozen parameters (5 + 2 + 3 bp, PD10); the reference computes
    the fee with its own exact arithmetic, so a cost bug cannot hide in a module the fast engine
    shares.
    """

    world: MarketWorld
    parameters: LedgerParameters
    program: Program

    @classmethod
    def build(
        cls, *, world: MarketWorld, program: Program, parameters: LedgerParameters
    ) -> SimulationAccount:
        """Build the run's account, checking that every declared instrument exists in the world."""
        for instrument_id in (
            *program.initial_positions,
            *(fill.instrument_id for fill in program.fills),
            *(block.instrument_id for block in program.blocked),
            *(name for reb in program.rebalances for name in reb.target_weights),
        ):
            world.instrument(instrument_id)
        return cls(world=world, parameters=parameters, program=program)


class ReferenceLedger:
    """The slow event-driven ledger: one method per [G p.17] step, exact fractions throughout."""

    def __init__(self, account: SimulationAccount) -> None:
        self._account = account
        program = account.program
        world = account.world
        initial: dict[str, Position] = {}
        for instrument_id, quantity in program.initial_positions.items():
            if quantity == 0:
                continue
            entry = program.initial_entries.get(instrument_id)
            if entry is None:
                raise ProgramError(
                    f"{program.program_id}: the opening position in {instrument_id} has no entry "
                    "price (the R-2 declared opening state)"
                )
            initial[instrument_id] = Position(quantity=quantity, entry_price=entry)
        self._state = LedgerState(
            wallet=program.starting_wallet,
            positions=MappingProxyType(initial),
            realized_pnl_cum=_F(0),
            fees_cum=_F(0),
            funding_charged_cum=_F(0),
            traded_notional_cum=_F(0),
            next_index=0,
            convention=program.convention,
        )
        self._events: list[LedgerEvent] = []
        self._rejections: list[RunRejection] = []
        #: The declared fixed-quantity fills this ledger has already executed, by (instrument,
        #: instant); the class-(i) measurement recovers "before every declared action" from it.
        self._applied_declared: dict[tuple[str, datetime], Fraction] = {}
        #: The same for the ledger's own rebalance orders.
        self._applied_orders: dict[tuple[str, datetime], Fraction] = {}
        self._last_equity: Fraction | None = None
        self._last_unrealized: Fraction = _F(0)
        self._last_marks: Mapping[str, Fraction] = MappingProxyType({})
        self._pending_mark: datetime | None = None
        self._d_realized: Fraction = _F(0)
        self._d_fees: Fraction = _F(0)
        self._d_funding: Fraction = _F(0)
        #: The exact reference's identity tolerance: exact arithmetic reconciles to the cent, so
        #: [G p.19]'s small-fixture value is the bound and the expected residual is exactly zero.
        self._identity_tolerance = account.parameters.small_fixture_cash_abs_usd
        if self._identity_tolerance <= 0:
            raise LedgerError("the identity tolerance must be positive")
        if world.epoch_start_utc is None:  # pragma: no cover - MarketWorld always sets an instant
            raise ProgramError("the world has no first instant")
        #: A spot account's mark rows name their instrument (the spot series has no mark series, so
        #: the row would otherwise carry no identifier at all).
        spot_instruments = {
            instrument_id
            for instrument_id, term in world.terms.items()
            if term.is_spot
            and (
                instrument_id in program.initial_positions
                or any(fill.instrument_id == instrument_id for fill in program.fills)
            )
        }
        self._spot_marker = next(iter(spot_instruments)) if len(spot_instruments) == 1 else None

    # -- state -------------------------------------------------------------------------------
    @property
    def state(self) -> LedgerState:
        """The current state (immutable: a caller cannot mutate the ledger's history)."""
        return self._state

    @property
    def events(self) -> tuple[LedgerEvent, ...]:
        """The persisted event sequence so far."""
        return tuple(self._events)

    @property
    def rejections(self) -> tuple[RunRejection, ...]:
        """Every reason-coded refusal recorded so far."""
        return tuple(self._rejections)

    def equity_at(self, instant: datetime) -> Fraction:
        """The account equity at ``instant`` (the sizing input of a rebalance)."""
        return self._state.equity(self._marks(instant))

    # -- observation reads -------------------------------------------------------------------
    def _marks(self, instant: datetime) -> Mapping[str, Fraction]:
        """The mark vector at ``instant``: the world-wide series plus a spot account's own series.

        The world-wide vector is what every perpetual event publishes (the fixture's rows carry all
        mark series). A spot account is valued at its own last completed trade close, which is not a
        mark series; publishing it alongside keeps ``equity = cash + q.mark`` checkable from the row
        alone.
        """
        vector = dict(self._account.world.marks_at(instant))
        if self._state.convention is LedgerConvention.SPOT:
            for instrument_id, term in self._account.world.terms.items():
                if term.is_spot:
                    vector[instrument_id] = self._mark_for(instrument_id, instant, vector)
        return MappingProxyType(vector)

    def _mark_for(
        self, instrument_id: str, instant: datetime, marks: Mapping[str, Fraction]
    ) -> Fraction:
        """The mark of one instrument at ``instant`` (a spot series has no mark bar).

        Raises:
            MissingObservationError: neither a mark bar nor a completed trade bar exists (the
                instrument is never valued at zero).
        """
        term = self._account.world.instrument(instrument_id)
        if term.is_spot or instrument_id not in marks:
            bar = self._account.world.last_completed_bar(instrument_id, instant)
            if bar is None:
                # the program's first instant: no bar is completed yet, so the value in force is
                # the covering bar's open -- known at that instant, never a future value
                covering = self._account.world.bar_opening_at(instrument_id, instant)
                if covering is None:
                    raise MissingObservationError(
                        instrument_id=instrument_id,
                        instant_utc=format_instant(instant),
                        reason=MissingReason.NO_TRADE,
                        detail="no completed trade bar marks this instrument at the instant",
                    )
                return covering.open
            return bar.close
        return marks[instrument_id]

    # -- the persisted row -------------------------------------------------------------------
    def _record(
        self,
        *,
        instant: datetime,
        kind: str,
        instrument_id: str | None,
        marks: Mapping[str, Fraction],
        rounding_applied: bool,
        extra: Mapping[str, Any] | None = None,
    ) -> LedgerEvent:
        """Append the event row, asserting the [G p.17] identity at this event."""
        for held_id, position in self._state.positions.items():
            if position.quantity != 0 and held_id not in marks:
                raise MissingObservationError(
                    instrument_id=held_id,
                    instant_utc=format_instant(instant),
                    reason=MissingReason.NO_TRADE,
                    detail="a held position has no mark at the instant (never valued at zero)",
                )
        equity = self._state.equity(marks)
        unrealized = self._state.unrealized(marks)
        last_equity = self._last_equity
        first = last_equity is None
        previous_equity = equity if last_equity is None else last_equity
        components = identity_check.IdentityComponents(
            index=self._state.next_index,
            context=f"{self._account.program.program_id}:{kind}",
            equity=equity,
            previous_equity=previous_equity,
            d_realized=_F(0) if first else self._d_realized,
            d_unrealized=_F(0) if first else unrealized - self._last_unrealized,
            fees_since_prev=_F(0) if first else self._d_fees,
            funding_since_prev=_F(0) if first else self._d_funding,
        )
        residual = identity_check.check_ledger_identity(
            components=components, tolerance=self._identity_tolerance
        )
        # [G p.20]'s price P&L: the change in the mark value of the book plus realized P&L, i.e. the
        # equity change before fees and funding (the pb3 fixture's own derivation of the column).
        price_pnl = components.d_realized + components.d_unrealized
        event = LedgerEvent(
            index=self._state.next_index,
            time_utc=instant,
            hour=self._account.world.hour_of(instant),
            kind=kind,
            instrument_id=instrument_id,
            positions=self._state.positions_only,
            entries=self._state.entries_only,
            marks=marks,
            wallet=self._state.wallet,
            equity=equity,
            unrealized_pnl=unrealized,
            realized_pnl_cum=self._state.realized_pnl_cum,
            fees_cum=self._state.fees_cum,
            funding_charged_cum=self._state.funding_charged_cum,
            traded_notional_cum=self._state.traded_notional_cum,
            price_pnl_since_prev=price_pnl,
            d_equity=components.d_equity,
            d_unrealized=components.d_unrealized,
            d_realized=components.d_realized,
            fees_since_prev=components.fees_since_prev,
            funding_since_prev=components.funding_since_prev,
            residual=residual,
            rounding_applied=rounding_applied,
            extra=MappingProxyType(dict(extra or {})),
        )
        self._events.append(event)
        self._state = replace(self._state, next_index=self._state.next_index + 1)
        self._last_equity = equity
        self._last_unrealized = unrealized
        self._last_marks = marks
        self._pending_mark = instant
        self._d_realized = _F(0)
        self._d_fees = _F(0)
        self._d_funding = _F(0)
        return event

    # -- [G p.17] steps ----------------------------------------------------------------------
    def mark(self, *, instant: datetime, note: str = "") -> LedgerEvent:
        """Mark equity at ``instant`` ([G p.17]: "mark equity" / "mark again")."""
        marks = self._marks(instant)
        return self._record(
            instant=instant,
            kind="spot_mark" if self._state.convention is LedgerConvention.SPOT else "mark",
            instrument_id=self._spot_marker,
            marks=marks,
            rounding_applied=False,
            extra={"note": note, "mark_hour": self._account.world.hour_of(instant)},
        )

    def settle_funding(self, *, instrument_id: str, instant: datetime) -> LedgerEvent:
        """Settle one funding event on the position actually held ([G p.17]).

        ``instant`` may be the raw archived ``fundingTime`` (1 ms off the hour): every lookup floors
        it (D98/R-10), and the published event time is the archived value.

        Raises:
            ProgramError: the world has no realized settlement of this instrument at the hour.
        """
        row = funding_math.funding_rows_due(
            world=self._account.world, instrument_id=instrument_id, settlement_instant=instant
        )
        settlement = row.settlement_time_utc
        event_time = row.calc_time_utc
        marks = self._marks(event_time)
        position = self._state.positions.get(instrument_id)
        quantity = position.quantity if position is not None else _F(0)
        convention = self._account.program.settlement_mark_convention
        mark_price = funding_math.settlement_mark(
            self._account.world, instrument_id, settlement, convention
        )
        readings = funding_math.settlement_marks(self._account.world, instrument_id, settlement)
        charged = funding_math.funding_charged(
            quantity=quantity, settlement_mark_price=mark_price, rate=row.rate_decimal
        )
        measured = self._measure_ordered(instrument_id, settlement, row.rate_decimal, marks)
        self._state = replace(
            self._state,
            wallet=self._state.wallet - charged,
            funding_charged_cum=self._state.funding_charged_cum + charged,
        )
        self._d_funding += charged
        return self._record(
            instant=event_time,
            kind="funding",
            instrument_id=instrument_id,
            marks=marks,
            rounding_applied=False,
            extra={
                "rate": row.rate_decimal,
                "funding_interval_hours": row.funding_interval_hours,
                "settlement_mark": mark_price,
                "settlement_mark_alternative_prev_bar_close": readings.previous_completed_bar_close,
                "funding_charged": charged,
                "funding_charged_alternative": (
                    None
                    if readings.previous_completed_bar_close is None
                    else funding_math.funding_charged(
                        quantity=quantity,
                        settlement_mark_price=readings.previous_completed_bar_close,
                        rate=row.rate_decimal,
                    )
                ),
                "q_at_settlement": quantity,
                "raw_calc_time_ms": row.raw_calc_time_ms,
                "ms_offset": row.ms_offset,
                "mark_hour": self._account.world.hour_of(settlement),
                "measured": measured,
                "note": "",
            },
        )

    def _measure_ordered(
        self,
        instrument_id: str,
        settlement: datetime,
        rate: Fraction,
        marks: Mapping[str, Fraction],
    ) -> Mapping[str, Fraction]:
        """Both class-(i) measurements of one settlement ([G p.17] "report the sensitivity").

        ``q_before_all`` and ``q_after_all`` are the instrument's quantity immediately before and
        after **every declared action** at the settlement instant, reconstructed from the ledger's
        own record of what it has already executed, so the measurement is available whichever
        ordering the caller chose. ``q_before_own_orders`` is what the ledger's own settlement saw.
        """
        held_now = self._state.positions.get(instrument_id)
        held = held_now.quantity if held_now is not None else _F(0)
        applied_orders = self._applied_orders.get((instrument_id, settlement), _F(0))
        applied_declared = self._applied_declared.get((instrument_id, settlement), _F(0))
        before_own = held - applied_orders
        before_all = held - applied_declared - applied_orders
        after_all = before_all + self._declared_quantity(instrument_id, settlement, before_all)
        return MappingProxyType(
            {
                "q_before_own_orders": before_own,
                "q_before_all": before_all,
                "q_after_all": after_all,
                "rate": rate,
                "settlement_mark": marks.get(instrument_id, _F(0)),
            }
        )

    def _declared_quantity(
        self, instrument_id: str, instant: datetime, current_quantity: Fraction
    ) -> Fraction:
        """Every quantity the program declares at ``instant`` for one instrument, fills included."""
        total = _F(0)
        for fill in self._account.program.fills:
            if (
                fill.instrument_id == instrument_id
                and floor_to_hour(fill.instant_utc) == floor_to_hour(instant)
                and fill.blocked_reason is None
            ):
                total += fill.quantity
        for rebalance in self._account.program.rebalances:
            if floor_to_hour(rebalance.fill_time_utc) != floor_to_hour(instant):
                continue
            if instrument_id not in rebalance.target_weights:
                continue
            read = self._account.world.executable_read(instrument_id, rebalance.fill_time_utc)
            if read.price is None or read.price <= 0:
                continue
            equity = self._state.equity(self._marks(rebalance.fill_time_utc))
            sizing = size_order(
                world=self._account.world,
                parameters=self._account.parameters,
                instrument_id=instrument_id,
                target_weight=rebalance.target_weights[instrument_id],
                equity_at_fill_instant=equity,
                reference_price=read.price,
                current_quantity=current_quantity,
                decision_instant_utc=rebalance.decision_time_utc,
            )
            if not sizing.dropped:
                total += sizing.dq_after_lot_rounding
        return total

    def record_declared_fill(
        self, instrument_id: str, instant: datetime, quantity: Fraction
    ) -> None:
        """Note a declared fill of ``quantity`` at ``instant`` (the class-(i) book)."""
        key = (instrument_id, instant)
        self._applied_declared[key] = self._applied_declared.get(key, _F(0)) + quantity

    def record_order_fill(self, instrument_id: str, instant: datetime, quantity: Fraction) -> None:
        """Note that one of the ledger's own orders executed at ``instant``."""
        key = (instrument_id, instant)
        self._applied_orders[key] = self._applied_orders.get(key, _F(0)) + quantity

    def apply_fill(
        self,
        *,
        instrument_id: str,
        instant: datetime,
        quantity: Fraction,
        cost_multiplier: int,
        rounding_applied: bool,
        sizing: OrderSizing | None = None,
        note: str = "",
    ) -> LedgerEvent:
        """Execute a fill and book its fee ([G p.17]: fills, then fees, then mark again)."""
        world = self._account.world
        marks = self._marks(instant)
        fill_price = self._fill_price(instrument_id, instant)
        notional = abs(quantity) * fill_price
        fee = self._fee(notional, cost_multiplier)
        components = self._fee_components(notional, cost_multiplier)
        previous = self._state.positions.get(instrument_id)
        new_position, realized_delta, cash_delta = fill_arithmetic(
            position=previous,
            fill_quantity=quantity,
            fill_price=fill_price,
            fee=fee,
            convention=self._state.convention,
        )
        positions = dict(self._state.positions)
        if new_position is None:
            positions.pop(instrument_id, None)
        else:
            positions[instrument_id] = new_position
        self._state = replace(
            self._state,
            positions=MappingProxyType(positions),
            wallet=self._state.wallet + cash_delta,
            realized_pnl_cum=self._state.realized_pnl_cum + realized_delta,
            fees_cum=self._state.fees_cum + fee,
            traded_notional_cum=self._state.traded_notional_cum + notional,
        )
        self._d_realized += realized_delta
        self._d_fees += fee
        return self._record(
            instant=instant,
            kind="spot_fill" if self._state.convention is LedgerConvention.SPOT else "fill",
            instrument_id=instrument_id,
            marks=marks,
            rounding_applied=rounding_applied,
            extra={
                "qty": quantity,
                "fill_price": fill_price,
                "filled_notional": notional,
                "fee": fee,
                "fee_components": components,
                "realized_delta": realized_delta,
                "mark_hour": world.hour_of(instant),
                "sizing": None if sizing is None else sizing,
                "note": note,
            },
        )

    def _fee(self, fill_notional: Fraction, cost_multiplier: int) -> Fraction:
        """The per-side cost of one fill from the frozen rates (PD10; [G p.18]).

        The exact reference computes the fee as ``notional x rate x multiplier`` with
        ``rate`` = 5 + 2 + 3 bp; the fast engine computes its own from the same frozen bp values.
        """
        rate = self._account.parameters.cost_rate_per_side * cost_multiplier
        return fill_notional * rate

    def _fee_components(
        self, fill_notional: Fraction, cost_multiplier: int
    ) -> Mapping[str, Fraction]:
        """The declared 5 + 2 + 3 bp decomposition of the fee ([G p.18]'s own illustration)."""
        params = self._account.parameters
        return MappingProxyType(
            {
                "taker_fee": (
                    fill_notional * params.taker_fee_bp_per_side * cost_multiplier / 10_000
                ),
                "half_spread": fill_notional
                * params.half_spread_bp_per_side
                * cost_multiplier
                / 10_000,
                "slippage_impact": fill_notional
                * params.slippage_impact_bp_per_side
                * cost_multiplier
                / 10_000,
            }
        )

    def _fill_price(self, instrument_id: str, instant: datetime) -> Fraction:
        """The fill price of one instant: the open of the PD20 fill bar (R-3, D99).

        [G p.17]: fills happen at the traded bar's open and marks mark positions — the two series
        are independent (the pb3 world contains a mark/trade dislocation day). A declared fill
        without an executable price is refused by the caller, never priced at a stale mark.

        Raises:
            MissingObservationError: no executable price exists (capacity zero or no bar).
        """
        read = self._account.world.executable_read(instrument_id, instant)
        if read.price is None:
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=format_instant(instant),
                reason=read.reason or MissingReason.NO_TRADE,
                detail=f"{read.detail}; a fill is never priced at a stale mark",
            )
        return read.price

    def block_order(
        self,
        *,
        instrument_id: str,
        instant: datetime,
        reason: MissingReason,
        detail: str,
        kind: OrderKind | None = None,
    ) -> LedgerEvent:
        """Record a refused execution: the position stands, no fee, no notional ([G p.14], PD24)."""
        marks = self._marks(instant)
        self._rejections.append(
            RunRejection(
                instrument_id=instrument_id,
                instant_utc=instant,
                kind=kind or order_kind_for(reason),
                reason=reason,
                detail=detail,
            )
        )
        return self._record(
            instant=instant,
            kind="order_blocked",
            instrument_id=instrument_id,
            marks=marks,
            rounding_applied=False,
            extra={
                "reason": reason.value,
                "note": detail,
                "mark_hour": self._account.world.hour_of(instant),
            },
        )

    def create_orders(self, rebalance: Rebalance) -> tuple[OrderSizing, ...]:
        """Size one rebalance's orders ([G p.17]: desired quantities from equity and weights).

        The pipeline is :func:`size_order` per instrument: desired quantity from the equity at the
        fill instant, the participation cap against the PD27 trailing median at the **decision**
        instant, lot rounding toward zero, then the minimum-notional test after rounding. A dropped
        order is recorded as a reason-coded rejection, never as a fill and never at the intended
        weight ([G p.17]).
        """
        instant = rebalance.fill_time_utc
        equity = self.equity_at(instant)
        out: list[OrderSizing] = []
        for instrument_id in sorted(rebalance.target_weights):
            read = self._account.world.executable_read(instrument_id, instant)
            weight = rebalance.target_weights[instrument_id]
            held = self._state.positions.get(instrument_id)
            current_quantity = held.quantity if held is not None else _F(0)
            if read.price is None:
                sizing = size_order(
                    world=self._account.world,
                    parameters=self._account.parameters,
                    instrument_id=instrument_id,
                    target_weight=weight,
                    equity_at_fill_instant=equity,
                    reference_price=_F(0),
                    current_quantity=current_quantity,
                    decision_instant_utc=rebalance.decision_time_utc,
                )
                # the reason-coded refusal is recorded when the driver emits the order_blocked
                # event, so it is not duplicated here
                out.append(sizing.as_order_sizing())
                continue
            sizing = size_order(
                world=self._account.world,
                parameters=self._account.parameters,
                instrument_id=instrument_id,
                target_weight=weight,
                equity_at_fill_instant=equity,
                reference_price=read.price,
                current_quantity=current_quantity,
                decision_instant_utc=rebalance.decision_time_utc,
            )
            if sizing.dropped:
                self._rejections.append(
                    RunRejection(
                        instrument_id=instrument_id,
                        instant_utc=instant,
                        kind=OrderKind.MIN_NOTIONAL_AFTER_ROUNDING,
                        reason=None,
                        detail=(
                            f"the rounded order notional {sizing.filled_notional} is below the "
                            f"minimum {sizing.min_notional}: dropped (PD9); the unfilled remainder "
                            "is cancelled for this execution (PD24)"
                        ),
                    )
                )
            out.append(sizing.as_order_sizing())
        return tuple(out)

    def execute_order(
        self, *, sizing: OrderSizing, cost_multiplier: int, note: str = ""
    ) -> LedgerEvent:
        """Fill one sized order (the unfilled remainder is cancelled, PD24)."""
        instant = self._fill_instant_for(sizing)
        self.record_order_fill(sizing.instrument_id, instant, sizing.dq_after_lot_rounding)
        return self.apply_fill(
            instrument_id=sizing.instrument_id,
            instant=instant,
            quantity=sizing.dq_after_lot_rounding,
            cost_multiplier=cost_multiplier,
            rounding_applied=True,
            sizing=sizing,
            note=note,
        )

    def _fill_instant_for(self, sizing: OrderSizing) -> datetime:
        """The declared fill instant of a sized order (looked up from the program)."""
        for rebalance in self._account.program.rebalances:
            if sizing.instrument_id in rebalance.target_weights:
                return rebalance.fill_time_utc
        raise ProgramError(f"{sizing.instrument_id}: a sized order without a declared rebalance")


def fill_arithmetic(
    *,
    position: Position | None,
    fill_quantity: Fraction,
    fill_price: Fraction,
    fee: Fraction,
    convention: LedgerConvention,
) -> tuple[Position | None, Fraction, Fraction]:
    """The [G p.17] fill arithmetic: new position, realized P&L credited, wallet cash movement.

    The three cost-basis cases (the venue convention, [G p.17]'s separate "average entry/cost basis,
    realized P&L, unrealized P&L"; the pb4 class-(iii) fixture encodes the same rule):

    * **ADD** (``sign(fill) == sign(q)``, and an opening from flat): the entry is re-averaged,
      ``entry = (|q|.entry + |dq|.price)/(|q| + |dq|)``; nothing realizes.
    * **REDUCE** (the fill's sign opposite to ``q``, ``|dq| < |q|``): the average entry is
      UNCHANGED and the closed lots realize ``(price - entry) x sign(q) x |dq|`` into the wallet.
    * **FLIP** (``|dq| > |q|``): the whole old book closes at the same rule and the excess opens a
      NEW position whose entry is the trade price.

    Perpetual (R-1): entering does not move the wallet; realized P&L, fees and funding do, so the
    wallet movement is ``realized - fee``. Spot: the cash pays or receives the notional, so the
    movement is ``-q.P - fee``.

    Returns:
        ``(new_position | None, realized_delta, wallet_delta)``; ``None`` means flat, so a stale
        entry price can never be republished.

    Raises:
        ProgramError: a fill of zero quantity.
    """
    previous = (
        position if position is not None else Position(quantity=_F(0), entry_price=fill_price)
    )
    old_quantity = previous.quantity
    if fill_quantity == 0:
        raise ProgramError("a fill of zero quantity is not an execution")
    new_quantity = old_quantity + fill_quantity
    realized = _F(0)
    entry = previous.entry_price
    if old_quantity == 0:
        entry = fill_price  # opening a book at the trade price
    elif _sign(fill_quantity) == _sign(old_quantity):
        # ADD: a same-side fill re-averages the volume-weighted entry; nothing closes
        weight = abs(old_quantity) + abs(fill_quantity)
        entry = (
            abs(old_quantity) * previous.entry_price + abs(fill_quantity) * fill_price
        ) / weight
    else:
        # REDUCE/FLIP: an opposite-side fill closes ``min(|dq|, |q|)`` lots against the UNCHANGED
        # average entry; a flip opens the excess as a new book at the trade price
        closed = min(abs(fill_quantity), abs(old_quantity))
        realized = (fill_price - previous.entry_price) * _sign(old_quantity) * closed
        if abs(fill_quantity) > abs(old_quantity):
            entry = fill_price
    new_position: Position | None = (
        None if new_quantity == 0 else Position(quantity=new_quantity, entry_price=entry)
    )
    wallet_delta = (
        -fill_quantity * fill_price - fee if convention is LedgerConvention.SPOT else realized - fee
    )
    return new_position, realized, wallet_delta


def _sign(value: Fraction) -> Fraction:
    """-1, 0 or +1 (exact, no float)."""
    return _F(1) if value > 0 else (_F(-1) if value < 0 else _F(0))


def _floor_to_lot(quantity: Fraction, lot_step: Fraction) -> Fraction:
    """Round a signed quantity **toward zero** to the lot step (PD9, "never over-trade").

    Python's floor division would round a negative quantity *away from* zero (``-1.2`` lots ->
    ``-2``, over-trading the reduction); PD9 truncates toward zero (``-1.2`` -> ``-1``, ``-0.7`` ->
    ``0``), matching :func:`aiquant.crypto.ledger.costs.lot_round_toward_zero` and the fast engine's
    ``_truncate_to_lot`` (PB5 escalation 2 fix). The fixture derivations were written for positive
    quantities, where the two readings coincide.
    """
    if lot_step <= 0:
        raise ProgramError("a lot step must be positive")
    steps = abs(quantity) // lot_step
    scaled = steps * lot_step
    return scaled if quantity >= 0 else -scaled


def size_order(
    *,
    world: MarketWorld,
    parameters: LedgerParameters,
    instrument_id: str,
    target_weight: Fraction,
    equity_at_fill_instant: Fraction,
    reference_price: Fraction,
    current_quantity: Fraction,
    decision_instant_utc: datetime,
) -> Notional:
    """The full R-4/D99 sizing pipeline of one order (PD9, PD24, PD27).

    ``desired dq = (w.E - q_now.P)/P`` with ``P`` = the PD20 fill-bar open (D99), then the
    participation cap (the order's notional at most ``capacity.hourly_volume_participation_max`` of
    the PD27 trailing 720-hour median hourly quote volume **measured at the decision instant**),
    rounding toward zero to the lot step, then the minimum-notional test **after** rounding. The
    unfilled remainder is cancelled for this execution (PD24) and the intended weight is never
    substituted ([G p.17]).

    ``reference_price <= 0`` is a declared no-price order: the pipeline still runs (so the record
    shows why nothing traded) and every notional step is zero.
    """
    term = world.instrument(instrument_id)
    desired_notional = target_weight * equity_at_fill_instant
    dq_raw = desired_notional / reference_price - current_quantity if reference_price > 0 else _F(0)
    lot_step = term.quantity_step()
    median = (
        None
        if term.is_spot
        else world.median_hourly_quote_volume(
            instrument_id, decision_instant_utc, parameters.participation_window_hours
        )
    )
    cap_notional = None if median is None else parameters.participation_max * median
    dq_cap = dq_raw
    capped = False
    if (
        cap_notional is not None
        and reference_price > 0
        and abs(dq_raw) * reference_price > cap_notional
    ):
        capped = True
        dq_cap = _sign(dq_raw) * (cap_notional / reference_price)
    dq_lot = _floor_to_lot(dq_cap, lot_step)
    rounded_notional = abs(dq_lot) * reference_price
    remainder = abs(dq_cap) * reference_price - rounded_notional
    if reference_price <= 0:
        dropped, because, filled = True, "no_executable_price", _F(0)
    elif rounded_notional < term.min_notional:
        dropped, because, filled = True, "min_notional_after_rounding", _F(0)
    else:
        dropped, because, filled = False, None, rounded_notional
    return Notional(
        instrument_id=instrument_id,
        target_weight=target_weight,
        equity_at_fill_instant=equity_at_fill_instant,
        reference_price=reference_price,
        desired_notional=desired_notional,
        dq_raw=dq_raw,
        participation_median_quote_volume=median,
        cap_notional=cap_notional,
        capped=capped,
        dq_after_cap=dq_cap,
        lot_step=lot_step,
        dq_after_lot_rounding=dq_lot,
        rounding_remainder_notional=remainder,
        min_notional=term.min_notional,
        filled_notional=filled,
        dropped=dropped,
        dropped_because=because,
    )


def run_program(
    *,
    world: MarketWorld,
    program: Program,
    parameters: LedgerParameters,
    note_by_instant: Mapping[datetime, str] | None = None,
) -> LedgerRun:
    """Run one declared program through the slow reference ([G p.17]) and persist its sequence.

    The driver owns the within-timestamp order ([G p.17]: "specify the ordering among
    mark updates, liquidation checks and trades"): with ``SETTLE_THEN_TRADE`` this instant's funding
    runs first and the account's own actions (its fills and its declared mark) follow; with
    ``TRADE_THEN_SETTLE`` the own actions come first. A mark row is emitted exactly at the declared
    mark instants — the program's start, a ``mark_times`` entry or the final mark — so the sequence
    holds the observations the program declares and nothing it does not.
    """
    account = SimulationAccount.build(world=world, program=program, parameters=parameters)
    ledger = ReferenceLedger(account)
    notes = note_by_instant or {}
    settlement_first = (
        program.within_timestamp_ordering is WithinTimestampOrdering.SETTLE_THEN_TRADE
    )
    for instant in program.instants():
        note = notes.get(instant, "")
        settlements = _due_settlements(program=program, world=world, ledger=ledger, instant=instant)
        fills = [fill for fill in program.fills if floor_to_hour(fill.instant_utc) == instant]
        blocks = [block for block in program.blocked if block.instant_utc == instant]
        rebalances = [reb for reb in program.rebalances if reb.fill_time_utc == instant]
        declared_mark = (
            instant == program.start_time_utc
            or instant in program.mark_times
            or instant == program.final_mark_time_utc
        )
        if settlement_first:
            for instrument_id in settlements:
                ledger.settle_funding(instrument_id=instrument_id, instant=instant)
        elif declared_mark:
            ledger.mark(instant=instant, note=note)
        for fill in fills:
            _execute_declared_fill(ledger=ledger, fill=fill)
        for block in blocks:
            ledger.block_order(
                instrument_id=block.instrument_id,
                instant=instant,
                reason=block.reason,
                detail=block.detail,
            )
        for rebalance in rebalances:
            for sizing in ledger.create_orders(rebalance):
                if sizing.dropped:
                    # a below-minimum order is a rejection record only (the fixture's shape); an
                    # order with no executable price is a dated ``order_blocked`` event, so an
                    # outage or a zero-volume hour is visible in the sequence ([G p.14], PD24)
                    if sizing.dropped_because == "no_executable_price":
                        read = world.executable_read(sizing.instrument_id, instant)
                        ledger.block_order(
                            instrument_id=sizing.instrument_id,
                            instant=instant,
                            reason=read.reason or MissingReason.NO_TRADE,
                            detail=read.detail,
                        )
                    continue
                ledger.execute_order(
                    sizing=sizing,
                    cost_multiplier=rebalance.cost_multiplier,
                    note=note or "scheduled rebalance",
                )
        if not settlement_first:
            for instrument_id in settlements:
                ledger.settle_funding(instrument_id=instrument_id, instant=instant)
        if settlement_first and declared_mark:
            ledger.mark(instant=instant, note=note)
    state = ledger.state
    final_marks = ledger._marks(program.end_time_utc)
    return LedgerRun(
        program_id=program.program_id,
        convention=program.convention,
        events=ledger.events,
        rejections=ledger.rejections,
        final_positions=state.positions_only,
        final_entries=state.entries_only,
        final_wallet=state.wallet,
        final_equity=state.equity(final_marks),
        unrealized_pnl=state.unrealized(final_marks),
        realized_pnl_cum=state.realized_pnl_cum,
        fees_cum=state.fees_cum,
        funding_charged_cum=state.funding_charged_cum,
        traded_notional_cum=state.traded_notional_cum,
        total_fees=state.fees_cum,
        total_funding_charged=state.funding_charged_cum,
        total_traded_notional=state.traded_notional_cum,
        spec_sha256=parameters.spec_sha256,
        parameters=parameters,
    )


def _execute_declared_fill(ledger: ReferenceLedger, fill: Any) -> None:
    """Execute (or block) one declared fixed-quantity fill from the program."""
    if fill.blocked_reason is not None:
        ledger.block_order(
            instrument_id=fill.instrument_id,
            instant=fill.instant_utc,
            reason=fill.blocked_reason,
            detail=fill.note
            or f"the declared order of {fill.quantity} is blocked ({fill.blocked_reason.value})",
        )
        return
    world = ledger._account.world
    read = world.executable_read(fill.instrument_id, fill.instant_utc)
    if read.price is None:
        ledger.block_order(
            instrument_id=fill.instrument_id,
            instant=fill.instant_utc,
            reason=read.reason or MissingReason.NO_TRADE,
            detail=f"{read.detail}; the declared fill does not execute",
        )
        return
    ledger.apply_fill(
        instrument_id=fill.instrument_id,
        instant=fill.instant_utc,
        quantity=fill.quantity,
        cost_multiplier=ledger._account.program.cost_multiplier,
        rounding_applied=False,
        note=fill.note,
    )
    ledger.record_declared_fill(fill.instrument_id, fill.instant_utc, fill.quantity)


def _due_settlements(
    *,
    program: Program,
    world: MarketWorld,
    ledger: ReferenceLedger,
    instant: datetime,
) -> tuple[str, ...]:
    """The instruments whose funding is due at ``instant`` (declared instants only)."""
    if not any(floor_to_hour(declared) == instant for declared in program.funding_instants):
        return ()
    candidates = set(ledger.state.positions)
    candidates.update(
        fill.instrument_id for fill in program.fills if floor_to_hour(fill.instant_utc) == instant
    )
    for rebalance in program.rebalances:
        if floor_to_hour(rebalance.fill_time_utc) == instant:
            candidates.update(rebalance.target_weights)
    due: list[str] = []
    for instrument_id in sorted(candidates):
        if world.funding_event_at(instrument_id, instant) is not None:
            due.append(instrument_id)
        elif world.funding_due_at(instrument_id, instant):
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=format_instant(instant),
                reason=MissingReason.LATE_PUBLICATION,
                detail=(
                    "the declared settlement instant is on the instrument's realized schedule but "
                    "no row exists at the hour"
                ),
            )
    return tuple(due)
