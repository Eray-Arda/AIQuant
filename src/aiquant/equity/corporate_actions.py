"""Corporate-action evidence in the SimFin price export (WP4 audit items 1, 2 and 3; [G p.8]).

[G p.8]: "Use contemporaneous raw prices for a dollar-price filter ... Back-adjusted historical
price levels can change when a later split occurs; those levels must not retroactively determine
eligibility", and "Never use a dividend-adjusted return and add the same dividend again". This
module answers, from the export alone, whether raw closes can be reconstructed exactly and how
the vendor's ``Adj. Close`` relates to ``Close`` plus ``Dividend``. Everything is a pure function
of its arguments; nothing is tuned and no threshold is invented (deviations are reported, not
judged).

D41 (supersedes D40): the export carries no split column, but the split-adjusted daily ``Volume``
keeps an exact integer signature of every forward split: before a split of factor N the adjusted
volumes are the raw (integer) volumes times the cumulative factor of the splits still to come, so
every pre-split adjusted volume is an integer multiple of that factor, and the first post-split
row breaks the divisibility. :func:`detect_splits` finds these runs (conservatively: a minimum
run length, a post-break window, a no-N-fold-step check on the adjusted ``Close``, round-lot and
level-consistency checks), :func:`reconstruct_raw_close` rebuilds ``raw_close = Close x
cumulative factor`` with the cent-rounding band, and anything it cannot support is flagged
``unsupported_split_pattern`` and never guessed. Reconstructed raw prices are for the price screen
ONLY; returns use the adjusted series.

Design: ``specs/wp4_design.md`` sections 4.6 and 4.8.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from statistics import median
from typing import Final

import numpy as np
import polars as pl
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

__all__ = [
    "CENT_HALF_WIDTH_USD",
    "DATE_UNCERTAINTY_ALPHA",
    "MIN_DIVISIBLE_RUN",
    "POST_WINDOW_ALPHA",
    "PRICE_SCREEN_MINIMUM_USD",
    "RAW_CLOSE_SCHEMA",
    "ROUND_LOT_SHARES",
    "SPLIT_EVENT_SCHEMA",
    "AdjCloseComparison",
    "ShareCountProfile",
    "SplitDetection",
    "SplitEvent",
    "SplitEvidence",
    "assess_split_unadjustment",
    "compare_adj_close",
    "detect_security_splits",
    "detect_splits",
    "divisibility_false_positive_profile",
    "max_price_decimals",
    "price_screen_expr",
    "price_screen_status",
    "reconstruct_adj_close",
    "reconstruct_raw_close",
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
    approximate_reconstruction_possible: bool
    reasons: tuple[str, ...]
    verdict: str


def assess_split_unadjustment(columns: Sequence[str], *, price_decimals: int) -> SplitEvidence:
    """Item 1: can the raw close be reconstructed from this export?

    EXACT un-adjustment is impossible unless the export carries a split event or factor column,
    and even then an adjusted price rounded to ``10**-price_decimals`` bounds the raw close only
    to within half a unit of that rounding times the cumulative split factor. An APPROXIMATE
    reconstruction within that cent-rounding band is possible when the export has the daily
    ``Volume`` and ``Close`` columns: splits are detected from adjusted-volume divisibility (D41,
    :func:`detect_splits`) and the factor is verified outside the export.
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
    approximate = "Volume" in columns and "Close" in columns
    if possible:
        verdict = "split columns present: candidate reconstruction must be verified"
    elif approximate:
        verdict = (
            "exact un-adjustment impossible; approximate reconstruction within a cent-rounding "
            "band is possible (splits detected from adjusted-volume divisibility, D41; "
            "raw close = Close x cumulative factor, band 0.005 x factor)"
        )
    else:
        verdict = "exact un-adjustment impossible and no volume column to detect splits from"
    return SplitEvidence(
        columns_checked=tuple(columns),
        split_columns_found=found,
        price_decimals=price_decimals,
        exact_unadjustment_possible=possible,
        approximate_reconstruction_possible=approximate,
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


# ---------------------------------------------------------------------------------------------
# D41: split detection from adjusted-volume divisibility, raw-close reconstruction
# ---------------------------------------------------------------------------------------------

#: Minimum run of consecutive positive-volume usable rows that must all be integer multiples of
#: the cumulative factor before a break counts as a split, and minimum number of rows after the
#: break needed to read the post-split level. ENGINEERING DEFAULT, not a research threshold
#: (decision log D42): one row divisible by a factor N happens by chance with probability about
#: 1/N, so a run of 60 rows has chance probability N**-60 (below 1e-18 for N=2) under random raw
#: volumes; the measured false-positive floor is reported by
#: :func:`divisibility_false_positive_profile` in every audit.
MIN_DIVISIBLE_RUN: Final = 60
#: Significance level of the post-window consistency test: after a split of factor N a post row is
#: divisible by chance with probability about 1/N, so the non-divisible count of the first
#: ``MIN_DIVISIBLE_RUN`` post rows is Binomial(run, 1 - 1/N); a count whose lower-tail probability
#: is below this level means divisibility simply continues (not a split). ENGINEERING DEFAULT
#: (decision log D42).
POST_WINDOW_ALPHA: Final = 1e-3
#: US round lot: a factor that is a multiple of 100 cannot be told apart from round-lot-only
#: reporting (every volume a multiple of 100), so it is flagged, never accepted.
ROUND_LOT_SHARES: Final = 100
#: Probability level that sets how many rows before a detected break may already be post-split
#: although their volume happens to be divisible (each such row has probability about 1/N):
#: rows = ceil(log(1/alpha) / log(N)). ENGINEERING DEFAULT (decision log D42).
DATE_UNCERTAINTY_ALPHA: Final = 1e-3
#: The vendor rounds adjusted prices to cents, so ``raw = adjusted x F`` is known to within half a
#: cent times F ([G p.8]: adjusted levels are not raw prices).
CENT_HALF_WIDTH_USD: Final = 0.005
#: Prior-raw-close minimum of the suggested liquid diagnostic screen, [G p.9] ("prior raw close
#: >= $5").
PRICE_SCREEN_MINIMUM_USD: Final = 5.0

SPLIT_EVENT_SCHEMA: Final[dict[str, pl.DataType | type[pl.DataType]]] = {
    "security_id": pl.Utf8,
    "simfin_id": pl.Int64,
    "ticker": pl.Utf8,
    "detection_basis": pl.Utf8,
    "event_kind": pl.Utf8,
    "status": pl.Utf8,
    "unsupported_reason": pl.Utf8,
    "effective_date": pl.Date,
    "effective_date_basis": pl.Utf8,
    "factor": pl.Int64,
    "cum_factor_before": pl.Int64,
    "cum_factor_after": pl.Int64,
    "pre_run_rows": pl.Int64,
    "pre_run_start_date": pl.Date,
    "pre_run_gcd": pl.Int64,
    "post_window_rows": pl.Int64,
    "post_window_gcd": pl.Int64,
    "post_window_non_divisible_rows": pl.Int64,
    "log10_p_chance_pre_run": pl.Float64,
    "p_effective_date_earlier": pl.Float64,
    "date_uncertainty_rows": pl.Int64,
    "uncertain_from_date": pl.Date,
    "close_min_ratio_in_window": pl.Float64,
    "close_n_fold_step": pl.Boolean,
}

_ACCEPTED: Final = "accepted"
_UNSUPPORTED: Final = "unsupported_split_pattern"
_BASIS_VOLUME: Final = "volume_divisibility"
_BASIS_PRICE: Final = "close_price_parity"
_DATE_BASIS_BREAK: Final = "first_non_divisible_row_upper_bound"
_DATE_BASIS_AFTER_EXPORT: Final = "after_export_last_date_undated"

IntArray = NDArray[np.int64]


@dataclass(frozen=True)
class SplitEvent:
    """One detected split pattern of one security (accepted or flagged unsupported).

    ``effective_date`` is the FIRST usable row at which divisibility by the pre-split level fails:
    an upper bound of the true effective date (each earlier post-split row is divisible by chance
    with probability ``p_effective_date_earlier`` = 1/factor, so the true date can precede it by a
    few sessions; ``uncertain_from_date`` bounds that window at probability
    :data:`DATE_UNCERTAINTY_ALPHA`). ``None`` means the factor holds for the whole file (a split
    after the file end that the download-date anchoring already applied). ``cum_factor_before`` is
    the cumulative factor of the splits at and after this event (the gcd of the pre-split run);
    ``cum_factor_after`` the gcd of the post-split window. ``factor`` = before / after.
    """

    simfin_id: int
    ticker: str | None
    detection_basis: str
    event_kind: str
    status: str
    unsupported_reason: str | None
    effective_date: date | None
    effective_date_basis: str
    factor: int | None
    cum_factor_before: int | None
    cum_factor_after: int | None
    pre_run_rows: int
    pre_run_start_date: date | None
    pre_run_gcd: int | None
    post_window_rows: int
    post_window_gcd: int | None
    post_window_non_divisible_rows: int | None
    log10_p_chance_pre_run: float | None
    p_effective_date_earlier: float | None
    date_uncertainty_rows: int | None
    uncertain_from_date: date | None
    close_min_ratio_in_window: float | None
    close_n_fold_step: bool | None

    def to_row(self) -> dict[str, object]:
        """Row of :data:`SPLIT_EVENT_SCHEMA`."""
        return {
            "security_id": f"simfin:{self.simfin_id}",
            "simfin_id": self.simfin_id,
            "ticker": self.ticker,
            "detection_basis": self.detection_basis,
            "event_kind": self.event_kind,
            "status": self.status,
            "unsupported_reason": self.unsupported_reason,
            "effective_date": self.effective_date,
            "effective_date_basis": self.effective_date_basis,
            "factor": self.factor,
            "cum_factor_before": self.cum_factor_before,
            "cum_factor_after": self.cum_factor_after,
            "pre_run_rows": self.pre_run_rows,
            "pre_run_start_date": self.pre_run_start_date,
            "pre_run_gcd": self.pre_run_gcd,
            "post_window_rows": self.post_window_rows,
            "post_window_gcd": self.post_window_gcd,
            "post_window_non_divisible_rows": self.post_window_non_divisible_rows,
            "log10_p_chance_pre_run": self.log10_p_chance_pre_run,
            "p_effective_date_earlier": self.p_effective_date_earlier,
            "date_uncertainty_rows": self.date_uncertainty_rows,
            "uncertain_from_date": self.uncertain_from_date,
            "close_min_ratio_in_window": self.close_min_ratio_in_window,
            "close_n_fold_step": self.close_n_fold_step,
        }


@dataclass(frozen=True)
class SecuritySplits:
    """Detection result of one security: events plus how much evidence there was."""

    simfin_id: int
    ticker: str | None
    evidence_rows: int
    assessable: bool
    events: tuple[SplitEvent, ...]


def _window_gcd(values: IntArray, k: int) -> IntArray:
    """gcd of every window of ``k`` consecutive values (``len(values) - k + 1`` windows)."""
    windows = sliding_window_view(values, k)
    return np.asarray(np.gcd.reduce(windows, axis=1), dtype=np.int64)


def _first_break(values: IntArray, start: int, level: int) -> int:
    """Index of the first value at or after ``start`` not divisible by ``level`` (len if none)."""
    rest = values[start:]
    bad = np.flatnonzero(rest % level != 0)
    return start + int(bad[0]) if bad.size else int(values.size)


def _tail_rows(factor: int) -> int:
    return max(1, math.ceil(math.log(1.0 / DATE_UNCERTAINTY_ALPHA) / math.log(factor)))


def _close_step(
    dates: Sequence[date],
    close: Sequence[float],
    from_date: date,
    to_date: date,
    factor: int,
) -> tuple[float | None, bool | None]:
    """Smallest close-to-close ratio of the usable rows dated ``from_date..to_date`` and whether
    it is an N-fold step, i.e. closer to ``1/factor`` than to 1 in log terms (ratio below
    ``factor ** -0.5``). ``(None, None)`` if the window holds no consecutive pair."""
    smallest: float | None = None
    for k in range(1, len(dates)):
        if from_date <= dates[k] <= to_date and close[k - 1] > 0 and close[k] > 0:
            ratio = close[k] / close[k - 1]
            if smallest is None or ratio < smallest:
                smallest = ratio
    if smallest is None:
        return None, None
    return smallest, smallest * smallest * factor <= 1.0


def _unsupported(
    simfin_id: int,
    ticker: str | None,
    basis: str,
    kind: str,
    reason: str,
    *,
    effective_date: date | None,
    pre_run_rows: int,
    pre_run_start: date | None,
    pre_run_gcd: int | None,
    post_rows: int = 0,
    post_gcd: int | None = None,
    factor: int | None = None,
    before: int | None = None,
    after: int | None = None,
) -> SplitEvent:
    return SplitEvent(
        simfin_id=simfin_id,
        ticker=ticker,
        detection_basis=basis,
        event_kind=kind,
        status=_UNSUPPORTED,
        unsupported_reason=reason,
        effective_date=effective_date,
        effective_date_basis=_DATE_BASIS_BREAK if effective_date else _DATE_BASIS_AFTER_EXPORT,
        factor=factor,
        cum_factor_before=before,
        cum_factor_after=after,
        pre_run_rows=pre_run_rows,
        pre_run_start_date=pre_run_start,
        pre_run_gcd=pre_run_gcd,
        post_window_rows=post_rows,
        post_window_gcd=post_gcd,
        post_window_non_divisible_rows=None,
        log10_p_chance_pre_run=None,
        p_effective_date_earlier=None,
        date_uncertainty_rows=None,
        uncertain_from_date=None,
        close_min_ratio_in_window=None,
        close_n_fold_step=None,
    )


def _volume_events(
    simfin_id: int,
    ticker: str | None,
    dates: Sequence[date],
    close: Sequence[float],
    volume: IntArray,
    min_run: int,
) -> list[SplitEvent]:
    """Volume-divisibility segmentation of one security (see :func:`detect_security_splits`)."""
    evidence = np.flatnonzero(volume > 0)
    v = volume[evidence]
    n = int(v.size)
    k = min_run
    ev_dates = [dates[int(r)] for r in evidence]
    g = _window_gcd(v, k)
    windows = int(g.size)
    events: list[SplitEvent] = []
    i = 0
    contiguous_at = 0
    while i < windows:
        level = int(g[i])
        if level < 2:
            i += 1
            continue
        j = _first_break(v, i + k, level)
        run_rows = j - i
        run_start = ev_dates[i]
        break_date = ev_dates[j] if j < n else None
        # a divisible run after rows that were not divisible: the cumulative factor went UP over
        # time, which no forward split does (reverse split, regime change, thin trading)
        level_up = i != contiguous_at
        if j >= n:
            terminal = _terminal_event(simfin_id, ticker, level, run_rows, run_start)
            events.append(_flag_level_increase(terminal) if level_up else terminal)
            break
        post_rows = n - j
        if post_rows < k:
            short = _unsupported(
                simfin_id,
                ticker,
                _BASIS_VOLUME,
                "forward_split",
                "insufficient_post_window",
                effective_date=break_date,
                pre_run_rows=run_rows,
                pre_run_start=run_start,
                pre_run_gcd=level,
                post_rows=post_rows,
                before=level,
            )
            events.append(_flag_level_increase(short) if level_up else short)
            break
        post_level = int(g[j])
        if level % post_level != 0:
            event = _unsupported(
                simfin_id,
                ticker,
                _BASIS_VOLUME,
                "forward_split",
                "inconsistent_levels",
                effective_date=break_date,
                pre_run_rows=run_rows,
                pre_run_start=run_start,
                pre_run_gcd=level,
                post_rows=k,
                post_gcd=post_level,
                before=level,
                after=post_level,
            )
        else:
            event = _forward_event(
                simfin_id,
                ticker,
                ev_dates,
                dates,
                close,
                i,
                j,
                level,
                post_level,
                int(np.count_nonzero(v[j : j + k] % level != 0)),
                k,
            )
        events.append(_flag_level_increase(event) if level_up else event)
        contiguous_at = j if post_level >= 2 else -1
        i = j
    return events


def _flag_level_increase(event: SplitEvent) -> SplitEvent:
    return replace(event, status=_UNSUPPORTED, unsupported_reason="level_increase")


def _binomial_cdf(successes: int, trials: int, p: float) -> float:
    """P(X <= successes) for X ~ Binomial(trials, p), summed exactly term by term."""
    total = 0.0
    for x in range(successes + 1):
        total += math.comb(trials, x) * p**x * (1.0 - p) ** (trials - x)
    return min(1.0, total)


def _terminal_event(
    simfin_id: int, ticker: str | None, level: int, run_rows: int, run_start: date
) -> SplitEvent:
    if level % ROUND_LOT_SHARES == 0:
        return _unsupported(
            simfin_id,
            ticker,
            _BASIS_VOLUME,
            "post_export_split",
            "round_lot_ambiguous",
            effective_date=None,
            pre_run_rows=run_rows,
            pre_run_start=run_start,
            pre_run_gcd=level,
            factor=level,
            before=level,
            after=1,
        )
    return SplitEvent(
        simfin_id=simfin_id,
        ticker=ticker,
        detection_basis=_BASIS_VOLUME,
        event_kind="post_export_split",
        status=_ACCEPTED,
        unsupported_reason=None,
        effective_date=None,
        effective_date_basis=_DATE_BASIS_AFTER_EXPORT,
        factor=level,
        cum_factor_before=level,
        cum_factor_after=1,
        pre_run_rows=run_rows,
        pre_run_start_date=run_start,
        pre_run_gcd=level,
        post_window_rows=0,
        post_window_gcd=None,
        post_window_non_divisible_rows=None,
        log10_p_chance_pre_run=-run_rows * math.log10(level),
        p_effective_date_earlier=None,
        date_uncertainty_rows=None,
        uncertain_from_date=None,
        close_min_ratio_in_window=None,
        close_n_fold_step=None,
    )


def _forward_event(
    simfin_id: int,
    ticker: str | None,
    ev_dates: Sequence[date],
    dates: Sequence[date],
    close: Sequence[float],
    run_start_idx: int,
    break_idx: int,
    level: int,
    post_level: int,
    non_divisible: int,
    k: int,
) -> SplitEvent:
    factor = level // post_level
    run_rows = break_idx - run_start_idx
    tail = _tail_rows(factor)
    uncertain_idx = max(run_start_idx, break_idx - tail)
    effective = ev_dates[break_idx]
    uncertain_from = ev_dates[uncertain_idx]
    ratio, n_fold = _close_step(dates, close, uncertain_from, effective, factor)
    reason: str | None = None
    if factor % ROUND_LOT_SHARES == 0:
        reason = "round_lot_ambiguous"
    elif _binomial_cdf(non_divisible, k, 1.0 - 1.0 / factor) < POST_WINDOW_ALPHA:
        # after a real split each post row is divisible with probability about 1/factor; a post
        # window that is almost always divisible means the "run" was a trait of the series
        reason = "post_window_too_divisible"
    elif n_fold is None:
        reason = "close_step_not_checkable"
    elif n_fold:
        reason = "close_n_fold_step"
    return SplitEvent(
        simfin_id=simfin_id,
        ticker=ticker,
        detection_basis=_BASIS_VOLUME,
        event_kind="forward_split",
        status=_UNSUPPORTED if reason else _ACCEPTED,
        unsupported_reason=reason,
        effective_date=effective,
        effective_date_basis=_DATE_BASIS_BREAK,
        factor=factor,
        cum_factor_before=level,
        cum_factor_after=post_level,
        pre_run_rows=run_rows,
        pre_run_start_date=ev_dates[run_start_idx],
        pre_run_gcd=level,
        post_window_rows=k,
        post_window_gcd=post_level,
        post_window_non_divisible_rows=non_divisible,
        log10_p_chance_pre_run=-run_rows * math.log10(level),
        p_effective_date_earlier=1.0 / factor,
        date_uncertainty_rows=tail,
        uncertain_from_date=uncertain_from,
        close_min_ratio_in_window=ratio,
        close_n_fold_step=n_fold,
    )


def _price_parity_events(
    simfin_id: int,
    ticker: str | None,
    dates: Sequence[date],
    close: Sequence[float],
    min_run: int,
) -> list[SplitEvent]:
    """Reverse-split signature: a reverse split of 1:M multiplies every pre-split adjusted price
    by M, so the pre-split ``Close`` in cents is a multiple of M. A run of ``min_run`` usable
    rows whose Close cents share a factor of at least 2 and then break is flagged. It is a flag
    only: the pattern also occurs for penny stocks, nickel-quoted names and stuck prices, so it is
    never used to reconstruct anything."""
    cents = np.rint(np.asarray(close, dtype=np.float64) * 100.0).astype(np.int64)
    n = int(cents.size)
    if n < min_run:
        return []
    g = _window_gcd(cents, min_run)
    events: list[SplitEvent] = []
    i = 0
    while i < int(g.size):
        level = int(g[i])
        if level < 2:
            i += 1
            continue
        j = _first_break(cents, i + min_run, level)
        if j >= n:
            break
        events.append(
            _unsupported(
                simfin_id,
                ticker,
                _BASIS_PRICE,
                "reverse_split_signature",
                "reverse_split_price_parity",
                effective_date=dates[j],
                pre_run_rows=j - i,
                pre_run_start=dates[i],
                pre_run_gcd=level,
            )
        )
        i = j
    return events


def detect_security_splits(
    simfin_id: int,
    ticker: str | None,
    dates: Sequence[date],
    close: Sequence[float],
    volume: Sequence[int],
    *,
    min_run: int = MIN_DIVISIBLE_RUN,
) -> SecuritySplits:
    """Detect splits of one security from its USABLE quote rows (zero-OHLC rows are not passed).

    Args:
        dates: usable-quote dates, ascending and unique.
        close: split-adjusted ``Close`` (not ``Adj. Close``), positive, aligned with ``dates``.
        volume: split-adjusted ``Volume`` (integers >= 0), aligned. Rows with volume 0 carry no
            divisibility evidence (zero divides by everything) and are skipped for it.
        min_run: :data:`MIN_DIVISIBLE_RUN`.

    The cumulative level of a segment is the gcd of its volumes; a forward split of factor N is
    a break from level L to level L/N (see :class:`SplitEvent`). Accepted only with: a pre-split
    run of at least ``min_run`` divisible rows, at least ``min_run`` rows after the break whose
    gcd divides the pre-level, no N-fold step of the adjusted Close around the break, and a
    factor that is not a multiple of the round lot. Anything else (level going up, inconsistent
    levels, too few post rows, a Close step, round-lot factors, reverse-split price parity) is
    flagged ``unsupported_split_pattern``. Integer forward splits only: fractional ratios (3-for-2)
    leave no divisibility signature and are NOT detected.

    Raises:
        ValueError: unequal lengths, ``min_run < 2``, unsorted or duplicate dates.
    """
    if not (len(dates) == len(close) == len(volume)):
        raise ValueError("dates, close and volume must have the same length")
    if min_run < 2:
        raise ValueError("min_run must be at least 2")
    if any(dates[i] >= dates[i + 1] for i in range(len(dates) - 1)):
        raise ValueError("dates must be strictly ascending")
    vol = np.asarray(volume, dtype=np.int64)
    if vol.size and int(vol.min()) < 0:
        raise ValueError("volume must be non-negative")
    evidence_rows = int(np.count_nonzero(vol > 0))
    assessable = evidence_rows >= min_run
    events: list[SplitEvent] = []
    if assessable:
        events.extend(_volume_events(simfin_id, ticker, dates, close, vol, min_run))
    events.extend(_price_parity_events(simfin_id, ticker, dates, close, min_run))
    events.sort(key=lambda e: (e.effective_date is None, e.effective_date or date.min))
    return SecuritySplits(simfin_id, ticker, evidence_rows, assessable, tuple(events))


@dataclass(frozen=True)
class SplitDetection:
    """Detection over a whole bar table.

    ``events``: one row per detected pattern (:data:`SPLIT_EVENT_SCHEMA`), sorted by
    ``(simfin_id, effective_date)``. ``assessment``: one row per security with usable quotes
    (``simfin_id``, ``evidence_rows``, ``assessable``, ``n_accepted``, ``n_unsupported``).
    """

    min_run: int
    events: pl.DataFrame
    assessment: pl.DataFrame
    event_objects: tuple[SplitEvent, ...] = ()


def _usable_security_arrays(
    bars: pl.DataFrame,
) -> list[tuple[int, str | None, list[date], list[float], list[int]]]:
    # a (SimFinId, Date) key that occurs more than once is ambiguous (which row is right?): it is
    # left out of the evidence; the duplicate-key invariant reports it
    usable = (
        bars.filter(pl.col("quote_status") == "ok")
        .select("SimFinId", "Ticker", "Date", "Close", "Volume")
        .filter(~pl.struct("SimFinId", "Date").is_duplicated())
        .sort(["SimFinId", "Date"])
    )
    out: list[tuple[int, str | None, list[date], list[float], list[int]]] = []
    for key, group in usable.group_by("SimFinId", maintain_order=True):
        tickers = group["Ticker"].drop_nulls()
        out.append(
            (
                int(str(key[0])),
                None if tickers.len() == 0 else str(tickers[0]),
                group["Date"].to_list(),
                group["Close"].to_list(),
                group["Volume"].fill_null(0).to_list(),
            )
        )
    return out


def detect_splits(bars: pl.DataFrame, *, min_run: int = MIN_DIVISIBLE_RUN) -> SplitDetection:
    """Run :func:`detect_security_splits` over normalized bars (``quote_status == 'ok'`` rows).

    ``bars`` needs ``SimFinId``, ``Ticker``, ``Date``, ``Close``, ``Volume``, ``quote_status``.
    Zero-OHLC rows (``quote_status == 'missing'``) never enter: missing is never a price or a
    volume ([G p.7]). A duplicated ``(SimFinId, Date)`` key is ambiguous and none of its rows is
    used.
    """
    event_rows: list[dict[str, object]] = []
    objects: list[SplitEvent] = []
    assess_rows: list[dict[str, object]] = []
    for sid, ticker, dates, close, volume in _usable_security_arrays(bars):
        result = detect_security_splits(sid, ticker, dates, close, volume, min_run=min_run)
        event_rows.extend(e.to_row() for e in result.events)
        objects.extend(result.events)
        assess_rows.append(
            {
                "simfin_id": sid,
                "evidence_rows": result.evidence_rows,
                "assessable": result.assessable,
                "n_accepted": sum(1 for e in result.events if e.status == _ACCEPTED),
                "n_unsupported": sum(1 for e in result.events if e.status == _UNSUPPORTED),
            }
        )
    events = pl.DataFrame(event_rows, schema=SPLIT_EVENT_SCHEMA).sort(
        ["simfin_id", "effective_date"], nulls_last=True
    )
    assessment = pl.DataFrame(
        assess_rows,
        schema={
            "simfin_id": pl.Int64,
            "evidence_rows": pl.Int64,
            "assessable": pl.Boolean,
            "n_accepted": pl.Int64,
            "n_unsupported": pl.Int64,
        },
    ).sort("simfin_id")
    return SplitDetection(
        min_run=min_run, events=events, assessment=assessment, event_objects=tuple(objects)
    )


def divisibility_false_positive_profile(
    bars: pl.DataFrame,
    detection: SplitDetection,
    run_lengths: Sequence[int],
) -> list[dict[str, object]]:
    """Empirical chance floor of the divisibility test on windows WITHOUT a split.

    A window is ``k`` consecutive positive-volume usable rows. "Split-free" windows are those of
    securities with no volume-detected pattern at ``detection.min_run`` (whole series) and the
    rows after the last volume break whose post level is 1 (a clean final segment). For each ``k``
    in ``run_lengths`` the entry counts split-free windows and how many have a gcd of at least 2
    (all volumes sharing a factor): the share is the per-window false-positive rate of a run of
    length ``k``. For ``k >= detection.min_run`` the count is zero BY CONSTRUCTION (such a run
    would have been detected); the entry then reports the rule-of-three 95 percent upper bound
    ``3 / windows`` instead of a rate.
    """
    flagged: dict[int, date | None] = {}
    for rec in detection.events.filter(pl.col("detection_basis") == _BASIS_VOLUME).iter_rows(
        named=True
    ):
        sid = int(rec["simfin_id"])
        if rec["event_kind"] == "forward_split" and rec["cum_factor_after"] == 1:
            eff = rec["effective_date"]
            prev = flagged.get(sid)
            flagged[sid] = eff if prev is None or eff > prev else prev
        else:
            flagged[sid] = None  # not a clean final segment: skip the whole security
    usable = (
        bars.filter((pl.col("quote_status") == "ok") & (pl.col("Volume") > 0))
        .select("SimFinId", "Date", "Volume")
        .sort(["SimFinId", "Date"])
    )
    stats = {k: [0, 0] for k in run_lengths}
    for key, group in usable.group_by("SimFinId", maintain_order=True):
        sid = int(str(key[0]))
        if sid in flagged:
            start = flagged[sid]
            if start is None:
                continue
            clean = group.filter(pl.col("Date") >= start)
        else:
            clean = group
        volume = clean["Volume"].to_numpy().astype(np.int64)
        for k in run_lengths:
            if volume.size < k:
                continue
            g = _window_gcd(volume, k)
            stats[k][0] += int(g.size)
            stats[k][1] += int(np.count_nonzero(g >= 2))
    out: list[dict[str, object]] = []
    for k in run_lengths:
        windows, divisible = stats[k]
        entry: dict[str, object] = {
            "run_length": k,
            "split_free_windows": windows,
            "windows_with_common_factor": divisible,
        }
        if k >= detection.min_run:
            entry["false_positive_rate"] = None
            entry["rule_of_three_upper_bound_95"] = 3.0 / windows if windows else None
            entry["note"] = "zero by construction: such a run would have been detected"
        else:
            entry["false_positive_rate"] = divisible / windows if windows else None
        out.append(entry)
    return out


def _accepted_chain(
    events: Sequence[SplitEvent],
) -> tuple[list[tuple[date, int]], list[date | None], int, date | None, bool, list[SplitEvent]]:
    """Dated accepted events as ``(effective_date, cum_factor_before)`` ascending, the uncertain
    window starts, the terminal (post-export) level, the latest unsupported date, whether an
    unsupported event is undated (every row unsupported), and the accepted events."""
    dated: list[tuple[date, int]] = []
    starts: list[date | None] = []
    accepted: list[SplitEvent] = []
    terminal = 1
    unsupported_until: date | None = None
    unsupported_all = False
    for event in events:
        if event.status == _ACCEPTED:
            level = 1 if event.cum_factor_before is None else event.cum_factor_before
            if event.effective_date is None:
                terminal = level
            else:
                dated.append((event.effective_date, level))
                starts.append(event.uncertain_from_date)
            accepted.append(event)
        elif event.effective_date is None:
            unsupported_all = True
        elif unsupported_until is None or event.effective_date > unsupported_until:
            unsupported_until = event.effective_date
    return dated, starts, terminal, unsupported_until, unsupported_all, accepted


RAW_CLOSE_SCHEMA: Final[dict[str, pl.DataType | type[pl.DataType]]] = {
    "simfin_id": pl.Int64,
    "Date": pl.Date,
    "raw_close": pl.Float64,
    "raw_close_band": pl.Float64,
    "cumulative_split_factor": pl.Int64,
    "raw_close_status": pl.Utf8,
    "raw_close_missing_reason": pl.Utf8,
    "raw_close_missing_detail": pl.Utf8,
    "split_date_uncertain": pl.Boolean,
    "includes_post_export_factor": pl.Boolean,
}


def reconstruct_raw_close(bars: pl.DataFrame, detection: SplitDetection) -> pl.DataFrame:
    """Rebuild ``raw_close_t = Close_t x F_t`` with ``raw_close_band = 0.005 x F_t`` (D41).

    ``F_t`` is the cumulative factor of the ACCEPTED splits dated after ``t`` (the gcd level of
    the segment containing ``t``) times the post-export factor, if any. ``Close`` is the vendor's
    split-adjusted, NOT dividend-adjusted, close; ``Adj. Close`` is never used. The true raw
    price lies within ``raw_close +- raw_close_band`` (cent rounding of the adjusted price).

    Never use the result for returns: returns use the adjusted series ([G p.8]). It exists for the
    prior-raw-close screen only; see :func:`price_screen_status`.

    Output (one row per bar row, sorted by ``simfin_id``, ``Date``): ``raw_close`` and the band are
    null (never zero) unless ``raw_close_status`` is ``ok``. Other statuses: ``quote_missing``
    (zero-OHLC or blank quote; reason from the bar), ``unsupported_split_pattern`` (the row
    precedes an unsupported event, or the security has an undated one) and
    ``splits_not_assessable`` (fewer evidence rows than ``detection.min_run``). Rows inside the
    date-uncertainty tail before an accepted split carry ``split_date_uncertain``.
    """
    by_security: dict[int, list[SplitEvent]] = {}
    for event in detection.event_objects:
        by_security.setdefault(event.simfin_id, []).append(event)
    assessable = {
        int(r["simfin_id"]): bool(r["assessable"])
        for r in detection.assessment.iter_rows(named=True)
    }
    frame = bars.select(
        "SimFinId", "Date", "Close", "quote_status", "missing_reason", "missing_detail"
    ).sort(["SimFinId", "Date"])
    parts: list[pl.DataFrame] = []
    for key, group in frame.group_by("SimFinId", maintain_order=True):
        sid = int(str(key[0]))
        parts.append(
            _raw_close_group(sid, group, by_security.get(sid, []), assessable.get(sid, False))
        )
    if not parts:
        return pl.DataFrame(schema=RAW_CLOSE_SCHEMA)
    return pl.concat(parts)


def _raw_close_group(
    sid: int, group: pl.DataFrame, events: Sequence[SplitEvent], is_assessable: bool
) -> pl.DataFrame:
    dated, starts, terminal, unsupported_until, unsupported_all, _ = _accepted_chain(events)
    dates: list[date] = group["Date"].to_list()
    close: list[float | None] = group["Close"].to_list()
    status_in: list[str] = group["quote_status"].to_list()
    reason_in: list[str | None] = group["missing_reason"].to_list()
    event_dates = [d for d, _ in dated]
    raw: list[float | None] = []
    band: list[float | None] = []
    factor_out: list[int | None] = []
    status: list[str] = []
    reason: list[str | None] = []
    detail: list[str | None] = []
    uncertain: list[bool] = []
    for t, c, q, r in zip(dates, close, status_in, reason_in, strict=True):
        if q != "ok" or c is None:
            raw.append(None)
            band.append(None)
            factor_out.append(None)
            status.append("quote_missing")
            reason.append(r if r is not None else "unknown")
            detail.append("quote_missing")
            uncertain.append(False)
            continue
        if not is_assessable:
            raw.append(None)
            band.append(None)
            factor_out.append(None)
            status.append("splits_not_assessable")
            reason.append("unknown")
            detail.append("split_assessment_short_history")
            uncertain.append(False)
            continue
        if unsupported_all or (unsupported_until is not None and t < unsupported_until):
            raw.append(None)
            band.append(None)
            factor_out.append(None)
            status.append(_UNSUPPORTED)
            reason.append("unknown")
            detail.append(_UNSUPPORTED)
            uncertain.append(False)
            continue
        idx = next((k for k, d in enumerate(event_dates) if d > t), None)
        factor = dated[idx][1] if idx is not None else terminal
        raw.append(c * factor)
        band.append(CENT_HALF_WIDTH_USD * factor)
        factor_out.append(factor)
        status.append("ok")
        reason.append(None)
        detail.append(None)
        start = starts[idx] if idx is not None else None
        uncertain.append(start is not None and start <= t)
    n = len(dates)
    return pl.DataFrame(
        {
            "simfin_id": [sid] * n,
            "Date": dates,
            "raw_close": raw,
            "raw_close_band": band,
            "cumulative_split_factor": factor_out,
            "raw_close_status": status,
            "raw_close_missing_reason": reason,
            "raw_close_missing_detail": detail,
            "split_date_uncertain": uncertain,
            "includes_post_export_factor": [terminal > 1] * n,
        },
        schema=RAW_CLOSE_SCHEMA,
    )


def price_screen_status(
    raw_close: float | None, band: float | None, minimum: float = PRICE_SCREEN_MINIMUM_USD
) -> str:
    """Prior-raw-close screen on a reconstructed price: ``pass``, ``fail``, ``straddles`` or
    ``missing``.

    ``pass``: the whole band ``raw_close +- band`` is at or above ``minimum`` ([G p.9]: prior raw
    close >= $5); ``fail``: the whole band is below it; ``straddles``: the band contains the
    threshold, so the screen cannot be decided from the export (flagged, not guessed).
    """
    if raw_close is None or band is None:
        return "missing"
    if raw_close - band >= minimum:
        return "pass"
    if raw_close + band < minimum:
        return "fail"
    return "straddles"


def price_screen_expr(
    raw_close: pl.Expr, band: pl.Expr, minimum: float = PRICE_SCREEN_MINIMUM_USD
) -> pl.Expr:
    """Vectorized :func:`price_screen_status` (same rule): ``pass``, ``fail``, ``straddles`` or
    ``missing`` for each row."""
    return (
        pl.when(raw_close.is_null() | band.is_null())
        .then(pl.lit("missing"))
        .when(raw_close - band >= minimum)
        .then(pl.lit("pass"))
        .when(raw_close + band < minimum)
        .then(pl.lit("fail"))
        .otherwise(pl.lit("straddles"))
    )
