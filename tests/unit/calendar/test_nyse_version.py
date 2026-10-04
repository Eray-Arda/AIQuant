"""WP2: ``calendar_version`` for run manifests ([G p.26] "calendar versions")."""

import re
from importlib.metadata import version

from aiquant.calendar import nyse

# Pins the served schedule (every session with its UTC open/close). If this fails after a
# lockfile change, exchange_calendars' NYSE data changed: review the diff of holidays and early
# closes, then update this value together with the design doc (specs/wp2_design.md 4.2).
PINNED_FINGERPRINT = "137b3f6f2ce6864e"


def test_calendar_version_records_library_version_and_bounds() -> None:
    text = nyse.calendar_version()
    assert f"exchange_calendars={version('exchange-calendars')};" in text
    assert "calendar=XNYS;" in text
    assert "start=1990-01-01;end=2026-12-31;" in text
    assert re.fullmatch(
        r"exchange_calendars=\d+\.\d+\.\d+;calendar=XNYS;start=1990-01-01;end=2026-12-31;"
        r"schedule_sha256=[0-9a-f]{16}",
        text,
    )


def test_calendar_version_is_stable_across_calls() -> None:
    assert nyse.calendar_version() == nyse.calendar_version()


def test_schedule_fingerprint_is_pinned() -> None:
    assert nyse.calendar_version().endswith(f"schedule_sha256={PINNED_FINGERPRINT}")
