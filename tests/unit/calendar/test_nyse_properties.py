"""WP2: property tests over the whole calendar range. Derandomized, so reproducible."""

from datetime import UTC, date, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.calendar import nyse

_SETTINGS = settings(derandomize=True, deadline=None, max_examples=300)
_ALL_SESSIONS = nyse.sessions(nyse.CALENDAR_START, nyse.CALENDAR_END)
_MAX_OPEN_TO_CLOSE = timedelta(hours=6, minutes=30)


def test_every_session_opens_before_it_closes_on_the_same_utc_day() -> None:
    for session in _ALL_SESSIONS:
        open_utc = nyse.session_open_utc(session)
        close_utc = nyse.session_close_utc(session)
        assert open_utc < close_utc
        assert open_utc.date() == close_utc.date() == session
        assert close_utc - open_utc <= _MAX_OPEN_TO_CLOSE
        assert (open_utc.hour, open_utc.minute) in {(13, 30), (14, 30)}


def test_sessions_are_strictly_increasing_weekdays() -> None:
    assert list(_ALL_SESSIONS) == sorted(set(_ALL_SESSIONS))
    assert all(session.weekday() < 5 for session in _ALL_SESSIONS)


@_SETTINGS
@given(
    day=st.dates(min_value=nyse.CALENDAR_START, max_value=nyse.CALENDAR_END - timedelta(days=10))
)
def test_next_session_is_the_first_session_strictly_after(day: date) -> None:
    result = nyse.next_session(day)
    assert result > day
    assert nyse.is_session(result)
    gap = (result - day).days
    assert all(not nyse.is_session(day + timedelta(days=i)) for i in range(1, gap))


@_SETTINGS
@given(
    day=st.dates(min_value=nyse.CALENDAR_START + timedelta(days=10), max_value=nyse.CALENDAR_END)
)
def test_previous_session_is_the_last_session_strictly_before(day: date) -> None:
    result = nyse.previous_session(day)
    assert result < day
    assert nyse.is_session(result)
    gap = (day - result).days
    assert all(not nyse.is_session(day - timedelta(days=i)) for i in range(1, gap))


# NYSE closures on weekdays in 2024-2026, hard-coded from the published NYSE holiday schedule and
# the 2025-01-09 national day of mourning. Independent of exchange_calendars.
_WEEKDAY_CLOSURES_2024_2026 = frozenset(
    {
        date(2024, 1, 1),
        date(2024, 1, 15),
        date(2024, 2, 19),
        date(2024, 3, 29),
        date(2024, 5, 27),
        date(2024, 6, 19),
        date(2024, 7, 4),
        date(2024, 9, 2),
        date(2024, 11, 28),
        date(2024, 12, 25),
        date(2025, 1, 1),
        date(2025, 1, 9),
        date(2025, 1, 20),
        date(2025, 2, 17),
        date(2025, 4, 18),
        date(2025, 5, 26),
        date(2025, 6, 19),
        date(2025, 7, 4),
        date(2025, 9, 1),
        date(2025, 11, 27),
        date(2025, 12, 25),
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    }
)


@_SETTINGS
@given(day=st.dates(min_value=date(2024, 1, 1), max_value=date(2026, 12, 31)))
def test_is_session_matches_weekdays_minus_hard_coded_closures(day: date) -> None:
    expected = day.weekday() < 5 and day not in _WEEKDAY_CLOSURES_2024_2026
    assert nyse.is_session(day) is expected
    assert (day in nyse.sessions(day, day)) is expected


@_SETTINGS
@given(
    instant=st.datetimes(
        min_value=datetime(1990, 1, 1),
        max_value=datetime(2026, 12, 31, 14, 30),
    )
)
def test_first_session_opening_at_or_after_is_minimal(instant: datetime) -> None:
    instant_utc = instant.replace(tzinfo=UTC)
    session = nyse.first_session_opening_at_or_after(instant_utc)
    assert nyse.session_open_utc(session) >= instant_utc
    previous_days = nyse.sessions(max(nyse.CALENDAR_START, session - timedelta(days=15)), session)
    earlier = [s for s in previous_days if s < session]
    if earlier:
        assert nyse.session_open_utc(earlier[-1]) < instant_utc
