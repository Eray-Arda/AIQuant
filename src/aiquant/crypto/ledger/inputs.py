"""Typed inputs of the PB3 perpetual ledger: bars, marks, funding, parameters, programs, events.

This module is the **only** thing the slow reference (:mod:`aiquant.crypto.ledger.reference`) and
the fast engine (:mod:`aiquant.crypto.ledger.engine`) share besides the output checks of
:mod:`aiquant.crypto.ledger.identity` and :mod:`aiquant.crypto.ledger.parity`: the typed inputs and
the data-access rules of the venue. No accounting arithmetic lives here, so a round of parity
between the two engines cannot be explained away by shared code (plan_phase0b PB3, [G p.19]).

Guide basis: [G p.7] (reason codes), [G p.13, 17] (bars, marks, funding, availability), [G p.17]
(accounting and event order), [G p.18, 19] (costs, capacity, risk). Frozen parameters are read from
``specs/crypto_spec.yaml`` through :meth:`LedgerParameters.from_spec`, which records every cited
dotted path; nothing is defaulted silently.

Conventions used throughout:

* instants are timezone-aware UTC ``datetime`` objects; the text form is
  ``YYYY-MM-DDTHH:MM:SS.mmmZ``;
* a bar is ``[open_time, close_time)`` and its ``close_time`` is the **last millisecond** of the bar
  (D86: ``bars.close_time_convention``); it is *completed* at instant ``t`` iff ``close_time < t``
  (``decision.decision_cutoff``, PD6);
* money and quantities are exact :class:`~fractions.Fraction` values. The fast engine keeps floats
  its own record type but reads the same typed inputs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType
from typing import Any, Final, TypeVar

from aiquant.crypto.ledger.errors import (
    InputError,
    MissingObservationError,
    ProgramError,
    UnsupportedConventionError,
)
from aiquant.crypto.spec import CryptoSpec
from aiquant.storage.reasons import MissingReason

__all__ = [
    "HOUR",
    "PARITY_FIELDS",
    "Bar",
    "BlockedOrder",
    "DerivedDailyBar",
    "ExecutableRead",
    "FixedQuantityFill",
    "FundingEvent",
    "InstrumentTerms",
    "LedgerConvention",
    "LedgerEvent",
    "LedgerParameters",
    "LedgerRun",
    "MarkBar",
    "MarketWorld",
    "OrderKind",
    "OrderSizing",
    "Program",
    "Rebalance",
    "RunRejection",
    "SettlementMarkConvention",
    "WithinTimestampOrdering",
    "floor_to_hour",
    "format_instant",
    "order_kind_for",
    "parse_instant",
]

#: One hour as a timedelta; the venue's bar is exactly one hour ([G p.13, 35]: ``1h``).
HOUR: Final = timedelta(hours=1)

#: Fields compared field-by-field by the slow-vs-fast parity check ([G p.19]).
PARITY_FIELDS: Final = (
    "wallet",
    "equity",
    "unrealized_pnl",
    "realized_pnl_cum",
    "fees_cum",
    "funding_charged_cum",
    "traded_notional_cum",
    "price_pnl_since_prev",
    "residual",
)

#: Event kinds of the persisted sequence ([G p.17] "persist the event sequence so it can be
#: replayed exactly"). ``mark`` and ``funding`` are the venue events; ``fill`` and ``spot_fill`` are
#: executions; ``order_blocked`` records a declared block (a zero-volume hour, [G p.14]).
_INDEX_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


def parse_instant(text: str) -> datetime:
    """Parse ``YYYY-MM-DDTHH:MM:SS[.mmm]Z`` (the fixture/venue text form) into a UTC datetime.

    Raises:
        InputError: the text is not a UTC instant of that shape.
    """
    if not isinstance(text, str):
        raise InputError(f"an instant must be a string, got {type(text).__name__}")
    candidate = text.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise InputError(f"{text!r} is not an ISO instant") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise InputError(f"{text!r} is not a UTC instant")
    return parsed


def format_instant(instant: datetime) -> str:
    """Format a UTC instant as ``YYYY-MM-DDTHH:MM:SS.mmmZ`` (milliseconds, the venue's form)."""
    if instant.tzinfo is None or instant.utcoffset() != timedelta(0):
        raise InputError(f"{instant!r} is not a UTC instant")
    return instant.strftime("%Y-%m-%dT%H:%M:%S.") + f"{instant.microsecond // 1000:03d}Z"


def floor_to_hour(instant: datetime) -> datetime:
    """The hour containing ``instant`` (D98: a 1 ms-off ``fundingTime`` is floored first)."""
    return instant.replace(minute=0, second=0, microsecond=0)


def hour_index(instant: datetime, epoch: datetime) -> int:
    """Whole completed hours between ``epoch`` and ``instant`` (the fixture's ``hour`` column)."""
    return (instant - epoch) // HOUR


# ------------------------------------------------------------------------------------ instruments
@dataclass(frozen=True)
class InstrumentTerms:
    """One contract's execution-relevant terms ([G p.14]; spec
    ``eligibility.valid_instrument_metadata``).

    ``multiplier`` is the contract multiplier applied once to the base quantity
    (``accounting.quantity_definition``). ``funding_interval_hours`` is ``None`` for a spot series
    (never funded).
    """

    instrument_id: str
    symbol: str
    venue: str
    base_asset: str
    quote_asset: str
    settlement_currency: str
    multiplier: int
    lot_step: Fraction
    tick_size: Fraction
    min_notional: Fraction
    funding_interval_hours: int | None
    is_spot: bool = False

    def __post_init__(self) -> None:
        if not self.instrument_id.strip() or not self.symbol.strip():
            raise InputError("an instrument needs a non-empty instrument_id and symbol")
        if not self.instrument_id.endswith(f":{self.symbol}"):
            raise InputError(
                f"{self.instrument_id}: the PD5 scheme is '<venue>:<SYMBOL>' but the symbol is "
                f"{self.symbol!r}"
            )
        if self.venue not in self.instrument_id:
            raise InputError(f"{self.instrument_id}: the venue {self.venue!r} is not in the id")
        if self.is_spot and self.funding_interval_hours is not None:
            raise InputError(f"{self.instrument_id}: a spot series is never funded")
        if not self.is_spot and self.funding_interval_hours is None:
            raise InputError(f"{self.instrument_id}: a perpetual needs its funding interval")
        if isinstance(self.multiplier, bool) or self.multiplier < 1:
            raise InputError(f"{self.instrument_id}: the multiplier must be an integer >= 1")
        for name in ("lot_step", "tick_size", "min_notional"):
            value = getattr(self, name)
            if not isinstance(value, Fraction) or value <= 0:
                raise InputError(f"{self.instrument_id}: {name} must be a positive fraction")

    def quantity_step(self) -> Fraction:
        """The effective lot size in base units (PD9; the multiplier is applied to the quantity)."""
        return self.lot_step


# ----------------------------------------------------------------------------------- observations
@dataclass(frozen=True)
class Bar:
    """One hourly trade bar (``[open_time, close_time)``; ``close_time`` = last ms, D86)."""

    instrument_id: str
    open_time_utc: datetime
    close_time_utc: datetime
    open: Fraction
    high: Fraction
    low: Fraction
    close: Fraction
    volume: Fraction
    quote_volume: Fraction

    def __post_init__(self) -> None:
        if self.close_time_utc < self.open_time_utc:
            raise InputError(f"{self.instrument_id}: close_time precedes open_time")
        if self.high < self.low:
            raise InputError(f"{self.instrument_id}: high < low at {self.open_time_utc}")
        if not (self.low <= self.open <= self.high and self.low <= self.close <= self.high):
            raise InputError(f"{self.instrument_id}: OHLC out of order at {self.open_time_utc}")
        if self.volume < 0 or self.quote_volume < 0:
            raise InputError(f"{self.instrument_id}: negative volume at {self.open_time_utc}")

    def completed_at(self, instant: datetime) -> bool:
        """True iff the bar is completed at ``instant`` (PD6/D86: ``close_time < instant``)."""
        return self.close_time_utc < instant


@dataclass(frozen=True)
class MarkBar:
    """One hourly mark-price bar (``markPriceKlines``, [G p.13, 17])."""

    instrument_id: str
    open_time_utc: datetime
    close_time_utc: datetime
    mark_open: Fraction
    mark_close: Fraction

    def __post_init__(self) -> None:
        if self.close_time_utc < self.open_time_utc:
            raise InputError(f"{self.instrument_id}: mark close_time precedes open_time")
        if self.mark_open <= 0 or self.mark_close <= 0:
            raise InputError(
                f"{self.instrument_id}: a mark must be positive at {self.open_time_utc}"
            )

    def covers(self, instant: datetime) -> bool:
        """True iff ``instant`` lies in ``[open_time, open_time + 1h)`` (the mark in force)."""
        return self.open_time_utc <= instant < self.open_time_utc + HOUR

    def completed_at(self, instant: datetime) -> bool:
        """True iff the mark bar is completed at ``instant`` (PD6/D86: ``close_time < instant``)."""
        return self.close_time_utc < instant


@dataclass(frozen=True)
class FundingEvent:
    """One realized funding settlement row ([G p.17], spec ``acquisition.funding``).

    ``calc_time_utc`` is the archived ``fundingTime`` and can sit 1 ms off the hour; the settlement
    instant is that value floored to the hour (D98). ``rate_decimal`` is a decimal rate: a percent
    source is converted exactly once before it reaches this type (plan rule 6).
    """

    instrument_id: str
    calc_time_utc: datetime
    funding_interval_hours: int
    rate_decimal: Fraction

    def __post_init__(self) -> None:
        if isinstance(self.funding_interval_hours, bool) or self.funding_interval_hours <= 0:
            raise InputError(f"{self.instrument_id}: a funding interval must be a positive integer")

    @property
    def settlement_time_utc(self) -> datetime:
        """The settlement instant: ``calc_time_utc`` floored to the hour (D98)."""
        return floor_to_hour(self.calc_time_utc)

    @property
    def raw_calc_time_ms(self) -> int:
        """The archived ``fundingTime`` in epoch milliseconds (published as evidence)."""
        return int(self.calc_time_utc.timestamp() * 1000)

    @property
    def ms_offset(self) -> int:
        """Milliseconds between the archived value and the floored settlement instant."""
        return int((self.calc_time_utc - self.settlement_time_utc).total_seconds() * 1000)


@dataclass(frozen=True)
class DerivedDailyBar:
    """A derived UTC daily bar (PD2/PD23): complete 24/24 hours only, close_time = last hour's."""

    instrument_id: str
    day_start_utc: datetime
    close_time_utc: datetime | None
    hours_present: int
    complete: bool
    close: Fraction | None
    volume: Fraction
    usable: bool
    reason: MissingReason | None

    def __post_init__(self) -> None:
        if self.complete and self.hours_present != 24:
            raise InputError(f"{self.instrument_id}: a complete day needs 24 hours")
        if self.usable and (not self.complete or self.close is None):
            raise InputError(f"{self.instrument_id}: a usable day is complete with a close")


# ---------------------------------------------------------------------------------------- the world
class MarketWorld:
    """The frozen observation set of one venue world and its availability rules.

    Construction validates and sorts everything once; every read afterwards is a pure lookup. The
    rules implemented here are the spec's, not the caller's:

    * a bar is *completed* at ``t`` iff ``close_time < t`` (PD6/D86);
    * the mark *in force* at ``t`` is ``mark_open`` of the mark bar containing ``t`` — known at the
      bar's open, so no read can see the future;
    * the participation median is the trailing 720 completed hourly quote volumes (PD27) with the
      PD4 median rule;
    * a derived daily bar needs a complete 24/24-hour set (PD2) and a positive close (PD23).
    """

    def __init__(
        self,
        *,
        instruments: Mapping[str, InstrumentTerms],
        bars: Mapping[str, Sequence[Bar]],
        marks: Mapping[str, Sequence[MarkBar]],
        funding: Mapping[str, Sequence[FundingEvent]],
        epoch_start_utc: datetime | None = None,
    ) -> None:
        self._terms: Mapping[str, InstrumentTerms] = MappingProxyType(dict(instruments))
        if not self._terms:
            raise InputError("a world needs at least one instrument")
        self._bars = _sorted_unique(bars, key=lambda b: b.open_time_utc, what="bar")
        self._marks = _sorted_unique(marks, key=lambda m: m.open_time_utc, what="mark")
        self._funding = _sorted_unique(funding, key=lambda f: f.calc_time_utc, what="funding row")
        for instrument_id in (*self._bars, *self._marks, *self._funding):
            if instrument_id not in self._terms:
                raise InputError(f"{instrument_id}: observations without instrument terms")
        for instrument_id, rows in self._funding.items():
            settlements = [row.settlement_time_utc for row in rows]
            if any(later <= earlier for earlier, later in pairwise(settlements)):
                raise InputError(
                    f"{instrument_id}: funding settlement instants must strictly increase"
                )
        starts = [bar.open_time_utc for rows in self._bars.values() for bar in rows]
        self._epoch_start_utc = epoch_start_utc or (
            min(starts) if starts else datetime(1970, 1, 1, tzinfo=UTC)
        )

    # -- identity ---------------------------------------------------------------------------
    @property
    def epoch_start_utc(self) -> datetime:
        """The world's first instant; ``hour`` indices are counted from it."""
        return self._epoch_start_utc

    @property
    def terms(self) -> Mapping[str, InstrumentTerms]:
        """Instrument terms by ``instrument_id``."""
        return self._terms

    def instrument(self, instrument_id: str) -> InstrumentTerms:
        """Terms of one instrument.

        Raises:
            ProgramError: the instrument is not in the world.
        """
        try:
            return self._terms[instrument_id]
        except KeyError:
            raise ProgramError(f"{instrument_id} is not in this world") from None

    def instrument_ids(self) -> tuple[str, ...]:
        """The instrument ids in ascending order (a deterministic iteration order)."""
        return tuple(sorted(self._terms))

    def mark_series_ids(self) -> tuple[str, ...]:
        """Instruments that carry a mark series (the world-wide mark vector's members)."""
        return tuple(sorted(self._marks))

    def hour_of(self, instant: datetime) -> int:
        """The whole-hour index of ``instant`` counted from the world's first instant."""
        return hour_index(instant, self._epoch_start_utc)

    def bars_of(self, instrument_id: str) -> tuple[Bar, ...]:
        """Every bar of one instrument, ascending by ``open_time``."""
        return tuple(self._bars.get(instrument_id, ()))

    def mark_bars_of(self, instrument_id: str) -> tuple[MarkBar, ...]:
        """Every mark bar of one instrument, ascending by ``open_time``."""
        return tuple(self._marks.get(instrument_id, ()))

    def funding_rows_of(self, instrument_id: str) -> tuple[FundingEvent, ...]:
        """Every funding row of one instrument, ascending by ``calc_time``."""
        return tuple(self._funding.get(instrument_id, ()))

    # -- bar reads --------------------------------------------------------------------------
    def completed_bars(self, instrument_id: str, instant: datetime) -> tuple[Bar, ...]:
        """Bars completed strictly before ``instant`` (ascending)."""
        return tuple(bar for bar in self._bars.get(instrument_id, ()) if bar.completed_at(instant))

    def last_completed_bar(self, instrument_id: str, instant: datetime) -> Bar | None:
        """The most recent bar completed strictly before ``instant`` (``None`` if there is none)."""
        completed = [bar for bar in self._bars.get(instrument_id, ()) if bar.completed_at(instant)]
        return completed[-1] if completed else None

    def bar_opening_at(self, instrument_id: str, instant: datetime) -> Bar | None:
        """The bar whose ``open_time`` equals ``instant`` exactly (the PD20 fill bar)."""
        for bar in self._bars.get(instrument_id, ()):
            if bar.open_time_utc == instant:
                return bar
        return None

    def executable_read(self, instrument_id: str, instant: datetime) -> ExecutableRead:
        """The execution read of one instrument at one instant ([G p.14], PD24).

        A bar with zero volume is a stale valuation and never an executable price, so it is a
        ``no_trade`` block; a bar before the first observation is ``pre_listing``, after the last
        ``terminated``, and an interior hole ``no_trade``. Nothing is forward-filled.
        """
        bar = self.bar_opening_at(instrument_id, instant)
        if bar is not None:
            if bar.volume == 0:
                return ExecutableRead(
                    instrument_id=instrument_id,
                    instant_utc=instant,
                    price=None,
                    reason=MissingReason.NO_TRADE,
                    detail="the bar's volume is zero: capacity is zero, no executable price",
                )
            return ExecutableRead(
                instrument_id=instrument_id,
                instant_utc=instant,
                price=bar.open,
                reason=None,
                detail=f"open of the {format_instant(instant)} bar",
            )
        rows = self._bars.get(instrument_id, ())
        if not rows:
            reason = MissingReason.PRE_LISTING
            detail = "the instrument has no bars in this world"
        elif instant < rows[0].open_time_utc:
            reason = MissingReason.PRE_LISTING
            detail = f"the first bar opens at {format_instant(rows[0].open_time_utc)}"
        elif instant > rows[-1].close_time_utc:
            reason = MissingReason.TERMINATED
            detail = f"the last bar closes at {format_instant(rows[-1].close_time_utc)}"
        else:
            reason = MissingReason.NO_TRADE
            detail = "no bar opens at this instant (an interior hole)"
        return ExecutableRead(
            instrument_id=instrument_id,
            instant_utc=instant,
            price=None,
            reason=reason,
            detail=detail,
        )

    # -- mark reads -------------------------------------------------------------------------
    def mark_bar_covering(self, instrument_id: str, instant: datetime) -> MarkBar:
        """The mark bar containing ``instant``.

        Raises:
            MissingObservationError: no mark bar of the instrument contains the instant
                (``no_trade``); a stale mark is never forward-filled into a valuation ([G p.14]).
        """
        rows = self._marks.get(instrument_id, ())
        if not rows:
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=format_instant(instant),
                reason=MissingReason.NO_TRADE,
                detail="the instrument has no mark series in this world",
            )
        for mark in rows:
            if mark.covers(instant):
                return mark
        last = rows[-1]
        if instant >= last.close_time_utc:
            # the world's edge: the final valuation uses the last observed mark. This is a valuation
            # read, never an executable price and never a forward-filled series ([G p.14]).
            return last
        raise MissingObservationError(
            instrument_id=instrument_id,
            instant_utc=format_instant(instant),
            reason=MissingReason.NO_TRADE,
            detail="no mark bar covers the instant (the mark is never forward-filled)",
        )

    def mark_in_force(self, instrument_id: str, instant: datetime) -> Fraction:
        """The mark in force at ``instant``: the open of the covering mark bar."""
        return self.mark_bar_covering(instrument_id, instant).mark_open

    def mark_open_at(self, instrument_id: str, instant: datetime) -> Fraction:
        """The open of the mark bar whose ``open_time`` equals ``instant`` (D98's venue mark).

        Raises:
            MissingObservationError: no mark bar opens at the instant (``no_trade``).
        """
        for mark in self._marks.get(instrument_id, ()):
            if mark.open_time_utc == instant:
                return mark.mark_open
        raise MissingObservationError(
            instrument_id=instrument_id,
            instant_utc=format_instant(instant),
            reason=MissingReason.NO_TRADE,
            detail="no mark bar opens at the instant (the venue's settlement-mark read)",
        )

    def last_completed_mark_bar(self, instrument_id: str, instant: datetime) -> MarkBar | None:
        """The last mark bar completed strictly before ``instant`` (the D86 alternative read)."""
        completed = [
            mark for mark in self._marks.get(instrument_id, ()) if mark.completed_at(instant)
        ]
        return completed[-1] if completed else None

    def marks_at(self, instant: datetime) -> Mapping[str, Fraction]:
        """The world-wide mark vector at ``instant`` (every instrument with a mark series)."""
        vector: dict[str, Fraction] = {}
        for instrument_id in self.mark_series_ids():
            vector[instrument_id] = self.mark_in_force(instrument_id, instant)
        return MappingProxyType(vector)

    # -- funding reads ----------------------------------------------------------------------
    def funding_events_before(
        self, instrument_id: str, instant: datetime
    ) -> tuple[FundingEvent, ...]:
        """Funding rows whose archived ``calc_time`` is strictly before ``instant`` (PD19)."""
        return tuple(
            row for row in self._funding.get(instrument_id, ()) if row.calc_time_utc < instant
        )

    def funding_due_at(self, instrument_id: str, instant: datetime) -> bool:
        """True iff ``instant`` falls on the instrument's realized settlement schedule.

        The schedule is read from the instrument's own rows (their first settlement instant and
        their ``funding_interval_hours``): a declared settlement instant that is *due* by that rule
        but absent from the world is a data gap (``late_publication``), while an instant that is not
        due is simply not this instrument's settlement hour. Nothing is assumed about the venue's
        current schedule.
        """
        rows = self._funding.get(instrument_id, ())
        if not rows:
            return False
        first = rows[0].settlement_time_utc
        interval = timedelta(hours=rows[0].funding_interval_hours)
        last = rows[-1].settlement_time_utc
        if instant < first or instant > last:
            return False
        return (instant - first) % interval == timedelta(0)

    def funding_event_at(self, instrument_id: str, instant: datetime) -> FundingEvent | None:
        """The funding row whose settlement instant equals ``instant`` floored to the hour.

        The archived ``calc_time`` is what is compared after flooring (D98/R-10): an archived value
        1 ms off the hour settles at the floored hour.
        """
        target = floor_to_hour(instant)
        for row in self._funding.get(instrument_id, ()):
            if row.settlement_time_utc == target:
                return row
        return None

    # -- windows ----------------------------------------------------------------------------
    def median_hourly_quote_volume(
        self, instrument_id: str, instant: datetime, window_hours: int
    ) -> Fraction:
        """The trailing ``window_hours`` completed hourly quote volumes' median (PD27/PD4).

        Raises:
            MissingObservationError: fewer than ``window_hours`` completed bars exist (an incomplete
                feature window is never silently shrunk), reason code ``unknown``.
        """
        if isinstance(window_hours, bool) or window_hours <= 0:
            raise InputError("the participation window must be a positive number of hours")
        completed = self.completed_bars(instrument_id, instant)
        window = completed[-window_hours:]
        if len(window) < window_hours:
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=format_instant(instant),
                reason=MissingReason.UNKNOWN,
                detail=(
                    f"the {window_hours}-hour participation window is incomplete "
                    f"({len(window)} completed bars)"
                ),
            )
        return _median(sorted(bar.quote_volume for bar in window))

    def derived_daily_bar(self, instrument_id: str, day_start_utc: datetime) -> DerivedDailyBar:
        """The UTC daily bar of ``day_start_utc`` derived from the hourly bars (PD2/PD6/PD23).

        Only the 24 hourly bars ``[day_start, day_start + 24h)`` count; the derived bar carries the
        last hourly bar's ``close_time``. A day with a missing or failed hour is incomplete (a gap
        handled by the complete-window rule, PD3), and a day whose volume sums to zero is stale
        with reason ``no_trade`` although its close remains a genuine price.
        """
        hours = {day_start_utc + i * HOUR for i in range(24)}
        present = [bar for bar in self._bars.get(instrument_id, ()) if bar.open_time_utc in hours]
        volume = sum((bar.volume for bar in present), Fraction(0))
        if len(present) < 24:
            return DerivedDailyBar(
                instrument_id=instrument_id,
                day_start_utc=day_start_utc,
                close_time_utc=None,
                hours_present=len(present),
                complete=False,
                close=None,
                volume=volume,
                usable=False,
                reason=MissingReason.UNKNOWN,
            )
        last = max(present, key=lambda bar: bar.open_time_utc)
        close_time = last.close_time_utc
        if volume == 0:
            return DerivedDailyBar(
                instrument_id=instrument_id,
                day_start_utc=day_start_utc,
                close_time_utc=close_time,
                hours_present=24,
                complete=True,
                close=last.close,
                volume=volume,
                usable=False,
                reason=MissingReason.NO_TRADE,
            )
        if last.close <= 0:
            return DerivedDailyBar(
                instrument_id=instrument_id,
                day_start_utc=day_start_utc,
                close_time_utc=close_time,
                hours_present=24,
                complete=True,
                close=None,
                volume=volume,
                usable=False,
                reason=MissingReason.SCHEMA_ERROR,
            )
        return DerivedDailyBar(
            instrument_id=instrument_id,
            day_start_utc=day_start_utc,
            close_time_utc=close_time,
            hours_present=24,
            complete=True,
            close=last.close,
            volume=volume,
            usable=True,
            reason=None,
        )


@dataclass(frozen=True)
class ExecutableRead:
    """The execution read of one instrument at one instant ([G p.14], PD24)."""

    instrument_id: str
    instant_utc: datetime
    price: Fraction | None
    reason: MissingReason | None
    detail: str

    @property
    def executable(self) -> bool:
        """True iff a price can be executed."""
        return self.price is not None


def _median(ordered: Sequence[Fraction]) -> Fraction:
    """The PD4 median: mean of the two middle ordered values, empty input refuses."""
    count = len(ordered)
    if count == 0:
        raise InputError("a median of zero values is undefined")
    if count % 2 == 1:
        return ordered[count // 2]
    return (ordered[count // 2 - 1] + ordered[count // 2]) / 2


_Row = TypeVar("_Row", Bar, MarkBar, FundingEvent)


def _sorted_unique(
    mapping: Mapping[str, Sequence[_Row]], *, key: Callable[[_Row], datetime], what: str
) -> Mapping[str, tuple[_Row, ...]]:
    """Sort each series by ``key`` and refuse duplicate keys (a duplicate is a schema error)."""
    out: dict[str, tuple[_Row, ...]] = {}
    for instrument_id, rows in mapping.items():
        ordered = tuple(sorted(rows, key=key))
        keys = [key(row) for row in ordered]
        if any(later <= earlier for earlier, later in pairwise(keys)):
            raise InputError(f"{instrument_id}: duplicate or unsorted {what} rows")
        out[instrument_id] = ordered
    return MappingProxyType(out)


# -------------------------------------------------------------------------------------- parameters
#: The dotted spec paths every PB3 parameter is read from; a missing path is a hard failure.
_PARAMETER_PATHS: Final = {
    "starting_equity_usd": "risk.starting_equity_usd",
    "cash_buffer_fraction": "risk.cash_buffer_fraction",
    "target_gross_exposure_max": "risk.target_gross_exposure_max",
    "gross_exposure_max": "risk.gross_exposure_max",
    "instrument_weight_max": "risk.instrument_weight_max",
    "taker_fee_bp_per_side": "costs.taker_fee_bp_per_side",
    "half_spread_bp_per_side": "costs.half_spread_bp_per_side",
    "slippage_impact_bp_per_side": "costs.slippage_impact_bp_per_side",
    "total_bp_per_side": "costs.total_bp_per_side",
    "cost_scenario_multipliers": "costs.cost_scenario_multipliers",
    "participation_max": "capacity.hourly_volume_participation_max",
    "participation_window_days": "capacity.participation_window_days",
    "impact_scenario_coefficients_y": "capacity.impact_scenario_coefficients_Y",
    "impact_window_days": "capacity.impact_window_days",
    "small_fixture_cash_abs_usd": "tolerance.small_fixture_cash_abs_usd",
    "parity_total_cap_bp": "tolerance.parity_total_cap_bp_of_mean_equity",
    "trend_vol_target_annualized": "risk.trend_volatility_target_annualized",
    "trend_vol_covariance_window_days": "risk.trend_volatility_covariance_window_days",
}


@dataclass(frozen=True)
class LedgerParameters:
    """The frozen spec's numbers that the ledger uses, each with its dotted spec path.

        ``from_spec`` is the only place where the crypto spec's values enter the ledger; it
        refuses a spec that is not the loader's frozen status (``FROZEN_v3`` since the E7 addendum;
        ``FROZEN_v2`` since D110) through
    :func:`aiquant.crypto.spec.load_frozen_crypto_spec` at
        call site and records the canonical spec SHA-256 on the run. No value here is a default of
        this module.
    """

    starting_equity_usd: Fraction
    cash_buffer_fraction: Fraction
    target_gross_exposure_max: Fraction
    gross_exposure_max: Fraction
    instrument_weight_max: Fraction
    taker_fee_bp_per_side: Fraction
    half_spread_bp_per_side: Fraction
    slippage_impact_bp_per_side: Fraction
    total_bp_per_side: Fraction
    cost_scenario_multipliers: tuple[int, ...]
    participation_max: Fraction
    participation_window_days: int
    impact_scenario_coefficients_y: tuple[Fraction, ...]
    impact_window_days: int
    small_fixture_cash_abs_usd: Fraction
    parity_total_cap_bp: Fraction
    trend_vol_target_annualized: Fraction
    trend_vol_covariance_window_days: int
    spec_status: str
    spec_sha256: str
    citation_paths: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.total_bp_per_side != (
            self.taker_fee_bp_per_side
            + self.half_spread_bp_per_side
            + self.slippage_impact_bp_per_side
        ):
            raise InputError(
                "costs.total_bp_per_side must equal fee + half-spread + slippage "
                f"({self.total_bp_per_side} != {self.taker_fee_bp_per_side} + "
                f"{self.half_spread_bp_per_side} + {self.slippage_impact_bp_per_side})"
            )
        if not self.cost_scenario_multipliers or any(
            m < 1 or isinstance(m, bool) for m in self.cost_scenario_multipliers
        ):
            raise InputError("cost scenario multipliers must be positive integers")

    @property
    def participation_window_hours(self) -> int:
        """The PD27 window in hours (30 completed days = 720 hours)."""
        return self.participation_window_days * 24

    @property
    def cost_rate_per_side(self) -> Fraction:
        """The 10 bp per-side rate as a decimal fraction (5 + 2 + 3 bp, PD10)."""
        return self.total_bp_per_side / 10_000

    @classmethod
    def from_spec(cls, spec: CryptoSpec) -> LedgerParameters:
        """Read every parameter from the crypto spec and record its dotted path.

        Raises:
            InputError: a path is missing (the spec is not the frozen v1) or a value is of the
                wrong type; the message names the path.
        """

        def value(name: str) -> Any:
            path = _PARAMETER_PATHS[name]
            try:
                return spec.value(path)
            except KeyError as exc:
                raise InputError(f"specs/crypto_spec.yaml: {path} is missing ({exc})") from None

        def fraction(name: str) -> Fraction:
            raw = value(name)
            if isinstance(raw, bool) or not isinstance(raw, (str, int)):
                raise InputError(
                    f"specs/crypto_spec.yaml: {_PARAMETER_PATHS[name]} must be a decimal string "
                    f"or an integer, got {raw!r}"
                )
            return Fraction(Decimal(str(raw)))

        def integer(name: str) -> int:
            raw = value(name)
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise InputError(
                    f"specs/crypto_spec.yaml: {_PARAMETER_PATHS[name]} must be an integer, "
                    f"got {raw!r}"
                )
            return raw

        multipliers = value("cost_scenario_multipliers")
        if not isinstance(multipliers, list) or not all(
            isinstance(m, int) and not isinstance(m, bool) for m in multipliers
        ):
            raise InputError(
                "specs/crypto_spec.yaml: costs.cost_scenario_multipliers must be a list of integers"
            )
        coefficients = value("impact_scenario_coefficients_y")
        if not isinstance(coefficients, list) or not all(
            isinstance(c, (str, int)) and not isinstance(c, bool) for c in coefficients
        ):
            raise InputError(
                "specs/crypto_spec.yaml: capacity.impact_scenario_coefficients_Y must be a list of "
                "decimal strings"
            )
        return cls(
            starting_equity_usd=fraction("starting_equity_usd"),
            cash_buffer_fraction=fraction("cash_buffer_fraction"),
            target_gross_exposure_max=fraction("target_gross_exposure_max"),
            gross_exposure_max=fraction("gross_exposure_max"),
            instrument_weight_max=fraction("instrument_weight_max"),
            taker_fee_bp_per_side=fraction("taker_fee_bp_per_side"),
            half_spread_bp_per_side=fraction("half_spread_bp_per_side"),
            slippage_impact_bp_per_side=fraction("slippage_impact_bp_per_side"),
            total_bp_per_side=fraction("total_bp_per_side"),
            cost_scenario_multipliers=tuple(sorted(multipliers)),
            participation_max=fraction("participation_max"),
            participation_window_days=integer("participation_window_days"),
            impact_scenario_coefficients_y=tuple(Fraction(Decimal(str(c))) for c in coefficients),
            impact_window_days=integer("impact_window_days"),
            small_fixture_cash_abs_usd=fraction("small_fixture_cash_abs_usd"),
            parity_total_cap_bp=fraction("parity_total_cap_bp"),
            trend_vol_target_annualized=fraction("trend_vol_target_annualized"),
            trend_vol_covariance_window_days=integer("trend_vol_covariance_window_days"),
            spec_status=str(spec.value("metadata.status")),
            spec_sha256=spec.sha256,
            citation_paths=MappingProxyType(dict(_PARAMETER_PATHS)),
        )


# ----------------------------------------------------------------------------------------- programs
class LedgerConvention(StrEnum):
    """The account convention of a program: a perpetual wallet or a spot cash account."""

    PERPETUAL = "perpetual"
    SPOT = "spot"


class SettlementMarkConvention(StrEnum):
    """The settlement mark ([G p.17], spec ``accounting.settlement_mark_definition``).

    ``VENUE_OPEN_AT_FLOORED_HOUR`` is the D98 primary value (the venue's published mark, which from
    ``markPriceKlines`` is the OPEN of the hourly bar whose ``open_time`` equals the settlement time
    floored to the hour). ``PREVIOUS_COMPLETED_BAR_CLOSE`` is the superseded D86 sentence, kept as a
    labelled alternative so the class-(ii) fixture's sensitivity is computable.
    """

    VENUE_OPEN_AT_FLOORED_HOUR = "venue_open_at_floored_hour"
    PREVIOUS_COMPLETED_BAR_CLOSE = "previous_completed_bar_close"


class WithinTimestampOrdering(StrEnum):
    """The two plausible [G p.17] orderings of a funding settlement and an execution in one hour."""

    SETTLE_THEN_TRADE = "settle_then_trade"
    TRADE_THEN_SETTLE = "trade_then_settle"


class OrderKind(StrEnum):
    """Why an order did not (fully) execute; a reason code where [G p.7] supplies one."""

    MIN_NOTIONAL_AFTER_ROUNDING = "min_notional_after_rounding"
    CAPACITY_ZERO = "capacity_zero"
    NO_EXECUTABLE_PRICE = "no_executable_price"


def order_kind_for(reason: MissingReason) -> OrderKind:
    """The kind of a refusal: a zero-volume hour is a capacity block, everything else an absence.

    [G p.14]: "a stale valuation can be carried with a flag, but do not create executable prices or
    nonzero capacity by forward-filling" — so a ``no_trade`` refusal is a *capacity* fact and the
    other reason codes are *absence* facts; the ledger publishes which one applies.
    """
    return (
        OrderKind.CAPACITY_ZERO
        if reason is MissingReason.NO_TRADE
        else OrderKind.NO_EXECUTABLE_PRICE
    )


@dataclass(frozen=True)
class FixedQuantityFill:
    """A declared execution of a fixed signed base quantity at one instant ([G p.16, 17]).

    ``blocked_reason`` turns the declared order into an ``order_blocked`` event with the position
    unchanged — a zero-volume hour or an outage recorded from evidence, never a silent skip
    ([G p.14]).
    """

    instrument_id: str
    instant_utc: datetime
    quantity: Fraction
    blocked_reason: MissingReason | None = None
    note: str = ""

    def __post_init__(self) -> None:
        if self.quantity == 0:
            raise ProgramError(
                f"{self.instrument_id}: a declared fill of zero quantity is not an execution"
            )


@dataclass(frozen=True)
class BlockedOrder:
    """A declared refusal of an order at one instant without a requested quantity.

    Used for a scenario where an execution is known to be impossible from evidence (the fixture's
    class-C entry block); the ledger records the event and leaves the position unchanged.
    """

    instrument_id: str
    instant_utc: datetime
    reason: MissingReason
    detail: str


@dataclass(frozen=True)
class Rebalance:
    """A scheduled decision and its execution instant with the declared target weights.

    ``target_weights`` are fractions of equity ([G p.19]: unallocated weight remains cash). The
    reference price is the PD20 fill-bar open (D99); the delay itself is already applied by the
    caller, which is why both instants are explicit.
    """

    decision_time_utc: datetime
    fill_time_utc: datetime
    target_weights: Mapping[str, Fraction]
    cost_multiplier: int = 1
    note: str = ""

    def __post_init__(self) -> None:
        if self.fill_time_utc <= self.decision_time_utc:
            raise ProgramError("a rebalance must fill strictly after its decision instant")
        if not self.target_weights:
            raise ProgramError("a rebalance needs at least one target weight")
        for instrument_id, weight in self.target_weights.items():
            if not isinstance(weight, Fraction):
                raise ProgramError(f"{instrument_id}: the target weight must be a Fraction")


@dataclass(frozen=True)
class Program:
    """A declared event stream over one world: the [G p.17] sequence a ledger must reproduce.

    The fixture's "scenario programs" are exactly this type: a starting wallet, optional declared
    opening state (the ordering fixtures isolate the ordering question from the sizing question),
    fixed-quantity fills, scheduled rebalances, declared blocks, extra mark instants and the
    funding instants drawn from the world's realized settlements.
    """

    program_id: str
    start_time_utc: datetime
    end_time_utc: datetime
    starting_wallet: Fraction
    convention: LedgerConvention = LedgerConvention.PERPETUAL
    fills: tuple[FixedQuantityFill, ...] = ()
    rebalances: tuple[Rebalance, ...] = ()
    blocked: tuple[BlockedOrder, ...] = ()
    funding_instants: tuple[datetime, ...] = ()
    mark_times: tuple[datetime, ...] = ()
    final_mark_time_utc: datetime | None = None
    initial_positions: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    initial_entries: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    cost_multiplier: int = 1
    settlement_mark_convention: SettlementMarkConvention = (
        SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR
    )
    within_timestamp_ordering: WithinTimestampOrdering = WithinTimestampOrdering.SETTLE_THEN_TRADE
    note: str = ""

    def __post_init__(self) -> None:
        if self.end_time_utc < self.start_time_utc:
            raise ProgramError(f"{self.program_id}: end_time precedes start_time")
        for position_id in (*self.initial_positions, *self.initial_entries):
            if (
                position_id in self.initial_positions
                and position_id not in self.initial_entries
                and self.initial_positions[position_id] != 0
            ):
                raise ProgramError(
                    f"{self.program_id}: {position_id} needs its entry price alongside its "
                    "opening position"
                )

    def instants(self) -> tuple[datetime, ...]:
        """Every instant the program declares, ascending (ties are resolved per event kind)."""
        seen: list[datetime] = [self.start_time_utc, self.end_time_utc]
        seen.extend(fill.instant_utc for fill in self.fills)
        seen.extend(block.instant_utc for block in self.blocked)
        seen.extend(reb.fill_time_utc for reb in self.rebalances)
        seen.extend(floor_to_hour(instant) for instant in self.funding_instants)
        seen.extend(self.mark_times)
        if self.final_mark_time_utc is not None:
            seen.append(self.final_mark_time_utc)
        out: list[datetime] = []
        for instant in sorted(set(seen)):
            if instant < self.start_time_utc or instant > self.end_time_utc:
                raise ProgramError(
                    f"{self.program_id}: the instant {format_instant(instant)} lies outside "
                    "[start_time, end_time]"
                )
            out.append(instant)
        return tuple(out)


# ------------------------------------------------------------------------------------------- events
@dataclass(frozen=True)
class OrderSizing:
    """The sizing pipeline of one order (R-4/D99; PD9, PD24, PD27).

    Every intermediate is published so a boundary of the cap, the lot step or the minimum notional
    can be re-checked without regenerating the inputs.
    """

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


@dataclass(frozen=True)
class RunRejection:
    """A reason-coded refusal recorded by a run (never a silent skip, [G p.7, p.14])."""

    instrument_id: str
    instant_utc: datetime
    kind: OrderKind
    reason: MissingReason | None
    detail: str


@dataclass(frozen=True)
class LedgerEvent:
    """One persisted row of the exact event sequence ([G p.17]; exact fractions).

    The separate state components are the row's own fields — cash/collateral wallet, positions,
    average entries, realized P&L, unrealized P&L, fees, funding, equity — plus the
    identity components of the event, so the [G p.17] identity can be re-checked by a reader
    without the engine.
    """

    index: int
    time_utc: datetime
    hour: int
    kind: str
    instrument_id: str | None
    positions: Mapping[str, Fraction]
    entries: Mapping[str, Fraction | None]
    marks: Mapping[str, Fraction]
    wallet: Fraction
    equity: Fraction
    unrealized_pnl: Fraction
    realized_pnl_cum: Fraction
    fees_cum: Fraction
    funding_charged_cum: Fraction
    traded_notional_cum: Fraction
    price_pnl_since_prev: Fraction
    d_equity: Fraction
    d_unrealized: Fraction
    d_realized: Fraction
    fees_since_prev: Fraction
    funding_since_prev: Fraction
    residual: Fraction
    rounding_applied: bool
    extra: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def parity_fields(self) -> Mapping[str, Fraction]:
        """The parity-compared quantities of the row (:data:`PARITY_FIELDS`, PD13 v2).

        The field names are the cross-engine contract: the fast engine publishes the same names with
        floats, so a residual is a comparison of two implementations of one row.
        """
        return MappingProxyType({name: getattr(self, name) for name in PARITY_FIELDS})

    @property
    def held_instruments(self) -> tuple[str, ...]:
        """The instruments with a non-zero position after this event (ascending)."""
        return tuple(sorted(k for k, v in self.positions.items() if v != 0))


@dataclass(frozen=True)
class LedgerRun:
    """The result of one program: the event sequence, the rejections and the final state."""

    program_id: str
    convention: LedgerConvention
    events: tuple[LedgerEvent, ...]
    rejections: tuple[RunRejection, ...]
    final_positions: Mapping[str, Fraction]
    final_entries: Mapping[str, Fraction | None]
    final_wallet: Fraction
    final_equity: Fraction
    unrealized_pnl: Fraction
    realized_pnl_cum: Fraction
    fees_cum: Fraction
    funding_charged_cum: Fraction
    traded_notional_cum: Fraction
    total_fees: Fraction
    total_funding_charged: Fraction
    total_traded_notional: Fraction
    spec_sha256: str
    parameters: LedgerParameters


def require_convention(value: object, *, what: str) -> None:
    """Refuse a convention the spec does not define (the ledger never guesses).

    Raises:
        UnsupportedConventionError: ``value`` is not a ``str`` naming a known convention.
    """
    known = {
        "settlement_mark": {c.value for c in SettlementMarkConvention},
        "within_timestamp_ordering": {c.value for c in WithinTimestampOrdering},
        "convention": {c.value for c in LedgerConvention},
    }
    if what not in known:
        raise UnsupportedConventionError(f"unknown convention group {what!r}")
    if not isinstance(value, str) or value not in known[what]:
        raise UnsupportedConventionError(f"{what}={value!r} is not one of {sorted(known[what])}")
