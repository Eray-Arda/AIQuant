"""The ICPUSDT 2022-09-22..26 price hole: a documented venue gap, pinned on the real tape.

Design and evidence: ``specs/icp_data_audit_design.md`` (D196, read-only venue-archive audit).

The measured problem: P1-REAL-0030's feasibility screen refused six candidates with
``unresolved_terminal_positions`` for ``binance_usdm:ICPUSDT`` held on 2022-09-22..26. This module
pins the audit's finding on the checkout's own gitignored artifacts:

* the venue's **current** ``ICPUSDT`` monthly kline object starts at 2022-09-27T02:00Z, and the
  venue's daily tree advertises **no** ``ICPUSDT`` daily object for the five days (the census
  catalogue captured 2026-10-16);
* the raw zone holds no ``ICPUSDT`` daily object for the five days either (the backfill's work
  list named the advertised days 2022-09-01..21 only);
* the only venue rows covering the days are ``ICPUSDT_SETTLED`` zero-volume constant-6.44 stub
  hours (a PB2 settled artifact, not the current instrument) and the mark-price feed (not a trade
  bar);
* the built ``bars_daily`` therefore has no row for the five days, while 2022-09-20/21 are complete
  zero-volume ``no_trade`` days and 2022-09-27 is a 22-hour ``outage`` day - the exact world shape
  the screen read when it refused the candidates.

The tests are **presence-conditional**: a worktree without the gitignored ``data/`` tree skips
with a named environment message (``AIQUANT_REPO_ROOT`` can point at the checkout that has the
tape). Nothing here writes, calls the network, or touches a hand fixture.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

import pytest

from aiquant.adapters.binance_archive import Feed, KlineRow, parse_kline_csv
from aiquant.nulls.real_fit import KlinesEntry, read_klines_manifest
from aiquant.phase1.site import ArchiveReader, BarTables, build_bar_tables

#: The checkout that carries the gitignored tape (a worktree is pointed here explicitly).
REPO: Final = Path(os.environ.get("AIQUANT_REPO_ROOT", Path(__file__).resolve().parents[2]))
RAW_ROOT: Final = REPO / "data" / "raw"
RAW: Final = RAW_ROOT / "binance"
MERGED_MANIFEST: Final = (
    REPO
    / "data"
    / "reports"
    / "pb1"
    / "census"
    / "staged"
    / "pb5_inputs_klines_manifest_with_backfill.json"
)
CENSUS: Final = REPO / "data" / "reports" / "pb1" / "census"
CATALOGUE: Final = CENSUS / "catalogue_2026-10-16.jsonl.gz"
REGISTRY: Final = REPO / "data" / "registry.sqlite"
SIDE_REGISTRY: Final = REPO / "data" / "registry-pb1-backfill.sqlite"
MEMBERSHIP_LOG: Final = REPO / "data" / "reports" / "pb2" / "membership_log.jsonl.gz"
CAMPAIGN_RECORD: Final = REPO / "data" / "reports" / "phase1" / "P1-REAL-0030" / "record.json"

#: The five days the world does not price ([G p.7] ``outage``, recorded by the PB1 census).
HOLE_DAYS: Final = ("2022-09-22", "2022-09-23", "2022-09-24", "2022-09-25", "2022-09-26")
#: The merged PB1 klines manifest the real site reads (the campaign receipt's own pin).
MERGED_MANIFEST_SHA256: Final = "b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d"
#: The venue's current ``ICPUSDT`` 2022-09 monthly kline object (the new tape only).
MONTHLY_SNAPSHOT: Final = "binance-9d2b210a8935d7e0"
MONTHLY_SHA256: Final = "9d2b210a8935d7e09401c0d7dcf980bd873d95be7c51fc75524f509db9ff10d7"
#: The settled artifact's 2022-09 monthly object (the zero-volume stubs through 09-26T07:00Z).
SETTLED_SNAPSHOT: Final = "binance-993bdcfc8e33bfc9"
SETTLED_SHA256: Final = "993bdcfc8e33bfc9742536cb85b73a88b4686caf04bf3c40755aaf7514dfdb5a"
#: The mark feed's 2022-09 monthly object (a price, not a trade bar).
MARK_SNAPSHOT: Final = "binance-973dbf8191e31db7"
MARK_SHA256: Final = "973dbf8191e31db72382bb181176b8b41416bc67ef0990eccf642dd414a86698"
#: The P1-REAL-0030 feasibility refusals this hole produced, exactly as the record states them.
EXPECTED_REFUSALS: Final = 6


def _sha256_of(path: Path) -> str:
    """One file's whole-file SHA-256."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require(*paths: Path) -> None:
    """Skip when the gitignored tape is absent (an environment condition, not a weak assertion)."""
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        pytest.skip(f"the gitignored real tape is not in this checkout: {missing}")


def _zip_member_text(path: Path) -> str:
    """The single CSV member of one raw archive, decoded as text."""
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as archive:
        names = archive.namelist()
        assert len(names) == 1, names
        return archive.read(names[0]).decode()


def _parsed_rows(path: Path, feed: Feed) -> tuple[KlineRow, ...]:
    """One raw archive's kline rows through the project's own detector and parser."""
    return parse_kline_csv(feed, _zip_member_text(path), path.name).rows


def _ms(day_iso: str, hour: int = 0) -> int:
    """The UTC epoch milliseconds of a whole hour (exact for these values)."""
    instant = datetime.fromisoformat(f"{day_iso}T{hour:02d}:00:00+00:00")
    return int(instant.timestamp()) * 1000


def _day_of(row: KlineRow) -> str:
    """The UTC day of one kline row's open time."""
    return datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC).date().isoformat()


def _rows_by_day(rows: tuple[KlineRow, ...]) -> dict[str, tuple[KlineRow, ...]]:
    """The rows grouped by their UTC open day, in file order."""
    grouped: dict[str, list[KlineRow]] = {}
    for row in rows:
        grouped.setdefault(_day_of(row), []).append(row)
    return {day: tuple(items) for day, items in grouped.items()}


def _registry_icpusdt_2022_09(path: Path) -> tuple[str, ...]:
    """Every ``source_snapshot`` URL of the registry that names ICPUSDT in 2022-09."""
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "select url from source_snapshot "
            "where url like '%ICPUSDT%' and url like '%2022-09%' order by url"
        ).fetchall()
    finally:
        connection.close()
    return tuple(str(row[0]) for row in rows)


def _icpusdt_entries(*, include_daily: bool) -> tuple[KlinesEntry, ...]:
    """The merged manifest's ``ICPUSDT`` entries (monthly plus, when asked, the daily fills)."""
    return tuple(
        entry
        for entry in read_klines_manifest(MERGED_MANIFEST, include_daily=include_daily)
        if entry.symbol == "ICPUSDT"
    )


def _build_icpusdt_bars() -> BarTables:
    """The site's own bar builder over the instrument's 2022-09 tape (monthly + daily union)."""
    return build_bar_tables(
        entries=_icpusdt_entries(include_daily=True),
        reader=ArchiveReader(raw_root=RAW_ROOT, provider="binance"),
        instruments=("binance_usdm:ICPUSDT",),
        span_first=date(2022, 9, 18),
        span_last=date(2022, 9, 30),
        decisions=("2022-09-27", "2022-09-28"),
    )


def _daily_row(bars: BarTables, day_iso: str) -> tuple[str, ...] | None:
    """The ``bars_daily`` row of ``binance_usdm:ICPUSDT`` on one day, or ``None``."""
    for row in bars.daily_rows:
        if row[0] == "binance_usdm:ICPUSDT" and row[3] == day_iso:
            return row
    return None


def test_the_icpusdt_monthly_archive_starts_after_the_hole() -> None:
    """The venue's own monthly object has no row for the five days: the parser cannot drop one.

    The audit's central byte-level fact. The object's first row is 2022-09-27T02:00Z, its last is
    2022-09-30T23:59:59.999Z, and it contains 94 rows - exactly the manifest's claim. There is no
    symbol filter or date boundary to blame: the rows are not in the bytes.
    """
    _require(RAW)
    path = RAW / MONTHLY_SNAPSHOT / "ICPUSDT-1h-2022-09.zip"
    _require(path)
    assert _sha256_of(path) == MONTHLY_SHA256
    rows = _parsed_rows(path, Feed.UM_KLINES)
    assert len(rows) == 94
    assert rows[0].open_time_ms == 1664244000000 == _ms("2022-09-27", 2)
    assert rows[-1].open_time_ms == _ms("2022-09-30", 23)
    assert rows[-1].close_time_ms == _ms("2022-10-01") - 1
    by_day = _rows_by_day(rows)
    for day_iso in HOLE_DAYS:
        assert day_iso not in by_day, day_iso


def test_the_merged_manifest_names_no_daily_entry_for_the_hole() -> None:
    """The manifest the search reads names the 21 advertised daily days and nothing in the hole.

    The backfill's targets are exactly the venue-advertised days (2022-09-01..21); the five days
    are absent from the manifest because the venue's daily tree advertises no object for them, not
    because a merge dropped an entry.
    """
    _require(MERGED_MANIFEST)
    assert _sha256_of(MERGED_MANIFEST) == MERGED_MANIFEST_SHA256
    entries = _icpusdt_entries(include_daily=True)
    monthly = [
        entry for entry in entries if entry.period_kind == "month" and entry.period == "2022-09"
    ]
    assert len(monthly) == 1
    assert monthly[0].snapshot_id == MONTHLY_SNAPSHOT
    assert monthly[0].sha256 == MONTHLY_SHA256
    assert monthly[0].row_count == 94
    daily = sorted(
        entry.period
        for entry in entries
        if entry.period_kind == "day" and entry.period.startswith("2022-09")
    )
    assert daily == [f"2022-09-{day:02d}" for day in range(1, 22)]
    for day_iso in HOLE_DAYS:
        assert day_iso not in daily, day_iso


def test_the_venue_catalogue_advertises_no_icpusdt_daily_object_in_the_hole() -> None:
    """Measured against the venue's own listing: the five daily objects do not exist remotely.

    The census catalogue (captured 2026-10-16, no network in this audit) advertises the daily
    objects 2022-09-01..21 and 27..30 and none in the hole. The ``ICPUSDT_SETTLED`` tree does
    advertise all five days: the absence is specific to the current instrument's directory, not a
    listing gap of the archive.
    """
    _require(CATALOGUE)
    sizes: dict[str, set[int]] = {}
    settled: set[str] = set()
    pattern = re.compile(r"^ICPUSDT-1h-2022-09-(\d{2})\.zip$")
    settled_pattern = re.compile(r"^ICPUSDT_SETTLED-1h-2022-09-(\d{2})\.zip$")
    with gzip.open(CATALOGUE, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            basename = str(row.get("key", "")).rsplit("/", 1)[-1]
            if pattern.match(basename):
                sizes.setdefault(basename, set()).add(int(row["size"]))
            elif settled_pattern.match(basename):
                settled.add(basename)
    expected = {f"ICPUSDT-1h-2022-09-{day:02d}.zip" for day in (*range(1, 22), 27, 28, 29, 30)}
    assert set(sizes) == expected
    for day_iso in HOLE_DAYS:
        day = day_iso[-2:]
        assert f"ICPUSDT-1h-2022-09-{day}.zip" not in sizes, day_iso
        assert f"ICPUSDT_SETTLED-1h-2022-09-{day}.zip" in settled, day_iso


def test_the_raw_zone_registry_holds_no_icpusdt_daily_object_for_the_hole() -> None:
    """Locally too, there is nothing downloaded to merge: the ingest registry names only 01..21.

    Every raw object enters the zone through ``SnapshotStore.ingest_file`` and carries its own
    ``source_snapshot`` row (WP1; the refresh design's M<->R check proved the zone and the registry
    agree). The registry's ``ICPUSDT`` 2022-09 rows are exactly the 21 backfilled daily objects,
    the monthly kline object, the funding archive and the two mark archives; no daily object for
    the five days was ever acquired. The side registry (the mark-daily backfill database) carries
    no ``ICPUSDT`` 2022-09 row either.
    """
    _require(REGISTRY)
    main = _registry_icpusdt_2022_09(REGISTRY)
    daily = sorted(
        url.rsplit("/", 1)[-1]
        for url in main
        if "/daily/klines/ICPUSDT/1h/" in url and url.endswith(".zip")
    )
    assert daily == [f"ICPUSDT-1h-2022-09-{day:02d}.zip" for day in range(1, 22)]
    for day_iso in HOLE_DAYS:
        assert f"ICPUSDT-1h-2022-09-{day_iso[-2:]}.zip" not in daily, day_iso
    assert any("/monthly/klines/ICPUSDT/1h/ICPUSDT-1h-2022-09.zip" in url for url in main)
    assert any("/monthly/fundingRate/ICPUSDT/" in url for url in main)
    assert any("/monthly/markPriceKlines/ICPUSDT/" in url for url in main)
    assert not [url for url in main if "/daily/klines/ICPUSDT_SETTLED/" in url]
    if SIDE_REGISTRY.exists():
        assert _registry_icpusdt_2022_09(SIDE_REGISTRY) == ()


def test_the_settled_artifact_rows_are_zero_volume_stubs() -> None:
    """The only venue rows covering the hole are stubs, not trades, and 09-26 is incomplete.

    ``ICPUSDT_SETTLED`` is a settled artifact (PB2: ``archive_settled_artifact``), not the current
    instrument. Its 2022-09 monthly object carries 24 zero-volume constant-6.44 rows for 09-22..25
    and 8 rows for 09-26, then stops. It cannot be a trade bar for ``ICPUSDT``.
    """
    _require(RAW)
    path = RAW / SETTLED_SNAPSHOT / "ICPUSDT_SETTLED-1h-2022-09.zip"
    _require(path)
    assert _sha256_of(path) == SETTLED_SHA256
    rows = _parsed_rows(path, Feed.UM_KLINES)
    assert len(rows) == 608
    by_day = _rows_by_day(rows)
    for day_iso in HOLE_DAYS[:-1]:
        assert len(by_day[day_iso]) == 24, day_iso
        assert {row.volume for row in by_day[day_iso]} == {0.0}, day_iso
        assert {row.close for row in by_day[day_iso]} == {6.44}, day_iso
    assert len(by_day["2022-09-26"]) == 8
    assert {row.volume for row in by_day["2022-09-26"]} == {0.0}
    assert {row.close for row in by_day["2022-09-26"]} == {6.44}
    assert rows[-1].open_time_ms == _ms("2022-09-26", 7)
    assert rows[-1].close_time_ms == _ms("2022-09-26", 8) - 1


def test_the_settled_symbol_is_not_a_panel_instrument() -> None:
    """PB2 publishes the settled artifact as ineligible: it is not a world instrument."""
    _require(MEMBERSHIP_LOG)
    found: dict[str, object] | None = None
    with gzip.open(MEMBERSHIP_LOG, "rt", encoding="utf-8") as handle:
        for line in handle:
            if '"instrument_id": "binance_usdm:ICPUSDT_SETTLED"' not in line:
                continue
            found = json.loads(line)
            break
    assert found is not None
    assert found["eligible"] is False
    assert found["primary_reason"] == "archive_settled_artifact"
    assert "below_min_observed_days" in found["failing_reasons"]


def test_the_mark_feed_prices_the_days_but_is_not_a_trade_bar() -> None:
    """The mark feed covers every hour of the hole with real, varying prices.

    That coverage is real, so it cannot explain the absence; it is also not the trade feed: the M2
    ``bars_daily``/``bars_hourly`` are built from ``um_klines`` and mark prices serve only the
    funding settlement read (``specs/p2_design.md`` section 3). Substituting them is a declared
    methodology change, not a data repair.
    """
    _require(RAW)
    path = RAW / MARK_SNAPSHOT / "ICPUSDT-1h-2022-09.zip"
    _require(path)
    assert _sha256_of(path) == MARK_SHA256
    rows = _parsed_rows(path, Feed.UM_MARK_PRICE_KLINES)
    assert len(rows) == 720
    by_day = _rows_by_day(rows)
    for day_iso in ("2022-09-20", *HOLE_DAYS, "2022-09-27", "2022-09-28"):
        assert len(by_day[day_iso]) == 24, day_iso
    hole_closes = {row.close for day_iso in HOLE_DAYS for row in by_day[day_iso]}
    assert len(hole_closes) > 1


def test_the_built_bars_leave_the_hole_unpriced() -> None:
    """The site's own bar builder produces exactly the world shape the screen refused.

    2022-09-20/21 are complete zero-volume ``no_trade`` days (the venue's stub bars), the five days
    build no row at all (no source object), and 2022-09-27 is a 22-hour ``outage`` day: the
    relaunch tape starts at 02:00Z. ``world.daily_bar(...) is None`` is the screen's own terminal
    test, so the refusal is the honest reading of this tape.
    """
    _require(MERGED_MANIFEST, RAW_ROOT)
    bars = _build_icpusdt_bars()
    for day_iso in ("2022-09-20", "2022-09-21"):
        row = _daily_row(bars, day_iso)
        assert row is not None, day_iso
        assert row[4:] == ("161/25", "0", "24", f"{day_iso}T23:59:59.999Z", "true", "no_trade")
    for day_iso in HOLE_DAYS:
        assert _daily_row(bars, day_iso) is None, day_iso
    relaunch = _daily_row(bars, "2022-09-27")
    assert relaunch is not None
    assert relaunch[6] == "22"
    assert relaunch[8:] == ("false", "outage")
    resumed = _daily_row(bars, "2022-09-28")
    assert resumed is not None
    assert resumed[6] == "24"
    assert resumed[8:] == ("true", "")


def test_the_campaign_refusal_names_the_hole() -> None:
    """P1-REAL-0030's record is the measured problem: six refusals, one cause, five named days.

    The record is immutable evidence (D196): each refusal is ``unresolved_terminal_positions`` with
    ``binance_usdm:ICPUSDT`` and all five days in its detail. The audit does not change it.
    """
    _require(CAMPAIGN_RECORD)
    record = json.loads(CAMPAIGN_RECORD.read_text(encoding="utf-8"))
    refusals = [
        refusal
        for refusal in record["feasibility_refusals"]
        if refusal["code"] == "unresolved_terminal_positions"
    ]
    assert len(refusals) == EXPECTED_REFUSALS
    assert record["pipeline_exits"]["feasibility_screen:unresolved_terminal_positions"] == (
        EXPECTED_REFUSALS
    )
    for refusal in refusals:
        detail = str(refusal["detail"])
        assert "binance_usdm:ICPUSDT" in detail
        for day_iso in HOLE_DAYS:
            assert day_iso in detail, (refusal["attempt_id"], day_iso)
