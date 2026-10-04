"""WP1: ``aiquant.utc`` (UTC timestamp contract, [G p.7] "Use UTC timestamps").

Positive, boundary and negative cases for ``to_utc_iso_z`` and ``parse_utc_iso_z``. The two
known deviations from the documented contract live in ``tests/unit/test_wp1_defects.py``.
"""

from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from aiquant.utc import parse_utc_iso_z, to_utc_iso_z


class _NoOffsetTz(tzinfo):
    """A tzinfo that is attached but cannot say its offset (utcoffset() is None)."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None

    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC), "2026-10-04T09:30:00.000000Z"),
        (datetime(2026, 10, 4, 9, 30, 0, 1, tzinfo=UTC), "2026-10-04T09:30:00.000001Z"),
        (datetime(2026, 10, 4, 9, 30, 0, 999999, tzinfo=UTC), "2026-10-04T09:30:00.999999Z"),
        (datetime(2000, 1, 1, tzinfo=UTC), "2000-01-01T00:00:00.000000Z"),
        (datetime(1000, 1, 1, tzinfo=UTC), "1000-01-01T00:00:00.000000Z"),
        (datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC), "9999-12-31T23:59:59.999999Z"),
        (
            datetime(2026, 2, 28, 23, 59, 59, tzinfo=timezone(timedelta(0))),
            "2026-02-28T23:59:59.000000Z",
        ),
    ],
)
def test_formats_fixed_width_utc_z(moment: datetime, expected: str) -> None:
    assert to_utc_iso_z(moment) == expected


def test_zero_offset_zone_is_accepted_only_while_its_offset_is_zero() -> None:
    london = ZoneInfo("Europe/London")
    assert (
        to_utc_iso_z(datetime(2026, 1, 15, 12, 0, tzinfo=london)) == "2026-01-15T12:00:00.000000Z"
    )
    assert to_utc_iso_z(datetime(2026, 1, 15, 12, 0, tzinfo=ZoneInfo("UTC"))) == (
        "2026-01-15T12:00:00.000000Z"
    )
    with pytest.raises(ValueError, match="UTC"):  # BST: offset +1h on a summer date
        to_utc_iso_z(datetime(2026, 7, 15, 12, 0, tzinfo=london))


def test_naive_datetime_is_rejected_not_assumed_utc() -> None:
    with pytest.raises(ValueError, match="naive"):
        to_utc_iso_z(datetime(2026, 10, 4, 9, 30))


def test_tzinfo_that_reports_no_offset_is_treated_as_naive() -> None:
    with pytest.raises(ValueError, match="naive"):
        to_utc_iso_z(datetime(2026, 10, 4, 9, 30, tzinfo=_NoOffsetTz()))


@pytest.mark.parametrize(
    "offset",
    [
        timedelta(hours=3),
        timedelta(hours=-5),
        timedelta(minutes=30),
        timedelta(seconds=1),
        timedelta(microseconds=1),
        timedelta(hours=-23, minutes=-59),
        timedelta(hours=23, minutes=59),
    ],
)
def test_non_utc_offset_is_rejected_not_converted(offset: timedelta) -> None:
    with pytest.raises(ValueError, match="UTC"):
        to_utc_iso_z(datetime(2026, 10, 4, 9, 30, tzinfo=timezone(offset)))


@pytest.mark.parametrize(
    "not_a_datetime",
    ["2026-10-04T09:30:00Z", 1_790_000_000, 1.5, None, date(2026, 10, 4), b"2026", (2026, 10, 4)],
)
def test_non_datetime_is_a_type_error(not_a_datetime: object) -> None:
    with pytest.raises(TypeError, match="must be a datetime"):
        to_utc_iso_z(not_a_datetime)  # type: ignore[arg-type]


def test_lexical_order_equals_time_order() -> None:
    moments = [
        datetime(2026, 10, 4, 9, 30, 0, 5, tzinfo=UTC),
        datetime(2026, 10, 4, 9, 30, 0, 500000, tzinfo=UTC),
        datetime(2026, 10, 4, 9, 30, 1, tzinfo=UTC),
        datetime(2026, 10, 4, 10, 0, 0, tzinfo=UTC),
        datetime(2027, 1, 1, tzinfo=UTC),
        datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC),
    ]
    by_time = sorted(moments)
    by_text = sorted(moments, key=to_utc_iso_z)
    assert by_text == by_time


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC),
        datetime(2026, 10, 4, 9, 30, 0, 123456, tzinfo=UTC),
        datetime(1000, 1, 1, tzinfo=UTC),
        datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
    ],
)
def test_parse_inverts_format(moment: datetime) -> None:
    parsed = parse_utc_iso_z(to_utc_iso_z(moment))
    assert parsed == moment
    assert parsed.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not a timestamp",
        "2026-10-04",
        "2026-10-04T09:30:00Z",  # no fractional part: not the canonical width
        "2026-10-04T09:30:00.000000",  # no Z
        "2026-10-04T09:30:00.000000+00:00",  # offset spelled out instead of Z
        "2026-10-04 09:30:00.000000Z",  # space instead of T
        " 2026-10-04T09:30:00.000000Z",
        "2026-10-04T09:30:00.000000Z\n",
        "2026-13-04T09:30:00.000000Z",  # month 13
        "2026-02-30T09:30:00.000000Z",  # impossible date
        "2026-10-04T24:00:00.000000Z",  # hour 24
        "2026-10-04T09:30:00.0000001Z",  # seven fractional digits
    ],
)
def test_parse_rejects_non_canonical_text(text: str) -> None:
    with pytest.raises(ValueError, match="not a canonical UTC timestamp"):
        parse_utc_iso_z(text)
