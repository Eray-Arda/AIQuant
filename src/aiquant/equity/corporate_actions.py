"""Corporate-action evidence in the SimFin price export (WP4 audit items 1, 2 and 3; [G p.8]).

[G p.8]: "Use contemporaneous raw prices for a dollar-price filter ... Back-adjusted historical
price levels can change when a later split occurs; those levels must not retroactively determine
eligibility", and "Never use a dividend-adjusted return and add the same dividend again". This
module answers, from the export alone, whether raw closes can be reconstructed exactly and how
the vendor's ``Adj. Close`` relates to ``Close`` plus ``Dividend``. Everything is a pure function
of its arguments; nothing is tuned and no threshold is invented (deviations are reported, not
judged).

Design: ``specs/wp4_design.md`` section 4.6.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from statistics import median
from typing import Final

import polars as pl

__all__ = [
    "AdjCloseComparison",
    "ShareCountProfile",
    "SplitEvidence",
    "assess_split_unadjustment",
    "compare_adj_close",
    "max_price_decimals",
    "reconstruct_adj_close",
    "share_count_change_profile",
    "split_probe_continuity",
    "usable_quotes",
]

_SPLIT_COLUMN_RE: Final = re.compile(r"split|factor|ratio|corporate|action", re.IGNORECASE)
_PRICE_COLUMNS: Final = ("Open", "High", "Low", "Close", "Adj. Close")
_CENT: Final = 0.01


def usable_quotes(bars: pl.DataFrame) -> pl.DataFrame:
    """Bars with the price columns set to null where ``quote_status`` is not ``ok``.

    Consumers must read prices through this function: the vendor's zero encoding of "no quote"
    is a missing observation, never a price ([G p.7]).
    """
    ok = pl.col("quote_status") == "ok"
    return bars.with_columns(
        *(pl.when(ok).then(pl.col(c)).otherwise(None).alias(c) for c in _PRICE_COLUMNS)
    )


def max_price_decimals(values: pl.Series, *, cap: int = 6) -> int:
    """Largest number of decimal places (up to ``cap``) needed to represent the non-null values.

    Used to measure the price precision of the export (cents) without assuming it.
    """
    clean = values.drop_nulls().cast(pl.Float64)
    if clean.len() == 0:
        return 0
    for places in range(cap + 1):
        scaled = clean * (10**places)
        if bool(((scaled - scaled.round(0)).abs() < 1e-6).all()):
            return places
    return cap


@dataclass(frozen=True)
class SplitEvidence:
    """Whether the export lets raw closes be reconstructed exactly (audit item 1)."""

    columns_checked: tuple[str, ...]
    split_columns_found: tuple[str, ...]
    price_decimals: int
    exact_unadjustment_possible: bool
    reasons: tuple[str, ...]
    verdict: str


def assess_split_unadjustment(columns: Sequence[str], *, price_decimals: int) -> SplitEvidence:
    """Item 1: can the raw close be reconstructed exactly from this export?

    It cannot unless the export carries a split event or factor column. Even with an external
    factor, an adjusted price rounded to ``10**-price_decimals`` bounds the raw close only to
    within half a unit of that rounding times the cumulative split factor.
    """
    found = tuple(c for c in columns if _SPLIT_COLUMN_RE.search(c))
    reasons: list[str] = []
    if not found:
        reasons.append(
            "no split event or split factor column in the export (columns checked by name)"
        )
    unit = 10.0**-price_decimals
    reasons.append(
        f"adjusted prices are stored to {price_decimals} decimals (unit {unit:g}), so a raw close "
        "rebuilt with an external split factor F is only known to within half a unit times F"
    )
    reasons.append(
        "Close, Open, High, Low and Volume are split-adjusted to the download date; the adjustment "
        "date and ratio of any split are not recorded"
    )
    possible = bool(found)
    verdict = (
        "NOT POSSIBLE from the export: raw closes cannot be reconstructed exactly"
        if not possible
        else "split columns present: candidate reconstruction must be verified"
    )
    return SplitEvidence(
        columns_checked=tuple(columns),
        split_columns_found=found,
        price_decimals=price_decimals,
        exact_unadjustment_possible=possible,
        reasons=tuple(reasons),
        verdict=verdict,
    )


@dataclass(frozen=True)
class AdjCloseComparison:
    """Result of comparing ``Adj. Close`` with the Close + Dividend reconstruction (item 2).

    ``scale`` is the median vendor/reconstruction ratio: the vendor series is anchored at the
    download date, later than the last row of the file, so dividends after the file end rescale
    the whole series; the reconstruction is fitted by that single scale before the deviations are
    measured. ``max_abs_dev`` is in price units (USD per share), ``max_rel_dev`` a ratio.
    ``max_ratio_step_rel`` is the largest day-to-day relative change of the vendor/reconstruction
    ratio and ``max_ratio_step_date`` its date: a step marks a vendor adjustment that the
    Close + Dividend rule does not reproduce (for example a spin-off listed as a Dividend).
    ``max_dividend_over_prior_close`` is the largest ``Dividend / previous Close``.
    """

    n_obs: int
    n_dividend_events_used: int
    n_dividends_rounded_to_zero: int
    n_dividends_unusable: int
    scale: float
    last_row_vendor_over_close: float
    max_abs_dev: float
    max_rel_dev: float
    median_abs_dev: float
    max_ratio_step_rel: float
    max_ratio_step_date: date | None
    max_dividend_over_prior_close: float


def reconstruct_adj_close(
    close: Sequence[float], dividend: Sequence[float | None]
) -> tuple[list[float], int, int, int]:
    """Backward dividend adjustment: ``adj_t = close_t * prod_{s>t}(1 - div_s / close_{s-1})``.

    ``close`` and ``dividend`` are aligned and ordered by date ascending, quotes usable only.
    Returns ``(adj, events_used, dividends_rounded_to_zero, dividends_unusable)``; the last
    element of ``adj`` equals the last close (the series is anchored at its own end). A dividend
    at the first row, or one not smaller than the previous close, cannot form a factor and is
    counted as unusable. A dividend of exactly 0 is counted as rounded to zero (the vendor
    rounds adjusted dividends to cents) and adds no factor.
    """
    n = len(close)
    if len(dividend) != n:
        raise ValueError("close and dividend must have the same length")
    factors = [1.0] * n
    used = zero = unusable = 0
    for i in range(n):
        div = dividend[i]
        if div is None:
            continue
        if div == 0:
            zero += 1
            continue
        if i == 0 or close[i - 1] <= 0 or div < 0 or div >= close[i - 1]:
            unusable += 1
            continue
        factors[i] = 1.0 - div / close[i - 1]
        used += 1
    adj = [0.0] * n
    cumulative = 1.0
    for i in range(n - 1, -1, -1):
        adj[i] = close[i] * cumulative
        cumulative *= factors[i]
    return adj, used, zero, unusable


def compare_adj_close(
    dates: Sequence[date],
    close: Sequence[float],
    dividend: Sequence[float | None],
    vendor_adj: Sequence[float],
) -> AdjCloseComparison:
    """Compare the vendor ``Adj. Close`` with the scale-anchored reconstruction (item 2).

    Raises:
        ValueError: fewer than one usable observation, or unequal lengths.
    """
    if not (len(dates) == len(close) == len(vendor_adj) == len(dividend)):
        raise ValueError("dates, close, dividend and vendor_adj must have the same length")
    adj, used, zero, unusable = reconstruct_adj_close(close, dividend)
    ratios = [v / a for v, a in zip(vendor_adj, adj, strict=True) if a > 0 and v > 0]
    if not ratios:
        raise ValueError("no usable observations to compare")
    scale = median(ratios)
    abs_dev = [abs(a * scale - v) for a, v in zip(adj, vendor_adj, strict=True)]
    rel_dev = [d / v for d, v in zip(abs_dev, vendor_adj, strict=True) if v > 0]
    step = 0.0
    step_date: date | None = None
    previous: float | None = None
    for day, vendor, rebuilt in zip(dates, vendor_adj, adj, strict=True):
        if rebuilt <= 0 or vendor <= 0:
            previous = None
            continue
        ratio = vendor / rebuilt
        if previous is not None and abs(ratio / previous - 1.0) > step:
            step = abs(ratio / previous - 1.0)
            step_date = day
        previous = ratio
    yields = [
        d / close[i - 1]
        for i, d in enumerate(dividend)
        if d is not None and d > 0 and i > 0 and close[i - 1] > 0
    ]
    return AdjCloseComparison(
        n_obs=len(close),
        n_dividend_events_used=used,
        n_dividends_rounded_to_zero=zero,
        n_dividends_unusable=unusable,
        scale=scale,
        last_row_vendor_over_close=vendor_adj[-1] / close[-1] if close[-1] > 0 else float("nan"),
        max_abs_dev=max(abs_dev),
        max_rel_dev=max(rel_dev) if rel_dev else float("nan"),
        median_abs_dev=median(abs_dev),
        max_ratio_step_rel=step,
        max_ratio_step_date=step_date,
        max_dividend_over_prior_close=max(yields) if yields else 0.0,
    )


def split_probe_continuity(
    dates: Sequence[date], close: Sequence[float], probe_date: date
) -> float | None:
    """Percentile (0 to 100) of the absolute close-to-close return on ``probe_date`` within the
    same series' own history; ``None`` if the date or its predecessor is not usable.

    A reported split that the adjusted ``Close`` has absorbed shows an ordinary percentile; an
    unadjusted split would show a return near the extreme of the history. Returns a rank
    statistic, not a price.
    """
    returns: dict[date, float] = {}
    for i in range(1, len(close)):
        if close[i - 1] > 0 and close[i] > 0:
            returns[dates[i]] = abs(close[i] / close[i - 1] - 1.0)
    if probe_date not in returns:
        return None
    target = returns[probe_date]
    below = sum(1 for r in returns.values() if r <= target)
    return 100.0 * below / len(returns)


@dataclass(frozen=True)
class ShareCountProfile:
    """Descriptive profile of changes in the daily ``Shares Outstanding`` field (item 3).

    ``ratio_buckets`` counts consecutive-value changes (non-null, different) by new/old ratio;
    the bins are descriptive, not decision thresholds.
    """

    rows: int
    null_rows: int
    ids_with_any_value: int
    ids_with_change: int
    change_events: int
    ratio_buckets: dict[str, int]
    large_changes_with_continuous_price: int


_RATIO_BINS: Final = (
    ("lt_0.5", 0.0, 0.5),
    ("0.5_to_0.9", 0.5, 0.9),
    ("0.9_to_1.1", 0.9, 1.1),
    ("1.1_to_2", 1.1, 2.0),
    ("ge_2", 2.0, float("inf")),
)


def share_count_change_profile(bars: pl.DataFrame) -> ShareCountProfile:
    """Profile the changes of ``Shares Outstanding`` per SimFinId (usable quotes for prices).

    A "large change with continuous price" is a change whose ratio is below 0.5 or at least 2
    while the close-to-close move of the same day is within a factor of two either way: a real
    split would move the unadjusted price, and the export's prices are already split-adjusted, so
    such jumps are share-count data events (issuance, class changes, errors) rather than splits.
    The bins and the factor-of-two test are descriptive.
    """
    frame = (
        usable_quotes(bars)
        .select("SimFinId", "Date", "Close", "Shares Outstanding")
        .sort(["SimFinId", "Date"])
    )
    stepped = (
        frame.filter(pl.col("Shares Outstanding").is_not_null())
        .with_columns(
            prev=pl.col("Shares Outstanding").shift(1).over("SimFinId"),
            close_prev=pl.col("Close").shift(1).over("SimFinId"),
        )
        .filter(pl.col("prev").is_not_null() & (pl.col("Shares Outstanding") != pl.col("prev")))
        .filter(pl.col("prev") > 0)
        .with_columns(ratio=pl.col("Shares Outstanding") / pl.col("prev"))
    )
    buckets: dict[str, int] = {}
    for name, low, high in _RATIO_BINS:
        buckets[name] = stepped.filter((pl.col("ratio") >= low) & (pl.col("ratio") < high)).height
    continuous = stepped.filter(
        ((pl.col("ratio") < 0.5) | (pl.col("ratio") >= 2.0))
        & pl.col("Close").is_not_null()
        & pl.col("close_prev").is_not_null()
        & (pl.col("close_prev") > 0)
        & ((pl.col("Close") / pl.col("close_prev")) > 0.5)
        & ((pl.col("Close") / pl.col("close_prev")) < 2.0)
    ).height
    per_id = frame.group_by("SimFinId").agg(
        has_value=pl.col("Shares Outstanding").is_not_null().any(),
    )
    changed_ids = stepped.select("SimFinId").unique().height
    return ShareCountProfile(
        rows=frame.height,
        null_rows=int(frame["Shares Outstanding"].null_count()),
        ids_with_any_value=int(per_id["has_value"].sum()),
        ids_with_change=changed_ids,
        change_events=stepped.height,
        ratio_buckets=buckets,
        large_changes_with_continuous_price=continuous,
    )
