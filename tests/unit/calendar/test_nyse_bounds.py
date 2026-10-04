"""WP2: the calendar never extrapolates outside its fixed bounds ([G p.6]; plan section 1)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from aiquant.calendar import nyse


def test_bounds_are_the_documented_constants() -> None:
    assert date(1990, 1, 1) == nyse.CALENDAR_START
    assert date(2026, 12, 31) == nyse.CALENDAR_END


def test_bounds_do_not_depend_on_the_wall_clock() -> None:
    # exchange_calendars' default window rolls with today's date (observed 2006-10-04..2027-10-04);
    # a fixed bound keeps the answerable range, and so every raise, independent of the run date.
    all_sessions = nyse.sessions(nyse.CALENDAR_START, nyse.CALENDAR_END)
    assert all_sessions[0] == date(1990, 1, 2)
    assert all_sessions[-1] == date(2026, 12, 31)
    assert nyse.is_session(date(1995, 6, 1))  # before the library's rolling default start


@pytest.mark.parametrize(
    "func_name",
    ["is_session", "next_session", "previous_session", "session_open_utc", "session_close_utc"],
)
def test_single_date_functions_raise_outside_bounds(func_name: str) -> None:
    func = getattr(nyse, func_name)
    for outside in (nyse.CALENDAR_START - timedelta(days=1), nyse.CALENDAR_END + timedelta(days=1)):
        with pytest.raises(nyse.CalendarBoundsError):
            func(outside)
    with pytest.raises(nyse.CalendarBoundsError):
        func(date(2100, 1, 4))
    with pytest.raises(nyse.CalendarBoundsError):
        func(date(1900, 1, 2))


def test_sessions_raises_outside_bounds() -> None:
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.sessions(date(1989, 12, 29), date(1990, 1, 10))
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.sessions(date(2026, 12, 1), date(2027, 1, 5))


def test_edges_inside_bounds_are_answered() -> None:
    assert not nyse.is_session(nyse.CALENDAR_START)  # 1990-01-01 is a holiday
    assert nyse.is_session(date(1990, 1, 2))
    assert nyse.is_session(nyse.CALENDAR_END)  # Thursday 2026-12-31
    assert nyse.next_session(date(1990, 1, 1)) == date(1990, 1, 2)
    assert nyse.previous_session(nyse.CALENDAR_END) == date(2026, 12, 30)


def test_next_session_at_the_last_session_raises() -> None:
    with pytest.raises(nyse.CalendarBoundsError, match="never extrapolates"):
        nyse.next_session(nyse.CALENDAR_END)
    assert nyse.next_session(date(2026, 12, 30)) == nyse.CALENDAR_END


def test_previous_session_at_the_first_session_raises() -> None:
    with pytest.raises(nyse.CalendarBoundsError, match="never extrapolates"):
        nyse.previous_session(date(1990, 1, 2))
    with pytest.raises(nyse.CalendarBoundsError, match="never extrapolates"):
        nyse.previous_session(nyse.CALENDAR_START)


def test_month_functions_require_whole_month_inside_bounds() -> None:
    assert nyse.last_session_of_month(1990, 1) == date(1990, 1, 31)
    assert nyse.last_session_of_month(2026, 12) == date(2026, 12, 31)
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.last_session_of_month(1989, 12)
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.last_session_of_month(2027, 1)
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.month_end_sessions(date(2026, 11, 1), date(2027, 1, 31))


def test_first_session_opening_at_or_after_never_extrapolates() -> None:
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.first_session_opening_at_or_after(datetime(1989, 12, 31, 23, tzinfo=UTC))
    # After the last session's open nothing in the bounds opens: no answer, not a guess.
    last_open = nyse.session_open_utc(nyse.CALENDAR_END)
    assert nyse.first_session_opening_at_or_after(last_open) == nyse.CALENDAR_END
    with pytest.raises(nyse.CalendarBoundsError):
        nyse.first_session_opening_at_or_after(last_open + timedelta(seconds=1))
