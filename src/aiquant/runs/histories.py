"""Per-security histories for the factor calls: month-end TR levels and daily close observations.

Both are built from the SAME rows of the bar frame (one security at a time, sorted by date):

* :func:`month_end_history` builds the month-end total-return index of ``factors.tr_index`` (M02,
  P1, P2) from the split-adjusted ``Close`` and the vendor ``Dividend`` of the calendar month (the
  file's dividend is on the ``Close`` basis, ``reports/wp8/dividend_basis_audit.json``). A month-end
  is the last NYSE session of the calendar month; a month without a usable close on that session is
  missing with a [G p.7] reason and no older close is carried (P2): a zero-OHLC row keeps the WP4
  reason, an absent row is ``pre_listing`` before the first row, ``terminated`` after the last row
  (D78 U-R4, unverified) and ``unknown`` otherwise (``before_export_start`` is ``unknown`` too,
  D65). Every conversion from the vendor float to the exact decimal happens BEFORE any arithmetic
  (D53).
* :func:`daily_observations` reuses ``equity.close_observations`` (D64: a usable bar with Volume 0
  is stale ``no_trade``; zero-OHLC rows are missing; absent sessions carry their reason).

Dividends of a calendar month include a vendor ``Dividend`` on a missing-quote row of that month
(the event happened; dropping it would understate the total return, design reading R-4); a negative
or non-finite value makes the month missing with reason ``schema_error`` (the TR builder, B3).
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Sequence
from datetime import date
from fractions import Fraction

import polars as pl

from aiquant.equity.close_observations import close_observations_from_rows
from aiquant.equity.universe import absent_session_reason
from aiquant.factors.exact import exact_observation
from aiquant.factors.lowvol import CloseObservation
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.factors.tr_index import (
    SPLIT_ADJUSTED_BASIS,
    MissingMonth,
    MonthEndObservation,
    build_month_end_tr_index,
)
from aiquant.runs.errors import InvariantViolationError
from aiquant.storage.reasons import MissingReason

__all__ = ["BarRow", "daily_observations", "iter_security_rows", "month_end_history"]

#: One vendor row: ``(date, close, volume, dividend, quote_status, missing_reason)``.
BarRow = tuple[date, float | None, int | None, float | None, str, str | None]
_ROW_COLUMNS = ("Date", "Close", "Volume", "Dividend", "quote_status", "missing_reason")
_QUOTE_OK = "ok"


def iter_security_rows(
    bars: pl.DataFrame, keys: Collection[int]
) -> Iterator[tuple[int, list[BarRow]]]:
    """``(key, rows)`` for each key of ``keys`` that has bars, ascending key, rows ascending date.

    Raises:
        InvariantViolationError: a duplicate ``(SimFinId, Date)`` row.
    """
    frame = (
        bars.filter(pl.col("SimFinId").is_in(sorted(keys)))
        .select("SimFinId", *_ROW_COLUMNS)
        .sort(["SimFinId", "Date"])
    )
    for (key,), group in frame.group_by("SimFinId", maintain_order=True):
        rows: list[BarRow] = group.select(_ROW_COLUMNS).rows()
        if len({row[0] for row in rows}) != len(rows):
            raise InvariantViolationError(f"duplicate (SimFinId, Date) rows for key {key}")
        yield int(str(key)), rows


def _missing_reason(code: str | None, day: date) -> MissingReason:
    if code is None:
        return MissingReason.UNKNOWN
    try:
        return MissingReason(code)
    except ValueError:
        raise InvariantViolationError(f"{day}: unknown missing_reason {code!r}") from None


def month_end_history(
    name: str,
    rows: Sequence[BarRow],
    months: Sequence[int],
    *,
    history_start: date,
) -> dict[int, Fraction | MissingMonth]:
    """The exact month-end TR levels of one security for ``months`` (consecutive ordinals).

    ``rows`` are all rows of the security (any usable or missing), ascending by date; ``months`` the
    consecutive month ordinals to build. Returns ``{month: TR level (Fraction) or MissingMonth}``;
    the chain restarts at level 1 after a missing month (B4), so only ratios inside a contiguous run
    are meaningful, which is all the signal reads.

    Raises:
        InvariantViolationError: an unknown missing reason in a row.
    """
    by_day = {row[0]: row for row in rows}
    first_row = rows[0][0] if rows else None
    last_row = rows[-1][0] if rows else None
    dividends: dict[int, list[float]] = {}
    for day, _close, _volume, dividend, _status, _reason in rows:
        if dividend is not None:
            dividends.setdefault(month_ordinal(day.year, day.month), []).append(dividend)
    observations: list[MonthEndObservation[float]] = []
    for month in months:
        session = month_end_session(month)
        month_dividends = tuple(dividends.get(month, ()))
        row = by_day.get(session)
        if row is None:
            if last_row is not None and session > last_row:
                reason = (
                    MissingReason.TERMINATED
                )  # D78 U-R4 (unverified): no row after the last row
            else:
                reason = MissingReason(
                    absent_session_reason(session, first_row, history_start).reason_code
                )
            observations.append(MonthEndObservation(month, session, None, reason, month_dividends))
            continue
        _day, close, _volume, _dividend, status, code = row
        if status == _QUOTE_OK and close is not None:
            observations.append(MonthEndObservation(month, session, close, None, month_dividends))
        elif status == _QUOTE_OK:  # an ok row without a close: malformed, missing never zero
            observations.append(
                MonthEndObservation(
                    month, session, None, MissingReason.SCHEMA_ERROR, month_dividends
                )
            )
        else:
            observations.append(
                MonthEndObservation(
                    month, session, None, _missing_reason(code, session), month_dividends
                )
            )
    exact = [exact_observation(observation) for observation in observations]
    return build_month_end_tr_index(
        name,
        exact,
        price_basis=SPLIT_ADJUSTED_BASIS,
        base_level=Fraction(1),
    )


def daily_observations(
    rows: Sequence[BarRow], sessions: Sequence[date], *, history_start: date
) -> dict[date, CloseObservation]:
    """Session -> :class:`CloseObservation` for every session of ``sessions`` (D64, P-L4)."""
    return close_observations_from_rows(rows, sessions, history_start_session=history_start)
