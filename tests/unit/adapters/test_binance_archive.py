"""Offline tests of the Binance USD-M archive adapter (PB1).

The recorded samples under ``tests/fixtures/synthetic/pb1/recorded`` are the ones the verified
facts describe: a headerless futures month (2021-12), the headered 2022-01 month that follows it,
headered 2024-01 hourly and daily files, the headered mark-price file, the headered fundingRate
file, a headerless spot file in milliseconds and one in microseconds, and two page listings. No
test in this module performs network I/O.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from aiquant.adapters import binance_archive as ba
from aiquant.adapters import binance_rest as br
from aiquant.adapters.errors import AdapterError, ParseError, VendorChecksumMismatchError
from aiquant.adapters.http import HttpClient, RedirectRefusedError
from aiquant.adapters.provenance import PROVENANCE_PATHS
from aiquant.storage.snapshot import SnapshotStore

COMMIT = "0123456789abcdef0123456789abcdef01234567"
STORE_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
HOUR = ba._INTERVAL_MS["1h"]
DAY0_MS = 1_704_067_200_000  # 2024-01-01T00:00:00Z
KLINE_LABEL = "binance-um-klines-1h-headered-12col-ms-v1"


# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------


def _zip(member: str, text: str) -> bytes:
    """Byte-stable one-member ZIP (stored, fixed timestamp)."""
    buffer = io.BytesIO()
    info = zipfile.ZipInfo(member, date_time=(2024, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(info, text)
    return buffer.getvalue()


def _checksum(content: bytes, file_name: str) -> bytes:
    return f"{hashlib.sha256(content).hexdigest()}  {file_name}\n".encode()


def _target(feed: ba.Feed = ba.Feed.UM_KLINES, period: str = "2024-01") -> ba.ArchiveTarget:
    return ba.make_target(feed, "BTCUSDT", period=period)


def _routes(target: ba.ArchiveTarget, body: bytes) -> dict[str, bytes]:
    return {target.url: body, target.checksum_url: _checksum(body, target.file_name)}


def _kline_zip(target: ba.ArchiveTarget, rows: list[str]) -> bytes:
    return _zip(target.member_name, _kline_text(rows))


def _kline_text(rows: list[str]) -> str:
    return ",".join(ba._KLINE_COLUMNS_12) + "\n" + "\n".join(rows) + "\n"


def _row(open_ms: int, *, volume: float = 1.0, high: str | None = None) -> str:
    close_ms = open_ms + HOUR - 1
    price = "100.00000000"
    return ",".join(
        (
            str(open_ms),
            price,
            high if high is not None else "101.00000000",
            "99.00000000",
            price,
            f"{volume:.8f}",
            str(close_ms),
            f"{volume * 100:.8f}",
            "10",
            f"{volume / 2:.8f}",
            f"{volume * 50:.8f}",
            "0",
        )
    )


def _hour_row(day_start: int, hour: int, *, volume: float = 1.0) -> ba.KlineRow:
    parsed = ba.parse_kline_csv(
        ba.Feed.UM_KLINES,
        _kline_text([_row(day_start + hour * HOUR, volume=volume)]),
        "hour",
    )
    return parsed.rows[0]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.email=t@example.test", "-c", "user.name=t", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _repo(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-q")
    for rel in (*PROVENANCE_PATHS, "docs"):
        (root / rel).mkdir(parents=True)
        (root / rel / "f.txt").write_text("a")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _cli_args(tmp_path: Path, repo: Path, *extra: str) -> list[str]:
    return [
        "--user-agent",
        "aiquant-tests (offline)",
        "--registry",
        str(tmp_path / "reg.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--report-dir",
        str(tmp_path / "reports"),
        "--repo-root",
        str(repo),
        "--min-interval-s",
        "0",
        *extra,
    ]


# --------------------------------------------------------------------------------------------
# URL shapes (the verified facts)
# --------------------------------------------------------------------------------------------


def test_url_shapes_monthly_daily_and_spot() -> None:
    assert ba.file_url(ba.Feed.UM_KLINES, "BTCUSDT", period="2024-01") == (
        "https://data.binance.vision/data/futures/um/monthly/klines/BTCUSDT/1h/"
        "BTCUSDT-1h-2024-01.zip"
    )
    assert ba.file_url(ba.Feed.UM_MARK_PRICE_KLINES, "ETHUSDT", period="2024-01") == (
        "https://data.binance.vision/data/futures/um/monthly/markPriceKlines/ETHUSDT/1h/"
        "ETHUSDT-1h-2024-01.zip"
    )
    assert ba.file_url(ba.Feed.UM_FUNDING_RATE, "BTCUSDT", period="2024-01") == (
        "https://data.binance.vision/data/futures/um/monthly/fundingRate/BTCUSDT/"
        "BTCUSDT-fundingRate-2024-01.zip"
    )
    assert ba.file_url(
        ba.Feed.UM_KLINES, "BTCUSDT", period="2026-10-03", kind=ba.PeriodKind.DAILY
    ) == (
        "https://data.binance.vision/data/futures/um/daily/klines/BTCUSDT/1h/"
        "BTCUSDT-1h-2026-10-03.zip"
    )
    assert ba.file_url(ba.Feed.SPOT_KLINES, "BTCUSDT", period="2024-01") == (
        "https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip"
    )
    assert _target().checksum_url == _target().url + ".CHECKSUM"
    assert ba.listing_prefix(ba.Feed.UM_FUNDING_RATE) == "data/futures/um/monthly/fundingRate/"
    assert ba.listing_prefix(ba.Feed.UM_KLINES) == "data/futures/um/monthly/klines/"


def test_bad_period_and_missing_daily_tree_are_refused() -> None:
    with pytest.raises(ValueError, match="YYYY-MM"):
        ba.data_file_names(ba.Feed.UM_KLINES, "BTCUSDT", period="2024-1")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        ba.data_file_names(ba.Feed.UM_KLINES, "BTCUSDT", period="2024-01", kind=ba.PeriodKind.DAILY)
    with pytest.raises(ValueError, match="no daily archive"):
        ba.data_file_names(
            ba.Feed.UM_FUNDING_RATE, "BTCUSDT", period="2026-10-03", kind=ba.PeriodKind.DAILY
        )
    with pytest.raises(ValueError, match="invalid symbol"):
        ba.file_url(ba.Feed.UM_KLINES, "../etc", period="2024-01")


def test_listing_urls_carry_the_prefix_delimiter_and_marker() -> None:
    assert ba.listing_url("data/futures/um/monthly/klines/", delimiter=True) == (
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2F&delimiter=%2F"
    )
    assert ba.listing_url("a/", delimiter=False, marker="a/b.zip") == (
        f"{STORE_URL}?prefix=a%2F&marker=a%2Fb.zip"
    )


# --------------------------------------------------------------------------------------------
# S3-style listing
# --------------------------------------------------------------------------------------------


def test_s3_listing_parser_on_the_recorded_symbol_page(pb1_syn: ModuleType) -> None:
    page = ba.parse_s3_listing(pb1_syn.recorded("s3_listing_symbols_truncated.xml"))
    assert page.prefix == "data/futures/um/monthly/klines/"
    assert page.is_truncated is True
    assert page.next_marker == "data/futures/um/monthly/klines/1000BTTCUSDT/"
    assert page.common_prefixes[0] == "data/futures/um/monthly/klines/0GUSDT/"
    assert len(page.common_prefixes) == 6
    assert page.next_request_marker() == page.next_marker


def test_s3_listing_parser_on_the_recorded_object_page(pb1_syn: ModuleType) -> None:
    page = ba.parse_s3_listing(pb1_syn.recorded("s3_listing_objects_truncated.xml"))
    assert page.contents, "the recorded object listing carries Contents with Size"
    assert page.contents[0].key.endswith(".zip")
    assert page.contents[0].size_bytes > 0
    if page.is_truncated:
        # No delimiter was requested, so S3 sends no NextMarker: the last key pages the listing.
        assert page.next_marker is None
        assert page.next_request_marker() == page.contents[-1].key


def test_s3_listing_rejects_bad_bodies() -> None:
    with pytest.raises(ParseError, match="not XML"):
        ba.parse_s3_listing("<not xml")
    with pytest.raises(ParseError, match="root is"):
        ba.parse_s3_listing("<Other></Other>")
    with pytest.raises(ParseError, match="DTD or entity"):
        ba.parse_s3_listing(
            '<!DOCTYPE x [<!ENTITY y "z">]>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"/>'
        )
    with pytest.raises(ParseError, match="Key/Size"):
        ba.parse_s3_listing(
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<Contents><Key>a.zip</Key></Contents></ListBucketResult>"
        )


def test_list_symbols_follows_next_marker_and_keeps_every_family(
    make_client: object, pb1_syn: ModuleType
) -> None:
    page1 = pb1_syn.recorded("s3_listing_symbols_truncated.xml")
    page2 = pb1_syn.listing_xml(
        prefix="data/futures/um/monthly/klines/",
        prefixes=[
            "data/futures/um/monthly/klines/AERGOUSDTSETTLED/",
            "data/futures/um/monthly/klines/BTCUSDT_210625/",
        ],
        delimiter=True,
    )
    marker = "data/futures/um/monthly/klines/1000BTTCUSDT/"
    routes = {
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2F&delimiter=%2F": (
            page1.encode()
        ),
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2F&delimiter=%2F&marker="
        f"data%2Ffutures%2Fum%2Fmonthly%2Fklines%2F1000BTTCUSDT%2F": page2.encode(),
    }
    seen: list[str] = []
    client = make_client(pb1_syn.make_handler(routes, seen=seen))  # type: ignore[operator]
    symbols = ba.list_symbols(client, ba.Feed.UM_KLINES)
    assert len(seen) == 2
    assert marker is not None
    assert len(symbols) == 8
    assert "AERGOUSDTSETTLED" in symbols, "archive artifacts are enumerated, never skipped"
    assert "BTCUSDT_210625" in symbols, "dated delivery directories are enumerated, never skipped"


def test_list_symbols_refuses_a_repeated_marker(make_client: object, pb1_syn: ModuleType) -> None:
    page = pb1_syn.listing_xml(
        prefix="data/futures/um/monthly/klines/",
        prefixes=["data/futures/um/monthly/klines/A/"],
        truncated=True,
        next_marker="data/futures/um/monthly/klines/A/",
        delimiter=True,
    )
    client = make_client(lambda request: httpx.Response(200, content=page.encode()))  # type: ignore[operator]
    with pytest.raises(ParseError, match="repeated marker"):
        ba.list_symbols(client, ba.Feed.UM_KLINES)


def test_list_objects_pages_by_the_last_key(make_client: object, pb1_syn: ModuleType) -> None:
    prefix = "data/futures/um/monthly/klines/BTCUSDT/1h/"
    page1 = pb1_syn.listing_xml(
        prefix=prefix, objects=[(f"{prefix}BTCUSDT-1h-2020-01.zip", 11)], truncated=True
    )
    page2 = pb1_syn.listing_xml(prefix=prefix, objects=[(f"{prefix}BTCUSDT-1h-2020-02.zip", 22)])
    routes = {
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F": (
            page1.encode()
        ),
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F&marker="
        f"data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2FBTCUSDT-1h-2020-01.zip": (
            page2.encode()
        ),
    }
    client = make_client(pb1_syn.make_handler(routes))  # type: ignore[operator]
    assert [o.size_bytes for o in ba.list_objects(client, prefix)] == [11, 22]


# --------------------------------------------------------------------------------------------
# Measurement (no download)
# --------------------------------------------------------------------------------------------


def test_measure_uses_listing_sizes_and_downloads_nothing(
    make_client: object, pb1_syn: ModuleType
) -> None:
    prefix = "data/futures/um/monthly/klines/BTCUSDT/1h/"
    objects = [
        (f"{prefix}BTCUSDT-1h-2024-01.zip", 38_890),
        (f"{prefix}BTCUSDT-1h-2024-01.zip.CHECKSUM", 89),
        (f"{prefix}BTCUSDT-1h-2024-02.zip", 40_000),
        (f"{prefix}BTCUSDT-1h-2024-02.zip.CHECKSUM", 89),
    ]
    routes = {
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F": (
            pb1_syn.listing_xml(prefix=prefix, objects=objects).encode()
        )
    }
    seen: list[str] = []
    client = make_client(pb1_syn.make_handler(routes, seen=seen))  # type: ignore[operator]
    report = ba.measure_targets(client, [ba.Feed.UM_KLINES], ["BTCUSDT"], months=["2024-01"])
    assert [t.period for t in report.targets] == ["2024-01"]
    assert report.data_bytes == 38_890
    assert report.checksum_bytes == 89
    assert report.total_bytes == 38_979
    assert report.missing_periods == ()
    assert all("amazonaws.com" in url for url in seen), "measure issues listing requests only"
    assert not any("data.binance.vision/data/" in url for url in seen)


def test_measure_reports_a_period_the_archive_does_not_advertise(
    make_client: object, pb1_syn: ModuleType
) -> None:
    prefix = "data/futures/um/monthly/klines/BTCUSDT/1h/"
    routes = {
        f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F": (
            pb1_syn.listing_xml(
                prefix=prefix, objects=[(f"{prefix}BTCUSDT-1h-2024-01.zip", 10)]
            ).encode()
        )
    }
    client = make_client(pb1_syn.make_handler(routes))  # type: ignore[operator]
    report = ba.measure_targets(client, [ba.Feed.UM_KLINES], ["BTCUSDT"], months=["2024-03"])
    assert report.targets == ()
    assert report.missing_periods == ("um_klines/BTCUSDT/monthly/2024-03",)


def test_targets_from_listing_rejects_a_foreign_object_name() -> None:
    prefix = "data/futures/um/monthly/klines/BTCUSDT/1h/"
    objects = [ba.S3Object(key=f"{prefix}BTCUSDT-1h-2024-01.csv", size_bytes=1, last_modified=None)]
    with pytest.raises(ParseError, match="unexpected archive object name"):
        ba.targets_from_listing(ba.Feed.UM_KLINES, "BTCUSDT", objects)


# --------------------------------------------------------------------------------------------
# Per-file schema detection (D88 / PD1)
# --------------------------------------------------------------------------------------------


def test_detector_headerless_month(pb1_syn: ModuleType) -> None:
    decision = ba.detect_csv_schema(
        ba.Feed.UM_KLINES, pb1_syn.recorded("klines_um_1h_2021_12_tail.csv"), "2021-12"
    )
    assert decision.header_present is False
    assert decision.column_count == 12
    assert decision.timestamp_unit is ba.TimestampUnit.MS
    assert decision.row_count == 2
    assert decision.label == "binance-um-klines-1h-headerless-12col-ms-v1"


def test_detector_headered_month(pb1_syn: ModuleType) -> None:
    decision = ba.detect_csv_schema(
        ba.Feed.UM_KLINES, pb1_syn.recorded("klines_um_1h_2022_01_head.csv"), "2022-01"
    )
    assert decision.header_present is True
    assert decision.row_count == 2
    assert decision.label == KLINE_LABEL


def test_transition_slice_2021_12_to_2022_01(pb1_syn: ModuleType) -> None:
    """The header appears exactly at the month boundary; continuity must survive it."""
    before = ba.parse_kline_csv(
        ba.Feed.UM_KLINES, pb1_syn.recorded("klines_um_1h_2021_12_tail.csv"), "2021-12"
    )
    after = ba.parse_kline_csv(
        ba.Feed.UM_KLINES, pb1_syn.recorded("klines_um_1h_2022_01_head.csv"), "2022-01"
    )
    assert before.decision.header_present is False
    assert after.decision.header_present is True
    assert before.rows[-1].open_time_ms == 1_640_991_600_000  # 2021-12-31T23:00:00Z
    assert after.rows[0].open_time_ms == 1_640_995_200_000  # 2022-01-01T00:00:00Z
    assert before.rows[-1].close_time_ms + 1 == after.rows[0].open_time_ms


def test_detector_spot_headerless_and_microseconds(pb1_syn: ModuleType) -> None:
    spot = ba.detect_csv_schema(
        ba.Feed.SPOT_KLINES, pb1_syn.recorded("klines_spot_1h_2024_01_head.csv"), "spot 2024-01"
    )
    assert spot.header_present is False
    assert spot.timestamp_unit is ba.TimestampUnit.MS
    micro = ba.detect_csv_schema(
        ba.Feed.SPOT_KLINES, pb1_syn.recorded("klines_spot_1h_2025_02_head_us.csv"), "spot 2025-02"
    )
    assert micro.header_present is False
    assert micro.timestamp_unit is ba.TimestampUnit.US
    assert micro.column_count == 12


def test_microsecond_conversion_happens_exactly_once(pb1_syn: ModuleType) -> None:
    parsed = ba.parse_kline_csv(
        ba.Feed.SPOT_KLINES, pb1_syn.recorded("klines_spot_1h_2025_02_head_us.csv"), "spot 2025-02"
    )
    first = parsed.rows[0]
    assert first.open_time_ms == 1_738_368_000_000  # 2025-02-01T00:00:00Z, converted from us
    assert first.close_time_ms == 1_738_371_599_999
    assert first.close_time_ms == first.open_time_ms + HOUR - 1


def test_detector_mark_price_is_headered_twelve_columns(pb1_syn: ModuleType) -> None:
    parsed = ba.parse_kline_csv(
        ba.Feed.UM_MARK_PRICE_KLINES,
        pb1_syn.recorded("markprice_um_1h_2024_01_head.csv"),
        "mark 2024-01",
    )
    assert parsed.decision.header_present is True
    assert parsed.decision.column_count == 12
    assert parsed.rows[0].volume == 0.0
    assert parsed.rows[0].count == 3600, "the verified mark file carries count=3600"


def test_detector_funding_is_headered_three_columns(pb1_syn: ModuleType) -> None:
    parsed = ba.parse_funding_csv(
        pb1_syn.recorded("fundingrate_um_2024_01_head.csv"), "funding 2024-01"
    )
    assert parsed.decision.header_present is True
    assert parsed.decision.column_count == 3
    assert parsed.rows[0].calc_time_ms == DAY0_MS
    assert parsed.rows[0].funding_interval_hours == 8
    assert parsed.rows[0].last_funding_rate_decimal == pytest.approx(0.00037409)
    assert parsed.decision.label == "binance-um-funding-rate-headered-3col-ms-v1"


def test_detector_daily_file_is_headered(pb1_syn: ModuleType) -> None:
    parsed = ba.parse_kline_csv(
        ba.Feed.UM_KLINES_1D, pb1_syn.recorded("klines_um_1d_2024_01_head.csv"), "1d 2024-01"
    )
    assert parsed.decision.header_present is True
    assert parsed.rows[0].close_time_ms == 1_704_153_599_999  # 2024-01-01T23:59:59.999Z


def test_close_time_is_stored_as_is(pb1_syn: ModuleType) -> None:
    """D86: the venue's last-millisecond close is never rewritten to an exclusive bound."""
    parsed = ba.parse_kline_csv(
        ba.Feed.UM_KLINES, pb1_syn.recorded("klines_um_1h_2024_01_head.csv"), "2024-01"
    )
    row = parsed.rows[0]
    assert row.open_time_ms == DAY0_MS
    assert row.close_time_ms == DAY0_MS + HOUR - 1
    assert str(row.close_time_ms).endswith("999")


def test_detector_rejects_an_eight_column_mark_file() -> None:
    text = (
        "open_time,open,high,low,close,close_time,quote_volume,count\n"
        "1704067200000,1,2,0.5,1.5,1704070799999,10,5\n"
    )
    with pytest.raises(ParseError, match="unexpected header"):
        ba.detect_csv_schema(ba.Feed.UM_MARK_PRICE_KLINES, text, "8col mark")


def test_detector_rejects_a_wrong_column_count_and_unknown_header() -> None:
    short_row = "1704067200000,1,2,0.5,1.5,10,1704070799999\n"
    header_and_row = ",".join(ba._KLINE_COLUMNS_12) + "\n" + short_row
    with pytest.raises(ParseError, match="fields, expected 12"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, header_and_row, "short")
    with pytest.raises(ParseError, match="unexpected header"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, "a,b\n" + short_row, "unknown header")


def test_ambiguous_timestamp_length_is_rejected() -> None:
    body = "170406720000,1,2,0.5,1.5,10,170407079999,1,1,1,1,0\n"
    header = ",".join(ba._KLINE_COLUMNS_12) + "\n"
    with pytest.raises(ParseError, match="ambiguous unit rejected"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, header + body, "15 digits")


def test_mixed_units_in_one_file_are_rejected() -> None:
    first = _row(DAY0_MS)
    second = "1738368000000000,1.0,2.0,0.5,1.5,10.0,1738371599999999,100.0,10,5.0,50.0,0"
    with pytest.raises(ParseError, match="mixes timestamp units"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([first, second]), "mixed")


def test_wrong_interval_endpoint_is_rejected() -> None:
    row = _row(DAY0_MS).split(",")
    row[6] = str(DAY0_MS)
    with pytest.raises(ParseError, match="not the last unit of the interval"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([",".join(row)]), "endpoint")


def test_ohlc_and_volume_invariants_are_enforced() -> None:
    with pytest.raises(ParseError, match="do not contain open/close"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([_row(DAY0_MS, high="0.1")]), "high")
    row = _row(DAY0_MS, volume=-1.0).split(",")
    with pytest.raises(ParseError, match="negative volume"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([",".join(row)]), "negative")


def test_duplicate_times_and_non_numeric_cells_are_rejected() -> None:
    row = _row(DAY0_MS)
    with pytest.raises(ParseError, match="not greater than"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([row, row]), "duplicate")
    broken = _row(DAY0_MS).split(",")
    broken[1] = "abc"
    with pytest.raises(ParseError, match="not a number"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, _kline_text([",".join(broken)]), "text")
    with pytest.raises(ParseError, match="empty file"):
        ba.detect_csv_schema(ba.Feed.UM_KLINES, "\n\n", "empty")


def test_funding_interval_and_order_are_checked(pb1_syn: ModuleType) -> None:
    with pytest.raises(ParseError, match="not positive"):
        ba.parse_funding_csv(pb1_syn.funding_text([(DAY0_MS, 0, "0.001")]), "funding")
    with pytest.raises(ParseError, match="not greater than"):
        ba.parse_funding_csv(
            pb1_syn.funding_text([(DAY0_MS, 8, "0.001"), (DAY0_MS, 8, "0.002")]), "funding"
        )


def test_detector_label_carries_every_decision() -> None:
    decision = ba.detect_csv_schema(
        ba.Feed.SPOT_KLINES,
        "1704067200000,1,2,0.5,1.5,10,1704070799999,1,1,1,1,0\n",
        "spot",
    )
    assert decision.label == "binance-spot-klines-1h-headerless-12col-ms-v1"


# --------------------------------------------------------------------------------------------
# Checksums
# --------------------------------------------------------------------------------------------


def test_checksum_line_is_parsed() -> None:
    body = b"payload"
    digest, name = ba.parse_checksum_line(_checksum(body, "x.zip").decode(), "c")
    assert (digest, name) == (hashlib.sha256(body).hexdigest(), "x.zip")


@pytest.mark.parametrize("text", ["", "not a checksum\n", "deadbeef  x.zip\n", "a  x.zip\n" * 2])
def test_malformed_checksum_lines_are_rejected(text: str) -> None:
    with pytest.raises(ParseError):
        ba.parse_checksum_line(text, "c")


def test_checksum_mismatch_refuses_and_keeps_the_bytes(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    body = _kline_zip(target, [_row(DAY0_MS)])  # type: ignore[arg-type]
    wrong = ("0" * 64 + f"  {target.file_name}\n").encode()
    routes = {target.url: body, target.checksum_url: wrong}
    client = make_client(_handler(routes))  # type: ignore[operator]
    with pytest.raises(VendorChecksumMismatchError):
        ba.verify_checksum(body, wrong.decode(), expected_name=target.file_name, label="c")
    result = ba.download_and_ingest(store, [client], [target], adapter_commit=COMMIT)
    assert result.items == ()
    assert len(result.failures) == 1
    failure = result.failures[0]
    assert failure.error_type == "VendorChecksumMismatchError"
    assert failure.snapshot_id is not None, "the refused bytes are preserved as evidence"
    snapshot = store.get_snapshot(failure.snapshot_id)
    assert "CHECKSUM MISMATCH" in snapshot.coverage
    assert snapshot.row_count is None
    assert snapshot.row_count_basis.startswith("unavailable:")


def test_checksum_naming_another_file_is_refused() -> None:
    body = b"payload"
    with pytest.raises(VendorChecksumMismatchError, match="names"):
        ba.verify_checksum(
            body,
            _checksum(body, "OTHER.zip").decode(),
            expected_name="BTCUSDT-1h-2024-01.zip",
            label="c",
        )


def _handler(
    routes: dict[str, bytes], seen: list[str] | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """Request handler serving exact bodies per URL; an unknown URL answers 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        body = routes.get(url)
        if body is None:
            return httpx.Response(404, content=b"not found")
        return httpx.Response(200, content=body)

    return handler


# --------------------------------------------------------------------------------------------
# Download, detection and ingestion
# --------------------------------------------------------------------------------------------


def test_download_and_ingest_records_the_detectors_decision(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    body = _kline_zip(target, [_row(DAY0_MS), _row(DAY0_MS + HOUR)])  # type: ignore[arg-type]
    client = make_client(_handler(_routes(target, body)))  # type: ignore[operator]
    result = ba.download_and_ingest(store, [client], [target], adapter_commit=COMMIT)
    assert result.failures == ()
    item = result.items[0]
    assert item.schema_label == KLINE_LABEL
    assert item.row_count == 2
    assert item.snapshot.schema_version == item.schema_label
    assert item.snapshot.row_count == 2
    assert item.snapshot.row_count_basis == "caller_supplied"
    assert item.snapshot.byte_size == len(body)
    assert item.snapshot.url == target.url
    assert "schema " + KLINE_LABEL in item.snapshot.coverage
    assert item.first_open_ms == DAY0_MS
    assert item.last_close_ms == DAY0_MS + 2 * HOUR - 1
    assert result.files_downloaded == 1
    assert result.bytes_downloaded == len(body)
    assert "final_url=" in item.snapshot.coverage


def test_parse_failure_keeps_the_bytes_and_says_schema_error(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    broken = "open_time,open\n1704067200000,1\n"
    client = make_client(_handler(_routes(target, _zip(target.member_name, broken))))  # type: ignore[operator]
    result = ba.download_and_ingest(store, [client], [target], adapter_commit=COMMIT)
    assert result.items == ()
    assert result.failures[0].error_type == "ParseError"
    snapshot = store.get_snapshot(result.failures[0].snapshot_id)  # type: ignore[arg-type]
    assert snapshot.coverage.startswith("PARSE FAILED")
    assert snapshot.row_count is None
    assert snapshot.schema_version.endswith("-unparsed-v1")


def test_zip_with_a_wrong_member_name_is_refused(make_client: object, store: SnapshotStore) -> None:
    target = _target()
    body = _zip("OTHER.csv", _kline_text([_row(DAY0_MS)]))
    client = make_client(_handler(_routes(target, body)))  # type: ignore[operator]
    result = ba.download_and_ingest(store, [client], [target], adapter_commit=COMMIT)
    assert result.failures[0].error_type == "ParseError"
    assert "unexpected member name" in result.failures[0].message


def test_zip_bomb_is_refused(make_client: object, store: SnapshotStore) -> None:
    target = _target()
    buffer = io.BytesIO()
    info = zipfile.ZipInfo(target.member_name, date_time=(2024, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buffer, "w", compresslevel=1) as archive:
        archive.writestr(info, b"\0" * (ba.MAX_UNCOMPRESSED_BYTES + 1024))
    body = buffer.getvalue()
    client = make_client(_handler(_routes(target, body)))  # type: ignore[operator]
    result = ba.download_and_ingest(store, [client], [target], adapter_commit=COMMIT)
    assert result.failures[0].error_type == "ParseError"
    assert "too large" in result.failures[0].message
    assert ba.MAX_UNCOMPRESSED_BYTES == 64 * 1024 * 1024


def test_a_refreshed_file_is_a_new_snapshot_never_an_overwrite(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    first_body = _kline_zip(target, [_row(DAY0_MS)])  # type: ignore[arg-type]
    second_body = _kline_zip(target, [_row(DAY0_MS, volume=7.0)])  # type: ignore[arg-type]
    first = ba.download_and_ingest(
        store,
        [make_client(_handler(_routes(target, first_body)))],  # type: ignore[operator]
        [target],
        adapter_commit=COMMIT,
    )
    second = ba.download_and_ingest(
        store,
        [make_client(_handler(_routes(target, second_body)))],  # type: ignore[operator]
        [target],
        adapter_commit=COMMIT,
        refresh=True,
    )
    assert first.items[0].snapshot.snapshot_id != second.items[0].snapshot.snapshot_id
    assert second.items[0].snapshot.url == target.url
    assert second.items[0].snapshot.sha256 != first.items[0].snapshot.sha256
    registered = {s.snapshot_id for s in store.registry.list_snapshots("binance")}
    assert registered == {
        first.items[0].snapshot.snapshot_id,
        second.items[0].snapshot.snapshot_id,
    }
    assert store.verify_snapshot(first.items[0].snapshot.snapshot_id).sha256 == (
        first.items[0].snapshot.sha256
    )


def test_existing_verified_snapshot_is_resumed_without_a_request(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    body = _kline_zip(target, [_row(DAY0_MS)])  # type: ignore[arg-type]
    routes = _routes(target, body)
    first = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    seen: list[str] = []
    second = ba.download_and_ingest(
        store,
        [make_client(_handler(routes, seen=seen))],  # type: ignore[operator]
        [target],
        adapter_commit=COMMIT,
    )
    assert seen == [], "a verified snapshot is resumed without any request"
    assert second.items[0].skipped is True
    assert second.files_downloaded == 0
    assert second.bytes_downloaded == 0
    assert second.items[0].snapshot.snapshot_id == first.items[0].snapshot.snapshot_id
    assert second.items[0].row_count == first.items[0].row_count
    assert second.items[0].schema_label == KLINE_LABEL


def test_a_broken_local_snapshot_is_not_reused(make_client: object, store: SnapshotStore) -> None:
    target = _target()
    routes = _routes(target, _kline_zip(target, [_row(DAY0_MS)]))  # type: ignore[arg-type]
    first = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    path = store.snapshot_path(first.items[0].snapshot.snapshot_id)
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b"corrupt")
    result = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    assert result.items == ()
    assert result.failures, "a broken local snapshot must surface instead of being reused"
    assert "Checksum" in result.failures[0].error_type


def test_nothing_is_extracted_to_disk(make_client: object, store: SnapshotStore) -> None:
    target = _target()
    routes = _routes(target, _kline_zip(target, [_row(DAY0_MS)]))  # type: ignore[arg-type]
    ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    written = sorted(p.name for p in store.raw_root.rglob("*") if p.is_file())
    assert written == [target.file_name, "manifest.json"]
    source = Path(ba.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\.extract(?:all)?\(", source), "ZIP members are never extracted"


def test_a_foreign_host_is_refused_by_the_archive_allow_list(make_client: object) -> None:
    client = make_client(lambda request: httpx.Response(200, content=b""))  # type: ignore[operator]
    assert isinstance(client, HttpClient)
    with pytest.raises(RedirectRefusedError):
        client.get("https://evil.example/data.zip", allowed_hosts=ba.ARCHIVE_ALLOWED_HOSTS)


def test_stored_urls_carry_no_query_fragment_or_userinfo(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    routes = _routes(target, _kline_zip(target, [_row(DAY0_MS)]))  # type: ignore[arg-type]
    result = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    url = result.items[0].snapshot.url
    assert "?" not in url
    assert "#" not in url
    assert "@" not in url


def test_download_and_ingest_needs_a_client(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="at least one HttpClient"):
        ba.download_and_ingest(store, [], [], adapter_commit=COMMIT)


# --------------------------------------------------------------------------------------------
# Derived daily bars and overlap reconciliation
# --------------------------------------------------------------------------------------------


def test_derive_daily_bars_needs_all_24_hours() -> None:
    complete = [_hour_row(DAY0_MS, hour) for hour in range(24)]
    incomplete = [_hour_row(DAY0_MS + 24 * HOUR, hour) for hour in range(23)]
    result = ba.derive_daily_bars([*complete, *incomplete])
    assert len(result.bars) == 1
    assert result.bars[0].hour_count == 24
    assert result.bars[0].usable is True
    assert result.dropped_incomplete_days == ("2024-01-02",)
    assert result.bars[0].volume == pytest.approx(24.0)
    assert result.bars[0].count == 240
    assert result.bars[0].open == 100.0
    assert result.bars[0].close == 100.0


def test_derived_daily_bar_closes_with_the_last_hour() -> None:
    """D86: the derived bar carries the last hourly close_time, so a 00:00 decision can use it."""
    bar = ba.derive_daily_bars([_hour_row(DAY0_MS, hour) for hour in range(24)]).bars[0]
    assert bar.close_time_ms == DAY0_MS + 24 * HOUR - 1
    assert bar.close_time_ms == 1_704_153_599_999
    assert bar.usable
    assert bar.close > 0


def test_a_non_positive_close_day_is_not_usable() -> None:
    rows = [_hour_row(DAY0_MS, hour) for hour in range(24)]
    zeroed = [*rows[:-1], dataclasses.replace(rows[-1], close=0.0, low=0.0)]
    bar = ba.derive_daily_bars(zeroed).bars[0]
    assert bar.usable is False, "PD23: a non-positive close is not usable"


def test_derive_daily_bars_refuses_a_non_hour_interval() -> None:
    with pytest.raises(ValueError, match="hourly bars only"):
        ba.derive_daily_bars([], interval_ms=ba._INTERVAL_MS["1d"])


def test_overlap_reconciliation_reports_and_refuses() -> None:
    monthly = [_hour_row(DAY0_MS, hour, volume=2.0) for hour in range(3)]
    daily = [_hour_row(DAY0_MS, hour, volume=2.0) for hour in range(2)]
    report = ba.reconcile_hourly_overlap(monthly, daily)
    assert report.compared == 2
    assert report.max_volume_rel_diff == 0.0
    assert report.only_in_monthly_ms == (DAY0_MS + 2 * HOUR,)
    assert report.only_in_daily_ms == ()
    differing = [_hour_row(DAY0_MS, 0, volume=3.0)]
    with pytest.raises(ParseError, match="differs between the monthly archive"):
        ba.reconcile_hourly_overlap(monthly, differing)


def test_settlement_mark_price_uses_the_bar_ending_at_the_settlement() -> None:
    rows = [_hour_row(DAY0_MS, hour) for hour in range(3)]
    assert ba.settlement_mark_price(rows, DAY0_MS + HOUR) == rows[0].close
    assert ba.settlement_mark_price_venue(rows, DAY0_MS + HOUR) == rows[1].open
    with pytest.raises(KeyError):
        ba.settlement_mark_price(rows, DAY0_MS + 10 * HOUR)
    with pytest.raises(KeyError):
        ba.settlement_mark_price_venue(rows, DAY0_MS + 10 * HOUR)


def test_settlement_mark_conventions_are_pinned_by_recorded_bytes(pb1_syn: ModuleType) -> None:
    """The venue settles on the OPEN of the bar starting at T, not the close of the previous bar.

    Recorded evidence, both files downloaded from the live sources on 2026-10-11: the REST
    fundingRate page for BTCUSDT reports markPrice=42313.90000000 at fundingTime=1704067200000,
    and the markPriceKlines bar starting at that instant opens at 42313.90000000. The frozen D86
    convention (the close of the bar ENDING at T) is a different number, and the reconciliation
    measured a ~1e-4 relative difference on the live slice. PB3 owns the choice.
    """
    mark = ba.parse_kline_csv(
        ba.Feed.UM_MARK_PRICE_KLINES,
        pb1_syn.recorded("markprice_um_1h_2024_01_head.csv"),
        "mark 2024-01",
    )
    settlement_ms = DAY0_MS
    assert mark.rows[0].open_time_ms == settlement_ms
    event = br.parse_funding_payload(
        pb1_syn.recorded("rest_fundingrate_btcusdt_2024_01_page1.json").encode(), "page"
    )[0]
    assert event.funding_time_ms == settlement_ms
    assert event.mark_price == mark.rows[0].open == 42313.9
    assert mark.rows[0].close != event.mark_price, "the two conventions differ on real bytes"


# --------------------------------------------------------------------------------------------
# Manifest and the source-by-instrument matrix
# --------------------------------------------------------------------------------------------


def test_manifest_entries_hash_is_stable_across_runs(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    routes = _routes(target, _kline_zip(target, [_row(DAY0_MS)]))  # type: ignore[arg-type]
    first = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    second = ba.download_and_ingest(
        store,
        [make_client(_handler(routes))],
        [target],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    moments = [
        datetime(2026, 10, 11, 9, 0, tzinfo=UTC),
        datetime(2026, 10, 11, 10, 0, tzinfo=UTC),
    ]
    manifests = [
        ba.build_manifest(
            result,
            measurement=None,
            workers=8,
            min_interval_s=0.25,
            matrix=ba.build_matrix(result.items, {}),
            generated_at_utc=moment,
        )
        for result, moment in zip((first, second), moments, strict=True)
    ]
    assert ba.entries_sha256(manifests[0]) == ba.entries_sha256(manifests[1])
    assert manifests[0]["entries"] != []
    measurement = manifests[1]["measurement"]
    assert isinstance(measurement, dict)
    assert measurement["files_skipped"] == 1
    tampered: dict[str, object] = {**manifests[0], "entries": []}
    assert ba.entries_sha256(tampered) != ba.entries_sha256(manifests[0])


def test_build_matrix_summarises_the_slice(make_client: object, store: SnapshotStore) -> None:
    target = _target()
    body = _kline_zip(target, [_row(DAY0_MS), _row(DAY0_MS + HOUR)])  # type: ignore[arg-type]
    result = ba.download_and_ingest(
        store,
        [make_client(_handler(_routes(target, body)))],
        [target],  # type: ignore[operator]
        adapter_commit=COMMIT,
    )
    matrix = ba.build_matrix(result.items, {target.key: len(body)})
    assert len(matrix) == 1
    row = matrix[0].to_dict()
    assert row["feed"] == "um_klines"
    assert row["symbol"] == "BTCUSDT"
    assert row["files"] == 1
    assert (row["first_period"], row["last_period"]) == ("2024-01", "2024-01")
    assert row["first_open_time_utc"] == "2024-01-01T00:00:00.000000Z"
    assert row["last_close_time_utc"] == "2024-01-01T01:59:59.999000Z"
    assert row["row_count"] == 2
    assert row["data_bytes"] == len(body)
    assert row["schema_labels"] == [KLINE_LABEL]
    assert row["kind"] == "monthly"
    assert row["missing_periods"] == []


def test_missing_months_reports_the_observed_gaps() -> None:
    assert ba.missing_months(["2024-01", "2024-02", "2024-03"]) == ()
    assert ba.missing_months(["2024-01", "2024-03", "2024-04"]) == ("2024-02",)
    assert ba.missing_months(["2023-11", "2024-02"]) == ("2023-12", "2024-01")
    assert ba.missing_months(["2024-01"]) == ()
    assert ba.missing_months([]) == ()
    # Daily labels are not months and never generate a month gap.
    assert ba.missing_months(["2024-01-15", "2024-01-17"]) == ()


def test_the_matrix_separates_monthly_from_daily_rows(
    make_client: object, store: SnapshotStore
) -> None:
    monthly = _target()
    daily = ba.make_target(
        ba.Feed.UM_KLINES, "BTCUSDT", period="2024-01-15", kind=ba.PeriodKind.DAILY
    )
    body = _kline_zip(monthly, [_row(DAY0_MS)])
    daily_body = _kline_zip(daily, [_row(DAY0_MS)])
    client = make_client(_handler({**_routes(monthly, body), **_routes(daily, daily_body)}))
    result = ba.download_and_ingest(
        store,
        [client],
        [monthly, daily],
        adapter_commit=COMMIT,  # type: ignore[operator]
    )
    matrix = ba.build_matrix(result.items, {})
    assert [(r.feed.value, r.symbol, r.kind) for r in matrix] == [
        ("um_klines", "BTCUSDT", "daily"),
        ("um_klines", "BTCUSDT", "monthly"),
    ]


def test_adaptive_concurrency_steps_up_while_nothing_fails(
    make_client: object, store: SnapshotStore
) -> None:
    targets = [
        ba.make_target(ba.Feed.UM_KLINES, "BTCUSDT", period=f"2024-0{month}") for month in (1, 2, 3)
    ]
    routes: dict[str, bytes] = {}
    for target in targets:
        routes.update(_routes(target, _kline_zip(target, [_row(DAY0_MS)])))
    clients = [make_client(_handler(routes)) for _ in range(3)]  # type: ignore[operator]
    progress: list[ba.ProgressReport] = []
    result = ba.download_and_ingest(
        store,
        clients,
        targets,
        adapter_commit=COMMIT,
        policy=ba.ConcurrencyPolicy(start=1, maximum=3, step=1, window=1),
        progress=progress.append,
    )
    assert result.final_workers == 3
    assert result.worker_transitions == ((1, 2), (2, 3))
    assert result.retryable_errors == 0
    assert len(result.items) == 3
    assert [report.done for report in progress] == [1, 2, 3]
    assert progress[-1].workers == 3
    assert progress[-1].files_per_second > 0


def test_adaptive_concurrency_backs_off_on_a_retryable_error(
    make_client: object, store: SnapshotStore
) -> None:
    targets = [
        ba.make_target(ba.Feed.UM_KLINES, "BTCUSDT", period=f"2024-0{month}")
        for month in (1, 2, 3, 4)
    ]
    routes = {target.url: b"rate limited" for target in targets}
    clients = [make_client(_handler(routes), max_attempts=2) for _ in range(4)]  # type: ignore[operator]
    # Always 429: every download exhausts its bounded retry, which is the back-off signal.
    handler = lambda request: httpx.Response(429, content=b"slow down")  # noqa: E731
    clients = [make_client(handler, max_attempts=2) for _ in range(4)]  # type: ignore[operator]
    result = ba.download_and_ingest(
        store,
        clients,
        targets,
        adapter_commit=COMMIT,
        policy=ba.ConcurrencyPolicy(start=4, maximum=4, minimum=1, step=1, window=1),
    )
    assert result.retryable_errors == 4
    assert result.items == ()
    assert result.final_workers == 1
    assert len(result.failures) == 4
    assert all(failure.error_type == "RetryExhaustedError" for failure in result.failures)


def test_a_bad_concurrency_policy_is_refused(store: SnapshotStore, make_client: object) -> None:
    with pytest.raises(ValueError, match="1 <= minimum <= start <= maximum"):
        ba.ConcurrencyPolicy(start=1, maximum=1, minimum=2)
    client = make_client(_handler({}))  # type: ignore[operator]
    with pytest.raises(ValueError, match="exceeds the 1 supplied client"):
        ba.download_and_ingest(
            store,
            [client],
            [],
            adapter_commit=COMMIT,
            policy=ba.ConcurrencyPolicy(start=2, maximum=2),
        )


def test_matrix_report_merges_runs_and_refuses_contradictions(
    make_client: object, store: SnapshotStore
) -> None:
    target = _target()
    body = _kline_zip(target, [_row(DAY0_MS)])
    result = ba.download_and_ingest(
        store,
        [make_client(_handler(_routes(target, body)))],
        [target],  # type: ignore[operator]
        adapter_commit=COMMIT,
    )
    report = ba.build_matrix_report(
        ba.build_matrix(result.items, {target.key: len(body)}),
        adapter_commit=COMMIT,
        generated_at_utc=datetime(2026, 10, 11, 12, 0, tzinfo=UTC),
    )
    assert report["schema"] == "pb1_source_by_instrument_v1"
    assert report["feeds"] == {
        "um_klines": {"rows": 1, "files": 1, "data_bytes": len(body), "row_count": 1, "symbols": 1}
    }
    coverage = report["coverage"]
    assert isinstance(coverage, dict)
    assert coverage["um_klines_symbols"] == 1
    assert coverage["klines_without_mark"] == ["BTCUSDT"]
    empty = ba.build_matrix_report(
        (),
        adapter_commit=COMMIT,
        generated_at_utc=datetime(2026, 10, 11, 12, 0, tzinfo=UTC),
    )
    moment = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
    merged = ba.merge_matrix_reports(
        [empty, report], adapter_commit=COMMIT, generated_at_utc=moment
    )
    assert len(merged["instruments"]) == 1  # type: ignore[arg-type]
    conflicting = {
        "instruments": [{**report["instruments"][0], "files": 99}],  # type: ignore[index]
        "failures": [],
    }
    with pytest.raises(ParseError, match="contradictory matrix rows"):
        ba.merge_matrix_reports(
            [report, conflicting], adapter_commit=COMMIT, generated_at_utc=moment
        )
    with pytest.raises(ParseError, match="without an instruments list"):
        ba.merge_matrix_reports([{}], adapter_commit=COMMIT, generated_at_utc=moment)


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def test_cli_requires_a_stage_and_a_user_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIQUANT_USER_AGENT", "aiquant-tests (offline)")
    assert ba.main(["--repo-root", str(tmp_path)]) == 2
    assert "choose at least one" in capsys.readouterr().err
    monkeypatch.delenv("AIQUANT_USER_AGENT", raising=False)
    assert ba.main(["--enumerate", "--repo-root", str(tmp_path)]) == 2
    assert "--user-agent" in capsys.readouterr().err


def test_cli_refuses_uncommitted_adapter_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path / "r")
    (repo / PROVENANCE_PATHS[0] / "f.txt").write_text("changed")
    assert ba.main(_cli_args(tmp_path, repo, "--enumerate", "--symbol", "BTCUSDT")) == 2
    assert "--allow-dirty" in capsys.readouterr().err


def _patch_client(monkeypatch: pytest.MonkeyPatch, handler: object) -> None:
    real = ba.HttpClient

    def factory(config: object) -> object:
        return real(config, transport=httpx.MockTransport(handler))  # type: ignore[arg-type]

    monkeypatch.setattr(ba, "HttpClient", factory)


def test_cli_enumerate_and_measure_write_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    pb1_syn: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "r")
    prefix = "data/futures/um/monthly/klines/"
    objects_prefix = f"{prefix}BTCUSDT/1h/"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2F&delimiter=%2F":
            return httpx.Response(
                200,
                content=pb1_syn.listing_xml(
                    prefix=prefix, prefixes=[f"{prefix}BTCUSDT/"], delimiter=True
                ).encode(),
            )
        if url == f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F":
            return httpx.Response(
                200,
                content=pb1_syn.listing_xml(
                    prefix=objects_prefix,
                    objects=[(f"{objects_prefix}BTCUSDT-1h-2024-01.zip", 38_890)],
                ).encode(),
            )
        raise AssertionError(f"unexpected URL {url}")

    _patch_client(monkeypatch, handler)
    status = ba.main(
        _cli_args(
            tmp_path,
            repo,
            "--enumerate",
            "--measure",
            "--feed",
            "um_klines",
            "--symbol",
            "BTCUSDT",
            "--month",
            "2024-01",
        )
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "enumerate um_klines: 1 symbol directories" in out
    assert "measure: 1 files, 38890 data bytes" in out
    assert not (tmp_path / "raw").exists(), "enumerate and measure never write a snapshot"
    assert not (tmp_path / "reports").exists(), "no manifest without a download"


def test_cli_slice_downloads_then_resumes_and_hashes_are_stable(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    pb1_syn: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "r")
    prefix = "data/futures/um/monthly/klines/"
    objects_prefix = f"{prefix}BTCUSDT/1h/"
    zip_url = f"https://data.binance.vision/{objects_prefix}BTCUSDT-1h-2024-01.zip"
    body = _zip("BTCUSDT-1h-2024-01.csv", _kline_text([_row(DAY0_MS)]))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("&delimiter=%2F"):
            payload = pb1_syn.listing_xml(
                prefix=prefix, prefixes=[f"{prefix}BTCUSDT/"], delimiter=True
            ).encode()
        elif url == f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fmonthly%2Fklines%2FBTCUSDT%2F1h%2F":
            payload = pb1_syn.listing_xml(
                prefix=objects_prefix,
                objects=[
                    (f"{objects_prefix}BTCUSDT-1h-2024-01.zip", len(body)),
                    (f"{objects_prefix}BTCUSDT-1h-2024-01.zip.CHECKSUM", 89),
                ],
            ).encode()
        elif url == zip_url:
            payload = body
        elif url == f"{zip_url}.CHECKSUM":
            payload = _checksum(body, "BTCUSDT-1h-2024-01.zip")
        else:
            raise AssertionError(f"unexpected URL {url}")
        return httpx.Response(200, content=payload)

    _patch_client(monkeypatch, handler)
    args = _cli_args(
        tmp_path,
        repo,
        "--slice",
        "--feed",
        "um_klines",
        "--symbol",
        "BTCUSDT",
        "--month",
        "2024-01",
    )
    assert ba.main(args) == 0
    out = capsys.readouterr().out
    assert "ok   um_klines/BTCUSDT/2024-01" in out
    assert "schema=binance-um-klines-1h-headered-12col-ms-v1" in out
    manifest_path = tmp_path / "reports" / "archive_manifest.json"
    first_manifest = manifest_path.read_text(encoding="utf-8")
    assert '"schema": "pb1_archive_manifest_v1"' in first_manifest
    first_hash = re.search(r"entries_sha256=([0-9a-f]{64})", out)
    assert first_hash is not None
    assert ba.main(args) == 0
    second_out = capsys.readouterr().out
    assert "skip um_klines/BTCUSDT/2024-01" in second_out
    second_hash = re.search(r"entries_sha256=([0-9a-f]{64})", second_out)
    assert second_hash is not None
    assert first_hash.group(1) == second_hash.group(1)
    assert (tmp_path / "raw" / "binance").is_dir()


def test_cli_reports_feeds_without_a_daily_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    empty_page = (
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        "<Prefix>data/futures/um/monthly/fundingRate/</Prefix><IsTruncated>false</IsTruncated>"
        "</ListBucketResult>"
    )
    monthly = (
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        "<Prefix>data/futures/um/monthly/fundingRate/BTCUSDT/</Prefix>"
        "<Contents><Key>data/futures/um/monthly/fundingRate/BTCUSDT/"
        "BTCUSDT-fundingRate-2024-01.zip</Key><Size>696</Size></Contents>"
        "</ListBucketResult>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = empty_page if "&delimiter=%2F" in url else monthly
        return httpx.Response(200, content=body.encode())

    _patch_client(monkeypatch, handler)
    status = ba.main(
        _cli_args(
            tmp_path,
            repo,
            "--measure",
            "--feed",
            "um_funding_rate",
            "--symbol",
            "BTCUSDT",
            "--day",
            "2026-10-03",
        )
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "no daily archive for ['um_funding_rate']" in out
    assert "monthly files only for those feeds" in out
    # The library still refuses to build a daily funding URL: only the CLI skips the feed.
    with pytest.raises(ValueError, match="no daily archive"):
        ba.symbol_prefix(ba.Feed.UM_FUNDING_RATE, "BTCUSDT", kind=ba.PeriodKind.DAILY)


# --------------------------------------------------------------------------------------------
# Backfill work lists (the census's measured targets)
# --------------------------------------------------------------------------------------------


def _s3_page(prefix: str, objects: list[tuple[str, int]]) -> str:
    """One delimited-free ``ListBucketResult`` page: enough for the CLI's own listing parser."""
    contents = "".join(
        f"<Contents><Key>{key}</Key><Size>{size}</Size></Contents>" for key, size in objects
    )
    return (
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"<Prefix>{prefix}</Prefix><IsTruncated>false</IsTruncated>{contents}</ListBucketResult>"
    )


def _work_list(rows: list[dict[str, object]]) -> dict[str, object]:
    return {"schema": ba.WORK_LIST_SCHEMA, "targets": rows}


def _dry_row(
    feed: str = "um_klines",
    symbol: str = "BTCUSDT",
    kind: str = "daily",
    period: str = "2024-01-02",
) -> dict[str, object]:
    return {"feed": feed, "symbol": symbol, "kind": kind, "period": period}


def test_work_list_builds_the_modules_own_targets() -> None:
    """Every row becomes a target built from the adapter's own URL and file-name rules."""
    targets = ba.targets_from_work_list(
        _work_list(
            [
                {"feed": "um_klines", "symbol": "BTCUSDT", "kind": "daily", "period": "2024-01-02"},
                {
                    "feed": "um_funding_rate",
                    "symbol": "ETHUSDT",
                    "kind": "monthly",
                    "period": "2022-02",
                },
            ]
        )
    )
    assert [t.url for t in targets] == [
        "https://data.binance.vision/data/futures/um/monthly/fundingRate/ETHUSDT/"
        "ETHUSDT-fundingRate-2022-02.zip",
        "https://data.binance.vision/data/futures/um/daily/klines/BTCUSDT/1h/"
        "BTCUSDT-1h-2024-01-02.zip",
    ]
    assert [t.member_name for t in targets] == [
        "ETHUSDT-fundingRate-2022-02.csv",
        "BTCUSDT-1h-2024-01-02.csv",
    ]
    assert [t.label for t in targets] == [
        "um_funding_rate/ETHUSDT/2022-02",
        "um_klines/BTCUSDT/2024-01-02",
    ]


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"schema": "other", "targets": [_dry_row()]}, "is not 'pb1_backfill_targets_v1'"),
        ({"schema": ba.WORK_LIST_SCHEMA, "targets": []}, "no targets list"),
        ({"schema": ba.WORK_LIST_SCHEMA}, "no targets list"),
        (_work_list([_dry_row(feed="um_spot")]), "feed 'um_spot' is not one of"),
        (_work_list([_dry_row(kind="week")]), "kind 'week' is not one of"),
        (_work_list([_dry_row(period="2024-01")]), "not a daily period"),
        (_work_list([_dry_row(kind="monthly", period="2024-01-02")]), "not a monthly period"),
        (_work_list([_dry_row(symbol="../etc")]), "invalid symbol directory name"),
        (_work_list([_dry_row(symbol="")]), "not a non-empty string"),
        (_work_list([_dry_row(), _dry_row()]), "appears twice"),
        (_work_list(["not a mapping"]), "not a mapping"),
        (
            _work_list([_dry_row(feed="um_funding_rate")]),
            "has no daily archive",
        ),
    ],
)
def test_work_list_refusals_name_the_row(payload: dict[str, object], match: str) -> None:
    """A malformed work list refuses; nothing is inferred from a missing or wrong field."""
    with pytest.raises(ParseError, match=match) as excinfo:
        ba.targets_from_work_list(payload)
    # Every refusal names the work list, and a row-level one names the row index.
    assert "work list" in str(excinfo.value)
    if "targets list" not in match and "is not 'pb1_backfill_targets_v1'" not in match:
        assert "row " in str(excinfo.value)


def test_read_work_list_reads_json_and_refuses_a_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(_work_list([_dry_row(period="2022-02-26")])), encoding="utf-8")
    assert [t.label for t in ba.read_work_list(path)] == ["um_klines/BTCUSDT/2022-02-26"]
    with pytest.raises(ParseError, match="cannot be read"):
        ba.read_work_list(tmp_path / "absent.json")
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ParseError, match="not JSON"):
        ba.read_work_list(path)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ParseError, match="must be a JSON object"):
        ba.read_work_list(path)


def test_union_targets_keeps_the_selection_order_and_drops_repeats() -> None:
    """The same URL is never acquired twice in one run, and the order stays deterministic."""
    selection = (_target(period="2024-01"),)
    work_list = (_target(period="2024-01"), _target(period="2024-02"))
    union = ba.union_targets(selection, work_list)
    assert [t.period for t in union] == ["2024-01", "2024-02"]


def test_cli_backfill_unions_the_work_list_with_the_day_selection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "r")
    objects_prefix = "data/futures/um/daily/klines/BTCUSDT/1h/"
    selected = ba.make_target(
        ba.Feed.UM_KLINES, "BTCUSDT", period="2024-01-02", kind=ba.PeriodKind.DAILY
    )
    backfilled = ba.make_target(
        ba.Feed.UM_KLINES, "BTCUSDT", period="2024-01-03", kind=ba.PeriodKind.DAILY
    )
    bodies = {
        selected.url: _kline_zip(selected, [_row(DAY0_MS + 24 * HOUR)]),
        backfilled.url: _kline_zip(backfilled, [_row(DAY0_MS + 48 * HOUR)]),
    }
    work_list_path = tmp_path / "targets.json"
    work_list_path.write_text(
        json.dumps(_work_list([_dry_row(period="2024-01-03"), _dry_row(period="2024-01-02")])),
        encoding="utf-8",
    )
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == f"{STORE_URL}?prefix=data%2Ffutures%2Fum%2Fdaily%2Fklines%2FBTCUSDT%2F1h%2F":
            return httpx.Response(
                200,
                content=_s3_page(
                    objects_prefix,
                    [(selected.key, len(bodies[selected.url]))],
                ).encode(),
            )
        if url in bodies:
            return httpx.Response(200, content=bodies[url])
        for target, body in bodies.items():
            if url == f"{target}.CHECKSUM":
                return httpx.Response(200, content=_checksum(body, target.rsplit("/", 1)[-1]))
        raise AssertionError(f"unexpected URL {url}")

    _patch_client(monkeypatch, handler)
    status = ba.main(
        _cli_args(
            tmp_path,
            repo,
            "--download",
            "--feed",
            "um_klines",
            "--symbol",
            "BTCUSDT",
            "--day",
            "2024-01-02",
            "--targets",
            str(work_list_path),
        )
    )
    out = capsys.readouterr().out
    assert status == 0
    assert f"backfill work list {work_list_path}: 2 target(s)" in out
    assert "targets: 1 from the selection, 1 from the work list (1 already in the selection)" in out
    assert "download: 2 files" in out
    manifest = json.loads((tmp_path / "reports" / "archive_manifest.json").read_text())
    assert sorted(entry["period"] for entry in manifest["entries"]) == ["2024-01-02", "2024-01-03"]
    assert all(entry["row_count"] == 1 for entry in manifest["entries"])


def test_cli_backfill_without_a_window_selects_nothing_else(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--targets`` with no declared window must never fall back to 'every monthly file'."""
    repo = _repo(tmp_path / "r")
    target = ba.make_target(
        ba.Feed.UM_KLINES, "BTCUSDT", period="2022-02-26", kind=ba.PeriodKind.DAILY
    )
    body = _kline_zip(target, [_row(DAY0_MS)])
    work_list_path = tmp_path / "targets.json"
    work_list_path.write_text(
        json.dumps(
            _work_list(
                [
                    {
                        "feed": "um_klines",
                        "symbol": "BTCUSDT",
                        "kind": "daily",
                        "period": "2022-02-26",
                    }
                ]
            )
        ),
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == target.url:
            return httpx.Response(200, content=body)
        if url == f"{target.url}.CHECKSUM":
            return httpx.Response(200, content=_checksum(body, target.file_name))
        raise AssertionError(f"unexpected URL {url}")

    _patch_client(monkeypatch, handler)
    status = ba.main(
        _cli_args(
            tmp_path,
            repo,
            "--download",
            "--targets",
            str(work_list_path),
        )
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "no --month/--day declared; the selection contributes nothing" in out
    assert "targets: 0 from the selection, 1 from the work list" in out
    manifest = json.loads((tmp_path / "reports" / "archive_manifest.json").read_text())
    assert [entry["period"] for entry in manifest["entries"]] == ["2022-02-26"]
    assert manifest["measurement"]["measured_files"] is None


def test_cli_refuses_a_malformed_work_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(_work_list([_dry_row(kind="week")])), encoding="utf-8")
    monkeypatch.setattr(ba, "HttpClient", lambda config: pytest.fail("no request may be made"))
    assert ba.main(_cli_args(tmp_path, repo, "--download", "--targets", str(path))) == 2
    assert "kind 'week' is not one of" in capsys.readouterr().err


def test_adapter_errors_share_one_base() -> None:
    assert issubclass(VendorChecksumMismatchError, AdapterError)
    assert issubclass(ParseError, AdapterError)


def test_registry_lock_is_retried_on_a_fixed_schedule() -> None:
    """The registry is shared with other acquisition jobs; a lock is retried, nothing else is."""
    calls: list[str] = []
    sleeps: list[float] = []

    def flaky() -> str:
        calls.append("attempt")
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return "ingested"

    assert ba.retry_on_lock(flaky, sleep=sleeps.append) == "ingested"
    assert len(calls) == 3
    assert sleeps == [ba.LOCK_BACKOFF_S * 1, ba.LOCK_BACKOFF_S * 2]


def test_registry_lock_retry_is_bounded_and_not_a_blanket_retry() -> None:
    def always_locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    sleeps: list[float] = []
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        ba.retry_on_lock(always_locked, sleep=sleeps.append)
    assert len(sleeps) == ba.LOCK_ATTEMPTS - 1

    def other_error() -> None:
        raise sqlite3.OperationalError("no such table: source_snapshot")

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        ba.retry_on_lock(other_error, sleep=sleeps.append)
