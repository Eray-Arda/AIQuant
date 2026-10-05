"""WP9 month grid: ordinals and the month-end session (M01)."""

from __future__ import annotations

from datetime import date

import pytest

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import (
    formation_session,
    month_end_session,
    month_label,
    month_ordinal,
    year_month,
)


@pytest.mark.parametrize(("year", "month"), [(1990, 1), (2023, 12), (2024, 2), (2026, 10)])
def test_ordinal_round_trip(year: int, month: int) -> None:
    assert year_month(month_ordinal(year, month)) == (year, month)
    assert month_label(month_ordinal(year, month)) == f"{year:04d}-{month:02d}"


def test_ordinals_are_consecutive_across_year_boundaries() -> None:
    assert month_ordinal(2024, 1) == month_ordinal(2023, 12) + 1
    assert month_ordinal(2024, 1) - month_ordinal(2023, 1) == 12


@pytest.mark.parametrize("month", [0, 13, -1])
def test_month_out_of_range_rejected(month: int) -> None:
    with pytest.raises(ValueError, match=r"month must be in 1\.\.12"):
        month_ordinal(2024, month)


@pytest.mark.parametrize("bad", [True, "2024-01", 1.5, None])
def test_year_month_rejects_non_int_ordinals(bad: object) -> None:
    with pytest.raises(TypeError):
        year_month(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("year", "month", "expected"),
    [
        (2023, 4, date(2023, 4, 28)),  # month ends on a weekend
        (2023, 12, date(2023, 12, 29)),
        (2024, 3, date(2024, 3, 28)),  # Good Friday 2024-03-29 is closed
        (2024, 11, date(2024, 11, 29)),  # early-close session is still the month-end session
        (2024, 12, date(2024, 12, 31)),
    ],
)
def test_month_end_session_is_last_nyse_session(year: int, month: int, expected: date) -> None:
    assert month_end_session(month_ordinal(year, month)) == expected


def test_formation_session_is_month_end_of_t_minus_1() -> None:
    assert formation_session(month_ordinal(2024, 1)) == date(2024, 1, 31)
    assert formation_session(month_ordinal(2024, 2)) == date(2024, 2, 29)


@pytest.mark.parametrize("bad", [True, "x", 1.0])
def test_formation_session_rejects_non_int(bad: object) -> None:
    with pytest.raises(FactorError) as caught:
        formation_session(bad)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_month_end_never_extrapolates_beyond_the_calendar() -> None:
    with pytest.raises(CalendarBoundsError):
        month_end_session(month_ordinal(2027, 1))
    with pytest.raises(CalendarBoundsError):
        formation_session(month_ordinal(1989, 12))
