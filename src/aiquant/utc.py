"""UTC timestamp helpers shared by the storage and registry layers.

Storage timestamps are UTC with an explicit ``Z`` suffix [G p.7]. Naive datetimes and
datetimes in other zones are rejected, never silently converted: the caller must convert
explicitly so that no local-time ambiguity can enter the evidence trail.

The canonical text is ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` with every field zero-padded to a fixed
width. ``datetime`` itself only represents years 1..9999, so a four-digit year always
suffices: no year bound beyond the one Python already imposes is added, the text round-trips
exactly and lexical order equals time order over the whole range.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Final

_CANONICAL_RE: Final = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{6})Z"
)


def to_utc_iso_z(ts_utc: datetime) -> str:
    """Format a timezone-aware UTC datetime as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.

    Fixed field widths (four-digit year, six-digit microseconds) keep lexical order equal
    to time order.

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
    utc = ts_utc.astimezone(UTC)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}T"
        f"{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}.{utc.microsecond:06d}Z"
    )


def parse_utc_iso_z(text: str) -> datetime:
    """Parse exactly the canonical string produced by :func:`to_utc_iso_z`.

    Anything else (unpadded fields, fewer or more fractional digits, lowercase ``z``,
    trailing whitespace, non-ASCII digits, impossible dates) is rejected.

    Raises:
        ValueError: if ``text`` is not in the canonical format.
    """
    if not isinstance(text, str):
        raise ValueError(f"not a canonical UTC timestamp: {text!r}")
    match = _CANONICAL_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a canonical UTC timestamp: {text!r}")
    year, month, day, hour, minute, second, micro = (int(g) for g in match.groups())
    try:
        parsed = datetime(year, month, day, hour, minute, second, micro, tzinfo=UTC)
    except ValueError as exc:
        raise ValueError(f"not a canonical UTC timestamp: {text!r}") from exc
    return parsed
