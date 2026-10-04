"""UTC timestamp helpers shared by the storage and registry layers.

Storage timestamps are UTC with an explicit ``Z`` suffix [G p.7]. Naive datetimes and
datetimes in other zones are rejected, never silently converted: the caller must convert
explicitly so that no local-time ambiguity can enter the evidence trail.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

_UTC_Z_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def to_utc_iso_z(ts_utc: datetime) -> str:
    """Format a timezone-aware UTC datetime as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.

    Fixed microsecond width keeps lexical order equal to time order.

    Raises:
        TypeError: if ``ts_utc`` is not a datetime.
        ValueError: if ``ts_utc`` is naive or its UTC offset is not exactly zero.
    """
    if not isinstance(ts_utc, datetime):
        raise TypeError(f"timestamp must be a datetime, got {type(ts_utc).__name__}")
    offset = ts_utc.utcoffset()
    if ts_utc.tzinfo is None or offset is None:
        raise ValueError("timestamp must be timezone-aware UTC; naive datetimes are rejected")
    if offset != timedelta(0):
        raise ValueError(
            f"timestamp must be UTC (offset 0), got offset {offset}; convert explicitly first"
        )
    return ts_utc.astimezone(UTC).strftime(_UTC_Z_FORMAT)


def parse_utc_iso_z(text: str) -> datetime:
    """Parse the canonical string produced by :func:`to_utc_iso_z`.

    Raises:
        ValueError: if ``text`` is not in the canonical format.
    """
    try:
        parsed = datetime.strptime(text, _UTC_Z_FORMAT)
    except ValueError as exc:
        raise ValueError(f"not a canonical UTC timestamp: {text!r}") from exc
    return parsed.replace(tzinfo=UTC)
