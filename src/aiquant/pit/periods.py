"""Fiscal-period selection rules: period rule, staleness, June formation (WP7 W08, P7).

[G p.11]: "At the June decision, find the issuer's latest eligible annual fiscal period ending
in the previous calendar year. ... Set a maximum age of 18 months as a project staleness rule."
The exact comparison and the month arithmetic are PROPOSED DEFAULT P7 (approved, D30):

* the cutoff is the New York local date of ``d`` minus ``N`` calendar months, the day clamped
  to the last day of the target month; a period is stale iff ``period_end < cutoff`` (age
  exactly ``N`` months is allowed);
* the June rule is defined only when the New York local date of ``d`` is in June;
* offset 1 is the formation period (year ``y - 1``, 18 months), offset 2 the comparison period
  of the investment recipe (year ``y - 2``, no age limit).
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from aiquant.pit.model import RejectionCode

__all__ = [
    "JUNE_FORMATION_MAX_AGE_MONTHS",
    "PeriodRule",
    "PeriodRuleError",
    "is_stale",
    "june_formation_rule",
    "local_date_new_york",
    "shift_months",
    "staleness_cutoff",
]

NEW_YORK: Final = ZoneInfo("America/New_York")

JUNE_FORMATION_MAX_AGE_MONTHS: Final = 18
"""[G p.11]: "Set a maximum age of 18 months as a project staleness rule"."""


class PeriodRuleError(ValueError):
    """The period rule is undefined for this decision (carries the rejection code)."""

    def __init__(self, code: RejectionCode, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.detail = message


@dataclass(frozen=True)
class PeriodRule:
    """Step-3 parameters (W08): annual period ending in ``calendar_year``, optional max age.

    Raises:
        ValueError: if ``annual`` is not True (only annual periods exist in Phase 0A, W11 U1),
            ``calendar_year`` is not an integer, or ``max_age_months`` is not a positive integer
            or ``None``.
    """

    calendar_year: int
    max_age_months: int | None
    annual: bool = True

    def __post_init__(self) -> None:
        if self.annual is not True:
            raise ValueError("PeriodRule.annual must be True: quarterly periods are out of scope")
        if not isinstance(self.calendar_year, int) or isinstance(self.calendar_year, bool):
            raise ValueError(f"calendar_year must be an integer, got {self.calendar_year!r}")
        if self.max_age_months is not None and (
            not isinstance(self.max_age_months, int)
            or isinstance(self.max_age_months, bool)
            or self.max_age_months < 1
        ):
            raise ValueError(
                f"max_age_months must be a positive integer or None, got {self.max_age_months!r}"
            )


def _require_utc_instant(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError(f"{name} must be timezone-aware UTC (offset 0)")
    return value


def local_date_new_york(instant_utc: datetime) -> date:
    """The America/New_York calendar date of a UTC instant."""
    return _require_utc_instant(instant_utc, "instant_utc").astimezone(NEW_YORK).date()


def shift_months(day: date, months: int) -> date:
    """Shift ``day`` by whole calendar months, clamping the day to the target month's end.

    ``shift_months(date(2024, 5, 31), -18) == date(2022, 11, 30)``.
    """
    index = day.year * 12 + (day.month - 1) + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def staleness_cutoff(decision_utc: datetime, max_age_months: int) -> date:
    """P7 cutoff: local New York date of ``d`` minus ``max_age_months`` calendar months."""
    return shift_months(local_date_new_york(decision_utc), -max_age_months)


def is_stale(period_end: date, decision_utc: datetime, max_age_months: int) -> bool:
    """P7: stale iff ``period_end`` is strictly before the cutoff (equality is not stale)."""
    return period_end < staleness_cutoff(decision_utc, max_age_months)


def june_formation_rule(decision_utc: datetime, offset: int) -> PeriodRule:
    """The June-formation period rule for decision ``d`` (W08, P7, [G p.11], [G p.35]).

    Args:
        decision_utc: decision instant (UTC); its New York local date decides month and year.
        offset: 1 = formation period (``y - 1``, max age 18 months); 2 = comparison period of
            the investment recipe (``y - 2``, no age limit).

    Raises:
        PeriodRuleError: ``UNSUPPORTED_OFFSET`` if ``offset`` is not 1 or 2 (checked first);
            ``NOT_A_JUNE_DECISION`` if the New York local month of ``d`` is not June.
    """
    local = local_date_new_york(decision_utc)
    if type(offset) is not int or offset not in (1, 2):  # rejects bool and 1.0 as well
        raise PeriodRuleError(
            RejectionCode.UNSUPPORTED_OFFSET,
            f"offset must be 1 or 2, got {offset!r}",
        )
    if local.month != 6:
        raise PeriodRuleError(
            RejectionCode.NOT_A_JUNE_DECISION,
            f"decision local date {local.isoformat()} is not in June",
        )
    if offset == 1:
        return PeriodRule(
            calendar_year=local.year - 1, max_age_months=JUNE_FORMATION_MAX_AGE_MONTHS
        )
    return PeriodRule(calendar_year=local.year - 2, max_age_months=None)
