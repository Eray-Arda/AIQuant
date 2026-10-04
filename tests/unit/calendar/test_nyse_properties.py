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


@_SETTINGS
@given(day=st.dates(min_value=nyse.CALENDAR_START, max_value=nyse.CALENDAR_END))
def test_is_session_matches_sessions_range(day: date) -> None:
    assert nyse.is_session(day) == (nyse.sessions(day, day) == (day,))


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
