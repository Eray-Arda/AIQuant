"""The four clocks and availability rules (WP2, [G p.6, 7]).

[G p.6]: "Store event_time (what the observation describes), published_at (when it became
public), available_at (when the simulated process could use it), and ingested_at (when this
project downloaded it)." ``ingested_at`` is provenance, never an availability time.

Two availability rules are implemented ([G p.6]):

* filing date only: usable after the end of that local calendar day plus one trading session.
  [G] does not say whether the instant is the open or the close of that session (SPEC
  AMBIGUITY, specs/wp2_design.md 9.1), so the caller must choose via ``availability_instant``;
* precise accepted timestamp: add a fixed operational delay, then use the next scheduled
  decision, read conservatively as the first decision strictly after that instant (D12). The
  delay value is UNRESOLVED (traceability H19) and has no default.

All instants are timezone-aware UTC. Naive datetimes and other offsets are rejected, never
converted silently. See ``specs/wp2_design.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiquant.calendar import nyse

__all__ = [
    "AvailabilityInstant",
    "ClockError",
    "DecisionSchedule",
    "ObservationClocks",
    "available_from_acceptance_timestamp",
    "available_from_filing_date",
    "is_available",
]

DecisionSchedule = Callable[[datetime], datetime]
"""Given an instant (tz-aware UTC), return the first scheduled decision at or after it.

``available_from_acceptance_timestamp`` derives "strictly after" (D12) by asking again one
microsecond later when the schedule returns the very instant it was given.
"""


class ClockError(ValueError):
    """A clock invariant or a decision-schedule contract was violated."""


class AvailabilityInstant(StrEnum):
    """Which instant of the first session after the filing day makes the data usable.

    [G p.6] says "the end of that local calendar day plus one trading session" without
    fixing the instant. Both readings are offered; there is deliberately no default.
    """

    NEXT_SESSION_OPEN = "next_session_open"
    """Interpretation A: usable from the open of the first session after the day ends."""

    NEXT_SESSION_CLOSE = "next_session_close"
    """Interpretation B: usable once that session has finished (never earlier than A)."""


def _require_utc(value: datetime, name: str) -> datetime:
    """Return ``value`` normalised to ``datetime.UTC`` after checking it is aware UTC."""
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime, got {type(value).__name__}")
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise ValueError(f"{name} must be timezone-aware UTC; naive datetimes are rejected")
    if offset != timedelta(0):
        raise ValueError(f"{name} must be UTC (offset 0), got offset {offset}; convert explicitly")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class ObservationClocks:
    """The four clocks of one observation ([G p.6]); all fields are timezone-aware UTC.

    Attributes:
        event_time: what the observation describes (for example a fiscal period end).
        published_at: when it became public.
        available_at: when the simulated process could use it. The only clock used for
            decisions.
        ingested_at: when this project downloaded it. Provenance only: it is validated for
            type and UTC but never compared with the other clocks or used for availability.

    Raises:
        TypeError: if a field is not a ``datetime``.
        ValueError: if a field is naive or not UTC.
        ClockError: if ``available_at`` is earlier than ``published_at`` or ``event_time``.
            [G p.7]: "available_at no earlier than the documented information event". [G] does
            not say whether that event is ``event_time`` or ``published_at``; both are enforced
            (specs/wp2_design.md 9.2). ``published_at >= event_time`` is not required.
    """

    event_time: datetime
    published_at: datetime
    available_at: datetime
    ingested_at: datetime

    def __post_init__(self) -> None:
        # Frozen dataclass: normalise through object.__setattr__ (tzinfo becomes datetime.UTC).
        for name in ("event_time", "published_at", "available_at", "ingested_at"):
            object.__setattr__(self, name, _require_utc(getattr(self, name), name))
        if self.available_at < self.published_at:
            raise ClockError(
                f"available_at {self.available_at.isoformat()} is earlier than published_at "
                f"{self.published_at.isoformat()}: data cannot be used before they are public"
            )
        if self.available_at < self.event_time:
            raise ClockError(
                f"available_at {self.available_at.isoformat()} is earlier than event_time "
                f"{self.event_time.isoformat()}: availability precedes the information event"
            )


def _require_zone(tz: str) -> ZoneInfo:
    """Return the zone for an IANA key, or raise naming the ``tz`` argument."""
    if not isinstance(tz, str):
        raise TypeError(f"tz must be an IANA time-zone name (str), got {tz!r}")
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        # ValueError: malformed key ("", "../x"); OSError: a directory such as "America"
        # (IsADirectoryError) or another unreadable path; not-found: unknown name.
        raise ValueError(f"tz {tz!r}: unknown time zone (not a valid IANA zone key)") from exc
    return zone


def available_from_filing_date(
    filing_date_local: date,
    tz: str = "America/New_York",
    *,
    availability_instant: AvailabilityInstant,
) -> datetime:
    """Return ``available_at`` for a filing known only by its local calendar date ([G p.6]).

    "make the data usable after the end of that local calendar day plus one trading session."
    The first NYSE session whose open is strictly after the end of the local filing day is
    selected (D13; for New York: the first session strictly after the filing date, skipping
    weekends, holidays and special closures). A session opening exactly when the local day
    ends moves to the following session (conservative reading). ``availability_instant``
    chooses its open (interpretation A) or its close (interpretation B); [G] does not decide,
    so it is required.

    Args:
        filing_date_local: calendar date of the filing in zone ``tz`` (a ``date``, not a
            ``datetime``).
        tz: IANA zone in which the filing date is a local calendar date.
        availability_instant: open or close of the selected session (no default).

    Returns:
        Timezone-aware UTC ``datetime`` strictly later than the end of the local filing day.

    Raises:
        TypeError: if ``filing_date_local`` is not a ``date`` or ``availability_instant`` is not
            an :class:`AvailabilityInstant`.
        TypeError: if ``tz`` is not a ``str``.
        ValueError: if ``tz`` is not a valid, known IANA zone key (message names ``tz``).
        CalendarBoundsError: if the answer lies outside the calendar bounds (never extrapolated).
    """
    if isinstance(filing_date_local, datetime) or not isinstance(filing_date_local, date):
        raise TypeError(
            f"filing_date_local must be a datetime.date (not a datetime), got {filing_date_local!r}"
        )
    if not isinstance(availability_instant, AvailabilityInstant):
        raise TypeError(
            f"availability_instant must be an AvailabilityInstant, got {availability_instant!r}"
        )
    zone = _require_zone(tz)
    if filing_date_local > nyse.CALENDAR_END:
        raise nyse.CalendarBoundsError(
            f"filing_date_local={filing_date_local.isoformat()} is after the calendar bounds end "
            f"{nyse.CALENDAR_END.isoformat()}; the calendar never extrapolates"
        )
    # The local day ends at the local midnight that starts the next calendar day.
    day_after = filing_date_local + timedelta(days=1)
    day_end_utc = datetime.combine(day_after, time.min, tzinfo=zone).astimezone(UTC)
    session = nyse.first_session_opening_after(day_end_utc)
    if availability_instant is AvailabilityInstant.NEXT_SESSION_OPEN:
        return nyse.session_open_utc(session)
    return nyse.session_close_utc(session)


def available_from_acceptance_timestamp(
    accepted_at_utc: datetime,
    operational_delay: timedelta,
    decision_schedule: DecisionSchedule,
) -> datetime:
    """Return ``available_at`` for a filing with a precise acceptance timestamp ([G p.6]).

    ILLUSTRATIVE mechanism (WP2, D12). Production rows do NOT use it: per D60 a row with a
    precise acceptance timestamp gets the D9 availability of the New York date of acceptance
    (``aiquant.pit.filing_date_availability``) with no numeric delay, and the next scheduled
    decision is applied by the as-of join. Production code must not call this function or
    ``aiquant.pit.derive_clocks_from_acceptance_timestamp``; they remain only for the
    manifest-locked WP7 fixtures.

    "add a fixed operational delay and use the next scheduled decision." The delay value is
    UNRESOLVED (traceability H19, sign-off item (c)), so it is a required argument. "The next
    scheduled decision" is read as the first decision strictly after ``accepted_at_utc +
    operational_delay`` (D12): a filing ready exactly at a decision instant is used at the
    following decision. A zero delay stays caller-supplied.

    Args:
        accepted_at_utc: acceptance instant, timezone-aware UTC.
        operational_delay: fixed non-negative delay added to the acceptance instant.
        decision_schedule: callable returning the first scheduled decision at or after the
            instant it is given (timezone-aware UTC).

    Returns:
        The first decision strictly after ``accepted_at_utc + operational_delay``: the schedule
        is called with that instant and, if it returns that very instant, once more with the
        instant plus one microsecond.

    Raises:
        TypeError: if an argument has the wrong type.
        ValueError: if ``accepted_at_utc`` is naive/non-UTC or ``operational_delay`` is negative.
        ClockError: if the schedule returns a naive/non-UTC value or one earlier than its input.
    """
    accepted_utc = _require_utc(accepted_at_utc, "accepted_at_utc")
    if not isinstance(operational_delay, timedelta):
        raise TypeError(f"operational_delay must be a timedelta, got {operational_delay!r}")
    if operational_delay < timedelta(0):
        raise ValueError(
            f"operational_delay must be >= 0, got {operational_delay}: a negative delay would "
            "make data available before they were accepted"
        )
    ready_utc = accepted_utc + operational_delay
    decision_utc = _checked_decision(decision_schedule, ready_utc)
    if decision_utc == ready_utc:
        # D12: "the next scheduled decision" is read as strictly after the ready instant, so a
        # filing that is ready exactly at a decision waits for the following one. The smallest
        # step of a datetime is one microsecond.
        decision_utc = _checked_decision(decision_schedule, ready_utc + timedelta(microseconds=1))
    return decision_utc


def _checked_decision(decision_schedule: DecisionSchedule, instant_utc: datetime) -> datetime:
    """Call the schedule and verify its contract: aware UTC, not earlier than ``instant_utc``."""
    decision = decision_schedule(instant_utc)
    try:
        decision_utc = _require_utc(decision, "decision_schedule result")
    except (TypeError, ValueError) as exc:
        raise ClockError(f"decision_schedule broke its contract: {exc}") from exc
    if decision_utc < instant_utc:
        raise ClockError(
            f"decision_schedule returned {decision_utc.isoformat()}, earlier than the instant "
            f"{instant_utc.isoformat()} it was given; it must return a decision at or after it"
        )
    return decision_utc


def is_available(clocks: ObservationClocks, decision_time_utc: datetime) -> bool:
    """Return True if the observation is usable at the decision: ``available_at <= decision``.

    Only ``available_at`` is read; ``ingested_at`` never affects availability ([G p.6]).

    Raises:
        TypeError: if ``clocks`` is not an :class:`ObservationClocks` or the decision time is
            not a ``datetime``.
        ValueError: if ``decision_time_utc`` is naive or not UTC.
    """
    if not isinstance(clocks, ObservationClocks):
        raise TypeError(f"clocks must be an ObservationClocks, got {type(clocks).__name__}")
    decision_utc = _require_utc(decision_time_utc, "decision_time_utc")
    return clocks.available_at <= decision_utc
