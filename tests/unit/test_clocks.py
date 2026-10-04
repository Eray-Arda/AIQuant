"""WP2: the four clocks and the availability rules ([G p.6, 7]; plan WP2 tests, H18, H19).

Open questions covered as explicit behaviour, never as silent defaults:
* H18 / SPEC AMBIGUITY: the filing-date rule needs ``availability_instant`` (open or close of the
  first session after the day ends); every case is asserted for both values.
* H19 UNRESOLVED: the operational delay is a required argument.
"""

import dataclasses
import inspect
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.calendar import nyse
from aiquant.clocks import (
    AvailabilityInstant,
    ClockError,
    ObservationClocks,
    available_from_acceptance_timestamp,
    available_from_filing_date,
    is_available,
)

OPEN = AvailabilityInstant.NEXT_SESSION_OPEN
CLOSE = AvailabilityInstant.NEXT_SESSION_CLOSE


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def _clocks(
    event: datetime | None = None,
    published: datetime | None = None,
    available: datetime | None = None,
    ingested: datetime | None = None,
) -> ObservationClocks:
    return ObservationClocks(
        event_time=event or _utc(2023, 12, 31),
        published_at=published or _utc(2024, 2, 20, 21),
        available_at=available or _utc(2024, 2, 21, 14, 30),
        ingested_at=ingested or _utc(2026, 10, 4, 12),
    )


# --------------------------------------------------------------------------------------------
# ObservationClocks: validation of [G p.7] "available_at no earlier than the information event"
# --------------------------------------------------------------------------------------------


def test_valid_clocks_are_stored_as_given_in_utc() -> None:
    clocks = _clocks()
    assert clocks.event_time == _utc(2023, 12, 31)
    assert clocks.published_at == _utc(2024, 2, 20, 21)
    assert clocks.available_at == _utc(2024, 2, 21, 14, 30)
    assert clocks.ingested_at == _utc(2026, 10, 4, 12)
    for field in dataclasses.fields(clocks):
        assert getattr(clocks, field.name).tzinfo is UTC


def test_fields_are_the_four_guide_clocks_in_order() -> None:
    assert [f.name for f in dataclasses.fields(ObservationClocks)] == [
        "event_time",
        "published_at",
        "available_at",
        "ingested_at",
    ]


def test_clocks_are_frozen() -> None:
    clocks = _clocks()
    with pytest.raises(dataclasses.FrozenInstanceError):
        clocks.available_at = _utc(2030, 1, 1)  # type: ignore[misc]


def test_utc_equivalent_tzinfo_is_normalised() -> None:
    clocks = _clocks(available=datetime(2024, 2, 21, 14, 30, tzinfo=timezone.utc))  # noqa: UP017 (alias is the point)
    assert clocks.available_at.tzinfo is UTC


def test_available_before_published_is_rejected() -> None:
    with pytest.raises(ClockError, match="earlier than published_at"):
        _clocks(published=_utc(2024, 2, 20, 21), available=_utc(2024, 2, 20, 20, 59))


def test_available_before_event_time_is_rejected() -> None:
    with pytest.raises(ClockError, match="earlier than event_time"):
        _clocks(
            event=_utc(2024, 3, 1),
            published=_utc(2024, 2, 20),
            available=_utc(2024, 2, 21),
        )


def test_available_equal_to_published_and_event_is_accepted() -> None:
    instant = _utc(2024, 2, 20, 21)
    clocks = _clocks(event=instant, published=instant, available=instant)
    assert clocks.available_at == clocks.published_at == clocks.event_time


def test_published_before_event_time_is_not_required_by_the_guide() -> None:
    # [G] does not state published_at >= event_time; only available_at is bounded (design 9.6).
    clocks = _clocks(
        event=_utc(2024, 2, 1),
        published=_utc(2024, 1, 15),
        available=_utc(2024, 2, 1),
    )
    assert clocks.published_at < clocks.event_time


@pytest.mark.parametrize("field", ["event_time", "published_at", "available_at", "ingested_at"])
def test_naive_datetime_is_rejected_in_every_field(field: str) -> None:
    values = {
        "event_time": _utc(2023, 12, 31),
        "published_at": _utc(2024, 2, 20, 21),
        "available_at": _utc(2024, 2, 21, 14, 30),
        "ingested_at": _utc(2026, 10, 4, 12),
    }
    values[field] = values[field].replace(tzinfo=None)
    with pytest.raises(ValueError, match=f"{field} must be timezone-aware UTC"):
        ObservationClocks(**values)


@pytest.mark.parametrize("field", ["event_time", "published_at", "available_at", "ingested_at"])
def test_non_utc_offset_is_rejected_in_every_field(field: str) -> None:
    values = {
        "event_time": _utc(2023, 12, 31),
        "published_at": _utc(2024, 2, 20, 21),
        "available_at": _utc(2024, 2, 21, 14, 30),
        "ingested_at": _utc(2026, 10, 4, 12),
    }
    values[field] = values[field].astimezone(timezone(timedelta(hours=-5)))
    with pytest.raises(ValueError, match=f"{field} must be UTC"):
        ObservationClocks(**values)


def test_non_datetime_is_rejected() -> None:
    with pytest.raises(TypeError, match="event_time must be a datetime"):
        ObservationClocks(
            event_time="2023-12-31",  # type: ignore[arg-type]
            published_at=_utc(2024, 2, 20),
            available_at=_utc(2024, 2, 21),
            ingested_at=_utc(2026, 10, 4),
        )
    with pytest.raises(TypeError):
        ObservationClocks(
            event_time=date(2023, 12, 31),  # type: ignore[arg-type]
            published_at=_utc(2024, 2, 20),
            available_at=_utc(2024, 2, 21),
            ingested_at=_utc(2026, 10, 4),
        )


def test_replace_revalidates_so_a_derived_value_cannot_break_the_invariant() -> None:
    clocks = _clocks()
    with pytest.raises(ClockError):
        dataclasses.replace(clocks, available_at=_utc(2023, 1, 1))
    with pytest.raises(ValueError, match="naive"):
        dataclasses.replace(clocks, ingested_at=datetime(2026, 10, 4))


# --------------------------------------------------------------------------------------------
# ingested_at is provenance only
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ingested",
    [
        _utc(1990, 1, 1),  # long before the observation was public
        _utc(2024, 2, 21, 14, 29),
        _utc(2024, 2, 21, 14, 30),
        _utc(2026, 10, 4, 12),  # a present-day download of a past observation
        _utc(9999, 12, 31),
    ],
)
def test_ingested_at_never_changes_availability(ingested: datetime) -> None:
    base = _clocks()
    other = dataclasses.replace(base, ingested_at=ingested)
    for decision in (
        _utc(2024, 2, 21, 14, 29),
        _utc(2024, 2, 21, 14, 30),
        _utc(2024, 2, 21, 14, 31),
        _utc(2020, 1, 1),
        _utc(2030, 1, 1),
    ):
        assert is_available(other, decision) == is_available(base, decision)


def test_present_day_download_is_available_at_its_historical_time_not_ingestion_time() -> None:
    clocks = _clocks(ingested=_utc(2026, 10, 4, 12))
    assert is_available(clocks, _utc(2024, 3, 1))  # long before ingested_at
    assert not is_available(clocks, _utc(2024, 2, 20))


def test_no_availability_function_takes_an_ingestion_time() -> None:
    for func in (available_from_filing_date, available_from_acceptance_timestamp, is_available):
        assert "ingested_at" not in inspect.signature(func).parameters


def test_is_available_is_inclusive_at_available_at() -> None:
    clocks = _clocks()
    assert is_available(clocks, clocks.available_at)
    assert is_available(clocks, clocks.available_at + timedelta(microseconds=1))
    assert not is_available(clocks, clocks.available_at - timedelta(microseconds=1))


def test_is_available_rejects_naive_non_utc_and_wrong_types() -> None:
    clocks = _clocks()
    with pytest.raises(ValueError, match="naive"):
        is_available(clocks, datetime(2024, 3, 1))
    with pytest.raises(ValueError, match="UTC"):
        is_available(clocks, datetime(2024, 3, 1, tzinfo=timezone(timedelta(hours=1))))
    with pytest.raises(TypeError):
        is_available(clocks, "2024-03-01")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        is_available("not clocks", _utc(2024, 3, 1))  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------
# available_from_filing_date: "end of that local calendar day plus one trading session" [G p.6]
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filing", "session", "open_utc", "close_utc"),
    [
        # Friday, in the week the US moved to daylight time (2024-03-10): Monday is EDT.
        (date(2024, 3, 8), date(2024, 3, 11), _utc(2024, 3, 11, 13, 30), _utc(2024, 3, 11, 20)),
        # Saturday and Sunday filings map to the same Monday.
        (date(2024, 3, 9), date(2024, 3, 11), _utc(2024, 3, 11, 13, 30), _utc(2024, 3, 11, 20)),
        (date(2024, 3, 10), date(2024, 3, 11), _utc(2024, 3, 11, 13, 30), _utc(2024, 3, 11, 20)),
        # Ordinary weekday: the filing day itself is never the answer.
        (date(2024, 3, 4), date(2024, 3, 5), _utc(2024, 3, 5, 14, 30), _utc(2024, 3, 5, 21)),
        # Day before a holiday (July 3 is an early-close day; July 4 is closed): Friday July 5.
        (date(2024, 7, 3), date(2024, 7, 5), _utc(2024, 7, 5, 13, 30), _utc(2024, 7, 5, 20)),
        # The holiday itself.
        (date(2024, 7, 4), date(2024, 7, 5), _utc(2024, 7, 5, 13, 30), _utc(2024, 7, 5, 20)),
        # Day before Good Friday: Monday after.
        (date(2024, 3, 28), date(2024, 4, 1), _utc(2024, 4, 1, 13, 30), _utc(2024, 4, 1, 20)),
        # Good Friday itself.
        (date(2024, 3, 29), date(2024, 4, 1), _utc(2024, 4, 1, 13, 30), _utc(2024, 4, 1, 20)),
        # Eve of Thanksgiving: Friday after is an early close (13:00 EST = 18:00Z).
        (
            date(2024, 11, 27),
            date(2024, 11, 29),
            _utc(2024, 11, 29, 14, 30),
            _utc(2024, 11, 29, 18),
        ),
        # Friday after Thanksgiving (early close): next is Monday.
        (date(2024, 11, 29), date(2024, 12, 2), _utc(2024, 12, 2, 14, 30), _utc(2024, 12, 2, 21)),
        # Friday before the end of daylight time: EDT filing, EST session.
        (date(2024, 11, 1), date(2024, 11, 4), _utc(2024, 11, 4, 14, 30), _utc(2024, 11, 4, 21)),
        # Christmas Eve (early close) into the Christmas holiday.
        (
            date(2024, 12, 24),
            date(2024, 12, 26),
            _utc(2024, 12, 26, 14, 30),
            _utc(2024, 12, 26, 21),
        ),
        # Special closure: NYSE was closed on 2025-01-09 (national day of mourning).
        (date(2025, 1, 8), date(2025, 1, 10), _utc(2025, 1, 10, 14, 30), _utc(2025, 1, 10, 21)),
        # Year end across New Year's Day.
        (date(2025, 12, 31), date(2026, 1, 2), _utc(2026, 1, 2, 14, 30), _utc(2026, 1, 2, 21)),
    ],
)
def test_filing_date_maps_to_the_first_session_strictly_after(
    filing: date, session: date, open_utc: datetime, close_utc: datetime
) -> None:
    assert nyse.next_session(filing) == session  # same session as the calendar says
    assert available_from_filing_date(filing, availability_instant=OPEN) == open_utc
    assert available_from_filing_date(filing, availability_instant=CLOSE) == close_utc
    # The default zone is America/New_York.
    assert (
        available_from_filing_date(filing, "America/New_York", availability_instant=OPEN)
        == open_utc
    )


def test_filing_date_results_are_timezone_aware_utc() -> None:
    for instant in (OPEN, CLOSE):
        result = available_from_filing_date(date(2024, 3, 8), availability_instant=instant)
        assert result.tzinfo is UTC


def test_filing_on_a_session_is_not_available_the_same_day() -> None:
    filing = date(2024, 3, 6)
    assert nyse.is_session(filing)
    assert available_from_filing_date(filing, availability_instant=OPEN) > nyse.session_close_utc(
        filing
    )


@pytest.mark.parametrize(
    ("filing", "tz", "expected_open"),
    [
        # Tokyo: 2024-03-08 ends at 15:00Z, after the 14:30Z open of session 2024-03-08, so that
        # session was already open when the day ended: the next one is Monday.
        (date(2024, 3, 8), "Asia/Tokyo", _utc(2024, 3, 11, 13, 30)),
        # Tokyo 2024-03-07 ends at 2024-03-07 15:00Z, before the next session (03-08) opens.
        (date(2024, 3, 7), "Asia/Tokyo", _utc(2024, 3, 8, 14, 30)),
        # Los Angeles: 2024-03-07 ends at 2024-03-08 08:00Z (PST), before Friday's open.
        (date(2024, 3, 7), "America/Los_Angeles", _utc(2024, 3, 8, 14, 30)),
        # Los Angeles Friday: day ends Saturday 08:00Z; next open is Monday.
        (date(2024, 3, 8), "America/Los_Angeles", _utc(2024, 3, 11, 13, 30)),
        (date(2024, 3, 8), "UTC", _utc(2024, 3, 11, 13, 30)),
    ],
)
def test_filing_date_in_other_time_zones(filing: date, tz: str, expected_open: datetime) -> None:
    assert available_from_filing_date(filing, tz, availability_instant=OPEN) == expected_open


def test_filing_date_unknown_time_zone_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown time zone"):
        available_from_filing_date(date(2024, 3, 8), "Not/AZone", availability_instant=OPEN)


@pytest.mark.parametrize("bad_tz", ["America", "America/", "", "../x", "/etc/passwd", "Not/AZone"])
def test_filing_date_bad_time_zone_string_raises_value_error_naming_tz(bad_tz: str) -> None:
    # "America" is a directory in the tz database: it used to leak IsADirectoryError.
    with pytest.raises(ValueError, match="tz") as excinfo:
        available_from_filing_date(date(2024, 3, 8), bad_tz, availability_instant=OPEN)
    assert not isinstance(excinfo.value, OSError)
    assert repr(bad_tz) in str(excinfo.value)


@pytest.mark.parametrize("bad_tz", [None, 5, b"UTC", ["UTC"]])
def test_filing_date_non_string_time_zone_raises_type_error_naming_tz(bad_tz: object) -> None:
    with pytest.raises(TypeError, match="tz"):
        available_from_filing_date(
            date(2024, 3, 8),
            bad_tz,  # type: ignore[arg-type]
            availability_instant=OPEN,
        )


def test_filing_date_equal_to_local_midnight_moves_to_the_following_session() -> None:
    """D13: the selected session must open strictly after the local filing day ends.

    Australia/Adelaide is UTC+10:30 (ACDT) on 2024-03-11, so that local day ends at
    2024-03-11 13:30Z, which is exactly the New York open of session 2024-03-11 (EDT).
    That session opens at the instant the day ends, not after it, so the answer is the next
    session, 2024-03-12 (open 13:30Z, close 20:00Z).
    """
    end_of_day = datetime(2024, 3, 12, tzinfo=ZoneInfo("Australia/Adelaide")).astimezone(UTC)
    assert end_of_day == _utc(2024, 3, 11, 13, 30)
    assert end_of_day == nyse.session_open_utc(date(2024, 3, 11))  # the equality being tested
    for instant, expected in ((OPEN, _utc(2024, 3, 12, 13, 30)), (CLOSE, _utc(2024, 3, 12, 20))):
        result = available_from_filing_date(
            date(2024, 3, 11), "Australia/Adelaide", availability_instant=instant
        )
        assert result == expected
        assert result > end_of_day


def test_filing_date_rejects_datetime_and_wrong_types() -> None:
    with pytest.raises(TypeError, match=r"datetime\.date"):
        available_from_filing_date(
            datetime(2024, 3, 8, 12, 0),  # type: ignore[arg-type]
            availability_instant=OPEN,
        )
    with pytest.raises(TypeError, match=r"datetime\.date"):
        available_from_filing_date("2024-03-08", availability_instant=OPEN)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="AvailabilityInstant"):
        available_from_filing_date(date(2024, 3, 8), availability_instant="open")  # type: ignore[arg-type]


def test_filing_date_outside_calendar_bounds_raises_not_extrapolates() -> None:
    # Last in-bounds session is 2026-12-31, so a filing on 2026-12-30 resolves to it ...
    assert available_from_filing_date(date(2026, 12, 30), availability_instant=OPEN) == _utc(
        2026, 12, 31, 14, 30
    )
    # ... but a filing on it needs a later session that the calendar refuses to guess.
    for filing in (date(2026, 12, 31), date(2027, 1, 4), date.max):
        with pytest.raises(nyse.CalendarBoundsError):
            available_from_filing_date(filing, availability_instant=OPEN)
    with pytest.raises(nyse.CalendarBoundsError):
        available_from_filing_date(date(1989, 6, 1), availability_instant=OPEN)


def test_close_interpretation_is_never_earlier_than_open_interpretation() -> None:
    for filing in (date(2024, 3, 8), date(2024, 7, 3), date(2024, 11, 27), date(2025, 1, 8)):
        assert available_from_filing_date(
            filing, availability_instant=CLOSE
        ) > available_from_filing_date(filing, availability_instant=OPEN)


def test_open_versus_close_only_matters_between_open_and_close_of_the_session() -> None:
    """Worked example of the H18 ambiguity: Friday filing, Monday session (2024-03-11)."""
    filing = date(2024, 3, 8)
    for instant, at_close_decision, intraday_decision in (
        (OPEN, True, True),
        (CLOSE, True, False),
    ):
        available_at = available_from_filing_date(filing, availability_instant=instant)
        clocks = _clocks(event=_utc(2024, 3, 1), published=_utc(2024, 3, 1), available=available_at)
        # A decision at the Monday close (the plan's monthly decision convention) sees both.
        assert is_available(clocks, nyse.session_close_utc(date(2024, 3, 11))) is at_close_decision
        # A decision at 15:00Z on Monday sees only interpretation A.
        assert is_available(clocks, _utc(2024, 3, 11, 15)) is intraday_decision
        # Neither interpretation is available at the Friday close.
        assert not is_available(clocks, nyse.session_close_utc(filing))


def test_availability_instant_has_no_default_and_both_values_exist() -> None:
    params = inspect.signature(available_from_filing_date).parameters
    assert params["availability_instant"].default is inspect.Parameter.empty
    assert params["availability_instant"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["tz"].default == "America/New_York"
    assert {member.value for member in AvailabilityInstant} == {
        "next_session_open",
        "next_session_close",
    }
    with pytest.raises(TypeError, match="availability_instant"):
        available_from_filing_date(date(2024, 3, 8))  # type: ignore[call-arg]


# These weekdays are NYSE holidays in 2019-2026 (hard-coded, independent of the library).
_NYSE_CLOSED_WEEKDAYS = frozenset(
    {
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
        date(2024, 3, 29),
        date(2024, 7, 4),
        date(2025, 1, 9),
        date(2025, 4, 18),
        date(2026, 4, 3),
        date(2026, 7, 3),
    }
)
_NEW_YORK = ZoneInfo("America/New_York")


@settings(derandomize=True, deadline=None, max_examples=300)
@given(
    filing=st.dates(min_value=date(1990, 1, 1), max_value=date(2026, 12, 29)),
    instant=st.sampled_from([OPEN, CLOSE]),
)
def test_filing_availability_is_after_end_of_local_day_and_on_a_session_instant(
    filing: date, instant: AvailabilityInstant
) -> None:
    result = available_from_filing_date(filing, availability_instant=instant)
    # End of the filing day is New York local midnight (04:00Z in EDT, 05:00Z in EST).
    end_of_filing_day = datetime.combine(
        filing + timedelta(days=1), datetime.min.time(), tzinfo=_NEW_YORK
    ).astimezone(UTC)
    assert end_of_filing_day.hour in {4, 5}
    assert result > end_of_filing_day
    # Checks that do not re-derive the answer from next_session:
    local = result.astimezone(_NEW_YORK)
    assert result.tzinfo is UTC
    assert local.date() > filing  # never the filing day itself
    assert (local.date() - filing).days <= 7  # no closure in 1990-2026 spans more than a week
    assert local.weekday() < 5  # never a weekend
    assert local.date() not in _NYSE_CLOSED_WEEKDAYS  # never a hard-coded holiday
    assert (local.month, local.day) not in {(1, 1), (7, 4), (12, 25)}  # fixed-date holidays
    if instant is OPEN:
        assert (local.hour, local.minute) == (9, 30)
    else:
        assert local.minute == 0
        assert local.hour in {13, 14, 16}  # regular 16:00; early 13:00 (14:00 in the early 1990s)
    # And it agrees with the calendar's own first session after the filing date.
    session = nyse.next_session(filing)
    expected = (
        nyse.session_open_utc(session) if instant is OPEN else nyse.session_close_utc(session)
    )
    assert result == expected


@settings(derandomize=True, deadline=None, max_examples=200)
@given(filing=st.dates(min_value=date(1990, 1, 1), max_value=date(2026, 12, 29)))
def test_filing_availability_never_precedes_the_information_event(filing: date) -> None:
    """[G p.7]: available_at no earlier than the event, even for a late-evening local event.

    The information event is 23:30 New York time on the filing day (published at once); the
    availability instant must still be strictly later and the clocks object must accept it.
    """
    late_evening = datetime.combine(filing, datetime.min.time().replace(hour=23, minute=30))
    event = late_evening.replace(tzinfo=_NEW_YORK).astimezone(UTC)
    for instant in (OPEN, CLOSE):
        available_at = available_from_filing_date(filing, availability_instant=instant)
        clocks = ObservationClocks(
            event_time=event,
            published_at=event,
            available_at=available_at,
            ingested_at=_utc(2026, 10, 4),
        )
        assert clocks.available_at > clocks.published_at
        assert clocks.available_at > clocks.event_time


# --------------------------------------------------------------------------------------------
# available_from_acceptance_timestamp: fixed delay, then the next scheduled decision [G p.6]
# --------------------------------------------------------------------------------------------


def _next_close_at_or_after(instant: datetime) -> datetime:
    """Test decision schedule: the first NYSE session close at or after ``instant``."""
    start = (instant - timedelta(days=1)).date()
    for session in nyse.sessions(start, start + timedelta(days=14)):
        close = nyse.session_close_utc(session)
        if close >= instant:
            return close
    raise AssertionError("no close found")  # pragma: no cover


@pytest.mark.parametrize(
    ("accepted", "delay", "expected"),
    [
        # 10:30 EST + 1h = 11:30 EST, before that day's close (21:00Z, EST).
        (_utc(2024, 3, 8, 15, 30), timedelta(hours=1), _utc(2024, 3, 8, 21)),
        # 15:30 EST + 1h = 16:30 EST, after the close: next scheduled decision is Monday's
        # close, which is in EDT (20:00Z).
        (_utc(2024, 3, 8, 20, 30), timedelta(hours=1), _utc(2024, 3, 11, 20)),
        # The delayed instant equals the close exactly: D12 reads "the next scheduled decision"
        # as strictly after it, so the FOLLOWING decision (Monday's close, EDT 20:00Z).
        (_utc(2024, 3, 8, 20), timedelta(hours=1), _utc(2024, 3, 11, 20)),
        # Weekend acceptance: next scheduled decision is Monday's close.
        (_utc(2024, 3, 9, 12), timedelta(hours=2), _utc(2024, 3, 11, 20)),
        # Early close: 12:30 EDT + 1h = 13:30 EDT, after the 13:00 early close; July 4 is a
        # holiday, so the decision is Friday 2024-07-05.
        (_utc(2024, 7, 3, 16, 30), timedelta(hours=1), _utc(2024, 7, 5, 20)),
        # A delay that spans a holiday weekend.
        (_utc(2024, 3, 28, 20, 30), timedelta(hours=1), _utc(2024, 4, 1, 20)),
        # Zero delay is a value the caller may choose deliberately; it is not a default.
        (_utc(2024, 3, 8, 20, 59), timedelta(0), _utc(2024, 3, 8, 21)),
        # Multi-day delay.
        (_utc(2024, 11, 1, 12), timedelta(days=2), _utc(2024, 11, 4, 21)),
    ],
)
def test_acceptance_timestamp_adds_delay_then_takes_next_decision(
    accepted: datetime, delay: timedelta, expected: datetime
) -> None:
    result = available_from_acceptance_timestamp(accepted, delay, _next_close_at_or_after)
    assert result == expected
    assert result.tzinfo is UTC
    assert result > accepted + delay  # D12: strictly after


def test_acceptance_exactly_at_a_decision_instant_with_zero_delay_uses_the_following_one() -> None:
    """D12: accepted exactly at the Friday close, delay 0 -> the Monday close, not that instant."""
    friday_close = nyse.session_close_utc(date(2024, 3, 8))
    assert friday_close == _utc(2024, 3, 8, 21)
    result = available_from_acceptance_timestamp(
        friday_close, timedelta(0), _next_close_at_or_after
    )
    assert result == _utc(2024, 3, 11, 20)
    assert result > friday_close
    # One microsecond earlier the Friday close is still the next decision.
    assert (
        available_from_acceptance_timestamp(
            friday_close - timedelta(microseconds=1), timedelta(0), _next_close_at_or_after
        )
        == friday_close
    )


def test_acceptance_at_decision_instant_asks_the_schedule_again_only_when_needed() -> None:
    seen: list[datetime] = []
    decisions = [_utc(2024, 3, 8, 21), _utc(2024, 3, 11, 20)]

    def schedule(instant: datetime) -> datetime:
        seen.append(instant)
        return next(d for d in decisions if d >= instant)

    result = available_from_acceptance_timestamp(
        _utc(2024, 3, 8, 20, 30), timedelta(minutes=30), schedule
    )
    assert result == _utc(2024, 3, 11, 20)
    assert seen == [_utc(2024, 3, 8, 21), _utc(2024, 3, 8, 21) + timedelta(microseconds=1)]


def test_acceptance_timestamp_passes_the_delayed_instant_to_the_schedule() -> None:
    seen: list[datetime] = []

    def schedule(instant: datetime) -> datetime:
        seen.append(instant)
        return instant + timedelta(minutes=5)

    result = available_from_acceptance_timestamp(
        _utc(2024, 3, 8, 15, 30), timedelta(minutes=45), schedule
    )
    assert seen == [_utc(2024, 3, 8, 16, 15)]
    assert result == _utc(2024, 3, 8, 16, 20)


def test_acceptance_timestamp_required_arguments_have_no_defaults() -> None:
    params = inspect.signature(available_from_acceptance_timestamp).parameters
    assert list(params) == ["accepted_at_utc", "operational_delay", "decision_schedule"]
    assert all(p.default is inspect.Parameter.empty for p in params.values())
    with pytest.raises(TypeError, match="operational_delay"):
        available_from_acceptance_timestamp(  # type: ignore[call-arg]
            _utc(2024, 3, 8, 15), decision_schedule=_next_close_at_or_after
        )
    with pytest.raises(TypeError, match="decision_schedule"):
        available_from_acceptance_timestamp(  # type: ignore[call-arg]
            _utc(2024, 3, 8, 15), timedelta(hours=1)
        )


def test_acceptance_timestamp_rejects_naive_and_non_utc() -> None:
    with pytest.raises(ValueError, match="naive"):
        available_from_acceptance_timestamp(
            datetime(2024, 3, 8, 15),
            timedelta(hours=1),
            _next_close_at_or_after,
        )
    with pytest.raises(ValueError, match="UTC"):
        available_from_acceptance_timestamp(
            datetime(2024, 3, 8, 10, tzinfo=timezone(timedelta(hours=-5))),
            timedelta(hours=1),
            _next_close_at_or_after,
        )
    with pytest.raises(TypeError):
        available_from_acceptance_timestamp(
            "2024-03-08T15:00:00Z",  # type: ignore[arg-type]
            timedelta(hours=1),
            _next_close_at_or_after,
        )


def test_acceptance_timestamp_rejects_negative_and_non_timedelta_delay() -> None:
    with pytest.raises(ValueError, match="operational_delay must be >= 0"):
        available_from_acceptance_timestamp(
            _utc(2024, 3, 8, 15), timedelta(seconds=-1), _next_close_at_or_after
        )
    with pytest.raises(TypeError, match="timedelta"):
        available_from_acceptance_timestamp(
            _utc(2024, 3, 8, 15),
            3600,  # type: ignore[arg-type]
            _next_close_at_or_after,
        )


@pytest.mark.parametrize(
    ("bad_schedule", "message"),
    [
        (lambda instant: instant - timedelta(seconds=1), "earlier than the instant"),
        (lambda instant: instant.replace(tzinfo=None), "naive"),
        (
            lambda instant: instant.astimezone(timezone(timedelta(hours=2))),
            "UTC",
        ),
        (lambda instant: "2024-03-08T21:00:00Z", "must be a datetime"),
    ],
)
def test_acceptance_timestamp_rejects_a_schedule_that_breaks_its_contract(
    bad_schedule: Callable[[datetime], datetime], message: str
) -> None:
    with pytest.raises(ClockError, match=message):
        available_from_acceptance_timestamp(_utc(2024, 3, 8, 15), timedelta(hours=1), bad_schedule)


def test_acceptance_timestamp_result_builds_a_valid_clocks_object() -> None:
    accepted = _utc(2024, 2, 20, 21, 30)
    available_at = available_from_acceptance_timestamp(
        accepted, timedelta(minutes=30), _next_close_at_or_after
    )
    clocks = ObservationClocks(
        event_time=_utc(2023, 12, 31),
        published_at=accepted,
        available_at=available_at,
        ingested_at=_utc(2026, 10, 4),
    )
    assert available_at == _utc(2024, 2, 21, 21)  # accepted after hours: next day's close
    assert not is_available(clocks, _utc(2024, 2, 21, 20, 59))
    assert is_available(clocks, _utc(2024, 2, 21, 21))


# --------------------------------------------------------------------------------------------
# Determinism: results do not depend on the process-local time zone (TZ environment variable)
# --------------------------------------------------------------------------------------------

_TZ_PROBE = Path(__file__).parent / "calendar" / "tz_probe.py"


def _run_probe(tz_name: str) -> dict[str, object]:
    env = {**os.environ, "TZ": tz_name}
    completed = subprocess.run(  # noqa: S603 - fixed argv, no untrusted input
        [sys.executable, str(_TZ_PROBE)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    result: dict[str, object] = json.loads(completed.stdout)
    return result


def test_calendar_and_clock_results_are_independent_of_the_process_time_zone() -> None:
    tokyo = _run_probe("Asia/Tokyo")
    new_york = _run_probe("America/New_York")
    kiritimati = _run_probe("Pacific/Kiritimati")
    # The probe really ran in different local zones (otherwise the test would prove nothing).
    assert tokyo["local_offset_hours"] == 9
    assert kiritimati["local_offset_hours"] == 14
    assert new_york["local_offset_hours"] in {-5, -4}
    assert tokyo["rows"] == new_york["rows"] == kiritimati["rows"]
    rows = tokyo["rows"]
    assert isinstance(rows, list)
    # Hard-coded anchors: Friday 2024-03-08 filing, New York, open then close of Monday.
    assert "2024-03-11T13:30:00+00:00" in rows
    assert "2024-03-11T20:00:00+00:00" in rows
    # The Adelaide D13 equality case resolved to 2024-03-12 open, in any process zone.
    adelaide_row = rows[6 * 4 * 2]
    assert adelaide_row == "2024-03-12T13:30:00+00:00"
