"""The fast engine: the same [G p.17] ledger semantics, held as NumPy float64 arrays.

An *independent* implementation. [G p.19]: "Run the fixed baselines on identical bars and fills in a
slow event reference and the fast engine. Under identical assumptions, position changes, funding and
fees should reconcile exactly apart from declared rounding." This module must not import, call or
share state with :mod:`aiquant.crypto.ledger.reference` — not even its sizing, rounding or cost
arithmetic, so a rounding or cost bug cannot hide in shared code and pass parity. The shared modules
are exactly the typed inputs (``inputs``), the output checks (``identity``, ``parity``) and the
data rule (``funding``); the AST/import scan test asserts it.

Shape of the computation (the 0A ``vector_engine`` precedent): the event instants are sequential by
nature, so a thin time loop remains, but every step inside it is a handful of array operations over
the instrument axis — one mark vector, one position vector, one order vector per rebalance, one
funding vector per settlement — with ``np.where`` masks instead of branches. Order sizing (desired
quantity, participation cap, lot rounding toward zero, minimum notional after rounding) is computed
for a whole rebalance at once.

The engine's own identity residual is checked at every event against the declared tolerance
([G p.19]'s $0.01 small-fixture value or the PD13 v2 per-event bound) and raises on a breach; the
published float events are the ones the parity check compares with the reference's exact ones.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from types import MappingProxyType

import numpy as np
from numpy.typing import NDArray

from aiquant.crypto.ledger import identity as identity_check
from aiquant.crypto.ledger.errors import ProgramError
from aiquant.crypto.ledger.inputs import (
    LedgerConvention,
    LedgerParameters,
    MarketWorld,
    OrderKind,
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
    "FastEvent",
    "FastLedgerRun",
    "FastRebalanceOrders",
    "run_program_fast",
]

F64 = NDArray[np.float64]
Bool = NDArray[np.bool_]


@dataclass(frozen=True)
class FastEvent:
    """One float64 event row: the fast engine's own record, field-for-field with the reference's."""

    index: int
    time_utc: datetime
    hour: int
    kind: str
    instrument_id: str | None
    positions: Mapping[str, float]
    entries: Mapping[str, float]
    marks: Mapping[str, float]
    wallet: float
    equity: float
    unrealized_pnl: float
    realized_pnl_cum: float
    fees_cum: float
    funding_charged_cum: float
    traded_notional_cum: float
    price_pnl_since_prev: float
    d_equity: float
    d_unrealized: float
    d_realized: float
    fees_since_prev: float
    funding_since_prev: float
    residual: float
    rounding_applied: bool
    extra: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))

    def parity_fields(self) -> Mapping[str, Fraction]:
        """The compared quantities as exact fractions of the float64 values (PD13 v2).

        The conversion is exact: ``Fraction(x)`` is the binary value of ``x``, so a residual is a
        statement about the two implementations, never about a rounded display.
        """
        return MappingProxyType(
            {
                "wallet": Fraction(self.wallet),
                "equity": Fraction(self.equity),
                "unrealized_pnl": Fraction(self.unrealized_pnl),
                "realized_pnl_cum": Fraction(self.realized_pnl_cum),
                "fees_cum": Fraction(self.fees_cum),
                "funding_charged_cum": Fraction(self.funding_charged_cum),
                "traded_notional_cum": Fraction(self.traded_notional_cum),
                "price_pnl_since_prev": Fraction(self.price_pnl_since_prev),
                "residual": Fraction(self.residual),
            }
        )

    @property
    def measured(self) -> Mapping[str, object]:
        """The class-(i) measurement published on a settlement event (empty elsewhere)."""
        measured = self.extra.get("measured")
        if isinstance(measured, Mapping):
            return {str(key): value for key, value in measured.items()}
        return MappingProxyType({})


@dataclass(frozen=True)
class FastLedgerRun:
    """The fast engine's result: the float event sequence and its final state."""

    program_id: str
    convention: LedgerConvention
    events: tuple[FastEvent, ...]
    rejections: tuple[RunRejection, ...]
    final_positions: Mapping[str, float]
    final_wallet: float
    final_equity: float
    realized_pnl_cum: float
    fees_cum: float
    funding_charged_cum: float
    traded_notional_cum: float
    max_abs_residual: float
    spec_sha256: str


@dataclass(frozen=True)
class FastRebalanceOrders:
    """The vectorised sizing result of one rebalance (one row per target instrument)."""

    instruments: tuple[str, ...]
    dq_after_lot_rounding: F64
    dropped: Bool
    filled_notional: F64
    reference_price: F64
    equity_at_fill_instant: float
    lot_step: F64
    min_notional: F64
    cap_notional: F64
    capped: Bool
    rounding_applied: Bool


def _truncate_to_lot(quantity: F64, lot_step: F64) -> F64:
    """Round toward zero to the lot step ([G p.17], PD9): ``trunc(q/L).L``, vectorised."""
    with np.errstate(invalid="ignore", divide="ignore"):
        steps = np.trunc(quantity / lot_step)
    return np.asarray(steps * lot_step, dtype=np.float64)


def _vectorised_sizing(
    *,
    instruments: Sequence[str],
    target_weights: Mapping[str, Fraction],
    equity: float,
    prices: Mapping[str, float],
    positions: Mapping[str, float],
    lot_steps: Mapping[str, float],
    min_notionals: Mapping[str, float],
    cap_notionals: Mapping[str, float],
    tradable: Mapping[str, bool],
) -> FastRebalanceOrders:
    """Size a whole rebalance with array operations (PD9/PD24/PD27; R-4/D99).

    ``desired dq = (w.E - q_now.P)/P`` with the PD20 fill-bar open; the participation cap bounds the
    order's notional; the lot rounding is toward zero; the minimum test comes after the rounding. An
    untradable instrument (no executable price) has a zero quantity, a zero notional and is dropped.
    """
    names = tuple(instruments)
    weights = np.array([float(target_weights[name]) for name in names], dtype=np.float64)
    price = np.array([prices.get(name, 0.0) for name in names], dtype=np.float64)
    held = np.array([positions.get(name, 0.0) for name in names], dtype=np.float64)
    lot = np.array([lot_steps[name] for name in names], dtype=np.float64)
    minimum = np.array([min_notionals[name] for name in names], dtype=np.float64)
    cap = np.array([cap_notionals[name] for name in names], dtype=np.float64)
    usable = np.array([tradable.get(name, False) for name in names], dtype=np.bool_)
    safe_price = np.where(price > 0.0, price, 1.0)
    desired = weights * equity
    dq_raw = np.where(usable, desired / safe_price - held, 0.0)
    over_cap = usable & (np.abs(dq_raw) * safe_price > cap)
    dq_capped = np.where(over_cap, np.sign(dq_raw) * (cap / safe_price), dq_raw)
    dq_lot = np.where(usable, _truncate_to_lot(dq_capped, lot), 0.0)
    rounded_notional = np.abs(dq_lot) * price
    dropped = (~usable) | (rounded_notional < minimum)
    filled = np.where(dropped, 0.0, rounded_notional)
    return FastRebalanceOrders(
        instruments=names,
        dq_after_lot_rounding=dq_lot,
        dropped=dropped,
        filled_notional=filled,
        reference_price=price,
        equity_at_fill_instant=equity,
        lot_step=lot,
        min_notional=minimum,
        cap_notional=cap,
        capped=over_cap,
        rounding_applied=usable & ~dropped,
    )


class FastLedger:
    """The event loop of the fast engine; all state is stored in float64 arrays."""

    def __init__(
        self,
        *,
        world: MarketWorld,
        program: Program,
        parameters: LedgerParameters,
        tolerance_abs: float | None = None,
    ) -> None:
        self._world = world
        self._program = program
        self._parameters = parameters
        self._mark_names = frozenset(world.mark_series_ids())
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
        self._names = tuple(
            sorted(
                {
                    *world.instrument_ids(),
                    *(fill.instrument_id for fill in program.fills),
                    *(block.instrument_id for block in program.blocked),
                    *(name for reb in program.rebalances for name in reb.target_weights),
                    *program.initial_positions,
                }
            )
        )
        size = len(self._names)
        self._position = np.zeros(size, dtype=np.float64)
        self._entry = np.zeros(size, dtype=np.float64)
        self._entry_set = np.zeros(size, dtype=np.bool_)
        for instrument_id, quantity in program.initial_positions.items():
            if quantity == 0:
                continue
            index = self._names.index(instrument_id)
            self._position[index] = float(quantity)
            entry = program.initial_entries.get(instrument_id)
            if entry is None:
                raise ProgramError(
                    f"{program.program_id}: the opening position in {instrument_id} has no entry "
                    "price (the R-2 declared opening state)"
                )
            self._entry[index] = float(entry)
            self._entry_set[index] = True
        self._wallet = float(program.starting_wallet)
        self._realized_cum = 0.0
        self._fees_cum = 0.0
        self._funding_cum = 0.0
        self._traded_cum = 0.0
        self._events: list[FastEvent] = []
        self._rejections: list[RunRejection] = []
        self._previous_equity: float | None = None
        self._previous_unrealized = 0.0
        self._previous_marks = np.zeros(size, dtype=np.float64)
        self._pending_mark: datetime | None = None
        self._d_realized = 0.0
        self._d_fees = 0.0
        self._d_funding = 0.0
        self._max_abs_residual = 0.0
        self._tolerance_abs = (
            float(tolerance_abs)
            if tolerance_abs is not None
            else float(parameters.small_fixture_cash_abs_usd)
        )
        if not np.isfinite(self._tolerance_abs) or self._tolerance_abs <= 0:
            raise ProgramError("the identity tolerance must be finite and positive")

    # -- marks -------------------------------------------------------------------------------
    def _mark_vector(self, instant: datetime) -> F64:
        """The world-wide mark vector (a spot series is marked at its last completed close)."""
        out = np.zeros(len(self._names), dtype=np.float64)
        for index, name in enumerate(self._names):
            term = self._world.instrument(name)
            if term.is_spot:
                bar = self._world.last_completed_bar(name, instant)
                if bar is None:
                    covering = self._world.bar_opening_at(name, instant)
                    if covering is None:
                        raise ProgramError(
                            f"{name}: no completed trade bar marks the spot leg at "
                            f"{format_instant(instant)}"
                        )
                    out[index] = float(covering.open)
                    continue
                out[index] = float(bar.close)
            else:
                out[index] = float(self._world.mark_in_force(name, instant))
        return out

    def _unrealized(self, marks: F64) -> float:
        """``sum q.(mark - entry)`` as one vector operation."""
        active = self._position != 0.0
        return float(np.sum(np.where(active, self._position * (marks - self._entry), 0.0)))

    def _equity(self, marks: F64) -> float:
        """The account equity (perpetual wallet convention, or the spot convention)."""
        if self._convention is LedgerConvention.SPOT:
            return self._wallet + float(np.sum(self._position * marks))
        return self._wallet + self._unrealized(marks)

    @property
    def _convention(self) -> LedgerConvention:
        return self._program.convention

    # -- the row -----------------------------------------------------------------------------
    def _record(
        self,
        *,
        instant: datetime,
        kind: str,
        instrument_id: str | None,
        marks: F64,
        rounding_applied: bool,
        extra: Mapping[str, object] | None = None,
    ) -> FastEvent:
        """Append one float event row, checking the identity at every event ([G p.17, p.19])."""
        equity = self._equity(marks)
        unrealized = self._unrealized(marks)
        last_equity = self._previous_equity
        first = last_equity is None
        previous_equity = equity if last_equity is None else last_equity
        d_realized = 0.0 if first else self._d_realized
        d_unrealized = 0.0 if first else unrealized - self._previous_unrealized
        fees_since = 0.0 if first else self._d_fees
        funding_since = 0.0 if first else self._d_funding
        residual = identity_check.check_ledger_identity_float(
            index=len(self._events),
            context=f"{self._program.program_id}:{kind}",
            equity=equity,
            previous_equity=previous_equity,
            d_realized=d_realized,
            d_unrealized=d_unrealized,
            fees_since_prev=fees_since,
            funding_since_prev=funding_since,
            tolerance=self._tolerance_abs,
        )
        self._max_abs_residual = max(self._max_abs_residual, abs(residual))
        # [G p.20]'s price P&L: realized plus the change in unrealized (the equity change before
        # fees and funding), computed from this engine's own arrays.
        price_pnl = d_realized + d_unrealized
        event = FastEvent(
            index=len(self._events),
            time_utc=instant,
            hour=self._world.hour_of(instant),
            kind=kind,
            instrument_id=instrument_id,
            positions=MappingProxyType(
                {
                    name: float(self._position[i])
                    for i, name in enumerate(self._names)
                    if self._position[i] != 0.0
                }
            ),
            entries=MappingProxyType(
                {
                    name: float(self._entry[i])
                    for i, name in enumerate(self._names)
                    if self._entry_set[i] and self._position[i] != 0.0
                }
            ),
            marks=MappingProxyType(
                {
                    name: float(marks[i])
                    for i, name in enumerate(self._names)
                    if name in self._mark_names
                }
            ),
            wallet=self._wallet,
            equity=equity,
            unrealized_pnl=unrealized,
            realized_pnl_cum=self._realized_cum,
            fees_cum=self._fees_cum,
            funding_charged_cum=self._funding_cum,
            traded_notional_cum=self._traded_cum,
            price_pnl_since_prev=price_pnl,
            d_equity=equity - previous_equity,
            d_unrealized=d_unrealized,
            d_realized=d_realized,
            fees_since_prev=fees_since,
            funding_since_prev=funding_since,
            residual=residual,
            rounding_applied=rounding_applied,
            extra=MappingProxyType(dict(extra or {})),
        )
        self._events.append(event)
        self._previous_equity = equity
        self._previous_unrealized = unrealized
        self._previous_marks = marks
        self._pending_mark = instant
        self._d_realized = 0.0
        self._d_fees = 0.0
        self._d_funding = 0.0
        return event

    # -- steps -------------------------------------------------------------------------------
    def mark(self, *, instant: datetime, note: str = "") -> FastEvent:
        """Mark equity at ``instant``."""
        marks = self._mark_vector(instant)
        return self._record(
            instant=instant,
            kind="spot_mark" if self._convention is LedgerConvention.SPOT else "mark",
            instrument_id=self._spot_marker,
            marks=marks,
            rounding_applied=False,
            extra={"note": note, "mark_hour": self._world.hour_of(instant)},
        )

    def settle_funding(self, *, instrument_id: str, instant: datetime) -> FastEvent:
        """Settle every funding row due at ``instant`` — one array operation per settlement."""
        row = self._world.funding_event_at(instrument_id, instant)
        if row is None:
            raise ProgramError(
                f"{instrument_id}: no realized settlement exists at {format_instant(instant)} "
                "(late_publication)"
            )
        settlement = row.settlement_time_utc
        event_time = row.calc_time_utc
        marks = self._mark_vector(event_time)
        convention = self._program.settlement_mark_convention
        if convention.value == "venue_open_at_floored_hour":
            mark_price = float(self._world.mark_open_at(instrument_id, settlement))
        else:
            bar = self._world.last_completed_mark_bar(instrument_id, settlement)
            if bar is None:
                raise ProgramError(f"{instrument_id}: no completed mark bar before the settlement")
            mark_price = float(bar.mark_close)
        index = self._names.index(instrument_id)
        quantity = float(self._position[index])
        rate = float(row.rate_decimal)
        charged = quantity * mark_price * rate
        measured = self._measure_ordered(instrument_id, settlement, rate)
        self._wallet -= charged
        self._funding_cum += charged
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
                "funding_charged": charged,
                "q_at_settlement": quantity,
                "raw_calc_time_ms": row.raw_calc_time_ms,
                "ms_offset": row.ms_offset,
                "mark_hour": self._world.hour_of(settlement),
                "measured": measured,
                "note": "",
            },
        )

    def _measure_ordered(
        self, instrument_id: str, settlement: datetime, rate: float
    ) -> Mapping[str, float]:
        """Both class-(i) measurements, computed from the engine's own arrays."""
        index = self._names.index(instrument_id)
        before, after = self._quantities_around(instrument_id, settlement)
        marks = self._mark_vector(settlement)
        return MappingProxyType(
            {
                "q_before_own_orders": float(self._position[index]),
                "q_before_all": float(before),
                "q_after_all": float(after),
                "rate": rate,
                "settlement_mark": float(marks[index]),
            }
        )

    def _quantities_around(self, instrument_id: str, instant: datetime) -> tuple[float, float]:
        """The instrument's quantity before and after every declared action at ``instant``.

        The declared fills are summed as one vector operation over the fills of the instant.
        """
        index = self._names.index(instrument_id)
        before = float(self._position[index])
        after = before
        for fill in self._program.fills:
            if fill.instrument_id == instrument_id and floor_to_hour(
                fill.instant_utc
            ) == floor_to_hour(instant):
                after += float(fill.quantity)
        for rebalance in self._program.rebalances:
            if floor_to_hour(rebalance.fill_time_utc) != floor_to_hour(instant):
                continue
            if instrument_id not in rebalance.target_weights:
                continue
            orders = self.sizing_for(rebalance)
            position = tuple(orders.instruments).index(instrument_id)
            if not bool(orders.dropped[position]):
                after += float(orders.dq_after_lot_rounding[position])
        return before, after

    def sizing_for(self, rebalance: Rebalance) -> FastRebalanceOrders:
        """The vectorised sizing of one rebalance ([G p.17], PD9/PD24/PD27)."""
        names = tuple(sorted(rebalance.target_weights))
        prices: dict[str, float] = {}
        tradable: dict[str, bool] = {}
        for name in names:
            read = self._world.executable_read(name, rebalance.fill_time_utc)
            prices[name] = float(read.price) if read.price is not None else 0.0
            tradable[name] = read.price is not None
        marks = self._mark_vector(rebalance.fill_time_utc)
        equity = self._wallet + (
            float(np.sum(self._position * marks))
            if self._convention is LedgerConvention.SPOT
            else self._unrealized(marks)
        )
        positions = {name: float(self._position[i]) for i, name in enumerate(self._names)}
        lot_steps: dict[str, float] = {}
        min_notionals: dict[str, float] = {}
        cap_notionals: dict[str, float] = {}
        for name in names:
            term = self._world.instrument(name)
            lot_steps[name] = float(term.quantity_step())
            min_notionals[name] = float(term.min_notional)
            if term.is_spot:
                cap_notionals[name] = float("inf")
            else:
                median = self._world.median_hourly_quote_volume(
                    name, rebalance.decision_time_utc, self._parameters.participation_window_hours
                )
                cap_notionals[name] = float(self._parameters.participation_max * median)
        return _vectorised_sizing(
            instruments=names,
            target_weights=rebalance.target_weights,
            equity=equity,
            prices=prices,
            positions=positions,
            lot_steps=lot_steps,
            min_notionals=min_notionals,
            cap_notionals=cap_notionals,
            tradable=tradable,
        )

    def create_orders(self, rebalance: Rebalance) -> FastRebalanceOrders:
        """Size a rebalance and record its reason-coded refusals (never a silent skip)."""
        orders = self.sizing_for(rebalance)
        for position, name in enumerate(orders.instruments):
            read = self._world.executable_read(name, rebalance.fill_time_utc)
            if not bool(orders.capped[position]) and not bool(orders.dropped[position]):
                continue
            if not read.executable:
                # the reason-coded refusal is recorded when the driver emits the order_blocked
                # event, so it is not duplicated here
                continue
            if bool(orders.dropped[position]):
                self._rejections.append(
                    RunRejection(
                        instrument_id=name,
                        instant_utc=rebalance.fill_time_utc,
                        kind=OrderKind.MIN_NOTIONAL_AFTER_ROUNDING,
                        reason=None,
                        detail=(
                            f"the rounded order notional {float(orders.filled_notional[position])} "
                            f"is below the minimum {float(orders.min_notional[position])}: dropped "
                            "(PD9); the remainder is cancelled for this execution (PD24)"
                        ),
                    )
                )
        return orders

    def apply_fill_vectorised(
        self,
        *,
        trading: Sequence[str],
        quantities: F64,
        instant: datetime,
        cost_multiplier: int,
        rounding_applied: bool,
        note: str = "",
    ) -> list[FastEvent]:
        """Execute a whole fill vector and record one event per filled instrument."""
        if len(trading) != len(quantities):
            raise ProgramError("the fill vector and its instrument list disagree")
        marks_before = self._mark_vector(instant)
        # the fast engine's own fee arithmetic from the frozen rate: 5 + 2 + 3 bp per side (PD10)
        rate = float(self._parameters.cost_rate_per_side * cost_multiplier)
        # the fill price is the PDT-20 fill bar's open (the traded series), never the mark
        price_vector = np.zeros(len(self._names), dtype=np.float64)
        vectors = np.zeros(len(self._names), dtype=np.float64)
        for name, quantity in zip(trading, quantities, strict=True):
            position = self._names.index(name)
            read = self._world.executable_read(name, instant)
            if read.price is None:
                raise ProgramError(
                    f"{name} at {format_instant(instant)}: no executable price for a fill"
                )
            vectors[position] = float(quantity)
            price_vector[position] = float(read.price)
        quantities = vectors
        notional_vector = np.abs(quantities) * price_vector
        cost_vector = notional_vector * rate
        active = quantities != 0.0
        old_position = self._position.copy()
        old_entry = self._entry.copy()
        new_position = old_position + quantities
        # The three [G p.17] cost-basis cases, all vectorised (the venue convention: the pb4
        # class-(iii) fixture encodes the same rule):
        #   ADD    (fill sign = current sign, or opening from flat): re-average the entry;
        #   REDUCE (fill sign opposite, |dq| < |q|): entry UNCHANGED, the closed lots realize
        #          (price - entry) x sign(q) x |dq| into the wallet;
        #   FLIP   (|dq| > |q|): the old book closes at the same rule and the excess opens at price.
        opening = old_position == 0.0
        add = opening | (np.sign(old_position) * np.sign(quantities) > 0.0)
        weight = np.abs(old_position) + np.abs(quantities)
        with np.errstate(invalid="ignore", divide="ignore"):
            blended = np.asarray(
                np.where(
                    weight > 0.0,
                    (np.abs(old_position) * old_entry + np.abs(quantities) * price_vector) / weight,
                    price_vector,
                ),
                dtype=np.float64,
            )
        closed = np.minimum(np.abs(quantities), np.abs(old_position))
        realized_vector = np.asarray(
            np.where(
                active & ~add,
                (price_vector - old_entry) * np.sign(old_position) * closed,
                0.0,
            ),
            dtype=np.float64,
        )
        flip = active & ~add & (np.abs(quantities) > np.abs(old_position))
        entry_vector = np.asarray(
            np.where(add & active, blended, np.where(flip, price_vector, old_entry)),
            dtype=np.float64,
        )
        entry_set_vector = np.asarray(new_position != 0.0, dtype=np.bool_)
        if self._convention is LedgerConvention.SPOT:
            wallet_delta = -float(
                np.sum(np.where(active, quantities * price_vector, 0.0), dtype=np.float64)
            ) - float(np.sum(np.where(active, cost_vector, 0.0), dtype=np.float64))
        else:
            wallet_delta = float(np.sum(realized_vector, dtype=np.float64)) - float(
                np.sum(np.where(active, cost_vector, 0.0), dtype=np.float64)
            )
        self._position = new_position
        self._entry = entry_vector
        self._entry_set = entry_set_vector
        self._wallet += wallet_delta
        realized_total = float(np.sum(np.where(active, realized_vector, 0.0), dtype=np.float64))
        fee_total = float(np.sum(np.where(active, cost_vector, 0.0), dtype=np.float64))
        self._realized_cum += realized_total
        self._fees_cum += fee_total
        self._traded_cum += float(np.sum(np.where(active, notional_vector, 0.0), dtype=np.float64))
        self._d_realized += realized_total
        self._d_fees += fee_total
        events: list[FastEvent] = []
        for position, instrument_id in enumerate(self._names):
            if not bool(active[position]):
                continue
            events.append(
                self._record(
                    instant=instant,
                    kind="spot_fill" if self._convention is LedgerConvention.SPOT else "fill",
                    instrument_id=instrument_id,
                    marks=marks_before,
                    rounding_applied=rounding_applied,
                    extra={
                        "qty": float(quantities[position]),
                        "fill_price": float(price_vector[position]),
                        "filled_notional": float(notional_vector[position]),
                        "fee": float(cost_vector[position]),
                        "realized_delta": float(realized_vector[position]),
                        "mark_hour": self._world.hour_of(instant),
                        "note": note,
                    },
                )
            )
        return events

    def block_order(
        self,
        *,
        instrument_id: str,
        instant: datetime,
        reason: MissingReason,
        detail: str,
        kind: OrderKind | None = None,
    ) -> FastEvent:
        """Record a refused execution: nothing changes but the row ([G p.14], PD24)."""
        marks = self._mark_vector(instant)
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
                "mark_hour": self._world.hour_of(instant),
            },
        )

    # -- results -----------------------------------------------------------------------------
    def run(self) -> FastLedgerRun:
        """Drive the whole program (the driver owns the same event order as the reference)."""
        program = self._program
        settlement_first = (
            program.within_timestamp_ordering is WithinTimestampOrdering.SETTLE_THEN_TRADE
        )
        for instant in program.instants():
            settlements = self._due_settlements(instant)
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
                    self.settle_funding(instrument_id=instrument_id, instant=instant)
            elif declared_mark:
                self.mark(instant=instant, note="")
            for fill in fills:
                if fill.blocked_reason is not None:
                    self.block_order(
                        instrument_id=fill.instrument_id,
                        instant=instant,
                        reason=fill.blocked_reason,
                        detail=fill.note
                        or f"the declared order of {fill.quantity} is blocked "
                        f"({fill.blocked_reason.value})",
                    )
                    continue
                read = self._world.executable_read(fill.instrument_id, fill.instant_utc)
                if not read.executable:
                    self.block_order(
                        instrument_id=fill.instrument_id,
                        instant=instant,
                        reason=read.reason or MissingReason.NO_TRADE,
                        detail=f"{read.detail}; the declared fill does not execute",
                    )
                    continue
                self.apply_fill_vectorised(
                    trading=(fill.instrument_id,),
                    quantities=np.array([float(fill.quantity)], dtype=np.float64),
                    instant=fill.instant_utc,
                    cost_multiplier=program.cost_multiplier,
                    rounding_applied=False,
                    note=fill.note,
                )
            for block in blocks:
                self.block_order(
                    instrument_id=block.instrument_id,
                    instant=instant,
                    reason=block.reason,
                    detail=block.detail,
                )
            for rebalance in rebalances:
                orders = self.create_orders(rebalance)
                keep = ~orders.dropped & np.array(
                    [
                        self._world.executable_read(name, instant).executable
                        for name in orders.instruments
                    ],
                    dtype=np.bool_,
                )
                for name, flag in zip(orders.instruments, keep, strict=True):
                    if not flag:
                        read = self._world.executable_read(name, instant)
                        if not read.executable:
                            # a dated order_blocked row, matching the slow reference's record
                            self.block_order(
                                instrument_id=name,
                                instant=instant,
                                reason=read.reason or MissingReason.NO_TRADE,
                                detail=read.detail,
                            )
                        continue
                    position = orders.instruments.index(name)
                    # one array update per fill: an event row is path dependent, so each fill's
                    # row must publish the state after that fill and no later one
                    self.apply_fill_vectorised(
                        trading=(name,),
                        quantities=np.array(
                            [float(orders.dq_after_lot_rounding[position])], dtype=np.float64
                        ),
                        instant=instant,
                        cost_multiplier=rebalance.cost_multiplier,
                        rounding_applied=True,
                        note="scheduled rebalance",
                    )
            if not settlement_first:
                for instrument_id in settlements:
                    self.settle_funding(instrument_id=instrument_id, instant=instant)
            if settlement_first and declared_mark:
                self.mark(instant=instant, note="")
        final_marks = self._mark_vector(program.end_time_utc)
        return FastLedgerRun(
            program_id=program.program_id,
            convention=self._convention,
            events=tuple(self._events),
            rejections=tuple(self._rejections),
            final_positions=MappingProxyType(
                {
                    name: float(self._position[i])
                    for i, name in enumerate(self._names)
                    if self._position[i] != 0.0
                }
            ),
            final_wallet=self._wallet,
            final_equity=self._equity(final_marks),
            realized_pnl_cum=self._realized_cum,
            fees_cum=self._fees_cum,
            funding_charged_cum=self._funding_cum,
            traded_notional_cum=self._traded_cum,
            max_abs_residual=self._max_abs_residual,
            spec_sha256=self._parameters.spec_sha256,
        )

    def _due_settlements(self, instant: datetime) -> tuple[str, ...]:
        """The instruments whose funding is due at ``instant`` (declared instants only)."""
        program = self._program
        if not any(floor_to_hour(declared) == instant for declared in program.funding_instants):
            return ()
        candidates = {name for i, name in enumerate(self._names) if self._position[i] != 0.0}
        candidates.update(
            fill.instrument_id
            for fill in program.fills
            if floor_to_hour(fill.instant_utc) == instant
        )
        for rebalance in program.rebalances:
            if floor_to_hour(rebalance.fill_time_utc) == instant:
                candidates.update(rebalance.target_weights)
        due: list[str] = []
        for name in sorted(candidates):
            if self._world.funding_event_at(name, instant) is not None:
                due.append(name)
            elif self._world.funding_due_at(name, instant):
                raise ProgramError(
                    f"{name}: the declared settlement instant is on the schedule but no realized "
                    "row exists at the hour (late_publication)"
                )
        return tuple(due)


def run_program_fast(
    *,
    world: MarketWorld,
    program: Program,
    parameters: LedgerParameters,
    tolerance_abs: float | None = None,
) -> FastLedgerRun:
    """Run one declared program through the fast engine ([G p.19]'s second implementation).

    ``tolerance_abs`` is the identity tolerance of the float engine; the default is the
    spec-derived ``tolerance.small_fixture_cash_abs_usd`` ([G p.19]'s $0.01), so a run never
    invents a looser tolerance than the frozen one.
    """
    return FastLedger(
        world=world, program=program, parameters=parameters, tolerance_abs=tolerance_abs
    ).run()


def final_positions_of(run: FastLedgerRun) -> Mapping[str, float]:
    """The final position vector of a fast run (a small helper for the parity report)."""
    return run.final_positions
