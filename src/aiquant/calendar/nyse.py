"""NYSE session calendar (WP2, [G p.6]).

A thin wrapper over ``exchange_calendars`` (calendar ``XNYS``, version pinned in ``uv.lock``).
"The equity calendar must handle holidays and daylight saving time before converting to UTC"
[G p.6]: sessions, full holidays, early closes and special closures come from the library, and
every session open/close is returned as a timezone-aware UTC ``datetime``.

Determinism and "never extrapolate". ``exchange_calendars.get_calendar`` called without bounds
uses a rolling window relative to the wall clock, which would make the answerable date range
depend on the day the code runs. This module always passes explicit bounds
(:data:`CALENDAR_START`, :data:`CALENDAR_END`) and raises :class:`CalendarBoundsError` for any
question that cannot be answered inside them. There is no clamping and no weekday fallback.

Dates are :class:`datetime.date`; a :class:`datetime.datetime` is rejected so that no time of day
or time zone can slip in unnoticed. See ``specs/wp2_design.md``.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left, bisect_right
from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from importlib.metadata import version as _distribution_version

import exchange_calendars as xc  # type: ignore[import-untyped]  # no stubs, no py.typed

__all__ = [
    "CALENDAR_END",
    "CALENDAR_START",
    "CalendarBoundsError",
    "NotASessionError",
    "calendar_version",
    "first_session_opening_after",
    "first_session_opening_at_or_after",
    "is_session",
    "last_session_of_month",
    "month_end_sessions",
    "next_session",
    "previous_session",
    "session_close_utc",
    "session_open_utc",
    "sessions",
]

CALENDAR_NAME = "XNYS"

CALENDAR_START = date(1990, 1, 1)
"""First calendar date that may be queried (engineering bound, specs/wp2_design.md 3.1)."""

CALENDAR_END = date(2026, 12, 31)
"""Last calendar date that may be queried (engineering bound, specs/wp2_design.md 3.1)."""

_FINGERPRINT_HEX_CHARS = 16


class CalendarBoundsError(ValueError):
    """A date, or the answer to a query, lies outside ``[CALENDAR_START, CALENDAR_END]``."""


class NotASessionError(ValueError):
    """A session-only query (open/close) was made for a date that is not an NYSE session."""


@dataclass(frozen=True)
class _Snapshot:
    """Immutable copy of the library schedule inside the fixed bounds."""

    session_dates: tuple[date, ...]
    opens_utc: tuple[datetime, ...]
    closes_utc: tuple[datetime, ...]


@cache
def _snapshot() -> _Snapshot:
    """Build the schedule once. A pure function of the pinned library and the bounds."""
    calendar = xc.get_calendar(CALENDAR_NAME, start=CALENDAR_START, end=CALENDAR_END)
    session_dates: list[date] = []
    opens_utc: list[datetime] = []
    closes_utc: list[datetime] = []
    for session, open_ts, close_ts in zip(
        calendar.sessions, calendar.opens, calendar.closes, strict=True
    ):
        session_dates.append(date(session.year, session.month, session.day))
        opens_utc.append(open_ts.to_pydatetime().astimezone(UTC))
        closes_utc.append(close_ts.to_pydatetime().astimezone(UTC))
    return _Snapshot(tuple(session_dates), tuple(opens_utc), tuple(closes_utc))


def _require_date(value: date, name: str) -> None:
    """Reject non-dates and datetimes (a datetime is a date subclass)."""
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{name} must be a datetime.date (not a datetime), got {value!r}")


def _require_in_bounds(value: date, name: str) -> None:
    _require_date(value, name)
    if not CALENDAR_START <= value <= CALENDAR_END:
        raise CalendarBoundsError(
            f"{name}={value.isoformat()} is outside the calendar bounds "
            f"{CALENDAR_START.isoformat()}..{CALENDAR_END.isoformat()}; the calendar never "
            "extrapolates"
        )


def _require_utc(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime, got {type(value).__name__}")
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise ValueError(f"{name} must be timezone-aware UTC; naive datetimes are rejected")
    if offset != timedelta(0):
        raise ValueError(f"{name} must be UTC (offset 0), got offset {offset}; convert explicitly")


def sessions(start: date, end: date) -> tuple[date, ...]:
    """Return every NYSE session with ``start <= session <= end`` (both inclusive).

    Raises:
        TypeError: if an argument is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``start`` or ``end`` is outside the calendar bounds.
        ValueError: if ``start > end``.
    """
    _require_in_bounds(start, "start")
    _require_in_bounds(end, "end")
    if start > end:
        raise ValueError(f"start {start.isoformat()} is after end {end.isoformat()}")
    snap = _snapshot()
    lo = bisect_left(snap.session_dates, start)
    hi = bisect_right(snap.session_dates, end)
    return snap.session_dates[lo:hi]


def is_session(day: date) -> bool:
    """Return True if ``day`` is an NYSE session (False for weekends, holidays, closures).

    Raises:
        TypeError: if ``day`` is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``day`` is outside the calendar bounds.
    """
    _require_in_bounds(day, "day")
    dates = _snapshot().session_dates
    index = bisect_left(dates, day)
    return index < len(dates) and dates[index] == day


def next_session(day: date) -> date:
    """Return the first session strictly after ``day`` (``day`` need not be a session).

    Raises:
        TypeError: if ``day`` is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``day`` is outside the bounds, or no session after ``day``
            exists inside the bounds.
    """
    _require_in_bounds(day, "day")
    dates = _snapshot().session_dates
    index = bisect_right(dates, day)
    if index == len(dates):
        raise CalendarBoundsError(
            f"no session after {day.isoformat()} inside the calendar bounds "
            f"(last session {dates[-1].isoformat()}); the calendar never extrapolates"
        )
    return dates[index]


def previous_session(day: date) -> date:
    """Return the last session strictly before ``day`` (``day`` need not be a session).

    Raises:
        TypeError: if ``day`` is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``day`` is outside the bounds, or no session before ``day``
            exists inside the bounds.
    """
    _require_in_bounds(day, "day")
    dates = _snapshot().session_dates
    index = bisect_left(dates, day)
    if index == 0:
        raise CalendarBoundsError(
            f"no session before {day.isoformat()} inside the calendar bounds "
            f"(first session {dates[0].isoformat()}); the calendar never extrapolates"
        )
    return dates[index - 1]


def _session_index(session: date) -> int:
    _require_in_bounds(session, "session")
    dates = _snapshot().session_dates
    index = bisect_left(dates, session)
    if index == len(dates) or dates[index] != session:
        raise NotASessionError(f"{session.isoformat()} is not an NYSE session")
    return index


def session_open_utc(session: date) -> datetime:
    """Return the session open as a timezone-aware UTC ``datetime`` (DST applied).

    Raises:
        TypeError: if ``session`` is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``session`` is outside the calendar bounds.
        NotASessionError: if ``session`` is not an NYSE session.
    """
    return _snapshot().opens_utc[_session_index(session)]


def session_close_utc(session: date) -> datetime:
    """Return the session close as a timezone-aware UTC ``datetime``.

    Early closes (13:00 New York time) and DST are applied by the library.

    Raises:
        TypeError: if ``session`` is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``session`` is outside the calendar bounds.
        NotASessionError: if ``session`` is not an NYSE session.
    """
    return _snapshot().closes_utc[_session_index(session)]


def last_session_of_month(year: int, month: int) -> date:
    """Return the last NYSE session of the calendar month ``year``-``month``.

    The whole calendar month must lie inside the calendar bounds.

    Raises:
        ValueError: if ``month`` is not in 1..12.
        CalendarBoundsError: if the month is not entirely inside the calendar bounds.
    """
    if not 1 <= month <= 12:
        raise ValueError(f"month must be in 1..12, got {month}")
    first_day = date(year, month, 1)
    last_day = date(year, month, monthrange(year, month)[1])
    if first_day < CALENDAR_START or last_day > CALENDAR_END:
        raise CalendarBoundsError(
            f"month {year:04d}-{month:02d} is not entirely inside the calendar bounds "
            f"{CALENDAR_START.isoformat()}..{CALENDAR_END.isoformat()}"
        )
    dates = _snapshot().session_dates
    index = bisect_right(dates, last_day)
    # Every month inside the bounds contains at least one session, so ``index - 1`` is in it.
    return dates[index - 1]


def month_end_sessions(start: date, end: date) -> tuple[date, ...]:
    """Return the last session of each calendar month that falls inside ``[start, end]``.

    A window ending mid-month does not include that month's end session.

    Raises:
        TypeError: if an argument is not a ``date`` (or is a ``datetime``).
        CalendarBoundsError: if ``start`` or ``end`` is outside the calendar bounds, or a month
            touched by the window is not entirely inside the bounds.
        ValueError: if ``start > end``.
    """
    _require_in_bounds(start, "start")
    _require_in_bounds(end, "end")
    if start > end:
        raise ValueError(f"start {start.isoformat()} is after end {end.isoformat()}")
    result: list[date] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        month_end = last_session_of_month(year, month)
        if start <= month_end <= end:
            result.append(month_end)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return tuple(result)


def _first_session_opening(instant_utc: datetime, *, strictly_after: bool) -> date:
    """Shared search for the first session open at/after (or strictly after) an instant."""
    _require_utc(instant_utc, "instant_utc")
    snap = _snapshot()
    if instant_utc < datetime.combine(CALENDAR_START, time.min, tzinfo=UTC):
        raise CalendarBoundsError(
            f"instant {instant_utc.isoformat()} is before the calendar bounds start "
            f"{CALENDAR_START.isoformat()}; the calendar never extrapolates"
        )
    search = bisect_right if strictly_after else bisect_left
    index = search(snap.opens_utc, instant_utc)
    if index == len(snap.opens_utc):
        relation = "after" if strictly_after else "at or after"
        raise CalendarBoundsError(
            f"no session opens {relation} {instant_utc.isoformat()} inside the calendar bounds "
            f"(last session opens {snap.opens_utc[-1].isoformat()}); the calendar never "
            "extrapolates"
        )
    return snap.session_dates[index]


def first_session_opening_at_or_after(instant_utc: datetime) -> date:
    """Return the first session whose open instant is ``>= instant_utc``.

    Raises:
        TypeError: if ``instant_utc`` is not a ``datetime``.
        ValueError: if ``instant_utc`` is naive or not UTC.
        CalendarBoundsError: if ``instant_utc`` is outside the bounds, or no session opens at
            or after it inside the bounds.
    """
    return _first_session_opening(instant_utc, strictly_after=False)


def first_session_opening_after(instant_utc: datetime) -> date:
    """Return the first session whose open instant is ``> instant_utc`` (strictly later).

    Raises:
        TypeError: if ``instant_utc`` is not a ``datetime``.
        ValueError: if ``instant_utc`` is naive or not UTC.
        CalendarBoundsError: if ``instant_utc`` is outside the bounds, or no session opens
            after it inside the bounds.
    """
    return _first_session_opening(instant_utc, strictly_after=True)


def calendar_version() -> str:
    """Return a string identifying the calendar data, for run manifests ([G p.26]).

    Format: ``exchange_calendars=<version>;calendar=XNYS;start=<date>;end=<date>;
    schedule_sha256=<16 hex>``. The fingerprint covers every session with its UTC open and
    close, so a change of holiday or early-close data is visible even if a version string is
    not enough to notice it.
    """
    snap = _snapshot()
    digest = hashlib.sha256()
    for session, open_utc, close_utc in zip(
        snap.session_dates, snap.opens_utc, snap.closes_utc, strict=True
    ):
        digest.update(
            f"{session.isoformat()},{open_utc.isoformat()},{close_utc.isoformat()}\n".encode()
        )
    return (
        f"exchange_calendars={_distribution_version('exchange-calendars')};"
        f"calendar={CALENDAR_NAME};"
        f"start={CALENDAR_START.isoformat()};end={CALENDAR_END.isoformat()};"
        f"schedule_sha256={digest.hexdigest()[:_FINGERPRINT_HEX_CHARS]}"
    )
