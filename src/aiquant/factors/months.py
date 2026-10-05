"""Calendar-month ordinals and the month-end session (M01, [G p.8, p.10]).

A month is an ``int`` ordinal ``12 * year + month - 1`` so that month arithmetic (``t - 13``) is
plain integer arithmetic. The month-end of month k is the **last NYSE session of the calendar
month** ([G p.10] "month-end total-return index TR", [G p.8] "the last exchange close of month
m"); the calendar is the WP2 NYSE calendar and is never extrapolated.
"""

from __future__ import annotations

from datetime import date

from aiquant.calendar.nyse import last_session_of_month
from aiquant.factors.errors import FactorError, FactorErrorCode

__all__ = ["formation_session", "month_end_session", "month_label", "month_ordinal", "year_month"]


def _require_ordinal(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {value!r}")


def month_ordinal(year: int, month: int) -> int:
    """Return the ordinal of calendar month ``year``-``month`` (``12 * year + month - 1``).

    Raises:
        TypeError: if ``year`` or ``month`` is not an ``int`` (``bool`` and ``float`` are
            rejected; ``2024.0`` would otherwise produce a float ordinal).
        ValueError: if ``month`` is not in 1..12.
    """
    _require_ordinal(year, "year")
    _require_ordinal(month, "month")
    if not 1 <= month <= 12:
        raise ValueError(f"month must be in 1..12, got {month}")
    return 12 * year + month - 1


def year_month(ordinal: int) -> tuple[int, int]:
    """Return ``(year, month)`` of a month ordinal."""
    _require_ordinal(ordinal, "ordinal")
    year, month_zero_based = divmod(ordinal, 12)
    return year, month_zero_based + 1


def month_label(ordinal: int) -> str:
    """Return ``YYYY-MM`` for a month ordinal."""
    year, month = year_month(ordinal)
    return f"{year:04d}-{month:02d}"


def month_end_session(ordinal: int) -> date:
    """Return the last NYSE session of the month with this ordinal (M01).

    Raises:
        CalendarBoundsError: if the month is outside the calendar bounds.
    """
    year, month = year_month(ordinal)
    return last_session_of_month(year, month)


def formation_session(formation_month: int) -> date:
    """Return the formation date of the portfolio held in ``formation_month + 1``.

    The portfolio held in month t is formed at the close of the last NYSE session of month t-1
    (M01); ``formation_month`` is the ordinal of month t-1.

    Raises:
        FactorError: ``SCHEMA_ERROR`` if the ordinal is not an int.
        CalendarBoundsError: if the month is outside the calendar bounds.
    """
    if isinstance(formation_month, bool) or not isinstance(formation_month, int):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"formation_month must be an int month ordinal, got {formation_month!r}",
        )
    return month_end_session(formation_month)
