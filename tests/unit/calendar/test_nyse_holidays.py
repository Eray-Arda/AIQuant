"""WP2: NYSE full holidays, early closes and special closures ([G p.6]; plan WP2 tests).

The expected lists below are hard-coded from the NYSE published holiday and early-close schedule
("NYSE Holidays & Trading Hours", nyse.com/markets/hours-calendars) and the NYSE announcements of
the national days of mourning and weather closures. They are deliberately NOT derived from
``exchange_calendars``: each date is checked against ``aiquant.calendar.nyse`` and against the
library directly, so a library regression is caught rather than trusted.
"""

from datetime import UTC, date, datetime, timedelta

import exchange_calendars as xc
import pytest

from aiquant.calendar import nyse

# Full-day closures (weekday sessions that do not exist).
FULL_HOLIDAYS: dict[int, list[date]] = {
    2024: [
        date(2024, 1, 1),  # New Year's Day
        date(2024, 1, 15),  # Martin Luther King Jr. Day
        date(2024, 2, 19),  # Washington's Birthday
        date(2024, 3, 29),  # Good Friday
        date(2024, 5, 27),  # Memorial Day
        date(2024, 6, 19),  # Juneteenth
        date(2024, 7, 4),  # Independence Day
        date(2024, 9, 2),  # Labor Day
        date(2024, 11, 28),  # Thanksgiving Day
        date(2024, 12, 25),  # Christmas Day
    ],
    2025: [
        date(2025, 1, 1),
        date(2025, 1, 9),  # National Day of Mourning for President Carter (special closure)
        date(2025, 1, 20),
        date(2025, 2, 17),
        date(2025, 4, 18),  # Good Friday
        date(2025, 5, 26),
        date(2025, 6, 19),
        date(2025, 7, 4),
        date(2025, 9, 1),
        date(2025, 11, 27),
        date(2025, 12, 25),
    ],
    2026: [
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),  # Good Friday
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),  # Independence Day observed (July 4 is a Saturday)
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    ],
}

# Early closes at 13:00 America/New_York.
EARLY_CLOSES: dict[int, list[date]] = {
    2024: [date(2024, 7, 3), date(2024, 11, 29), date(2024, 12, 24)],
    2025: [date(2025, 7, 3), date(2025, 11, 28), date(2025, 12, 24)],
    2026: [date(2026, 11, 27), date(2026, 12, 24)],
}

# Historic one-off weekday closures (September 11 attacks, days of mourning, Hurricane Sandy).
SPECIAL_CLOSURES: list[date] = [
    date(2001, 9, 11),
    date(2001, 9, 12),
    date(2001, 9, 13),
    date(2001, 9, 14),
    date(2004, 6, 11),  # President Reagan
    date(2007, 1, 2),  # President Ford
    date(2012, 10, 29),  # Hurricane Sandy
    date(2012, 10, 30),
    date(2018, 12, 5),  # President George H. W. Bush
    date(2025, 1, 9),  # President Carter
]

ALL_FULL_HOLIDAYS = [d for days in FULL_HOLIDAYS.values() for d in days]
ALL_EARLY_CLOSES = [d for days in EARLY_CLOSES.values() for d in days]


def _weekdays(year: int) -> list[date]:
    day = date(year, 1, 1)
    out: list[date] = []
    while day.year == year:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


@pytest.fixture(scope="module")
def library_calendar() -> xc.ExchangeCalendar:
    return xc.get_calendar("XNYS", start=nyse.CALENDAR_START, end=nyse.CALENDAR_END)


@pytest.mark.parametrize("holiday", ALL_FULL_HOLIDAYS + SPECIAL_CLOSURES)
def test_full_holiday_is_not_a_session(
    holiday: date, library_calendar: xc.ExchangeCalendar
) -> None:
    assert not nyse.is_session(holiday)
    assert not library_calendar.is_session(holiday.isoformat())


@pytest.mark.parametrize("year", sorted(FULL_HOLIDAYS))
def test_weekday_sessions_are_exactly_weekdays_minus_official_holidays(year: int) -> None:
    expected = sorted(set(_weekdays(year)) - set(FULL_HOLIDAYS[year]))
    actual = list(nyse.sessions(date(year, 1, 1), date(year, 12, 31)))
    assert actual == expected


@pytest.mark.parametrize("year", sorted(FULL_HOLIDAYS))
def test_session_counts_per_year(year: int) -> None:
    # 2024: 262 weekdays - 10 holidays; 2025: 261 - 11; 2026: 261 - 10.
    weekdays = len(_weekdays(year))
    assert len(nyse.sessions(date(year, 1, 1), date(year, 12, 31))) == weekdays - len(
        FULL_HOLIDAYS[year]
    )


def test_saturdays_and_sundays_are_never_sessions() -> None:
    for day in nyse.sessions(date(2024, 1, 1), date(2024, 12, 31)):
        assert day.weekday() < 5
    assert not nyse.is_session(date(2024, 3, 9))  # Saturday
    assert not nyse.is_session(date(2024, 3, 10))  # Sunday


@pytest.mark.parametrize("early", ALL_EARLY_CLOSES)
def test_early_close_is_thirteen_hundred_new_york(early: date) -> None:
    assert nyse.is_session(early)
    close_utc = nyse.session_close_utc(early)
    # 13:00 New York is 17:00Z in EDT (July) and 18:00Z in EST (late November, December).
    expected_hour_utc = 17 if early.month == 7 else 18
    assert close_utc == datetime(early.year, early.month, early.day, expected_hour_utc, tzinfo=UTC)


@pytest.mark.parametrize("year", sorted(EARLY_CLOSES))
def test_no_early_close_other_than_the_official_ones(year: int) -> None:
    short = [
        day
        for day in nyse.sessions(date(year, 1, 1), date(year, 12, 31))
        if nyse.session_close_utc(day) - nyse.session_open_utc(day) < timedelta(hours=6)
    ]
    assert short == sorted(EARLY_CLOSES[year])


def test_special_closure_neighbours_are_sessions() -> None:
    assert nyse.is_session(date(2001, 9, 10))
    assert nyse.is_session(date(2001, 9, 17))  # trading resumed Monday 17 September 2001
    assert nyse.is_session(date(2012, 10, 31))
    assert nyse.next_session(date(2001, 9, 10)) == date(2001, 9, 17)
    assert nyse.next_session(date(2025, 1, 8)) == date(2025, 1, 10)
