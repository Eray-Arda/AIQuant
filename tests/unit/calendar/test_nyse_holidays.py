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

# Explicit expected UTC close of every early-close date above (13:00 America/New_York):
# 17:00Z while daylight time applies (July), 18:00Z in standard time (late Nov, Dec).
EARLY_CLOSE_UTC: dict[date, datetime] = {
    date(2019, 7, 3): datetime(2019, 7, 3, 17, tzinfo=UTC),
    date(2024, 7, 3): datetime(2024, 7, 3, 17, tzinfo=UTC),
    date(2024, 11, 29): datetime(2024, 11, 29, 18, tzinfo=UTC),
    date(2024, 12, 24): datetime(2024, 12, 24, 18, tzinfo=UTC),
    date(2025, 7, 3): datetime(2025, 7, 3, 17, tzinfo=UTC),
    date(2025, 11, 28): datetime(2025, 11, 28, 18, tzinfo=UTC),
    date(2025, 12, 24): datetime(2025, 12, 24, 18, tzinfo=UTC),
    date(2026, 11, 27): datetime(2026, 11, 27, 18, tzinfo=UTC),
    date(2026, 12, 24): datetime(2026, 12, 24, 18, tzinfo=UTC),
}

# 2019-2023 checks, hard-coded from NYSE holiday rules (not from the library):
# * Juneteenth became an NYSE holiday in 2022: 2021-06-18 (Friday) was a normal session,
#   2022-06-19 fell on a Sunday so Monday 2022-06-20 was closed, 2023-06-19 (Monday) closed.
# * New Year's Day 2022 fell on a Saturday: NYSE does not close the preceding Friday
#   (2021-12-31 trades) but Christmas 2021 (Saturday) was observed on Friday 2021-12-24.
# * Christmas 2022 and New Year's Day 2023 fell on Sundays and were observed on Mondays.
# * Independence Day 2020 fell on a Saturday and was observed on Friday 2020-07-03; the day
#   before (2020-07-02) is a full 16:00 EDT = 20:00Z session; 2019-07-03 (day before a
#   Thursday July 4) closes early at 13:00 EDT = 17:00Z.
# * Good Friday = Friday before Easter (2019-04-21, 2020-04-12, 2021-04-04, 2022-04-17,
#   2023-04-09).
# * The day after Thanksgiving (fourth Thursday of November) closes at 13:00 EST = 18:00Z.
# * 2018-12-05: national day of mourning for President George H. W. Bush.
CLOSED_2018_2023: list[date] = [
    date(2018, 12, 5),
    date(2019, 4, 19),
    date(2020, 4, 10),
    date(2020, 7, 3),
    date(2021, 4, 2),
    date(2021, 12, 24),
    date(2022, 4, 15),
    date(2022, 6, 20),
    date(2022, 12, 26),
    date(2023, 1, 2),
    date(2023, 4, 7),
    date(2023, 6, 19),
]
SESSIONS_2019_2023: dict[date, datetime] = {
    # session date -> expected UTC close
    date(2021, 6, 18): datetime(2021, 6, 18, 20, tzinfo=UTC),  # Juneteenth not yet a holiday
    date(2021, 12, 31): datetime(2021, 12, 31, 21, tzinfo=UTC),  # Friday before Sat Jan 1
    date(2020, 7, 2): datetime(2020, 7, 2, 20, tzinfo=UTC),  # full session before observed holiday
    date(2019, 7, 3): datetime(2019, 7, 3, 17, tzinfo=UTC),  # early close
    date(2019, 11, 29): datetime(2019, 11, 29, 18, tzinfo=UTC),  # day after Thanksgiving
    date(2020, 11, 27): datetime(2020, 11, 27, 18, tzinfo=UTC),
    date(2021, 11, 26): datetime(2021, 11, 26, 18, tzinfo=UTC),
    date(2022, 11, 25): datetime(2022, 11, 25, 18, tzinfo=UTC),
    date(2023, 11, 24): datetime(2023, 11, 24, 18, tzinfo=UTC),
}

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


def test_early_close_table_covers_every_early_close_date() -> None:
    expected_dates = set(ALL_EARLY_CLOSES) | {date(2019, 7, 3)}
    assert set(EARLY_CLOSE_UTC) == expected_dates


@pytest.mark.parametrize(("early", "expected_close"), sorted(EARLY_CLOSE_UTC.items()))
def test_early_close_is_thirteen_hundred_new_york(early: date, expected_close: datetime) -> None:
    assert nyse.is_session(early)
    assert nyse.session_close_utc(early) == expected_close


@pytest.mark.parametrize("closed", CLOSED_2018_2023)
def test_2018_2023_closed_days_are_not_sessions(
    closed: date, library_calendar: xc.ExchangeCalendar
) -> None:
    assert not nyse.is_session(closed)
    assert not library_calendar.is_session(closed.isoformat())


@pytest.mark.parametrize(("session", "expected_close"), sorted(SESSIONS_2019_2023.items()))
def test_2019_2023_sessions_have_the_expected_close(
    session: date, expected_close: datetime, library_calendar: xc.ExchangeCalendar
) -> None:
    assert nyse.is_session(session)
    assert library_calendar.is_session(session.isoformat())
    assert nyse.session_close_utc(session) == expected_close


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
