"""Derivation of ``published_at`` / ``available_at`` for statement versions (WP7 W02, P2).

Thin, explicit wrappers over :mod:`aiquant.clocks` ([G p.6]):

* filing date only: ``available_at`` = close of the first NYSE session strictly after the local
  filing day (D9, ``NEXT_SESSION_CLOSE``); ``published_at`` = start of the local filing day in
  UTC with precision ``date`` (P2);
* precise acceptance timestamp: ``available_at`` = first scheduled decision strictly after
  ``accepted_at + operational_delay`` (D12). The delay (H19, UNRESOLVED) and the decision
  schedule are required keyword arguments: there is no default for either;
* reconstruction: a disclosed lag date plays the role of the filing date and ``published_at``
  becomes ``available_at`` (P2, precision ``reconstructed``). The lag is a caller input, never a
  default ([G p.6] "disclosed conservative lag").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from aiquant.clocks import (
    AvailabilityInstant,
    DecisionSchedule,
    available_from_acceptance_timestamp,
    available_from_filing_date,
)
from aiquant.pit.model import PublishedAtPrecision

__all__ = [
    "DerivedClocks",
    "derive_clocks_from_acceptance_timestamp",
    "derive_clocks_from_filing_date",
    "derive_clocks_reconstructed",
    "event_time_from_period_end",
    "published_at_from_filing_date",
]

_NEW_YORK = "America/New_York"


@dataclass(frozen=True)
class DerivedClocks:
    """The clocks that availability derivation determines for one row."""

    published_at: datetime
    published_at_precision: PublishedAtPrecision
    available_at: datetime


def published_at_from_filing_date(filing_date_local: date) -> datetime:
    """P2: New York midnight starting ``filing_date_local``, in UTC (DST applied)."""
    if isinstance(filing_date_local, datetime) or not isinstance(filing_date_local, date):
        raise TypeError(f"filing_date_local must be a datetime.date, got {filing_date_local!r}")
    return datetime.combine(filing_date_local, time.min, tzinfo=ZoneInfo(_NEW_YORK)).astimezone(UTC)


def event_time_from_period_end(period_end: date) -> datetime:
    """P2: 00:00:00Z of the calendar day after ``period_end`` (first instant after the period)."""
    if isinstance(period_end, datetime) or not isinstance(period_end, date):
        raise TypeError(f"period_end must be a datetime.date, got {period_end!r}")
    return datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=UTC)


def derive_clocks_from_filing_date(filing_date_local: date) -> DerivedClocks:
    """Clocks for a filing known only by its New York local date (D9, P2)."""
    return DerivedClocks(
        published_at=published_at_from_filing_date(filing_date_local),
        published_at_precision=PublishedAtPrecision.DATE,
        available_at=available_from_filing_date(
            filing_date_local,
            _NEW_YORK,
            availability_instant=AvailabilityInstant.NEXT_SESSION_CLOSE,
        ),
    )


def derive_clocks_from_acceptance_timestamp(
    accepted_at_utc: datetime,
    *,
    operational_delay: timedelta,
    decision_schedule: DecisionSchedule,
) -> DerivedClocks:
    """Clocks for a filing with a precise acceptance timestamp (D12).

    ``operational_delay`` (H19, UNRESOLVED) and ``decision_schedule`` have no defaults.
    ``published_at`` is the acceptance instant itself.
    """
    return DerivedClocks(
        published_at=accepted_at_utc,
        published_at_precision=PublishedAtPrecision.INSTANT,
        available_at=available_from_acceptance_timestamp(
            accepted_at_utc, operational_delay, decision_schedule
        ),
    )


def derive_clocks_reconstructed(lag_date_local: date) -> DerivedClocks:
    """Clocks for a reconstructed (lag-rule) row: the lag date plays the filing date (P2).

    ``published_at`` is set to ``available_at`` (conservative stand-in) with precision
    ``reconstructed``. A reconstructed row stays ``restated_unknown_vintage`` if its value is a
    latest-restated vendor value: the lag changes when it is visible, never its vintage ([G p.6]).
    """
    available_at = derive_clocks_from_filing_date(lag_date_local).available_at
    return DerivedClocks(
        published_at=available_at,
        published_at_precision=PublishedAtPrecision.RECONSTRUCTED,
        available_at=available_at,
    )
