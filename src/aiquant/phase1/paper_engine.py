"""The paper replay: one ``Program`` per book per day, state carried explicitly.

Design: ``specs/paper_trading_design.md`` §4. This module holds the day-by-day ledger replay and
the six rule books; :mod:`aiquant.phase1.paper` turns the results into the committed record.

The engine is used as it is: ``aiquant.crypto.ledger.engine.run_program_fast``. The paper adapter
supplies only the engine's typed inputs (the real tape's bars, marks, funding and terms) and the
per-day rule decisions. The engine's own ``[G p.17]`` identity is checked at every event; the
maximum absolute residual and the maximum cross-segment continuity gap are published.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from types import MappingProxyType
from typing import Final

from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.carry import (
    CarryOpen,
    carry_close,
    carry_condition,
    carry_open,
)
from aiquant.crypto.baselines.daily import declared_carry_arms
from aiquant.crypto.baselines.trend import held_mark
from aiquant.crypto.baselines.venue_benchmark import lagged_membership
from aiquant.crypto.ledger.engine import FastLedgerRun, run_program_fast
from aiquant.crypto.ledger.errors import InputError, MissingObservationError
from aiquant.crypto.ledger.inputs import (
    Bar,
    FixedQuantityFill,
    FundingEvent,
    InstrumentTerms,
    LedgerConvention,
    LedgerParameters,
    MarkBar,
    MarketWorld,
    Program,
    Rebalance,
)
from aiquant.phase1.paper_tape import PaperTape, PaperWindow
from aiquant.storage.reasons import MissingReason

__all__ = [
    "BASELINE_ORDER",
    "CARRY_DENOMINATOR",
    "BookResult",
    "BookState",
    "DayRow",
    "PaperRunError",
    "TargetDecision",
    "render_decimal",
    "run_all_books",
    "run_carry",
    "run_series",
]

#: The record's book order: the four [G p.16] books, then the two [G p.15] comparators.
BASELINE_ORDER: Final = (
    "trend",
    "xsmom",
    "carry",
    "venue_benchmark",
    "btc_buy_and_hold",
    "cash",
)

#: The carry's committed-capital denominator (PD16 v2/D84: 0.5E spot + 0.65E collateral = 1.15E).
CARRY_DENOMINATOR: Final = Fraction(115, 100)

#: The books that pay the declared 1x cost model (the benchmark and the comparators do not).
_COSTED_BOOKS: Final = frozenset({"trend", "xsmom", "carry"})
#: The books whose daily target is a rebalance (the carry and the comparators are handled apart).
_REBALANCING_BOOKS: Final = ("trend", "xsmom", "venue_benchmark")

#: The funding hours the venue's USD-M perpetuals use (8-hour and 4-hour schedules).
_FUNDING_HOURS: Final = (0, 4, 8, 12, 16, 20)


class PaperRunError(ValueError):
    """The replay cannot proceed without inventing a value (a typed refusal)."""


# ------------------------------------------------------------------------------------- rendering
def render_decimal(value: Fraction | float | Decimal, digits: int = 12) -> str:
    """Render a value at ``digits`` significant decimal digits (D113(b)'s declared precision).

    The result is a plain decimal string (never scientific notation), so ``Fraction(text)`` is
    always a valid exact reading. Zero is ``"0"``. A :class:`Decimal` input is a working-precision
    aggregate (the cross-check's moments and the drawdown path), rendered at the same declaration.
    """
    if isinstance(value, Decimal):
        decimal = value
    else:
        fraction = value if isinstance(value, Fraction) else Fraction(value)
        if fraction == 0:
            return "0"
        with localcontext() as context:
            context.prec = 80
            decimal = Decimal(fraction.numerator) / Decimal(fraction.denominator)
    if decimal == 0:  # pragma: no cover - guarded by the zero branch for fractions
        return "0"
    with localcontext() as context:
        context.prec = 80
        exponent = decimal.adjusted() - (digits - 1)
        quantum = Decimal(1).scaleb(exponent)
        rounded = decimal.quantize(quantum, rounding=ROUND_HALF_EVEN)
        return format(rounded, "f")


def _quantized(value: Fraction | float, digits: int = 12) -> Fraction:
    return Fraction(render_decimal(value, digits))


# --------------------------------------------------------------------------------------- results
@dataclass(frozen=True)
class DayRow:
    """One book-day: the record's PNL series and its summary fields."""

    day: date
    equity_start_usd: Fraction
    equity_end_usd: Fraction
    net_return: Fraction
    gross_return: Fraction
    fees_usd: Fraction
    funding_usd: Fraction
    traded_notional_usd: Fraction
    turnover_ratio: Fraction
    gross_exposure: Fraction
    net_exposure: Fraction
    positions_count: int
    rebalanced: bool
    suspended_reason: str | None = None

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "day": self.day.isoformat(),
                "equity_start_usd": render_decimal(self.equity_start_usd),
                "equity_end_usd": render_decimal(self.equity_end_usd),
                "net_return": render_decimal(self.net_return),
                "gross_return": render_decimal(self.gross_return),
                "fees_usd": render_decimal(self.fees_usd),
                "funding_usd": render_decimal(self.funding_usd),
                "traded_notional_usd": render_decimal(self.traded_notional_usd),
                "turnover_ratio": render_decimal(self.turnover_ratio),
                "gross_exposure": render_decimal(self.gross_exposure),
                "net_exposure": render_decimal(self.net_exposure),
                "positions_count": self.positions_count,
                "rebalanced": self.rebalanced,
                "suspended_reason": self.suspended_reason,
            }
        )


@dataclass(frozen=True)
class BookResult:
    """One book's whole-window replay."""

    name: str
    label: str
    denominator_usd: Fraction
    start_state: str
    days: tuple[DayRow, ...]
    events: Mapping[str, int]
    max_abs_residual_usd: float
    max_reconciliation_gap_usd: float
    max_continuity_gap_usd: float
    funding_skipped: tuple[tuple[str, str, str], ...] = ()
    terminations: tuple[tuple[str, str, str], ...] = ()
    marks_fallback: tuple[tuple[str, str], ...] = ()
    detail_rows: tuple[Mapping[str, object], ...] = ()
    two_point_return: str | None = None


@dataclass
class BookState:
    """The account state carried between day segments."""

    wallet: Fraction
    positions: dict[str, Fraction] = field(default_factory=dict)
    entries: dict[str, Fraction] = field(default_factory=dict)


@dataclass(frozen=True)
class TargetDecision:
    """One day's rule decision: the target book, or a declared no-rebalance state."""

    targets: Mapping[str, Fraction] | None
    suspended_reason: str | None = None
    skipped: tuple[tuple[str, str], ...] = ()


# ----------------------------------------------------------------------------------- the world
class PaperMarketWorld(MarketWorld):
    """A ``MarketWorld`` whose PD27 medians are the PB5 loader's measured values.

    The engine recomputes the participation median from the world's hourly bars, but a day segment
    carries only the bars it executes; the paper adapter therefore injects the trailing 720-hour
    median the PB5 real-data loader already measured for that decision day. The override changes no
    engine rule: it supplies the same PD27 input the frozen driver used.
    """

    def __init__(
        self,
        *,
        medians: Mapping[str, Fraction],
        instruments: Mapping[str, InstrumentTerms],
        bars: Mapping[str, Sequence[Bar]],
        marks: Mapping[str, Sequence[MarkBar]],
        funding: Mapping[str, Sequence[FundingEvent]],
        epoch_start_utc: datetime,
    ) -> None:
        super().__init__(
            instruments=instruments,
            bars=bars,
            marks=marks,
            funding=funding,
            epoch_start_utc=epoch_start_utc,
        )
        self._paper_medians = dict(medians)

    def median_hourly_quote_volume(
        self, instrument_id: str, instant: datetime, window_hours: int
    ) -> Fraction:
        try:
            return self._paper_medians[instrument_id]
        except KeyError:
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=instant,
                reason=MissingReason.UNKNOWN,
                detail=(
                    "no PD27 trailing median hourly quote volume is sourced for this decision: "
                    "the order is refused, never filled uncapped ([G p.18], PD27)"
                ),
            ) from None


def _boundary(day: date) -> datetime:
    """The closing instant of ``day``: the last millisecond before the next UTC day."""
    return datetime.combine(day, time(23, 59, 59, 999_000), tzinfo=UTC)


def _fill_instant(day: date) -> datetime:
    return datetime.combine(day, time(1, 0), tzinfo=UTC)


def _decision_instant(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=UTC)


def _close_of(tape: PaperTape, instrument_id: str, day: date) -> tuple[Fraction, str]:
    """The valuation close of ``day`` and its provenance (``held_mark``'s class-8/9/10 rules)."""
    return held_mark(tape.inputs, instrument_id, day)


def _mark_bar(*, instrument_id: str, instant: datetime, value: Fraction) -> MarkBar:
    return MarkBar(
        instrument_id=instrument_id,
        open_time_utc=instant,
        close_time_utc=instant + timedelta(hours=1) - timedelta(milliseconds=1),
        mark_open=value,
        mark_close=value,
    )


def _fill_bar(tape: PaperTape, instrument_id: str, day: date) -> Bar | None:
    """The PD20 fill bar as the ledger's ``Bar`` (derived high/low/base volume; see the design)."""
    hourly = tape.fill_bar(instrument_id, day)
    if hourly is None:
        return None
    opened = hourly.open_time_utc
    closed = hourly.close_time_utc
    close = hourly.close_usd
    high = max(hourly.open_usd, close)
    low = min(hourly.open_usd, close)
    # the loader's HourlyBar carries no base volume: the capacity flag is derived from the venue's
    # own quote volume and close (positive iff the venue traded). The participation cap reads the
    # quote volume, which is the venue's own field.
    volume = hourly.quote_volume_usd / close if close > 0 else Fraction(0)
    return Bar(
        instrument_id=instrument_id,
        open_time_utc=opened,
        close_time_utc=closed,
        open=hourly.open_usd,
        high=high,
        low=low,
        close=close,
        volume=volume,
        quote_volume=hourly.quote_volume_usd,
    )


def _spot_valuation_bar(instrument_id: str, day: date, close: Fraction) -> Bar:
    """A spot leg's closing observation: a valuation bar at 22:00 whose close is the day's close."""
    opened = datetime.combine(day, time(22, 0), tzinfo=UTC)
    return Bar(
        instrument_id=instrument_id,
        open_time_utc=opened,
        close_time_utc=opened + timedelta(minutes=59, seconds=59, milliseconds=999),
        open=close,
        high=close,
        low=close,
        close=close,
        volume=Fraction(0),
        quote_volume=Fraction(0),
    )


def _segment_world(
    tape: PaperTape,
    *,
    day: date,
    instruments: Sequence[str],
    funding_hours: Sequence[int],
    medians: Mapping[str, Fraction],
    fallbacks: list[tuple[str, str]],
) -> PaperMarketWorld:
    """Build the day's world: the fill bar, the spot valuation bars and every needed mark.

    Mark precedence (declared): the venue mark tape's open at the instant where the tape carries
    it; otherwise the last observed daily close (a valuation read only). The daily boundary and
    the fill use the trade observation (the day's close and the fill bar's open), so the accounting
    basis matches the frozen baselines' daily return.
    """
    previous = day - timedelta(days=1)
    previous_boundary = _boundary(previous)
    day_boundary = _boundary(day)
    terms: dict[str, InstrumentTerms] = {}
    bars: dict[str, list[Bar]] = {}
    marks: dict[str, list[MarkBar]] = {}
    funding: dict[str, list[FundingEvent]] = {}
    for instrument_id in instruments:
        term = tape.ledger_terms.get(instrument_id)
        if term is None:
            raise PaperRunError(f"{instrument_id}: no ledger terms are sourced")
        terms[instrument_id] = term
        try:
            prev_close, prev_provenance = _close_of(tape, instrument_id, previous)
        except InputError as error:
            raise PaperRunError(
                f"{instrument_id}: no prior close values the segment start ({error})"
            ) from error
        if prev_provenance != "usable_daily_close":
            fallbacks.append((f"{instrument_id} {previous.isoformat()}", prev_provenance))
        try:
            day_close, day_provenance = _close_of(tape, instrument_id, day)
        except InputError as error:
            raise PaperRunError(
                f"{instrument_id}: no close values the segment end ({error})"
            ) from error
        if day_provenance != "usable_daily_close":
            fallbacks.append((f"{instrument_id} {day.isoformat()}", day_provenance))
        if term.is_spot:
            bars[instrument_id] = [
                _spot_valuation_bar(instrument_id, previous, prev_close),
                _spot_valuation_bar(instrument_id, day, day_close),
            ]
            fill = _fill_bar(tape, instrument_id, day)
            if fill is not None:
                bars[instrument_id].append(fill)
            # the spot leg never reads a mark (the engine values it from its completed trade bars)
        else:
            values: dict[datetime, Fraction] = {
                datetime.combine(previous, time(23, 0), tzinfo=UTC): prev_close
            }
            venue_open = tape.mark_bar(instrument_id, datetime.combine(day, time(0, 0), tzinfo=UTC))
            values[datetime.combine(day, time(0, 0), tzinfo=UTC)] = (
                venue_open.open_usd if venue_open is not None else prev_close
            )
            fill = _fill_bar(tape, instrument_id, day)
            values[_fill_instant(day)] = fill.open if fill is not None else prev_close
            for hour in funding_hours:
                instant = datetime.combine(day, time(hour, 0), tzinfo=UTC)
                venue = tape.mark_bar(instrument_id, instant)
                values.setdefault(
                    instant,
                    venue.open_usd if venue is not None else prev_close,
                )
            values[datetime.combine(day, time(23, 0), tzinfo=UTC)] = day_close
            marks[instrument_id] = [
                _mark_bar(instrument_id=instrument_id, instant=instant, value=value)
                for instant, value in sorted(values.items())
            ]
            if fill is not None:
                bars.setdefault(instrument_id, []).append(fill)
        segment_rows = tuple(
            row
            for row in tape.inputs.funding.get(instrument_id, ())
            if previous_boundary < row.calc_time_utc <= day_boundary
        )
        if segment_rows:
            funding[instrument_id] = [
                FundingEvent(
                    instrument_id=row.instrument_id,
                    calc_time_utc=row.calc_time_utc,
                    funding_interval_hours=row.interval_hours,
                    rate_decimal=row.rate_decimal,
                )
                for row in segment_rows
            ]
    return PaperMarketWorld(
        medians=medians,
        instruments=MappingProxyType(terms),
        bars=MappingProxyType({name: tuple(rows) for name, rows in bars.items()}),
        marks=MappingProxyType({name: tuple(rows) for name, rows in marks.items()}),
        funding=MappingProxyType({name: tuple(rows) for name, rows in funding.items()}),
        epoch_start_utc=datetime.combine(previous, time(23, 0), tzinfo=UTC),
    )


# ------------------------------------------------------------------------------ funding / skips
def _funding_hole(tape: PaperTape, instrument_id: str, instant: datetime) -> bool:
    """True iff the instrument's own schedule is due at ``instant`` but the row is absent."""
    rows = tape.inputs.funding.get(instrument_id, ())
    if not rows:
        return False
    first = rows[0].calc_time_utc
    interval = timedelta(hours=rows[0].interval_hours)
    last = rows[-1].calc_time_utc
    if instant < first or instant > last:
        return False
    if (instant - first) % interval != timedelta(0):
        return False
    return all(row.calc_time_utc != instant for row in rows)


def _funding_plan(
    tape: PaperTape, *, day: date, held: Sequence[str]
) -> tuple[tuple[int, ...], tuple[tuple[str, str, str], ...]]:
    """The day's declared funding hours and the settlements skipped because of a hole.

    A hole at an hour means the engine cannot settle *any* instrument at that instant without
    raising on the missing one; the whole hour is therefore not declared, and every due settlement
    at it (present or missing) is recorded as skipped with its reason. Missing is never zero.
    """
    hours: set[int] = set()
    for instrument_id in held:
        for row in tape.inputs.funding.get(instrument_id, ()):
            settlement = row.calc_time_utc
            if settlement.date() == day:
                hours.add(settlement.hour)
    skipped: list[tuple[str, str, str]] = []
    declared: list[int] = []
    for hour in sorted(hours):
        instant = datetime.combine(day, time(hour, 0), tzinfo=UTC)
        hole = any(_funding_hole(tape, instrument_id, instant) for instrument_id in held)
        if not hole:
            declared.append(hour)
            continue
        for instrument_id in held:
            rows = tape.inputs.funding.get(instrument_id, ())
            present = any(row.calc_time_utc == instant for row in rows)
            if present or _funding_hole(tape, instrument_id, instant):
                skipped.append((day.isoformat(), instrument_id, f"{hour:02d}:00 late_publication"))
    return tuple(declared), tuple(skipped)


# ----------------------------------------------------------------------------------- the replay
def _run_segment(
    *,
    name: str,
    tape: PaperTape,
    day: date,
    state: BookState,
    targets: Mapping[str, Fraction] | None,
    fills: Sequence[FixedQuantityFill],
    funding_instants: Sequence[datetime],
    cost_multiplier: int,
    parameters: LedgerParameters,
    fallbacks: list[tuple[str, str]],
) -> tuple[FastLedgerRun, Fraction, Fraction]:
    """Run one day's ``Program`` and return the run, the start equity and the decision equity."""
    instruments = sorted(
        set(state.positions) | set(targets or {}) | {fill.instrument_id for fill in fills}
    )
    if not instruments:
        # a cash account still needs one world instrument to mark against: BTC is the declared
        # reference instrument and holds no position
        instruments = ["binance_usdm:BTCUSDT"]
    held = sorted(set(state.positions) | {fill.instrument_id for fill in fills})
    funding_hours, _ = _funding_plan(tape, day=day, held=held)
    medians = {
        instrument_id: tape.medians[day][instrument_id]
        for instrument_id in instruments
        if day in tape.medians and instrument_id in tape.medians[day]
    }
    world = _segment_world(
        tape,
        day=day,
        instruments=instruments,
        funding_hours=funding_hours,
        medians=medians,
        fallbacks=fallbacks,
    )
    previous = day - timedelta(days=1)
    start = _boundary(previous)
    end = _boundary(day)
    rebalances: tuple[Rebalance, ...] = ()
    if targets:
        rebalances = (
            Rebalance(
                decision_time_utc=_decision_instant(day),
                fill_time_utc=_fill_instant(day),
                target_weights=MappingProxyType(dict(targets)),
                cost_multiplier=cost_multiplier,
                note=f"{name} scheduled rebalance",
            ),
        )
    program = Program(
        program_id=f"paper-{name}-{day.isoformat()}",
        start_time_utc=start,
        end_time_utc=end,
        starting_wallet=state.wallet,
        convention=LedgerConvention.PERPETUAL,
        fills=tuple(fills),
        rebalances=rebalances,
        funding_instants=tuple(funding_instants),
        final_mark_time_utc=end,
        initial_positions=MappingProxyType(
            {key: value for key, value in state.positions.items() if value != 0}
        ),
        initial_entries=MappingProxyType(
            {key: value for key, value in state.entries.items() if key in state.positions}
        ),
        cost_multiplier=cost_multiplier,
    )
    run = run_program_fast(world=world, program=program, parameters=parameters)
    start_equity = run.events[0].equity if run.events else state.wallet
    return run, Fraction(start_equity), Fraction(run.final_equity)


def _state_from_run(run: FastLedgerRun) -> BookState:
    last = run.events[-1]
    positions = {name: Fraction(value) for name, value in last.positions.items() if value != 0}
    entries = {name: Fraction(value) for name, value in last.entries.items() if name in positions}
    for name in positions:
        if name not in entries:
            raise PaperRunError(f"{name}: a carried position has no published entry price")
    return BookState(wallet=Fraction(run.final_wallet), positions=positions, entries=entries)


def _sum_delta(run: FastLedgerRun) -> tuple[Fraction, Fraction, Fraction, Fraction]:
    """``(net, gross, fees, funding)`` over the day's events (the start mark carries no delta)."""
    net = gross = fees = funding = Fraction(0)
    for event in run.events[1:]:
        net += Fraction(event.d_equity)
        gross += Fraction(event.price_pnl_since_prev)
        fees += Fraction(event.fees_since_prev)
        funding += Fraction(event.funding_since_prev)
    return net, gross, fees, funding


def _filled_notional(event: object) -> Fraction:
    """The ``filled_notional`` a fill event publishes (zero for a non-fill or a bad cell)."""
    extra = getattr(event, "extra", None)
    if not isinstance(extra, Mapping):
        return Fraction(0)
    value = extra.get("filled_notional", 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return Fraction(0)
    return Fraction(float(value))


def _jsonable(value: object) -> object:
    """A JSON-safe reading of an engine event ``extra`` cell (Fractions and maps included)."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, (Fraction, Decimal)):
        return render_decimal(value)
    if isinstance(value, float):
        return render_decimal(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=str)}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)


def _exposures(run: FastLedgerRun) -> tuple[Fraction, Fraction, int]:
    """``(gross, net, positions)`` at the closing event, as fractions of the closing equity."""
    last = run.events[-1]
    equity = Fraction(last.equity)
    if equity == 0:
        return Fraction(0), Fraction(0), len(last.positions)
    gross = sum(
        (
            abs(Fraction(qty)) * Fraction(last.marks[name])
            for name, qty in last.positions.items()
            if name in last.marks
        ),
        Fraction(0),
    )
    net = sum(
        (
            Fraction(qty) * Fraction(last.marks[name])
            for name, qty in last.positions.items()
            if name in last.marks
        ),
        Fraction(0),
    )
    return gross / equity, net / equity, len(last.positions)


def _event_counts(run: FastLedgerRun) -> dict[str, int]:
    counts: dict[str, int] = {
        "events": len(run.events),
        "fills": 0,
        "marks": 0,
        "funding_settlements": 0,
        "blocked_orders": 0,
        "min_notional_rejections": 0,
    }
    for event in run.events:
        if event.kind in ("fill", "spot_fill"):
            counts["fills"] += 1
        elif event.kind in ("mark", "spot_mark"):
            counts["marks"] += 1
        elif event.kind == "funding":
            counts["funding_settlements"] += 1
        elif event.kind == "order_blocked":
            counts["blocked_orders"] += 1
    counts["min_notional_rejections"] = sum(
        1 for rejection in run.rejections if rejection.kind.value == "min_notional_after_rounding"
    )
    return counts


def _termination_roll(
    tape: PaperTape, *, day: date, state: BookState, name: str
) -> tuple[BookState, list[tuple[str, str, str]]]:
    """Close positions the venue terminated at their last observed close (D52/D55, no cost)."""
    ended: list[tuple[str, str, str]] = []
    positions = dict(state.positions)
    entries = dict(state.entries)
    wallet = state.wallet
    for instrument_id in sorted(positions):
        quantity = positions[instrument_id]
        if quantity == 0:
            continue
        try:
            close, provenance = _close_of(tape, instrument_id, day)
        except InputError:
            continue
        if not provenance.startswith("terminated("):
            continue
        last_day = provenance[len("terminated(") : -1]
        entry = entries.get(instrument_id)
        if entry is None:
            raise PaperRunError(f"{instrument_id}: a terminated position has no entry price")
        term = tape.ledger_terms.get(instrument_id)
        if term is None:
            raise PaperRunError(f"{instrument_id}: a terminated position has no terms")
        if term.is_spot:
            wallet += quantity * close
        else:
            wallet += quantity * (close - entry)
        ended.append((day.isoformat(), instrument_id, last_day))
        del positions[instrument_id]
        del entries[instrument_id]
    return BookState(wallet=wallet, positions=positions, entries=entries), ended


def _zero_out(
    targets: Mapping[str, Fraction], held: Mapping[str, Fraction]
) -> Mapping[str, Fraction]:
    """Add an explicit zero target for every held name absent from the new book."""
    out = dict(targets)
    for instrument_id in held:
        out.setdefault(instrument_id, Fraction(0))
    return MappingProxyType(out)


def _filter_targets(
    tape: PaperTape, day: date, targets: Mapping[str, Fraction]
) -> tuple[Mapping[str, Fraction], tuple[tuple[str, str], ...]]:
    """Drop names with no sourced PD27 median (the order is refused, never filled uncapped)."""
    medians = tape.medians.get(day, {})
    kept: dict[str, Fraction] = {}
    skipped: list[tuple[str, str]] = []
    for instrument_id, weight in sorted(targets.items()):
        if instrument_id not in medians:
            skipped.append((instrument_id, "unknown: no PD27 trailing median is sourced"))
            continue
        kept[instrument_id] = weight
    return MappingProxyType(kept), tuple(skipped)


# ----------------------------------------------------------------------------------- the books
def _trend_decision(tape: PaperTape, day: date, held: Mapping[str, Fraction]) -> TargetDecision:
    precision = tape.inputs.parameters_or_raise.precision
    book = trend_module.trend_book(tape.inputs, day)
    weights = {
        instrument_id: precision.quantize(weight)
        for instrument_id, weight in book.final_weights.items()
    }
    if not weights:
        return TargetDecision(None, "the trend book is empty at this decision")
    targets, skipped = _filter_targets(tape, day, weights)
    # a name absent from today's book HOLDS (PD22's skips are not exits); only explicit zeros exit
    return TargetDecision(targets, skipped=skipped)


def _xsmom_decision(tape: PaperTape, day: date, held: Mapping[str, Fraction]) -> TargetDecision:
    precision = tape.inputs.parameters_or_raise.precision
    decision = xsmom_module.xsmom_decision(tape.inputs, day)
    if not decision.legs.available:
        return TargetDecision(
            None,
            decision.legs.suspension_reason or "the min-4 rule suspended the rebalance",
        )
    weights = {
        instrument_id: precision.quantize(weight)
        for instrument_id, weight in decision.legs.target_weights.items()
    }
    targets, skipped = _filter_targets(tape, day, _zero_out(weights, held))
    return TargetDecision(targets, skipped=skipped)


def _benchmark_decision(tape: PaperTape, day: date, held: Mapping[str, Fraction]) -> TargetDecision:
    membership = lagged_membership(tape.inputs, day)
    if not membership.ids:
        return TargetDecision(None, "the lagged membership is empty at this comparison day")
    weight = Fraction(1, len(membership.ids))
    weights = dict.fromkeys(membership.ids, weight)
    targets, skipped = _filter_targets(tape, day, _zero_out(weights, held))
    return TargetDecision(targets, skipped=skipped)


_DECISIONS: Final[
    Mapping[str, Callable[[PaperTape, date, Mapping[str, Fraction]], TargetDecision]]
] = MappingProxyType(
    {
        "trend": _trend_decision,
        "xsmom": _xsmom_decision,
        "venue_benchmark": _benchmark_decision,
    }
)


def run_series(
    *,
    name: str,
    label: str,
    tape: PaperTape,
    window: PaperWindow,
    parameters: LedgerParameters,
    decision: Callable[[PaperTape, date, Mapping[str, Fraction]], TargetDecision],
    denominator: Fraction,
    starting_equity: Fraction,
    cost_multiplier: int,
    start_state: str,
    charge_funding: bool = True,
) -> BookResult:
    """Replay one rebalancing book over the window, one ledger ``Program`` per day."""
    state = BookState(wallet=starting_equity)
    rows: list[DayRow] = []
    detail: list[Mapping[str, object]] = []
    totals = {
        "orders": 0,
        "events": 0,
        "fills": 0,
        "marks": 0,
        "funding_settlements": 0,
        "blocked_orders": 0,
        "min_notional_rejections": 0,
    }
    max_residual = 0.0
    max_gap = 0.0
    max_continuity = 0.0
    funding_skipped: list[tuple[str, str, str]] = []
    terminations: list[tuple[str, str, str]] = []
    fallbacks: list[tuple[str, str]] = []
    previous_equity: Fraction | None = None
    for day in window.decision_days:
        held = MappingProxyType(dict(state.positions))
        try:
            target = decision(tape, day, held)
        except InputError as error:
            raise PaperRunError(f"{name} {day}: the rule refuses: {error}") from error
        declared_hours, skipped_hours = _funding_plan(tape, day=day, held=sorted(held))
        funding_skipped.extend(skipped_hours)
        instants = (
            tuple(datetime.combine(day, time(hour, 0), tzinfo=UTC) for hour in declared_hours)
            if charge_funding
            else ()
        )
        run, start_equity, end_equity = _run_segment(
            name=name,
            tape=tape,
            day=day,
            state=state,
            targets=target.targets,
            fills=(),
            funding_instants=instants,
            cost_multiplier=cost_multiplier,
            parameters=parameters,
            fallbacks=fallbacks,
        )
        net, gross, fees, funding = _sum_delta(run)
        gap = net - (gross - fees - funding)
        max_gap = max(max_gap, abs(float(gap)))
        gross_exposure, net_exposure, positions_count = _exposures(run)
        fill_events = [event for event in run.events if event.kind in ("fill", "spot_fill")]
        traded = sum(
            (_filled_notional(event) for event in fill_events),
            Fraction(0),
        )
        if previous_equity is not None:
            max_continuity = max(max_continuity, abs(float(start_equity - previous_equity)))
        rows.append(
            DayRow(
                day=day,
                equity_start_usd=_quantized(start_equity),
                equity_end_usd=_quantized(end_equity),
                net_return=_quantized(net / denominator),
                gross_return=_quantized(gross / denominator),
                fees_usd=_quantized(fees),
                funding_usd=_quantized(funding),
                traded_notional_usd=_quantized(traded),
                turnover_ratio=_quantized(traded / start_equity) if start_equity else Fraction(0),
                gross_exposure=_quantized(gross_exposure),
                net_exposure=_quantized(net_exposure),
                positions_count=positions_count,
                rebalanced=bool(target.targets),
                suspended_reason=target.suspended_reason,
            )
        )
        detail.append(
            MappingProxyType(
                {
                    "kind": "day",
                    "book": name,
                    "day": day.isoformat(),
                    "targets": (
                        None
                        if target.targets is None
                        else {
                            key: render_decimal(value)
                            for key, value in sorted(target.targets.items())
                        }
                    ),
                    "skipped": [{"instrument_id": i, "reason": r} for i, r in target.skipped],
                    "funding_instants": [instant.isoformat() for instant in instants],
                    "funding_skipped": [
                        {"day": d, "instrument_id": i, "detail": r} for d, i, r in skipped_hours
                    ],
                }
            )
        )
        detail.extend(
            MappingProxyType(
                {
                    "kind": "event",
                    "book": name,
                    "day": day.isoformat(),
                    "index": event.index,
                    "time_utc": event.time_utc.isoformat(),
                    "event_kind": event.kind,
                    "instrument_id": event.instrument_id,
                    "positions": {k: render_decimal(v) for k, v in sorted(event.positions.items())},
                    "marks": {k: render_decimal(v) for k, v in sorted(event.marks.items())},
                    "equity_usd": render_decimal(event.equity),
                    "d_equity_usd": render_decimal(event.d_equity),
                    "fees_since_prev_usd": render_decimal(event.fees_since_prev),
                    "funding_since_prev_usd": render_decimal(event.funding_since_prev),
                    "residual_usd": render_decimal(event.residual),
                    "extra": _jsonable(dict(event.extra)),
                }
            )
            for event in run.events
        )
        counts = _event_counts(run)
        for key, value in counts.items():
            totals[key] += value
        if target.targets:
            totals["orders"] += 1
        max_residual = max(max_residual, run.max_abs_residual)
        state = _state_from_run(run)
        state, ended = _termination_roll(tape, day=day, state=state, name=name)
        terminations.extend(ended)
        for ended_day, instrument_id, last_day in ended:
            detail.append(
                MappingProxyType(
                    {
                        "kind": "termination",
                        "book": name,
                        "day": ended_day,
                        "instrument_id": instrument_id,
                        "last_observed_day": last_day,
                    }
                )
            )
        previous_equity = end_equity
    return BookResult(
        name=name,
        label=label,
        denominator_usd=denominator,
        start_state=start_state,
        days=tuple(rows),
        events=MappingProxyType(dict(totals)),
        max_abs_residual_usd=max_residual,
        max_reconciliation_gap_usd=max_gap,
        max_continuity_gap_usd=max_continuity,
        funding_skipped=tuple(funding_skipped),
        terminations=tuple(terminations),
        marks_fallback=tuple(sorted(set(fallbacks))),
        detail_rows=tuple(detail),
    )


# ------------------------------------------------------------------------------------------ carry
def _leg_executable(tape: PaperTape, instrument_id: str, day: date) -> bool:
    """True iff the leg's PD20 fill bar exists and the venue traded in that hour."""
    bar = tape.fill_bar(instrument_id, day)
    return bar is not None and bar.quote_volume_usd > 0


def _carry_decision(
    tape: PaperTape,
    *,
    day: date,
    open_states: dict[str, CarryOpen],
) -> tuple[list[FixedQuantityFill], list[FixedQuantityFill], list[Mapping[str, object]]]:
    """The day's carry decisions: matched spot/perp fills and the recorded decision rows."""
    spot_fills: list[FixedQuantityFill] = []
    perp_fills: list[FixedQuantityFill] = []
    rows: list[Mapping[str, object]] = []
    instant = _fill_instant(day)
    day_medians = tape.medians.get(day, {})
    for perp_id, spot_id in sorted(declared_carry_arms(tape.inputs).items()):
        condition = carry_condition(tape.inputs, perp_id, instant)
        state = open_states.get(perp_id)
        row: dict[str, object] = {
            "kind": "carry_decision",
            "book": "carry",
            "day": day.isoformat(),
            "instrument_id": perp_id,
            "spot_instrument_id": spot_id,
            "rate_sum": render_decimal(condition.rate_sum),
            "condition_met": condition.condition_met,
            "was_open": state is not None,
        }
        if condition.condition_met and state is None:
            if not _leg_executable(tape, perp_id, day) or not _leg_executable(tape, spot_id, day):
                row["action"] = "not_opened"
                row["reason"] = "no_trade: a leg has no executable PD20 fill bar"
            elif perp_id not in day_medians:
                row["action"] = "not_opened"
                row["reason"] = "unknown: no PD27 trailing median hourly quote volume is sourced"
            else:
                opened = carry_open(
                    tape.inputs,
                    instrument_id=perp_id,
                    spot_instrument_id=spot_id,
                    decision_day=day,
                    participation_medians=day_medians,
                )
                open_states[perp_id] = opened
                spot_fills.append(
                    FixedQuantityFill(
                        instrument_id=spot_id,
                        instant_utc=instant,
                        quantity=opened.spot_position,
                        note="carry entry: spot leg",
                    )
                )
                perp_fills.append(
                    FixedQuantityFill(
                        instrument_id=perp_id,
                        instant_utc=instant,
                        quantity=opened.perp_position,
                        note="carry entry: perpetual leg",
                    )
                )
                row["action"] = "opened"
                row["quantity"] = render_decimal(opened.matched_quantity)
                row["capped"] = opened.capped
        elif not condition.condition_met and state is not None:
            if not _leg_executable(tape, perp_id, day) or not _leg_executable(tape, spot_id, day):
                row["action"] = "not_closed"
                row["reason"] = (
                    "no_trade: a leg has no executable PD20 exit bar; the pair stays open"
                )
            elif perp_id not in day_medians:
                row["action"] = "not_closed"
                row["reason"] = (
                    "unknown: no PD27 trailing median hourly quote volume is sourced; the pair "
                    "stays open"
                )
            else:
                close = carry_close(
                    tape.inputs,
                    state,
                    exit_day=day,
                    participation_medians=day_medians,
                )
                quantity = close.closed_quantity
                spot_fills.append(
                    FixedQuantityFill(
                        instrument_id=spot_id,
                        instant_utc=instant,
                        quantity=-quantity,
                        note="carry exit: spot leg",
                    )
                )
                perp_fills.append(
                    FixedQuantityFill(
                        instrument_id=perp_id,
                        instant_utc=instant,
                        quantity=quantity,
                        note="carry exit: perpetual leg",
                    )
                )
                if close.residual_quantity != 0:
                    open_states[perp_id] = state.resized(close.residual_quantity)
                else:
                    del open_states[perp_id]
                row["action"] = "closed"
                row["quantity"] = render_decimal(quantity)
                row["residual_quantity"] = render_decimal(close.residual_quantity)
                row["capped"] = close.capped
        else:
            row["action"] = "none"
        rows.append(MappingProxyType(row))
    return spot_fills, perp_fills, rows


def run_carry(*, tape: PaperTape, window: PaperWindow, parameters: LedgerParameters) -> BookResult:
    """Replay the carry pair as two ledger accounts (spot + perpetual), summed."""
    starting = parameters.starting_equity_usd
    spot_wallet = starting * Fraction(1, 2)
    perp_wallet = starting * Fraction(13, 20)
    spot_state = BookState(wallet=spot_wallet)
    perp_state = BookState(wallet=perp_wallet)
    open_states: dict[str, CarryOpen] = {}
    rows: list[DayRow] = []
    detail: list[Mapping[str, object]] = []
    totals = {
        "orders": 0,
        "events": 0,
        "fills": 0,
        "marks": 0,
        "funding_settlements": 0,
        "blocked_orders": 0,
        "min_notional_rejections": 0,
    }
    max_residual = 0.0
    max_gap = 0.0
    max_continuity = 0.0
    funding_skipped: list[tuple[str, str, str]] = []
    terminations: list[tuple[str, str, str]] = []
    fallbacks: list[tuple[str, str]] = []
    previous_equity: Fraction | None = None
    denominator = starting * CARRY_DENOMINATOR
    for day in window.decision_days:
        spot_fills, perp_fills, decision_rows = _carry_decision(
            tape, day=day, open_states=open_states
        )
        detail.extend(decision_rows)
        held_perp = sorted(set(perp_state.positions) | {fill.instrument_id for fill in perp_fills})
        declared_hours, skipped_hours = _funding_plan(tape, day=day, held=held_perp)
        funding_skipped.extend(skipped_hours)
        instants = tuple(
            datetime.combine(day, time(hour, 0), tzinfo=UTC) for hour in declared_hours
        )
        spot_run, spot_start, spot_end = _run_segment(
            name="carry_spot",
            tape=tape,
            day=day,
            state=spot_state,
            targets=None,
            fills=spot_fills,
            funding_instants=(),
            cost_multiplier=1,
            parameters=parameters,
            fallbacks=fallbacks,
        )
        perp_run, perp_start, perp_end = _run_segment(
            name="carry_perp",
            tape=tape,
            day=day,
            state=perp_state,
            targets=None,
            fills=perp_fills,
            funding_instants=instants,
            cost_multiplier=1,
            parameters=parameters,
            fallbacks=fallbacks,
        )
        net_spot, gross_spot, fees_spot, _ = _sum_delta(spot_run)
        net_perp, gross_perp, fees_perp, funding_perp = _sum_delta(perp_run)
        net = net_spot + net_perp
        gross = gross_spot + gross_perp
        fees = fees_spot + fees_perp
        gap = net - (gross - fees - funding_perp)
        max_gap = max(max_gap, abs(float(gap)))
        start_equity = spot_start + perp_start
        end_equity = spot_end + perp_end
        if previous_equity is not None:
            max_continuity = max(max_continuity, abs(float(start_equity - previous_equity)))
        traded = sum(
            (
                _filled_notional(event)
                for run in (spot_run, perp_run)
                for event in run.events
                if event.kind in ("fill", "spot_fill")
            ),
            Fraction(0),
        )
        # the pair's closing exposure: both legs at their closing marks. The spot leg's close is
        # the daily close (the same observation its valuation bar carries); the perpetual leg's is
        # the closing mark the engine published.
        spot_last = spot_run.events[-1]
        perp_last = perp_run.events[-1]
        spot_marked = Fraction(0)
        for name, qty in spot_last.positions.items():
            close, _ = _close_of(tape, name, day)
            spot_marked += abs(Fraction(qty)) * close
        perp_gross = sum(
            (
                abs(Fraction(qty)) * Fraction(perp_last.marks[name])
                for name, qty in perp_last.positions.items()
                if name in perp_last.marks
            ),
            Fraction(0),
        )
        gross_exposure = (spot_marked + perp_gross) / end_equity if end_equity else Fraction(0)
        spot_net = Fraction(0)
        for name, qty in spot_last.positions.items():
            close, _ = _close_of(tape, name, day)
            spot_net += Fraction(qty) * close
        perp_net = sum(
            (
                Fraction(qty) * Fraction(perp_last.marks[name])
                for name, qty in perp_last.positions.items()
                if name in perp_last.marks
            ),
            Fraction(0),
        )
        net_exposure = (spot_net + perp_net) / end_equity if end_equity else Fraction(0)
        rows.append(
            DayRow(
                day=day,
                equity_start_usd=_quantized(start_equity),
                equity_end_usd=_quantized(end_equity),
                net_return=_quantized(net / denominator),
                gross_return=_quantized(gross / denominator),
                fees_usd=_quantized(fees),
                funding_usd=_quantized(funding_perp),
                traded_notional_usd=_quantized(traded),
                turnover_ratio=(_quantized(traded / start_equity) if start_equity else Fraction(0)),
                gross_exposure=_quantized(gross_exposure),
                net_exposure=_quantized(net_exposure),
                positions_count=(len(spot_last.positions) + len(perp_last.positions)),
                rebalanced=bool(spot_fills),
            )
        )
        for run in (spot_run, perp_run):
            detail.extend(
                MappingProxyType(
                    {
                        "kind": "event",
                        "book": "carry",
                        "leg": "spot" if run is spot_run else "perp",
                        "day": day.isoformat(),
                        "index": event.index,
                        "time_utc": event.time_utc.isoformat(),
                        "event_kind": event.kind,
                        "instrument_id": event.instrument_id,
                        "positions": {
                            k: render_decimal(v) for k, v in sorted(event.positions.items())
                        },
                        "marks": {k: render_decimal(v) for k, v in sorted(event.marks.items())},
                        "equity_usd": render_decimal(event.equity),
                        "d_equity_usd": render_decimal(event.d_equity),
                        "fees_since_prev_usd": render_decimal(event.fees_since_prev),
                        "funding_since_prev_usd": render_decimal(event.funding_since_prev),
                        "residual_usd": render_decimal(event.residual),
                        "extra": _jsonable(dict(event.extra)),
                    }
                )
                for event in run.events
            )
            for key, value in _event_counts(run).items():
                totals[key] += value
            max_residual = max(max_residual, run.max_abs_residual)
        if spot_fills:
            totals["orders"] += 1
        spot_state = _state_from_run(spot_run)
        perp_state = _state_from_run(perp_run)
        spot_state, spot_ended = _termination_roll(
            tape, day=day, state=spot_state, name="carry_spot"
        )
        perp_state, perp_ended = _termination_roll(
            tape, day=day, state=perp_state, name="carry_perp"
        )
        terminations.extend(spot_ended)
        terminations.extend(perp_ended)
        previous_equity = end_equity
    return BookResult(
        name="carry",
        label=(
            "financing and limits to arbitrage, not a constant yield ([G p.16]); the pair is two "
            "ledger accounts, never netted for margin (PD16 v2)"
        ),
        denominator_usd=denominator,
        start_state=(
            "cold start at the window's first day: both legs flat, 0.5E spot cash and 0.65E "
            "derivative collateral (1.15E committed capital, PD16 v2/D84)"
        ),
        days=tuple(rows),
        events=MappingProxyType(dict(totals)),
        max_abs_residual_usd=max_residual,
        max_reconciliation_gap_usd=max_gap,
        max_continuity_gap_usd=max_continuity,
        funding_skipped=tuple(funding_skipped),
        terminations=tuple(terminations),
        marks_fallback=tuple(sorted(set(fallbacks))),
        detail_rows=tuple(detail),
    )


def run_buy_and_hold(
    *, tape: PaperTape, window: PaperWindow, parameters: LedgerParameters
) -> BookResult:
    """The [G p.15] BTC two-point comparator, replayed as a held ledger position."""
    instrument_id = "binance_usdm:BTCUSDT"
    information_day = window.start - timedelta(days=1)
    try:
        information_close, information_provenance = _close_of(tape, instrument_id, information_day)
    except InputError as error:
        raise PaperRunError(f"the BTC comparator's information close is absent: {error}") from error
    starting = parameters.starting_equity_usd
    quantity = starting / information_close
    entry = information_close
    state = BookState(
        wallet=Fraction(0), positions={instrument_id: quantity}, entries={instrument_id: entry}
    )
    rows: list[DayRow] = []
    detail: list[Mapping[str, object]] = []
    totals = {
        "orders": 0,
        "events": 0,
        "fills": 0,
        "marks": 0,
        "funding_settlements": 0,
        "blocked_orders": 0,
        "min_notional_rejections": 0,
    }
    max_residual = 0.0
    max_gap = 0.0
    max_continuity = 0.0
    fallbacks: list[tuple[str, str]] = []
    previous_equity: Fraction | None = None
    last_close = information_close
    for day in window.decision_days:
        run, start_equity, end_equity = _run_segment(
            name="btc_buy_and_hold",
            tape=tape,
            day=day,
            state=state,
            targets=None,
            fills=(),
            funding_instants=(),
            cost_multiplier=0,
            parameters=parameters,
            fallbacks=fallbacks,
        )
        net, gross, fees, funding = _sum_delta(run)
        gap = net - (gross - fees - funding)
        max_gap = max(max_gap, abs(float(gap)))
        if previous_equity is not None:
            max_continuity = max(max_continuity, abs(float(start_equity - previous_equity)))
        try:
            last_close, day_provenance = _close_of(tape, instrument_id, day)
        except InputError:
            day_provenance = "the day's close is absent: the last observed close is carried"
        if day_provenance != "usable_daily_close":
            fallbacks.append((f"{instrument_id} {day.isoformat()}", day_provenance))
        rows.append(
            DayRow(
                day=day,
                equity_start_usd=_quantized(start_equity),
                equity_end_usd=_quantized(end_equity),
                net_return=_quantized(net / starting),
                gross_return=_quantized(gross / starting),
                fees_usd=Fraction(0),
                funding_usd=Fraction(0),
                traded_notional_usd=Fraction(0),
                turnover_ratio=Fraction(0),
                gross_exposure=_quantized(Fraction(1)),
                net_exposure=_quantized(Fraction(1)),
                positions_count=len(run.events[-1].positions),
                rebalanced=False,
            )
        )
        detail.extend(
            MappingProxyType(
                {
                    "kind": "event",
                    "book": "btc_buy_and_hold",
                    "day": day.isoformat(),
                    "index": event.index,
                    "time_utc": event.time_utc.isoformat(),
                    "event_kind": event.kind,
                    "instrument_id": event.instrument_id,
                    "positions": {k: render_decimal(v) for k, v in sorted(event.positions.items())},
                    "marks": {k: render_decimal(v) for k, v in sorted(event.marks.items())},
                    "equity_usd": render_decimal(event.equity),
                    "d_equity_usd": render_decimal(event.d_equity),
                    "residual_usd": render_decimal(event.residual),
                }
            )
            for event in run.events
        )
        for key, value in _event_counts(run).items():
            totals[key] += value
        max_residual = max(max_residual, run.max_abs_residual)
        state = _state_from_run(run)
        previous_equity = end_equity
    two_point = last_close / information_close - 1
    return BookResult(
        name="btc_buy_and_hold",
        label=(
            "the [G p.15] BTC buy-and-hold two-point comparator: no costs and no funding; a price "
            f"series, not a strategy (information close {information_day.isoformat()})"
        ),
        denominator_usd=starting,
        start_state=(
            f"the position is established at the information close {information_day.isoformat()} "
            f"({render_decimal(information_close)} USD, {information_provenance}); the window's "
            "first decision "
            "holds it without a trade"
        ),
        days=tuple(rows),
        events=MappingProxyType(dict(totals)),
        max_abs_residual_usd=max_residual,
        max_reconciliation_gap_usd=max_gap,
        max_continuity_gap_usd=max_continuity,
        marks_fallback=tuple(sorted(set(fallbacks))),
        detail_rows=tuple(detail),
        two_point_return=render_decimal(two_point),
    )


def _no_decision(_tape: PaperTape, _day: date, _held: Mapping[str, Fraction]) -> TargetDecision:
    return TargetDecision(None)


def run_all_books(
    *, tape: PaperTape, window: PaperWindow, parameters: LedgerParameters
) -> Mapping[str, BookResult]:
    """Replay every declared book over the window (the record's input)."""
    start_state = (
        "cold start at the window's first day: no position, no average entry and no realized P&L "
        "is carried from the frozen full-tape run; the rule's trailing windows read the loaded "
        "history from 2023-06 (legitimate warm-up, [G p.21])"
    )
    results: dict[str, BookResult] = {}
    for name in _REBALANCING_BOOKS:
        decision = _DECISIONS[name]
        results[name] = run_series(
            name=name,
            label="",
            tape=tape,
            window=window,
            parameters=parameters,
            decision=decision,
            denominator=parameters.starting_equity_usd,
            starting_equity=parameters.starting_equity_usd,
            cost_multiplier=1 if name in _COSTED_BOOKS else 0,
            start_state=start_state,
            charge_funding=name in _COSTED_BOOKS,
        )
    results["carry"] = run_carry(tape=tape, window=window, parameters=parameters)
    results["btc_buy_and_hold"] = run_buy_and_hold(tape=tape, window=window, parameters=parameters)
    results["cash"] = run_series(
        name="cash",
        label="the [G p.15] zero-yield cash comparator ([G p.19]: no Treasury yield by default)",
        tape=tape,
        window=window,
        parameters=parameters,
        decision=_no_decision,
        denominator=parameters.starting_equity_usd,
        starting_equity=parameters.starting_equity_usd,
        cost_multiplier=0,
        start_state="a constant-cash account: no position, no execution, no funding",
        charge_funding=False,
    )
    return MappingProxyType({name: results[name] for name in BASELINE_ORDER})
