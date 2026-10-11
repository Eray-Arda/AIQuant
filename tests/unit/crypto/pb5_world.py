"""A tiny synthetic crypto world for the PB5 unit tests (the ``wp11_world.py`` precedent).

The builder makes the smallest world each rule needs: daily bars (with a configurable tape),
one hourly bar at every 01:00 instant (the PD20 fill), one funding settlement per day and the
fixture world's terms (lot step 1/1000, minimum notional 10).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
)

__all__ = ["tiny_world"]

FIRST_DAY = date(2026, 1, 1)


def tiny_world(
    parameters: BaselineParameters,
    *,
    days: int,
    symbols: tuple[str, ...] = ("AAAUSDT", "BBBUSDT"),
    with_spot: bool = False,
    flat: tuple[str, ...] = (),
    signed: tuple[str, ...] = (),
    old_step: tuple[str, ...] = (),
    mark_source: str = "daily",
    funding_plan: tuple[Fraction, ...] | None = None,
) -> BaselineInputs:
    """A minimal world of ``days`` daily bars per instrument.

    The tape: ``AAAUSDT`` and the ``signed`` symbols alternate +1 %/+2 % a day (a positive trend
    signal with a non-zero return variance); a symbol in ``old_step`` steps once inside the 90-day
    signal window and outside the 30-day volatility window; every other symbol is flat. ``flat`` and
    ``old_step`` name extra symbols to add. ``funding_plan`` gives the per-day rate (default +1 bp;
    a plan that turns negative closes an open carry).
    """
    daily: dict[str, list[DailyBar]] = {}
    hourly: dict[str, list[HourlyBar]] = {}
    funding: dict[str, list[FundingRow]] = {}
    terms: dict[str, InstrumentTerms] = {}
    ids: list[str] = []
    for symbol in (*symbols, *flat, *signed, *old_step):
        instrument_id = f"binance_usdm:{symbol}"
        if instrument_id in ids:
            continue
        ids.append(instrument_id)
        close = Fraction(100)
        bars: list[DailyBar] = []
        for offset in range(days):
            if symbol == "AAAUSDT" or symbol in signed:
                close = close * (Fraction(101, 100) if offset % 2 == 0 else Fraction(102, 100))
            elif symbol in old_step and offset == max(days - 60, 0):
                close = close * Fraction(101, 100)
            bars.append(
                DailyBar(
                    instrument_id=instrument_id,
                    day_utc=FIRST_DAY + timedelta(days=offset),
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                    hours_present=24,
                    usable=True,
                )
            )
        daily[instrument_id] = bars
        hourly[instrument_id] = [
            HourlyBar(
                instrument_id=instrument_id,
                open_time_utc=datetime.combine(bar.day_utc, time(1), tzinfo=UTC),
                close_time_utc=datetime.combine(bar.day_utc, time(1, 59, 59), tzinfo=UTC),
                open_usd=bar.close_usd,
                close_usd=bar.close_usd,
                quote_volume_usd=Fraction(1_000_000),
            )
            for bar in bars
        ]
        funding[instrument_id] = [
            FundingRow(
                instrument_id=instrument_id,
                calc_time_utc=datetime.combine(
                    FIRST_DAY + timedelta(days=offset), time(8), tzinfo=UTC
                ),
                interval_hours=8,
                rate_decimal=(
                    funding_plan[offset] if funding_plan is not None else Fraction(1, 10_000)
                ),
            )
            for offset in range(min(days, len(funding_plan) if funding_plan is not None else days))
        ]
        terms[instrument_id] = InstrumentTerms(
            instrument_id=instrument_id,
            symbol=symbol,
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            funding_interval_hours=8,
        )
    if with_spot:
        spot_id = "binance_spot:BTCUSDT_SPOT"
        ids.append(spot_id)
        daily[spot_id] = daily["binance_usdm:BTCUSDT"]
        hourly[spot_id] = [
            HourlyBar(
                instrument_id=spot_id,
                open_time_utc=bar.open_time_utc,
                close_time_utc=bar.close_time_utc,
                open_usd=bar.open_usd,
                close_usd=bar.close_usd,
                quote_volume_usd=bar.quote_volume_usd,
            )
            for bar in hourly["binance_usdm:BTCUSDT"]
        ]
        terms[spot_id] = InstrumentTerms(
            instrument_id=spot_id,
            symbol="BTCUSDT_SPOT",
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            is_spot=True,
        )
    eligibility = {
        FIRST_DAY + timedelta(days=offset): tuple(ids) for offset in range(1, max(days, 2))
    }
    return BaselineInputs(
        daily_bars=MappingProxyType({name: tuple(values) for name, values in daily.items()}),
        hourly_bars=MappingProxyType({name: tuple(values) for name, values in hourly.items()}),
        mark_bars=MappingProxyType({}),
        funding=MappingProxyType({name: tuple(values) for name, values in funding.items()}),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source=mark_source,
    )
