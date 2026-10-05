"""Synthetic bar generators for the split-detection and liquidity tests (fictional values)."""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import polars as pl
import pytest

START = date(2022, 1, 3)


def business_days(n: int, start: date = START) -> list[date]:
    """``n`` consecutive Monday-to-Friday dates (no holidays: detection never reads a calendar)."""
    out: list[date] = []
    day = start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


@dataclass(frozen=True)
class Synthetic:
    """One generated security: the bar frame plus the ground truth that produced it."""

    frame: pl.DataFrame
    dates: list[date]
    adj_volume: list[int]
    adj_close: list[float]
    raw_close_cents: list[int]
    cum_factor: list[int]


def make_series(
    *,
    simfin_id: int = 1,
    ticker: str = "SYN",
    n: int = 160,
    splits: Sequence[tuple[int, int]] = (),
    post_export_factor: int = 1,
    seed: int = 7,
    volume_low: int = 20_000,
    volume_high: int = 900_000,
    adjust_close: bool = True,
    start: date = START,
) -> Synthetic:
    """A security with forward splits ``(index of the first post-split row, factor)``.

    Raw volumes are random integers (the economic volume is the same before and after a split);
    the vendor-style adjusted volume is raw x the cumulative factor of the splits still to come
    (times ``post_export_factor``, a split after the file end).
    Prices follow a random walk in economic terms; the raw price is that times the cumulative
    factor; the adjusted close is the raw price divided by the factor, rounded half up to cents.
    ``adjust_close=False`` emits the raw price instead (an unadjusted series).
    """
    rng = random.Random(seed)  # noqa: S311
    dates = business_days(n, start)
    cum = [post_export_factor] * n
    for index, factor in splits:
        for t in range(index):
            cum[t] *= factor
    economic = 100.0
    adj_volume: list[int] = []
    adj_close: list[float] = []
    raw_cents: list[int] = []
    for t in range(n):
        economic *= 1.0 + rng.uniform(-0.02, 0.02)
        raw_c = round(economic * cum[t] * 100)
        raw_cents.append(raw_c)
        adj_c = (2 * raw_c + cum[t]) // (2 * cum[t])  # half-up division
        adj_close.append((adj_c if adjust_close else raw_c) / 100.0)
        # constant economic volume: raw (then-current) shares shrink as the factor grows
        adj_volume.append(rng.randint(volume_low // cum[t], volume_high // cum[t]) * cum[t])
    frame = frame_from(simfin_id, ticker, dates, adj_close, adj_volume)
    return Synthetic(frame, dates, adj_volume, adj_close, raw_cents, cum)


def frame_from(
    simfin_id: int,
    ticker: str,
    dates: Sequence[date],
    close: Sequence[float],
    volume: Sequence[int],
    status: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Normalized-bar-shaped frame (``quote_status`` ``ok`` unless given)."""
    states = list(status) if status is not None else ["ok"] * len(dates)
    return pl.DataFrame(
        {
            "SimFinId": [simfin_id] * len(dates),
            "Ticker": [ticker] * len(dates),
            "Date": list(dates),
            "Close": list(close),
            "Volume": list(volume),
            "quote_status": states,
            "missing_reason": [None if s == "ok" else "unknown" for s in states],
            "missing_detail": [
                None if s == "ok" else "zero_ohlc_with_positive_volume" for s in states
            ],
        },
        schema={
            "SimFinId": pl.Int64,
            "Ticker": pl.Utf8,
            "Date": pl.Date,
            "Close": pl.Float64,
            "Volume": pl.Int64,
            "quote_status": pl.Utf8,
            "missing_reason": pl.Utf8,
            "missing_detail": pl.Utf8,
        },
    )


@pytest.fixture
def series() -> Callable[..., Synthetic]:
    return make_series
