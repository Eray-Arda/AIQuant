"""Counts about the holding month and the formation close (no return, no price level in any result).

* :class:`BarIndex`: lookups on usable quotes by session (which names have a usable quote on a
  session, the last usable session of a name, how many usable sessions a name has in a range, how
  many dividend events a set of names has in a range). Counting only: no price is returned.
* :func:`classify_holding_month` (D68, D55, D78 U-R5): of the leg names of an AVAILABLE rebalance,
  the ones whose close at the month-end session of the holding month is missing are a STALE MARK
  when a usable quote exists after that session in the data (a halt or vendor gap), else a TERMINAL
  EVENT (the data end). Nothing is valued here: the counts only say how many names need the D68 mark
  and the D55 recovery scenarios in phase 2. A holding month that is not complete in the data gives
  status ``holding_month_beyond_data`` and no counts (never 0); an unavailable rebalance has no legs
  (status ``unavailable_rebalance``, counts 0 are a fact there).
* :func:`no_valid_formation_close` (D75 (2), WP9 U4, oracle U-R12): ranked names whose formation
  close is not a usable positive close; the runner must count it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

import polars as pl

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.factors.months import month_end_session

__all__ = [
    "STATUS_BEYOND_DATA",
    "STATUS_COUNTED",
    "STATUS_UNAVAILABLE_REBALANCE",
    "BarIndex",
    "HoldingMonthEvents",
    "classify_holding_month",
    "no_valid_formation_close",
]

STATUS_COUNTED = "counted"
STATUS_UNAVAILABLE_REBALANCE = "unavailable_rebalance"
STATUS_BEYOND_DATA = "holding_month_beyond_data"


class BarIndex:
    """Lookups on the usable quotes of a bar frame (``security_id``, ``Date``, ``Close``, ...).

    A quote is usable iff ``quote_status == 'ok'`` and ``Close`` is not null. The frame is not
    modified; each lookup is a filter on a private copy of three columns.
    """

    def __init__(self, bars: pl.DataFrame) -> None:
        usable = bars.filter((pl.col("quote_status") == "ok") & pl.col("Close").is_not_null())
        self._usable = usable.select("security_id", "Date", "Close")
        self._dividends = bars.filter(pl.col("Dividend").is_not_null()).select(
            "security_id", "Date"
        )
        self._last_usable: dict[str, date] = {
            str(name): last
            for name, last in self._usable.group_by("security_id").agg(pl.col("Date").max()).rows()
        }
        self._last_row: dict[str, date] = {
            str(name): last
            for name, last in bars.group_by("security_id").agg(pl.col("Date").max()).rows()
        }
        self._names_cache: dict[date, frozenset[str]] = {}
        self._positive_cache: dict[date, frozenset[str]] = {}

    def usable_names_on(self, day: date) -> frozenset[str]:
        """Names with a usable quote on ``day``."""
        cached = self._names_cache.get(day)
        if cached is None:
            names = self._usable.filter(pl.col("Date") == day)["security_id"].to_list()
            cached = frozenset(str(name) for name in names)
            self._names_cache[day] = cached
        return cached

    def positive_close_names_on(self, day: date) -> frozenset[str]:
        """Names with a usable quote whose close is strictly positive on ``day``."""
        cached = self._positive_cache.get(day)
        if cached is None:
            names = self._usable.filter((pl.col("Date") == day) & (pl.col("Close") > 0))[
                "security_id"
            ].to_list()
            cached = frozenset(str(name) for name in names)
            self._positive_cache[day] = cached
        return cached

    def last_usable_date(self, name: str) -> date | None:
        """The latest session with a usable quote of ``name`` in the data (``None`` if none)."""
        return self._last_usable.get(name)

    def last_row_date(self, name: str) -> date | None:
        """The latest session with any row of ``name`` in the data (``None`` if none)."""
        return self._last_row.get(name)

    def usable_session_counts(
        self, names: Collection[str], start: date, end: date
    ) -> dict[str, int]:
        """Sessions with a usable quote in ``[start, end]`` for each of ``names`` (zeros kept)."""
        counts = dict.fromkeys(sorted(names), 0)
        if not counts or start > end:
            return counts
        frame = (
            self._usable.filter(
                pl.col("security_id").is_in(sorted(counts))
                & (pl.col("Date") >= start)
                & (pl.col("Date") <= end)
            )
            .group_by("security_id")
            .len()
        )
        for name, count in frame.rows():
            counts[str(name)] = int(count)
        return counts

    def dividend_event_count(self, names: Collection[str], start: date, end: date) -> int:
        """Rows with a non-null vendor ``Dividend`` of ``names`` dated in ``[start, end]``."""
        if not names or start > end:
            return 0
        return self._dividends.filter(
            pl.col("security_id").is_in(sorted(names))
            & (pl.col("Date") >= start)
            & (pl.col("Date") <= end)
        ).height


@dataclass(frozen=True)
class HoldingMonthEvents:
    """Stale-mark and terminal counts of the holding month (D68, D55); counts, no values.

    ``stale_mark_ids`` / ``terminal_event_ids`` are ``None`` exactly when ``status`` is
    ``holding_month_beyond_data`` (not computable, never 0).
    """

    status: str
    stale_mark_ids: tuple[str, ...] | None
    terminal_event_ids: tuple[str, ...] | None

    @property
    def stale_mark_count(self) -> int | None:
        """Number of stale-marked leg names, ``None`` if not computable."""
        return None if self.stale_mark_ids is None else len(self.stale_mark_ids)

    @property
    def terminal_event_count(self) -> int | None:
        """Number of terminal leg names, ``None`` if not computable."""
        return None if self.terminal_event_ids is None else len(self.terminal_event_ids)


def classify_holding_month(
    leg_names: Iterable[str] | None,
    holding_month: int,
    export_last_date: date,
    index: BarIndex,
) -> HoldingMonthEvents:
    """Stale marks and terminal events among the leg names of one rebalance (counts only).

    Args:
        leg_names: winners and losers of an AVAILABLE rebalance, or ``None`` for an unavailable one.
        holding_month: the holding month ordinal (``formation month + 1``).
        export_last_date: the last date of the data.
        index: the usable-quote lookups.
    """
    if leg_names is None:
        return HoldingMonthEvents(STATUS_UNAVAILABLE_REBALANCE, (), ())
    try:
        holding_end = month_end_session(holding_month)
    except CalendarBoundsError:
        return HoldingMonthEvents(STATUS_BEYOND_DATA, None, None)
    if holding_end > export_last_date:
        return HoldingMonthEvents(STATUS_BEYOND_DATA, None, None)
    usable_at_end = index.usable_names_on(holding_end)
    stale: list[str] = []
    terminal: list[str] = []
    for name in sorted(set(leg_names)):
        if name in usable_at_end:
            continue
        last_usable = index.last_usable_date(name)
        if last_usable is not None and last_usable > holding_end:
            stale.append(name)  # a later usable quote exists: halt or vendor gap (D68)
        else:
            terminal.append(name)  # the data end: terminal event (D55)
    return HoldingMonthEvents(STATUS_COUNTED, tuple(stale), tuple(terminal))


def no_valid_formation_close(
    ranked_names: Iterable[str], decision_date: date, index: BarIndex
) -> tuple[str, ...]:
    """Ranked names without a usable positive close on the formation session (U-R12, D75 (2))."""
    positive = index.positive_close_names_on(decision_date)
    return tuple(sorted(name for name in set(ranked_names) if name not in positive))
