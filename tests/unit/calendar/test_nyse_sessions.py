"""WP2: NYSE session API, DST to UTC conversion, month ends ([G p.6])."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from aiquant.calendar import nyse


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# DST: the US moved to daylight time on 2024-03-10 and back to standard time on 2024-11-03.
# 16:00 New York is 21:00Z in EST and 20:00Z in EDT; 09:30 New York is 14:30Z / 13:30Z.
@pytest.mark.parametrize(
    ("session", "open_utc", "close_utc"),
    [
        (date(2024, 3, 8), _utc(2024, 3, 8, 14, 30), _utc(2024, 3, 8, 21)),  # Friday, EST
        (date(2024, 3, 11), _utc(2024, 3, 11, 13, 30), _utc(2024, 3, 11, 20)),  # Monday, EDT
        (date(2024, 11, 1), _utc(2024, 11, 1, 13, 30), _utc(2024, 11, 1, 20)),  # Friday, EDT
        (date(2024, 11, 4), _utc(2024, 11, 4, 14, 30), _utc(2024, 11, 4, 21)),  # Monday, EST
        (date(2024, 7, 3), _utc(2024, 7, 3, 13, 30), _utc(2024, 7, 3, 17)),  # early close, EDT
        (date(2024, 11, 29), _utc(2024, 11, 29, 14, 30), _utc(2024, 11, 29, 18)),  # early, EST
        (date(2024, 12, 24), _utc(2024, 12, 24, 14, 30), _utc(2024, 12, 24, 18)),  # early, EST
        (date(2025, 3, 7), _utc(2025, 3, 7, 14, 30), _utc(2025, 3, 7, 21)),  # EST before DST
        (date(2025, 3, 10), _utc(2025, 3, 10, 13, 30), _utc(2025, 3, 10, 20)),  # EDT after DST
        (date(2025, 10, 31), _utc(2025, 10, 31, 13, 30), _utc(2025, 10, 31, 20)),
        (date(2025, 11, 3), _utc(2025, 11, 3, 14, 30), _utc(2025, 11, 3, 21)),
    ],
)
def test_session_open_close_in_utc_across_dst_and_early_closes(
    session: date, open_utc: datetime, close_utc: datetime
) -> None:
    assert nyse.session_open_utc(session) == open_utc
    assert nyse.session_close_utc(session) == close_utc


def test_open_and_close_are_timezone_aware_utc() -> None:
    for session in (date(2024, 3, 8), date(2024, 7, 3)):
        for instant in (nyse.session_open_utc(session), nyse.session_close_utc(session)):
            assert instant.tzinfo is UTC
            assert instant.utcoffset() == timedelta(0)


def test_open_and_close_of_non_session_are_rejected() -> None:
    for non_session in (date(2024, 3, 9), date(2024, 7, 4), date(2025, 1, 9)):
        with pytest.raises(nyse.NotASessionError):
            nyse.session_open_utc(non_session)
        with pytest.raises(nyse.NotASessionError):
            nyse.session_close_utc(non_session)


def test_sessions_range_is_inclusive_and_ascending() -> None:
    result = nyse.sessions(date(2024, 7, 1), date(2024, 7, 8))
    assert result == (
        date(2024, 7, 1),
        date(2024, 7, 2),
        date(2024, 7, 3),
        date(2024, 7, 5),  # July 4 is a holiday
        date(2024, 7, 8),
    )
    assert nyse.sessions(date(2024, 7, 3), date(2024, 7, 3)) == (date(2024, 7, 3),)
    assert nyse.sessions(date(2024, 7, 4), date(2024, 7, 4)) == ()
    assert nyse.sessions(date(2024, 3, 9), date(2024, 3, 10)) == ()


def test_sessions_rejects_reversed_range() -> None:
    with pytest.raises(ValueError, match="after end"):
        nyse.sessions(date(2024, 7, 8), date(2024, 7, 1))


@pytest.mark.parametrize(
    ("day", "expected_next", "expected_previous"),
    [
        (date(2024, 3, 8), date(2024, 3, 11), date(2024, 3, 7)),  # Friday
        (date(2024, 3, 9), date(2024, 3, 11), date(2024, 3, 8)),  # Saturday
        (date(2024, 3, 10), date(2024, 3, 11), date(2024, 3, 8)),  # Sunday
        (date(2024, 7, 3), date(2024, 7, 5), date(2024, 7, 2)),  # eve of a holiday
        (date(2024, 7, 4), date(2024, 7, 5), date(2024, 7, 3)),  # the holiday
        (date(2024, 3, 28), date(2024, 4, 1), date(2024, 3, 27)),  # eve of Good Friday
        (date(2024, 3, 29), date(2024, 4, 1), date(2024, 3, 28)),  # Good Friday
        (date(2024, 11, 27), date(2024, 11, 29), date(2024, 11, 26)),  # eve of Thanksgiving
        (date(2025, 12, 31), date(2026, 1, 2), date(2025, 12, 30)),  # year end
        (date(2025, 1, 8), date(2025, 1, 10), date(2025, 1, 7)),  # before Carter closure
        (date(2025, 1, 9), date(2025, 1, 10), date(2025, 1, 8)),  # Carter closure day
    ],
)
def test_next_and_previous_session_are_strict(
    day: date, expected_next: date, expected_previous: date
) -> None:
    assert nyse.next_session(day) == expected_next
    assert nyse.previous_session(day) == expected_previous


MONTH_ENDS_2024 = [
    date(2024, 1, 31),
    date(2024, 2, 29),  # leap year
    date(2024, 3, 28),  # March 29 Good Friday, March 30-31 weekend
    date(2024, 4, 30),
    date(2024, 5, 31),
    date(2024, 6, 28),  # June 29-30 weekend
    date(2024, 7, 31),
    date(2024, 8, 30),  # Aug 31 Saturday
    date(2024, 9, 30),
    date(2024, 10, 31),
    date(2024, 11, 29),  # Nov 30 Saturday; early-close day
    date(2024, 12, 31),
]
MONTH_ENDS_2025 = [
    date(2025, 1, 31),
    date(2025, 2, 28),
    date(2025, 3, 31),
    date(2025, 4, 30),
    date(2025, 5, 30),  # May 31 Saturday
    date(2025, 6, 30),
    date(2025, 7, 31),
    date(2025, 8, 29),  # Aug 30-31 weekend
    date(2025, 9, 30),
    date(2025, 10, 31),
    date(2025, 11, 28),  # Nov 29-30 weekend; early-close day
    date(2025, 12, 31),
]


@pytest.mark.parametrize(("year", "expected"), [(2024, MONTH_ENDS_2024), (2025, MONTH_ENDS_2025)])
def test_last_session_of_month_matches_hard_coded_calendar(year: int, expected: list[date]) -> None:
    assert [nyse.last_session_of_month(year, month) for month in range(1, 13)] == expected
    assert nyse.month_end_sessions(date(year, 1, 1), date(year, 12, 31)) == tuple(expected)


def test_month_end_sessions_window_semantics() -> None:
    # A month end inside the window is included; one after the window's end is not.
    assert nyse.month_end_sessions(date(2024, 1, 15), date(2024, 3, 15)) == (
        date(2024, 1, 31),
        date(2024, 2, 29),
    )
    assert nyse.month_end_sessions(date(2024, 1, 1), date(2024, 3, 28)) == (
        date(2024, 1, 31),
        date(2024, 2, 29),
        date(2024, 3, 28),
    )
    assert nyse.month_end_sessions(date(2024, 1, 1), date(2024, 3, 27))[-1] == date(2024, 2, 29)
    # A window that starts after the month's last session does not include that month.
    assert nyse.month_end_sessions(date(2024, 3, 29), date(2024, 4, 29)) == ()
    # Window crossing the year boundary.
    assert nyse.month_end_sessions(date(2024, 12, 1), date(2025, 1, 31)) == (
        date(2024, 12, 31),
        date(2025, 1, 31),
    )


def test_month_end_sessions_rejects_reversed_window_and_bad_month() -> None:
    with pytest.raises(ValueError, match="after end"):
        nyse.month_end_sessions(date(2024, 3, 1), date(2024, 2, 1))
    for bad_month in (0, 13, -1):
        with pytest.raises(ValueError, match="month"):
            nyse.last_session_of_month(2024, bad_month)


def test_first_session_opening_at_or_after() -> None:
    assert nyse.first_session_opening_at_or_after(_utc(2024, 3, 11, 13, 30)) == date(2024, 3, 11)
    assert nyse.first_session_opening_at_or_after(_utc(2024, 3, 11, 13, 31)) == date(2024, 3, 12)
    assert nyse.first_session_opening_at_or_after(_utc(2024, 3, 9, 5)) == date(2024, 3, 11)
    assert nyse.first_session_opening_at_or_after(_utc(2024, 7, 4, 0)) == date(2024, 7, 5)


def test_instant_functions_reject_naive_and_non_utc() -> None:
    with pytest.raises(ValueError, match="naive"):
        nyse.first_session_opening_at_or_after(datetime(2024, 3, 11, 13, 30))
    with pytest.raises(ValueError, match="UTC"):
        nyse.first_session_opening_at_or_after(
            datetime(2024, 3, 11, 9, 30, tzinfo=timezone(timedelta(hours=-4)))
        )
    with pytest.raises(TypeError):
        nyse.first_session_opening_at_or_after("2024-03-11")  # type: ignore[arg-type]


def test_datetime_is_rejected_where_a_date_is_required() -> None:
    moment = datetime(2024, 3, 11, 12, 0)
    for func in (
        nyse.is_session,
        nyse.next_session,
        nyse.previous_session,
        nyse.session_open_utc,
        nyse.session_close_utc,
    ):
        with pytest.raises(TypeError, match=r"datetime\.date"):
            func(moment)  # type: ignore[operator]
    with pytest.raises(TypeError, match=r"datetime\.date"):
        nyse.sessions(moment, date(2024, 4, 1))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match=r"datetime\.date"):
        nyse.sessions("2024-03-11", date(2024, 4, 1))  # type: ignore[arg-type]
