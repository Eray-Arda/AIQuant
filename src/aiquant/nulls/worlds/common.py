"""The shared construction of the synthetic worlds' M2 tables.

Design: ``specs/c5_design.md`` section 3.1. A world's tables are regenerated from an exact price
level per instrument and day (never shuffled), with the synthetic worlds' declared intraday
convention (fixture ``03_funding_friction.yaml`` ``settlement_mark_rule``):

* the 01:00 fill bar of a decision day ``d`` opens at ``level(d-1) * 1001/1000`` (the c3 +10 bp tape
  gap), so a fill never equals the signal price (PD20/D83);
* the 23:00 signal-price bar of day ``d-1`` carries ``level(d-1)``;
* the intraday path is flat at the previous day's close, so the D98 settlement mark at **any**
  settlement of day ``X`` is ``level(X-1)``; the labelled D86 alternative is that mark + 1/4;
* prices are published at 12 significant digits with ``ROUND_HALF_EVEN`` (design section 11 item 1).

The tables carry the M2 headers verbatim; the PB2 membership ledger is a **declared input** (PD45:
eligibility is routed through the gate and published, never re-decided by the world).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from fractions import Fraction
from typing import Final

from aiquant.holdout.seal import RegionCalendar
from aiquant.nulls.tables import (
    TableSet,
    render_12_significant,
    render_bool,
    render_fraction,
)

__all__ = [
    "HOURLY_QUOTE_VOLUME",
    "HOURLY_VOLUME",
    "MARK_DISLOCATION",
    "SETTLEMENT_HOURS",
    "TAPE_GAP",
    "WORKING_PRECISION",
    "LedgerEntry",
    "SyntheticTape",
    "decimal_of_fraction",
    "instrument_id_of",
    "symbol_of",
    "synthetic_calendar",
    "tables_of",
]

#: The far date a world with no synthetic holdout uses so that every row is in discovery.
ALL_DISCOVERY_END: Final = "9999-12-31"


def day_before(day_iso: str) -> str:
    """The calendar day before a quoted ``YYYY-MM-DD`` date."""
    return (date.fromisoformat(day_iso) - timedelta(days=1)).isoformat()


def synthetic_calendar(holdout_days: tuple[str, str] | None) -> RegionCalendar:
    """The region calendar of a synthetic world: everything before its holdout is discovery.

    ``holdout_days`` is the world's declared synthetic holdout range (or ``None`` when the world
    declares none, in which case every row is in the discovery region). The validation region is
    empty by construction (its start and end equal the last discovery date, which is itself
    discovery), so a C5 world never claims a validation region it does not have.
    """
    if holdout_days is None:
        return RegionCalendar(
            discovery_end=ALL_DISCOVERY_END,
            validation_start=ALL_DISCOVERY_END,
            validation_end=ALL_DISCOVERY_END,
            holdout_start=ALL_DISCOVERY_END,
            holdout_end=ALL_DISCOVERY_END,
        )
    last_discovery = day_before(holdout_days[0])
    return RegionCalendar(
        discovery_end=last_discovery,
        validation_start=last_discovery,
        validation_end=last_discovery,
        holdout_start=holdout_days[0],
        holdout_end=holdout_days[1],
    )


#: The c3 declared tape gap: the 01:00 open is the previous close times 1001/1000.
TAPE_GAP: Final = Fraction(1001, 1000)
#: The c3 declared D86 mark/trade dislocation (the labelled alternative settlement mark).
MARK_DISLOCATION: Final = Fraction(1, 4)
#: The funding settlement hours (``funding_interval_hours = 8``; the c3 schedule).
SETTLEMENT_HOURS: Final[tuple[int, ...]] = (0, 8, 16)
#: The declared hourly bar sizes of the synthetic worlds (the c3/c5 fixture's own values).
HOURLY_VOLUME: Final = Fraction(1000)
HOURLY_QUOTE_VOLUME: Final = Fraction(500_000)


#: The working precision of an exact rational's ``Decimal`` rendering (the D129 precision reading).
WORKING_PRECISION: Final = 80


def decimal_of_fraction(value: Fraction, *, sig: int = WORKING_PRECISION) -> Decimal:
    """An exact rational as a ``Decimal`` at ``sig`` significant digits (never through a float)."""
    with localcontext(Context(prec=sig, rounding=ROUND_HALF_EVEN)):
        return +Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(
            Decimal(value.numerator) / Decimal(value.denominator)
        )


def instrument_id_of(symbol: str) -> str:
    """The PD5 instrument id scheme ``binance_usdm:<SYMBOL>``."""
    return f"binance_usdm:{symbol}"


def symbol_of(instrument_id: str) -> str:
    """The bare symbol of a PD5 instrument id."""
    return instrument_id.split(":")[-1].removesuffix("USDT")


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """One declared PB2 membership decision row (the gate's published output, PD45)."""

    day_index: int
    instrument_id: str
    eligible: bool
    lagged_rank: int
    lagged_median_daily_quote_volume: Fraction
    exclusion_reasons: str


@dataclass(frozen=True, slots=True)
class SyntheticTape:
    """A synthetic world's exact price levels and its declared decision grid.

    ``levels[instrument_id][day]`` is the exact price level of that day (``Decimal``, exact by
    construction); ``quote_volumes`` are the declared daily quote volumes; ``decision_days`` are the
    day indices whose 00:00 carries a decision.
    """

    universe_id: str
    day_dates: tuple[str, ...]
    levels: Mapping[str, tuple[Decimal, ...]]
    quote_volumes: Mapping[str, Fraction]
    decision_days: tuple[int, ...]
    ledger: tuple[LedgerEntry, ...]
    hourly_days: tuple[int, ...] | None = None

    @property
    def instruments(self) -> tuple[str, ...]:
        """The declared instrument ids, sorted (the PD5 ordering)."""
        return tuple(sorted(self.levels))

    @property
    def days(self) -> int:
        """The number of day rows."""
        return len(self.day_dates)

    def instant(self, day_index: int, hour: int) -> str:
        """The venue's millisecond UTC instant of one hour of one day."""
        return f"{self.day_dates[day_index]}T{hour:02d}:00:00.000Z"

    def close_time(self, day_index: int) -> str:
        """The D86 close time of a derived daily bar (``23:59:59.999Z``)."""
        return f"{self.day_dates[day_index]}T23:59:59.999Z"

    def bars_days(self) -> tuple[int, ...]:
        """The day indices whose 01:00/23:00 bars the hourly store carries.

        The hourly store is a store, not a decision list: a world may carry the bars of days outside
        its decision grid (the c3 world does; the C5 fixture's ``ze_bars_hourly.csv`` publishes the
        bars of a two-day window that includes one decision outside the ledger's grid). Defaults to
        the decision grid.
        """
        return self.decision_days if self.hourly_days is None else self.hourly_days

    def rendered_level(self, instrument_id: str, day_index: int) -> str:
        """The 12-significant-digit rendering of one day's price level."""
        return render_12_significant(self.levels[instrument_id][day_index])


def _daily_rows(tape: SyntheticTape) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for instrument_id in tape.instruments:
        symbol = instrument_id.split(":")[-1]
        rows.extend(
            (
                instrument_id,
                symbol,
                str(day),
                tape.day_dates[day],
                tape.rendered_level(instrument_id, day),
                render_fraction(tape.quote_volumes[instrument_id]),
                "24",
                tape.close_time(day),
                render_bool(True),
                "",
            )
            for day in range(tape.days)
        )
    return tuple(rows)


def _hourly_rows(tape: SyntheticTape) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for instrument_id in tape.instruments:
        symbol = instrument_id.split(":")[-1]
        for decision_day in tape.bars_days():
            previous = decision_day - 1
            signal = tape.rendered_level(instrument_id, previous)
            with localcontext(Context(prec=WORKING_PRECISION, rounding=ROUND_HALF_EVEN)):
                fill_level = (
                    tape.levels[instrument_id][previous]
                    * Decimal(TAPE_GAP.numerator)
                    / Decimal(TAPE_GAP.denominator)
                )
            fill = render_12_significant(fill_level)
            rows.append(
                (
                    instrument_id,
                    symbol,
                    tape.instant(previous, 23),
                    f"{tape.day_dates[previous]}T23:59:59.999Z",
                    signal,
                    signal,
                    signal,
                    signal,
                    render_fraction(HOURLY_VOLUME),
                    render_fraction(HOURLY_QUOTE_VOLUME),
                    "signal_price_bar",
                )
            )
            rows.append(
                (
                    instrument_id,
                    symbol,
                    tape.instant(decision_day, 1),
                    f"{tape.day_dates[decision_day]}T01:59:59.999Z",
                    fill,
                    fill,
                    fill,
                    fill,
                    render_fraction(HOURLY_VOLUME),
                    render_fraction(HOURLY_QUOTE_VOLUME),
                    "fill_bar",
                )
            )
    return tuple(rows)


def _funding_rows(
    tape: SyntheticTape, rate_of: Fraction | Mapping[str, Fraction]
) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for instrument_id in tape.instruments:
        rate = rate_of if isinstance(rate_of, Fraction) else rate_of[instrument_id]
        for day in range(1, tape.days):
            mark = tape.rendered_level(instrument_id, day - 1)
            with localcontext(Context(prec=WORKING_PRECISION, rounding=ROUND_HALF_EVEN)):
                alternative_level = tape.levels[instrument_id][day - 1] + Decimal(
                    MARK_DISLOCATION.numerator
                ) / Decimal(MARK_DISLOCATION.denominator)
            alternative = render_12_significant(alternative_level)
            rows.extend(
                (
                    instrument_id,
                    tape.instant(day, hour),
                    "8",
                    render_fraction(rate),
                    mark,
                    alternative,
                )
                for hour in SETTLEMENT_HOURS
            )
    return tuple(rows)


def _mark_rows(tape: SyntheticTape) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for instrument_id in tape.instruments:
        for day in range(1, tape.days):
            mark = tape.rendered_level(instrument_id, day - 1)
            rows.extend(
                (
                    instrument_id,
                    tape.instant(day, hour),
                    f"{tape.day_dates[day]}T{hour:02d}:59:59.999Z",
                    mark,
                    mark,
                )
                for hour in SETTLEMENT_HOURS
            )
    return tuple(rows)


def _membership_rows(tape: SyntheticTape) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for decision_day in tape.decision_days:
        cutoff = tape.close_time(decision_day - 1)
        for entry in tape.ledger:
            if entry.day_index != decision_day:
                continue
            rows.append(
                (
                    tape.universe_id,
                    tape.instant(decision_day, 0),
                    entry.instrument_id,
                    render_bool(entry.eligible),
                    str(entry.lagged_rank),
                    render_fraction(entry.lagged_median_daily_quote_volume),
                    entry.exclusion_reasons,
                    cutoff,
                )
            )
    return tuple(rows)


def tables_of(tape: SyntheticTape, *, rate_of: Fraction | Mapping[str, Fraction]) -> TableSet:
    """Emit the five M2 tables of a synthetic tape (with the declared funding rate)."""
    return TableSet(
        tables={
            "bars_daily": _daily_rows(tape),
            "bars_hourly": _hourly_rows(tape),
            "funding": _funding_rows(tape, rate_of),
            "hourly_mark_bars": _mark_rows(tape),
            "universe_member": _membership_rows(tape),
        }
    )
