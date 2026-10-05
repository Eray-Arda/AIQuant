"""Dollar-volume liquidity helper (WP4, D41; [G p.8, p.9]).

[G p.9]: "Suggested liquid diagnostic screen: prior raw close >= $5 and trailing 60-session median
dollar volume >= $1 million, using only completed sessions." [G p.8]: "contemporaneous volume for
liquidity".

Dollar volume of a session is ``Close x Volume`` taken ONLY from usable quotes: a zero-OHLC row
(``quote_status != 'ok'``) is a missing observation, never a price, so its dollar volume is
missing (null) even when the row carries a positive volume. The split-adjusted ``Close`` and
``Volume`` carry opposite adjustment factors, so the product is invariant to a split up to the cent
rounding of ``Close`` (an absolute error of at most ``0.005 x Volume`` dollars per session).

The trailing window is the ``window_sessions`` NYSE sessions ending at (and including) the
decision session: the decision session is completed at its close, later sessions are never read.
Missing sessions (a missing quote or no row at all) are skipped, never zero; the median is over
the usable sessions of the window and the counts are returned so the caller can apply a coverage
rule ([G p.9] states none: it is a WP8 calibration choice).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Final

import polars as pl

__all__ = [
    "DOLLAR_VOLUME_SCREEN_MINIMUM_USD",
    "TRAILING_SESSIONS",
    "dollar_volume",
    "dollar_volume_screen_status",
    "trailing_median_dollar_volume",
]

#: [G p.9] "trailing 60-session median dollar volume".
TRAILING_SESSIONS: Final = 60
#: [G p.9] "median dollar volume >= $1 million".
DOLLAR_VOLUME_SCREEN_MINIMUM_USD: Final = 1_000_000.0

_OUTPUT_SCHEMA: Final[dict[str, pl.DataType | type[pl.DataType]]] = {
    "simfin_id": pl.Int64,
    "decision_date": pl.Date,
    "window_first_session": pl.Date,
    "window_last_session": pl.Date,
    "n_sessions": pl.Int64,
    "n_usable": pl.Int64,
    "n_missing": pl.Int64,
    "median_dollar_volume": pl.Float64,
    "missing_reason": pl.Utf8,
    "missing_detail": pl.Utf8,
}


def dollar_volume(bars: pl.DataFrame) -> pl.DataFrame:
    """``SimFinId``, ``Date``, ``dollar_volume`` = ``Close x Volume`` on usable quotes, else null.

    ``bars`` needs ``SimFinId``, ``Date``, ``Close``, ``Volume`` and ``quote_status``. A usable
    quote with ``Volume == 0`` has a genuine dollar volume of 0.0 (a traded-nothing session); a
    zero-OHLC row is null whatever its volume.
    """
    usable = (pl.col("quote_status") == "ok") & pl.col("Close").is_not_null()
    return bars.select(
        "SimFinId",
        "Date",
        dollar_volume=pl.when(usable & pl.col("Volume").is_not_null())
        .then(pl.col("Close") * pl.col("Volume").cast(pl.Float64))
        .otherwise(None),
    )


def trailing_median_dollar_volume(
    bars: pl.DataFrame,
    sessions: Sequence[date],
    decision_dates: Sequence[date],
    *,
    window_sessions: int = TRAILING_SESSIONS,
) -> pl.DataFrame:
    """Trailing median dollar volume per security at each decision date.

    Args:
        bars: normalized bars (see :func:`dollar_volume`).
        sessions: the exchange sessions, ascending and unique, covering every window (the caller
            passes the NYSE calendar; a security's absent session counts as missing).
        decision_dates: sessions at whose close the median is taken.
        window_sessions: window length; :data:`TRAILING_SESSIONS` ([G p.9]).

    Returns:
        One row per (security with at least one row in the window, decision date):
        ``simfin_id``, ``decision_date``, ``window_first_session``, ``window_last_session``,
        ``n_sessions`` (= ``window_sessions``), ``n_usable`` (sessions with a usable quote),
        ``n_missing`` (= ``n_sessions - n_usable``), ``median_dollar_volume`` (null, never 0, when
        ``n_usable == 0``) and ``missing_reason`` / ``missing_detail`` for that case. Sorted by
        ``(decision_date, simfin_id)``.

    Raises:
        ValueError: ``window_sessions < 1``, unsorted or duplicate ``sessions``, a decision date
            that is not a session, or fewer than ``window_sessions`` sessions up to a decision.
    """
    if window_sessions < 1:
        raise ValueError("window_sessions must be at least 1")
    if any(sessions[i] >= sessions[i + 1] for i in range(len(sessions) - 1)):
        raise ValueError("sessions must be strictly ascending")
    position = {d: i for i, d in enumerate(sessions)}
    dv = dollar_volume(bars).filter(pl.col("Date").is_in(list(position)))
    indexed = dv.with_columns(
        pos=pl.col("Date").replace_strict(position, return_dtype=pl.Int64),
    )
    parts: list[pl.DataFrame] = []
    for decision in sorted(set(decision_dates)):
        end = position.get(decision)
        if end is None:
            raise ValueError(f"decision date {decision} is not a session")
        if end + 1 < window_sessions:
            raise ValueError(
                f"decision date {decision} has fewer than {window_sessions} sessions before it"
            )
        start = end - window_sessions + 1
        window = (
            indexed.filter((pl.col("pos") >= start) & (pl.col("pos") <= end))
            .group_by("SimFinId")
            .agg(
                n_usable=pl.col("dollar_volume").count().cast(pl.Int64),
                median_dollar_volume=pl.col("dollar_volume").median(),
            )
            .with_columns(
                decision_date=pl.lit(decision, dtype=pl.Date),
                window_first_session=pl.lit(sessions[start], dtype=pl.Date),
                window_last_session=pl.lit(decision, dtype=pl.Date),
                n_sessions=pl.lit(window_sessions, dtype=pl.Int64),
            )
            .with_columns(n_missing=pl.col("n_sessions") - pl.col("n_usable"))
            .rename({"SimFinId": "simfin_id"})
        )
        parts.append(window)
    if not parts:
        return pl.DataFrame(schema=_OUTPUT_SCHEMA)
    out = pl.concat(parts).with_columns(
        missing_reason=pl.when(pl.col("n_usable") == 0).then(pl.lit("unknown")),
        missing_detail=pl.when(pl.col("n_usable") == 0).then(pl.lit("no_usable_quote_in_window")),
    )
    return out.select(list(_OUTPUT_SCHEMA)).sort(["decision_date", "simfin_id"])


def dollar_volume_screen_status(
    median_dollar_volume: float | None, minimum: float = DOLLAR_VOLUME_SCREEN_MINIMUM_USD
) -> str:
    """``pass`` (median >= ``minimum``), ``fail`` or ``missing`` (null median, never read as 0)."""
    if median_dollar_volume is None:
        return "missing"
    return "pass" if median_dollar_volume >= minimum else "fail"
