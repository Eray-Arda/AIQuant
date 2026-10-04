"""Subprocess probe for the process-time-zone determinism test (not a test module).

Run as ``TZ=<zone> python tz_probe.py``; prints one JSON object with the local UTC offset of the
process and a list of calendar/clock results as strings. ``test_clocks.py`` runs it under several
``TZ`` values and requires identical ``rows``.
"""

import json
import sys
from datetime import UTC, date, datetime, timedelta

from aiquant.calendar import nyse
from aiquant.clocks import (
    AvailabilityInstant,
    available_from_acceptance_timestamp,
    available_from_filing_date,
)

_FILINGS = (
    date(2024, 3, 8),
    date(2024, 3, 9),
    date(2024, 7, 3),
    date(2024, 11, 27),
    date(2025, 1, 8),
    date(2021, 12, 31),
)
_ZONES = ("America/New_York", "Asia/Tokyo", "Australia/Adelaide", "UTC")
_OPEN_BOUNDARY = datetime(2024, 3, 11, 13, 30, tzinfo=UTC)


def _next_close_after(instant: datetime) -> datetime:
    """First close at or after ``instant`` (only called with instants in March 2024)."""
    for session in nyse.sessions(instant.date() - timedelta(days=1), instant.date() + timedelta(7)):
        close = nyse.session_close_utc(session)
        if close >= instant:
            return close
    raise AssertionError("no close found")


def main() -> None:
    local_offset = datetime.now().astimezone().utcoffset()
    assert local_offset is not None
    rows: list[str] = []
    rows.extend(
        available_from_filing_date(filing, zone, availability_instant=instant).isoformat()
        for filing in _FILINGS
        for zone in _ZONES
        for instant in AvailabilityInstant
    )
    # Index 6 * 4 * 2 (right after the loop above): the D13 Adelaide equality case.
    rows.append(
        available_from_filing_date(
            date(2024, 3, 11),
            "Australia/Adelaide",
            availability_instant=AvailabilityInstant.NEXT_SESSION_OPEN,
        ).isoformat()
    )
    rows.extend(d.isoformat() for d in nyse.sessions(date(2024, 3, 1), date(2024, 3, 31)))
    for day in (date(2024, 3, 8), date(2024, 3, 11), date(2024, 7, 3), date(2024, 11, 1)):
        rows.append(nyse.session_open_utc(day).isoformat())
        rows.append(nyse.session_close_utc(day).isoformat())
    rows.append(nyse.first_session_opening_at_or_after(_OPEN_BOUNDARY).isoformat())
    rows.append(nyse.first_session_opening_after(_OPEN_BOUNDARY).isoformat())
    rows.append(nyse.calendar_version())
    rows.append(
        available_from_acceptance_timestamp(
            datetime(2024, 3, 8, 20, tzinfo=UTC), timedelta(hours=1), _next_close_after
        ).isoformat()
    )
    payload = {"local_offset_hours": local_offset.total_seconds() / 3600, "rows": rows}
    sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    main()
