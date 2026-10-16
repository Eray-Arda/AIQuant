"""Binance USD-M monthly archive adapter: enumeration, measurement, detection, download.

Guide basis: [G p.13] ("Download completed monthly hourly klines, use daily files for the
incomplete archive month, and reconcile overlaps. Obtain funding history, mark-price data and
contract specifications for the same instruments. Add spot bars only for matched two-leg
experiments. Save archive checksums and replacement versions... First validate BTC and ETH over a
short interval containing at least one funding settlement and a day boundary. Check source rows
against the documented schema, convert timestamps, and derive daily bars from hourly observations.
Then enumerate archive symbols, including inactive ones, and produce coverage summaries before
downloading a larger universe"); [G p.33] ("Validate timestamp units, interval endpoints and
funding signs"); [G p.32] ("Measure memory on a representative slice and cap concurrent workers");
[G p.5] ("Record SHA-256, byte size, row count, schema and adapter version"); [G p.7] (the
``crypto_bar`` contract, "high >= open/close >= low; nonnegative volume; unique times").

Design: ``specs/pb1_design.md``. Binding decisions: D82-D88 (plan PB1), D14 (row-count basis),
D15 (URL screen), D24 (caps), D27 (provenance scope).

Nothing here decides the universe: the adapter acquires every directory the archive advertises,
including the dated-delivery and ``*SETTLED*`` families, and classifies nothing (PD25 is PB2).
Every URL is public and carries no credential; no key is read anywhere in this module.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Final, TypeVar
from urllib.parse import quote, urlencode

from aiquant.adapters.errors import AdapterError, ParseError, VendorChecksumMismatchError
from aiquant.adapters.http import HttpClient, HttpClientConfig, RetryExhaustedError
from aiquant.adapters.provenance import adapter_commit, utc_now
from aiquant.adapters.ziputil import MAX_UNCOMPRESSED_BYTES, read_single_member_text
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.errors import StorageError
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import to_utc_iso_z

__all__ = [
    "ARCHIVE_ALLOWED_HOSTS",
    "ARCHIVE_BASE_URL",
    "CURRENT_ONLY_FLAG",
    "LISTING_BASE_URL",
    "MAX_WORKERS",
    "MAX_WORKERS_CAP",
    "AcquiredArchiveFile",
    "AcquisitionFailure",
    "AcquisitionResult",
    "ArchiveTarget",
    "ConcurrencyPolicy",
    "DailyBar",
    "DailyBarSet",
    "DownloadedFile",
    "Feed",
    "KlineRow",
    "MeasurementReport",
    "ParsedArchiveFile",
    "ParsedFundingFile",
    "ParsedKlineFile",
    "PeriodKind",
    "ProgressReport",
    "ReconcileReport",
    "S3ListingPage",
    "S3Object",
    "SchemaDecision",
    "SchemaFamily",
    "SymbolCoverage",
    "TimestampUnit",
    "build_manifest",
    "build_matrix",
    "data_file_names",
    "derive_daily_bars",
    "detect_csv_schema",
    "detect_timestamp_unit",
    "download_and_ingest",
    "entries_sha256",
    "file_url",
    "ingest_downloaded",
    "list_objects",
    "list_symbols",
    "listing_prefix",
    "listing_url",
    "make_target",
    "measure_targets",
    "parse_checksum_line",
    "parse_funding_csv",
    "parse_kline_csv",
    "parse_s3_listing",
    "read_work_list",
    "reconcile_hourly_overlap",
    "retry_on_lock",
    "settlement_mark_price",
    "settlement_mark_price_venue",
    "targets_from_listing",
    "targets_from_work_list",
    "to_ms",
    "union_targets",
    "verify_checksum",
]

# ---------------------------------------------------------------------------------------------
# Constants. Engineering defaults (spec section 10) only; none of them is a research threshold
# and none alters a [G] number.
# ---------------------------------------------------------------------------------------------

ARCHIVE_BASE_URL: Final = "https://data.binance.vision"
LISTING_BASE_URL: Final = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ARCHIVE_ALLOWED_HOSTS: Final[tuple[str, ...]] = (
    "data.binance.vision",
    "s3-ap-northeast-1.amazonaws.com",
)
PROVIDER: Final = "binance"
SCHEMA_LABEL_SUFFIX: Final = "v1"
CURRENT_ONLY_FLAG: Final = "current_only"
LICENSE_NOTE: Final = (
    "Binance public market-data archive (data.binance.vision) and public USD-M futures REST API "
    "(fapi.binance.com), accessed 2026-10-11; public data, no credentials used; terms as published "
    "by Binance at acquisition ([G p.13], [G p.4] rule 11); raw data is never committed."
)

# The plan froze "<= 8 workers initially"; the ceiling was raised to 32 by the controller for the
# full-universe pull after the slice measured a latency-bound 6.5 files/s at 8 workers. Both are
# engineering defaults (spec section 10); the final cap of a run is recorded in its manifest.
MAX_WORKERS: Final = 8
MAX_WORKERS_CAP: Final = 32
# Registry lock handling: bounded attempts on a fixed schedule (engineering default, spec 10.6).
LOCK_ATTEMPTS: Final = 5
LOCK_BACKOFF_S: Final = 0.5
DEFAULT_WORKERS: Final = 8
DEFAULT_PROGRESS_EVERY: Final = 2000
DEFAULT_MIN_INTERVAL_S: Final = 0.25
MAX_PAGES: Final = 2000

_HOUR_MS: Final = 3_600_000
_DAY_MS: Final = 86_400_000
_INTERVAL_MS: Final[Mapping[str, int]] = {"1h": _HOUR_MS, "1d": _DAY_MS}
_MS_DIGITS: Final = 13
_US_DIGITS: Final = 16
# Both sides of the overlap comparison parse the same decimal literals, so prices, times and
# counts are compared exactly; summed float volumes use this relative tolerance (spec 10.2).
_VOLUME_REL_TOL: Final = 1e-9
_S3_NAMESPACE: Final = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_MONTH_RE: Final = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")
_DAY_RE: Final = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$")
_MONTHLY_KEY_RE: Final = re.compile(r"^(?P<stem>.+)-(?P<period>\d{4}-\d{2})\.zip$")
_DAILY_KEY_RE: Final = re.compile(r"^(?P<stem>.+)-(?P<period>\d{4}-\d{2}-\d{2})\.zip$")
_LOG: Final = logging.getLogger("aiquant.adapters.binance_archive")
_BAD_PATH_CHARS: Final = frozenset("/\\?#\x00")
_CHECKSUM_RE: Final = re.compile(r"^(?P<sha>[0-9a-fA-F]{64})[ \t]+\*?(?P<name>\S+)[ \t]*$")

# Column order of the twelve-field kline layout, written down from the downloaded bytes
# (BTCUSDT 1h 2021-12/2022-01/2024-01, 1d 2024-01, daily 2026-10-03, spot 2024-01) on 2026-10-11.
# Note: the plan's facts table lists eleven names for this twelve-column layout (the volume field
# is missing there); the layout below is the one the files carry. See spec section 2.1.
_KLINE_COLUMNS_12: Final[tuple[str, ...]] = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
)
_FUNDING_COLUMNS_3: Final[tuple[str, ...]] = (
    "calc_time",
    "funding_interval_hours",
    "last_funding_rate",
)


class TimestampUnit(StrEnum):
    """Timestamp unit detected per file (PD1). Canonical form inside this adapter: ``MS``."""

    MS = "ms"
    US = "us"


class PeriodKind(StrEnum):
    """Which archive tree a file comes from (completed monthly files, recent daily files)."""

    MONTHLY = "monthly"
    DAILY = "daily"


class SchemaFamily(StrEnum):
    """The CSV layout family of a feed (detected per file, never assumed)."""

    KLINE = "kline"
    MARK_PRICE = "mark_price"
    FUNDING_RATE = "funding_rate"


class Feed(StrEnum):
    """Archive feeds acquired for Phase 0B."""

    UM_KLINES = "um_klines"
    UM_KLINES_1D = "um_klines_1d"
    UM_MARK_PRICE_KLINES = "um_mark_price_klines"
    UM_FUNDING_RATE = "um_funding_rate"
    SPOT_KLINES = "spot_klines"


@dataclass(frozen=True, slots=True)
class _FeedShape:
    """Static facts about one feed, verified on the live archive 2026-10-11."""

    family: SchemaFamily
    interval: str
    monthly_tree: str
    daily_tree: str | None
    monthly_stem: str
    daily_stem: str | None


# ``{sym}`` and ``{period}`` are substituted. fundingRate files carry no interval segment and no
# daily archive (the verified fact: there is NO daily fundingRate prefix). The kline trees and the
# markPriceKlines tree both carry a daily archive (the class-13 re-acquisition verified
# ``daily/markPriceKlines/BTCUSDT/1h/BTCUSDT-1h-2021-07-01.zip`` at the venue: the monthly mark
# file for that month is short, the daily file carries the hours it lacks).
_FEEDS: Final[Mapping[Feed, _FeedShape]] = {
    Feed.UM_KLINES: _FeedShape(
        SchemaFamily.KLINE,
        "1h",
        "data/futures/um/monthly/klines",
        "data/futures/um/daily/klines",
        "{sym}-1h-{period}",
        "{sym}-1h-{period}",
    ),
    Feed.UM_KLINES_1D: _FeedShape(
        SchemaFamily.KLINE,
        "1d",
        "data/futures/um/monthly/klines",
        "data/futures/um/daily/klines",
        "{sym}-1d-{period}",
        "{sym}-1d-{period}",
    ),
    Feed.UM_MARK_PRICE_KLINES: _FeedShape(
        SchemaFamily.MARK_PRICE,
        "1h",
        "data/futures/um/monthly/markPriceKlines",
        "data/futures/um/daily/markPriceKlines",
        "{sym}-1h-{period}",
        "{sym}-1h-{period}",
    ),
    Feed.UM_FUNDING_RATE: _FeedShape(
        SchemaFamily.FUNDING_RATE,
        "",
        "data/futures/um/monthly/fundingRate",
        None,
        "{sym}-fundingRate-{period}",
        None,
    ),
    Feed.SPOT_KLINES: _FeedShape(
        SchemaFamily.KLINE,
        "1h",
        "data/spot/monthly/klines",
        "data/spot/daily/klines",
        "{sym}-1h-{period}",
        "{sym}-1h-{period}",
    ),
}

_FAMILY_COLUMNS: Final[Mapping[SchemaFamily, tuple[str, ...]]] = {
    SchemaFamily.KLINE: _KLINE_COLUMNS_12,
    SchemaFamily.MARK_PRICE: _KLINE_COLUMNS_12,
    SchemaFamily.FUNDING_RATE: _FUNDING_COLUMNS_3,
}


# ---------------------------------------------------------------------------------------------
# URL shapes
# ---------------------------------------------------------------------------------------------


def _quote_segment(value: str) -> str:
    """Percent-encode one URL path segment, leaving the unreserved ASCII set alone."""
    return quote(value, safe="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-_")


def _check_symbol(symbol: str) -> str:
    if not symbol or any(ch in _BAD_PATH_CHARS for ch in symbol) or symbol in (".", ".."):
        raise ValueError(f"invalid symbol directory name: {symbol!r}")
    return symbol


def listing_prefix(feed: Feed, *, kind: PeriodKind = PeriodKind.MONTHLY) -> str:
    """Listing prefix of a feed without the symbol, ending with ``/``.

    Raises:
        ValueError: a daily request on a feed with no daily archive (the verified fact: only the
            kline feeds have one; fundingRate has no daily prefix at all).
    """
    shape = _FEEDS[feed]
    if kind is PeriodKind.DAILY:
        if shape.daily_tree is None:
            raise ValueError(f"feed {feed.value} has no daily archive (no daily prefix exists)")
        return f"{shape.daily_tree}/"
    return f"{shape.monthly_tree}/"


def listing_url(prefix: str, *, delimiter: bool, marker: str | None = None) -> str:
    """One S3-style listing URL. ``delimiter=False`` is the listing that reports object sizes."""
    params: dict[str, str] = {"prefix": prefix}
    if delimiter:
        params["delimiter"] = "/"
    if marker is not None:
        params["marker"] = marker
    return f"{LISTING_BASE_URL}?{urlencode(params)}"


def symbol_prefix(feed: Feed, symbol: str, *, kind: PeriodKind = PeriodKind.MONTHLY) -> str:
    """Listing prefix of one feed and symbol."""
    _check_symbol(symbol)
    shape = _FEEDS[feed]
    tree = shape.monthly_tree
    if kind is PeriodKind.DAILY:
        if shape.daily_tree is None:
            raise ValueError(f"feed {feed.value} has no daily archive (no daily prefix exists)")
        tree = shape.daily_tree
    if shape.interval:
        return f"{tree}/{_quote_segment(symbol)}/{shape.interval}/"
    return f"{tree}/{_quote_segment(symbol)}/"


def data_file_names(
    feed: Feed, symbol: str, *, period: str, kind: PeriodKind = PeriodKind.MONTHLY
) -> tuple[str, str]:
    """``(zip file name, CSV member name)`` for one archive file, validating the period format.

    Raises:
        ValueError: a malformed symbol/period, or a daily request on a feed without a daily tree.
    """
    _check_symbol(symbol)
    if kind is PeriodKind.MONTHLY:
        if not _MONTH_RE.match(period):
            raise ValueError(f"monthly period must be YYYY-MM, got {period!r}")
    elif not _DAY_RE.match(period):
        raise ValueError(f"daily period must be YYYY-MM-DD, got {period!r}")
    shape = _FEEDS[feed]
    if kind is PeriodKind.DAILY and shape.daily_stem is None:
        raise ValueError(f"feed {feed.value} has no daily archive (no daily funding files exist)")
    stem = shape.daily_stem if kind is PeriodKind.DAILY else shape.monthly_stem
    if stem is None:  # pragma: no cover - the check above already refuses this case
        raise ValueError(f"feed {feed.value} has no daily archive")
    name = stem.format(sym=symbol, period=period)
    return f"{name}.zip", f"{name}.csv"


def file_url(feed: Feed, symbol: str, *, period: str, kind: PeriodKind = PeriodKind.MONTHLY) -> str:
    """Exact archive URL of one zip file."""
    zip_name, _ = data_file_names(feed, symbol, period=period, kind=kind)
    return f"{ARCHIVE_BASE_URL}/{symbol_prefix(feed, symbol, kind=kind)}{zip_name}"


@dataclass(frozen=True, slots=True)
class ArchiveTarget:
    """One archive file to measure or download."""

    feed: Feed
    symbol: str
    period: str
    kind: PeriodKind
    url: str
    file_name: str
    member_name: str

    @property
    def period_kind(self) -> str:
        """``month`` or ``day``: what :attr:`period` means."""
        return "month" if self.kind is PeriodKind.MONTHLY else "day"

    @property
    def key(self) -> str:
        """The object key inside the listing bucket."""
        return self.url[len(ARCHIVE_BASE_URL) + 1 :]

    @property
    def checksum_url(self) -> str:
        """URL of the vendor's ``.CHECKSUM`` sidecar (every archive zip has one)."""
        return self.url + ".CHECKSUM"

    @property
    def label(self) -> str:
        """Stable human label: ``feed/symbol/period``."""
        return f"{self.feed.value}/{self.symbol}/{self.period}"


def make_target(
    feed: Feed, symbol: str, *, period: str, kind: PeriodKind = PeriodKind.MONTHLY
) -> ArchiveTarget:
    """Build a target from its coordinates."""
    zip_name, member_name = data_file_names(feed, symbol, period=period, kind=kind)
    return ArchiveTarget(
        feed=feed,
        symbol=symbol,
        period=period,
        kind=kind,
        url=file_url(feed, symbol, period=period, kind=kind),
        file_name=zip_name,
        member_name=member_name,
    )


# ---------------------------------------------------------------------------------------------
# S3-style listing
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class S3Object:
    """One object of a listing page: key, declared byte size, last modification time."""

    key: str
    size_bytes: int
    last_modified: str | None


@dataclass(frozen=True, slots=True)
class S3ListingPage:
    """One parsed listing page (``CommonPrefixes`` with delimiter, ``Contents`` without)."""

    prefix: str
    common_prefixes: tuple[str, ...]
    contents: tuple[S3Object, ...]
    is_truncated: bool
    next_marker: str | None

    def next_request_marker(self) -> str | None:
        """Marker of the next page, or ``None`` when the listing is complete.

        S3 only sends ``NextMarker`` for delimited requests, so an object listing is paged by
        repeating its last key; a delimited listing falls back to its last common prefix.
        """
        if not self.is_truncated:
            return None
        if self.next_marker is not None:
            return self.next_marker
        if self.contents:
            return self.contents[-1].key
        if self.common_prefixes:
            return self.common_prefixes[-1]
        return None


def parse_s3_listing(xml_text: str) -> S3ListingPage:
    """Parse one ``ListBucketResult`` page of the archive's S3-style listing.

    Raises:
        ParseError: the body declares a DTD or entity (refused before parsing, so a hostile or
            corrupt listing cannot expand entities), is not XML, is not a ``ListBucketResult``, or
            has an object entry without a usable ``Key``/``Size``. An unreadable listing is never
            treated as an empty one.
    """
    if "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        raise ParseError("listing response declares a DTD or entity; refused without parsing")
    try:
        root = ElementTree.fromstring(xml_text)  # noqa: S314  (DTD/entity input rejected above)
    except ElementTree.ParseError:
        raise ParseError("listing response is not XML") from None
    if root.tag != f"{_S3_NAMESPACE}ListBucketResult":
        raise ParseError(f"listing response root is {root.tag!r}, expected ListBucketResult")
    prefixes: list[str] = []
    for node in root.findall(f"{_S3_NAMESPACE}CommonPrefixes"):
        value = node.findtext(f"{_S3_NAMESPACE}Prefix")
        if value:
            prefixes.append(value)
    contents: list[S3Object] = []
    for node in root.findall(f"{_S3_NAMESPACE}Contents"):
        key = node.findtext(f"{_S3_NAMESPACE}Key")
        size_text = node.findtext(f"{_S3_NAMESPACE}Size")
        if not key or size_text is None or not size_text.strip().isdigit():
            raise ParseError(f"listing object without a usable Key/Size: key={key!r}")
        contents.append(
            S3Object(
                key=key,
                size_bytes=int(size_text),
                last_modified=node.findtext(f"{_S3_NAMESPACE}LastModified"),
            )
        )
    return S3ListingPage(
        prefix=root.findtext(f"{_S3_NAMESPACE}Prefix") or "",
        common_prefixes=tuple(prefixes),
        contents=tuple(contents),
        is_truncated=(root.findtext(f"{_S3_NAMESPACE}IsTruncated") or "").strip().lower() == "true",
        # An empty <NextMarker></NextMarker> element carries no marker, so it becomes None.
        next_marker=root.findtext(f"{_S3_NAMESPACE}NextMarker") or None,
    )


def _listing_page(
    client: HttpClient, prefix: str, *, delimiter: bool, marker: str | None
) -> S3ListingPage:
    response = client.get(
        listing_url(prefix, delimiter=delimiter, marker=marker),
        allowed_hosts=ARCHIVE_ALLOWED_HOSTS,
    )
    return parse_s3_listing(response.content.decode("utf-8"))


def list_symbols(
    client: HttpClient, feed: Feed, *, kind: PeriodKind = PeriodKind.MONTHLY
) -> tuple[str, ...]:
    """Every symbol directory of a feed, INCLUDING inactive and non-perpetual families.

    The archive retains delisted instruments and carries dated delivery-contract directories
    (``BTCUSDT_210625``) and ``*SETTLED*`` artifacts beside the perpetuals; all of them are
    returned verbatim. Classification is PB2's job (PD25/D87).

    Raises:
        ParseError: a truncated page without a usable marker, or a repeated marker (either would
            silently shrink the universe, and coverage is never assumed).
    """
    prefix = listing_prefix(feed, kind=kind)
    symbols: list[str] = []
    marker: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        page = _listing_page(client, prefix, delimiter=True, marker=marker)
        for common in page.common_prefixes:
            if not common.startswith(prefix):
                raise ParseError(f"listing prefix {common!r} does not start with {prefix!r}")
            symbol = common[len(prefix) :].rstrip("/")
            if not symbol or "/" in symbol:
                raise ParseError(f"unexpected nested listing prefix {common!r}")
            symbols.append(symbol)
        marker = page.next_request_marker()
        if marker is None:
            return tuple(symbols)
        if marker in seen:
            raise ParseError(f"listing pagination repeated marker {marker!r} for {prefix!r}")
        seen.add(marker)
    raise ParseError(f"listing pagination exceeded {MAX_PAGES} pages for prefix {prefix!r}")


def list_objects(client: HttpClient, prefix: str) -> tuple[S3Object, ...]:
    """Every object under ``prefix`` with its declared size, without downloading anything.

    Raises:
        ParseError: a truncated page without a usable marker, or a repeated marker.
    """
    objects: list[S3Object] = []
    marker: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        page = _listing_page(client, prefix, delimiter=False, marker=marker)
        objects.extend(page.contents)
        marker = page.next_request_marker()
        if marker is None:
            return tuple(objects)
        if marker in seen:
            raise ParseError(f"listing pagination repeated marker {marker!r} for {prefix!r}")
        seen.add(marker)
    raise ParseError(f"listing pagination exceeded {MAX_PAGES} pages for prefix {prefix!r}")


# ---------------------------------------------------------------------------------------------
# Targets and the measurement pass
# ---------------------------------------------------------------------------------------------


def targets_from_listing(
    feed: Feed,
    symbol: str,
    objects: Sequence[S3Object],
    *,
    kind: PeriodKind = PeriodKind.MONTHLY,
    periods: Sequence[str] | None = None,
) -> tuple[ArchiveTarget, ...]:
    """Archive targets derived from what the listing advertises (never from a guessed calendar).

    ``periods`` filters to the requested months or days; a period the archive does not advertise
    is simply absent from the result, so coverage stays a measured output.

    Raises:
        ParseError: an object key that does not match the feed's file-name pattern.
    """
    wanted = None if periods is None else set(periods)
    prefix = symbol_prefix(feed, symbol, kind=kind)
    pattern = _MONTHLY_KEY_RE if kind is PeriodKind.MONTHLY else _DAILY_KEY_RE
    targets: list[ArchiveTarget] = []
    for obj in objects:
        if obj.key.endswith(".CHECKSUM") or not obj.key.startswith(prefix):
            continue
        file_name = obj.key[len(prefix) :]
        match = pattern.match(file_name)
        if match is None:
            raise ParseError(f"unexpected archive object name {file_name!r} under {prefix!r}")
        period = match.group("period")
        expected_name, member_name = data_file_names(feed, symbol, period=period, kind=kind)
        if expected_name != file_name:
            raise ParseError(
                f"archive object {file_name!r} does not match the {feed.value} name "
                f"{expected_name!r}"
            )
        if wanted is None or period in wanted:
            targets.append(
                ArchiveTarget(
                    feed=feed,
                    symbol=symbol,
                    period=period,
                    kind=kind,
                    url=f"{ARCHIVE_BASE_URL}/{prefix}{file_name}",
                    file_name=file_name,
                    member_name=member_name,
                )
            )
    return tuple(sorted(targets, key=lambda t: t.period))


# ---------------------------------------------------------------------------------------------
# Backfill work lists (the census's measured targets)
# ---------------------------------------------------------------------------------------------

#: The work-list document the census writes and :func:`targets_from_work_list` reads.
WORK_LIST_SCHEMA: Final = "pb1_backfill_targets_v1"


def _work_list_period(kind: PeriodKind, period: object, label: str, index: int) -> str:
    """One work-list period, checked against the shape the feed's own file names carry."""
    pattern = _MONTH_RE if kind is PeriodKind.MONTHLY else _DAY_RE
    shape = "YYYY-MM" if kind is PeriodKind.MONTHLY else "YYYY-MM-DD"
    if not isinstance(period, str) or not pattern.match(period):
        raise ParseError(
            f"{label} row {index}: period {period!r} is not a {kind.value} period ({shape})"
        )
    return period


def _work_list_target(row: Mapping[str, object], label: str, index: int) -> ArchiveTarget:
    """One work-list row as an :class:`ArchiveTarget`; nothing is inferred from a missing field."""
    feed_value = row.get("feed")
    try:
        feed = Feed(feed_value) if isinstance(feed_value, str) else None
    except ValueError:
        feed = None
    if feed is None:
        raise ParseError(
            f"{label} row {index}: feed {feed_value!r} is not one of "
            f"{sorted(item.value for item in Feed)}"
        )
    kind_value = row.get("kind")
    try:
        kind = PeriodKind(kind_value) if isinstance(kind_value, str) else None
    except ValueError:
        kind = None
    if kind is None:
        raise ParseError(
            f"{label} row {index}: kind {kind_value!r} is not one of "
            f"{sorted(item.value for item in PeriodKind)}"
        )
    symbol = row.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        raise ParseError(f"{label} row {index}: symbol {symbol!r} is not a non-empty string")
    period = _work_list_period(kind, row.get("period"), label, index)
    try:
        return make_target(feed, symbol, period=period, kind=kind)
    except ValueError as exc:
        # _check_symbol and the daily-unsupported check both refuse here; the row is named either
        # way, so a work list can never name a path or a tree the feed does not have.
        raise ParseError(f"{label} row {index}: {exc}") from None


def targets_from_work_list(
    payload: Mapping[str, object], *, label: str = "work list"
) -> tuple[ArchiveTarget, ...]:
    """The explicit targets of a measured backfill work list (never a guessed calendar).

    The census writes one row per ``(feed, symbol, kind, period)`` the acquisition does not hold;
    this reads them back. Every field is validated: the feed and kind are enum members (no
    free-form strings), the period must match the shape the feed's own file names carry, and the
    symbol must pass :func:`_check_symbol`. The URL is built from :data:`ARCHIVE_BASE_URL` and the
    feed's tree by :func:`make_target`, so a work list cannot point at a foreign host (the D25
    allow-list screens every request either way). A repeated key is refused rather than silently
    deduplicated: a work list that names the same file twice is a defect in the census.

    Raises:
        ParseError: the document is not a work list, carries no targets, or a row is malformed.
    """
    schema = payload.get("schema")
    if schema != WORK_LIST_SCHEMA:
        raise ParseError(f"{label}: schema {schema!r} is not {WORK_LIST_SCHEMA!r}")
    rows = payload.get("targets")
    if not isinstance(rows, list) or not rows:
        raise ParseError(f"{label}: no targets list (a backfill never guesses its own targets)")
    targets: list[ArchiveTarget] = []
    seen: set[tuple[Feed, str, PeriodKind, str]] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ParseError(f"{label} row {index}: not a mapping")
        target = _work_list_target(row, label, index)
        key = (target.feed, target.symbol, target.kind, target.period)
        if key in seen:
            raise ParseError(f"{label} row {index}: {target.label} appears twice")
        seen.add(key)
        targets.append(target)
    return tuple(sorted(targets, key=lambda t: (t.feed.value, t.symbol, t.kind.value, t.period)))


def union_targets(
    selection: Sequence[ArchiveTarget], work_list: Sequence[ArchiveTarget]
) -> tuple[ArchiveTarget, ...]:
    """The run's targets: the declared selection, then the work list, deduplicated by URL.

    A work-list target the selection already carries is dropped, so the same file is never
    acquired twice in one run; the order is the selection's own (itself deterministic), then the
    work list's, so the resulting run is reproducible.
    """
    seen = {target.url for target in selection}
    return tuple(selection) + tuple(target for target in work_list if target.url not in seen)


def read_work_list(path: Path) -> tuple[ArchiveTarget, ...]:
    """Read a work list from disk.

    Raises:
        ParseError: the file is missing or unreadable, is not JSON, or is not a valid work list.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ParseError(f"{path}: work list cannot be read ({exc})") from None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"{path}: work list is not JSON ({exc})") from None
    if not isinstance(payload, Mapping):
        raise ParseError(f"{path}: the work list must be a JSON object")
    return targets_from_work_list(payload, label=str(path))


@dataclass(frozen=True, slots=True)
class MeasurementReport:
    """The byte measurement of one slice: what a download costs, measured before downloading it.

    ``size_by_key`` maps the object key (URL path) to the size the listing reports; a target whose
    key is absent from the listing is listed in ``missing_periods`` rather than assumed to exist.
    A feed with no daily archive is named in ``daily_unsupported`` and contributes monthly files
    only, so a skipped feed is never silent.
    """

    targets: tuple[ArchiveTarget, ...]
    size_by_key: Mapping[str, int]
    selections: tuple[tuple[Feed, str], ...]
    missing_periods: tuple[str, ...]
    daily_unsupported: tuple[Feed, ...] = ()

    @property
    def data_bytes(self) -> int:
        """Bytes of the selected zip files (checksums excluded)."""
        return sum(self.size_by_key.get(t.key, 0) for t in self.targets)

    @property
    def checksum_bytes(self) -> int:
        """Bytes of the ``.CHECKSUM`` sidecars of the selected files."""
        return sum(self.size_by_key.get(t.key + ".CHECKSUM", 0) for t in self.targets)

    @property
    def total_bytes(self) -> int:
        """Data plus checksum bytes: what the transfer moves."""
        return self.data_bytes + self.checksum_bytes


def measure_targets(
    client: HttpClient,
    feeds: Sequence[Feed],
    symbols: Sequence[str],
    *,
    months: Sequence[str] | None = None,
    days: Sequence[str] | None = None,
) -> MeasurementReport:
    """Measure every advertised file of the selected (feed, symbol) pairs; no download happens.

    The S3-style listing returns each object's ``Size``, so this is the [G p.13] coverage summary
    and the [G p.32] size measurement before a larger pull. Monthly files are included unless only
    days were requested; daily files are included only when days were requested. A feed with no
    daily archive (the verified fact: fundingRate has no daily prefix, markPriceKlines none
    either) is named in ``daily_unsupported`` and still contributes its monthly files.

    Raises:
        ParseError: an unreadable listing.
    """
    include_monthly = bool(months) or not days
    include_daily = bool(days)
    targets: list[ArchiveTarget] = []
    sizes: dict[str, int] = {}
    selections: list[tuple[Feed, str]] = []
    missing: list[str] = []
    daily_unsupported: list[Feed] = []
    for feed in feeds:
        supports_daily = _FEEDS[feed].daily_tree is not None
        if include_daily and not supports_daily and feed not in daily_unsupported:
            daily_unsupported.append(feed)
        for symbol in symbols:
            selections.append((feed, symbol))
            plans: list[tuple[PeriodKind, Sequence[str] | None]] = []
            if include_monthly:
                plans.append((PeriodKind.MONTHLY, months))
            if include_daily and supports_daily:
                plans.append((PeriodKind.DAILY, days))
            for kind, periods in plans:
                objects = list_objects(client, symbol_prefix(feed, symbol, kind=kind))
                for obj in objects:
                    sizes[obj.key] = obj.size_bytes
                found = targets_from_listing(feed, symbol, objects, kind=kind, periods=periods)
                targets.extend(found)
                if periods is not None:
                    available = {t.period for t in found}
                    missing.extend(
                        f"{feed.value}/{symbol}/{kind.value}/{period}"
                        for period in periods
                        if period not in available
                    )
    ordered = sorted(targets, key=lambda t: (t.feed.value, t.symbol, t.kind.value, t.period))
    return MeasurementReport(
        targets=tuple(ordered),
        size_by_key=sizes,
        selections=tuple(selections),
        missing_periods=tuple(missing),
        daily_unsupported=tuple(daily_unsupported),
    )


# ---------------------------------------------------------------------------------------------
# Per-file schema detection (D88 / PD1)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SchemaDecision:
    """What the detector decided about one file; this is what ``schema_version`` carries."""

    feed: Feed
    family: SchemaFamily
    header_present: bool
    column_count: int
    timestamp_unit: TimestampUnit
    row_count: int
    interval: str

    @property
    def label(self) -> str:
        """Stable ``schema_version`` string carrying the detector's decision."""
        head = "headered" if self.header_present else "headerless"
        interval = f"{self.interval}-" if self.interval else ""
        feed = self.feed.value.replace("_", "-")
        return (
            f"binance-{feed}-{interval}{head}-{self.column_count}col-"
            f"{self.timestamp_unit.value}-{SCHEMA_LABEL_SUFFIX}"
        )


@dataclass(frozen=True, slots=True)
class KlineRow:
    """One kline row with canonical millisecond times (the unit conversion happens once)."""

    open_time_ms: int
    close_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    count: int
    taker_buy_volume: float
    taker_buy_quote_volume: float
    ignore: int


@dataclass(frozen=True, slots=True)
class FundingRow:
    """One archived funding settlement: a realized outcome, never a forecast [G p.13]."""

    calc_time_ms: int
    funding_interval_hours: int
    last_funding_rate_decimal: float


@dataclass(frozen=True, slots=True)
class ParsedKlineFile:
    """A parsed kline file: the detector's decision plus the canonical rows."""

    decision: SchemaDecision
    rows: tuple[KlineRow, ...]


@dataclass(frozen=True, slots=True)
class ParsedFundingFile:
    """A parsed fundingRate file: the detector's decision plus the settlements."""

    decision: SchemaDecision
    rows: tuple[FundingRow, ...]


ParsedArchiveFile = ParsedKlineFile | ParsedFundingFile


def _ascii_digits(value: str) -> bool:
    return bool(value) and value.isascii() and value.isdigit()


def detect_timestamp_unit(value: str, *, label: str) -> TimestampUnit:
    """13 ASCII digits -> milliseconds; 16 -> microseconds; anything else is rejected (PD1).

    Raises:
        ParseError: not ASCII digits, or a length other than 13/16. A unit is never guessed and
            two units can never be mixed inside one file.
    """
    if not _ascii_digits(value):
        raise ParseError(f"{label}: timestamp {value!r} is not an integer")
    digits = len(value)
    if digits == _MS_DIGITS:
        return TimestampUnit.MS
    if digits == _US_DIGITS:
        return TimestampUnit.US
    raise ParseError(
        f"{label}: timestamp {value!r} has {digits} digits; expected {_MS_DIGITS} (ms) or "
        f"{_US_DIGITS} (us); ambiguous unit rejected"
    )


def to_ms(value: str, unit: TimestampUnit) -> int:
    """Canonical milliseconds: the single unit conversion of this adapter."""
    raw = int(value)
    return raw if unit is TimestampUnit.MS else raw // 1000


def _number(text: str, label: str, field: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise ParseError(f"{label}: field {field} is not a number: {text!r}") from None
    if not math.isfinite(value):
        raise ParseError(f"{label}: field {field} is not finite: {text!r}")
    return value


def _integer(text: str, label: str, field: str) -> int:
    if not _ascii_digits(text.lstrip("-")):
        raise ParseError(f"{label}: field {field} is not an integer: {text!r}")
    return int(text)


def _lines(text: str, label: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [line for line in lines if line.strip() != ""]
    if not lines:
        raise ParseError(f"{label}: empty file")
    return lines


@dataclass(frozen=True, slots=True)
class _Body:
    """Header decision plus the validated data fields of one archive CSV."""

    decision: SchemaDecision
    rows: tuple[tuple[str, ...], ...]


def _parse_body(feed: Feed, text: str, label: str) -> _Body:
    """Detect one archive CSV's shape and split it into fields (no value conversion yet)."""
    shape = _FEEDS[feed]
    expected = _FAMILY_COLUMNS[shape.family]
    lines = _lines(text, label)
    head = tuple(field.strip() for field in lines[0].split(","))
    if _ascii_digits(head[0]):
        header_present = False
        body = lines
    else:
        header_present = True
        if head != expected:
            raise ParseError(
                f"{label}: unexpected header {head!r}; the {shape.family.value} layout is "
                f"{expected!r}"
            )
        body = lines[1:]
    if not body:
        raise ParseError(f"{label}: no data rows")
    column_count = len(expected)
    rows: list[tuple[str, ...]] = []
    unit: TimestampUnit | None = None
    for index, line in enumerate(body):
        fields = tuple(field.strip() for field in line.split(","))
        if len(fields) != column_count:
            raise ParseError(
                f"{label}: row {index} has {len(fields)} fields, expected {column_count}"
            )
        row_unit = detect_timestamp_unit(fields[0], label=f"{label} row {index}")
        if unit is None:
            unit = row_unit
        elif unit is not row_unit:
            raise ParseError(
                f"{label}: row {index} mixes timestamp units ({unit.value} then {row_unit.value})"
            )
        rows.append(fields)
    if unit is None:  # pragma: no cover - the empty-body check above already refuses this
        raise ParseError(f"{label}: no data rows")
    return _Body(
        decision=SchemaDecision(
            feed=feed,
            family=shape.family,
            header_present=header_present,
            column_count=column_count,
            timestamp_unit=unit,
            row_count=len(rows),
            interval=shape.interval,
        ),
        rows=tuple(rows),
    )


def parse_kline_csv(feed: Feed, text: str, label: str) -> ParsedKlineFile:
    """Parse a kline or mark-price CSV; anything that is not a known variant is rejected.

    Raises:
        ParseError: unknown header, wrong column count, ambiguous timestamp unit, non-numeric
            cell, non-increasing or duplicate times, a wrong interval endpoint, a negative
            volume/count, or ``high``/``low`` outside the open/close range.
    """
    body = _parse_body(feed, text, label)
    decision = body.decision
    if decision.family is SchemaFamily.FUNDING_RATE:
        raise ParseError(f"{label}: {feed.value} is not a kline feed")
    interval_ms = _INTERVAL_MS[_FEEDS[feed].interval]
    rows: list[KlineRow] = []
    previous_open: int | None = None
    for index, fields in enumerate(body.rows):
        where = f"{label} row {index}"
        open_ms = to_ms(fields[0], decision.timestamp_unit)
        open_price = _number(fields[1], where, "open")
        high = _number(fields[2], where, "high")
        low = _number(fields[3], where, "low")
        close = _number(fields[4], where, "close")
        volume = _number(fields[5], where, "volume")
        close_ms = to_ms(fields[6], decision.timestamp_unit)
        quote_volume = _number(fields[7], where, "quote_volume")
        count = _integer(fields[8], where, "count")
        taker_buy_volume = _number(fields[9], where, "taker_buy_volume")
        taker_buy_quote_volume = _number(fields[10], where, "taker_buy_quote_volume")
        ignore = _integer(fields[11], where, "ignore")
        if previous_open is not None and open_ms <= previous_open:
            raise ParseError(f"{where}: open_time {open_ms} is not greater than {previous_open}")
        previous_open = open_ms
        if close_ms != open_ms + interval_ms - 1:
            raise ParseError(
                f"{where}: close_time {close_ms} is not the last unit of the interval starting "
                f"{open_ms} (expected {open_ms + interval_ms - 1})"
            )
        if high < max(open_price, close) or low > min(open_price, close):
            raise ParseError(
                f"{where}: high/low {high}/{low} do not contain open/close {open_price}/{close}"
            )
        if min(volume, quote_volume, taker_buy_volume, taker_buy_quote_volume, count) < 0:
            raise ParseError(f"{where}: negative volume or count")
        rows.append(
            KlineRow(
                open_time_ms=open_ms,
                close_time_ms=close_ms,
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=volume,
                quote_volume=quote_volume,
                count=count,
                taker_buy_volume=taker_buy_volume,
                taker_buy_quote_volume=taker_buy_quote_volume,
                ignore=ignore,
            )
        )
    return ParsedKlineFile(decision=decision, rows=tuple(rows))


def parse_funding_csv(text: str, label: str) -> ParsedFundingFile:
    """Parse a fundingRate CSV (``calc_time,funding_interval_hours,last_funding_rate``).

    Raises:
        ParseError: unknown header, wrong column count, ambiguous timestamp unit, a non-positive
            funding interval, a non-finite rate, or non-increasing settlement times.
    """
    body = _parse_body(Feed.UM_FUNDING_RATE, text, label)
    decision = body.decision
    rows: list[FundingRow] = []
    previous: int | None = None
    for index, fields in enumerate(body.rows):
        where = f"{label} row {index}"
        calc_ms = to_ms(fields[0], decision.timestamp_unit)
        hours = _integer(fields[1], where, "funding_interval_hours")
        rate = _number(fields[2], where, "last_funding_rate")
        if hours <= 0:
            raise ParseError(f"{where}: funding_interval_hours {hours} is not positive")
        if previous is not None and calc_ms <= previous:
            raise ParseError(f"{where}: calc_time {calc_ms} is not greater than {previous}")
        previous = calc_ms
        rows.append(
            FundingRow(
                calc_time_ms=calc_ms,
                funding_interval_hours=hours,
                last_funding_rate_decimal=rate,
            )
        )
    return ParsedFundingFile(decision=decision, rows=tuple(rows))


def parse_archive_text(feed: Feed, text: str, label: str) -> ParsedArchiveFile:
    """Parse any archive CSV of ``feed`` into its typed result."""
    if _FEEDS[feed].family is SchemaFamily.FUNDING_RATE:
        return parse_funding_csv(text, label)
    return parse_kline_csv(feed, text, label)


def detect_csv_schema(feed: Feed, text: str, label: str) -> SchemaDecision:
    """The detector's decision for one archive CSV (the only shape entry point)."""
    return parse_archive_text(feed, text, label).decision


# ---------------------------------------------------------------------------------------------
# Checksums ([G p.13] "Save archive checksums"; the sidecar is a standard sha256sum -c line)
# ---------------------------------------------------------------------------------------------


def parse_checksum_line(text: str, label: str) -> tuple[str, str]:
    """``(sha256_hex_lower, file_name)`` from a standard ``sha256sum -c`` line.

    Raises:
        ParseError: the body is not exactly one checksum line.
    """
    lines = [line for line in text.splitlines() if line.strip() != ""]
    if len(lines) != 1:
        raise ParseError(f"{label}: expected one checksum line, found {len(lines)}")
    match = _CHECKSUM_RE.match(lines[0].strip())
    if match is None:
        raise ParseError(f"{label}: malformed checksum line")
    return match.group("sha").lower(), match.group("name")


def verify_checksum(content: bytes, checksum_text: str, *, expected_name: str, label: str) -> str:
    """Return the verified SHA-256 of ``content``, or refuse the download.

    Raises:
        ParseError: the checksum body is malformed.
        VendorChecksumMismatchError: the checksum names another file, or its SHA-256 differs from
            the served bytes. Such a download is never accepted as good data.
    """
    declared_sha, declared_name = parse_checksum_line(checksum_text, label)
    actual_sha = hashlib.sha256(content).hexdigest()
    if declared_name != expected_name:
        raise VendorChecksumMismatchError(
            f"{label}: .CHECKSUM names {declared_name!r}, expected {expected_name!r}"
        )
    if declared_sha != actual_sha:
        raise VendorChecksumMismatchError(
            f"{label}: .CHECKSUM sha256={declared_sha} does not match the downloaded bytes "
            f"sha256={actual_sha}"
        )
    return actual_sha


# ---------------------------------------------------------------------------------------------
# Download, detection and ingestion
# ---------------------------------------------------------------------------------------------


def _iso(ms: int) -> str:
    return to_utc_iso_z(datetime.fromtimestamp(ms / 1000.0, tz=UTC))


@dataclass(frozen=True, slots=True)
class DownloadedFile:
    """Raw outcome of one archive download (the bytes are kept even when the checksum refuses)."""

    target: ArchiveTarget
    content: bytes
    checksum_text: str
    fetched_at_utc: datetime
    status_code: int
    final_url: str
    transfer_note: str
    checksum_sha256: str | None
    error_type: str | None
    error_message: str | None

    @property
    def checksum_verified(self) -> bool:
        """True when the vendor ``.CHECKSUM`` matched the served bytes."""
        return self.error_type is None


@dataclass(frozen=True, slots=True)
class AcquiredArchiveFile:
    """One archive file that reached the raw zone."""

    target: ArchiveTarget
    snapshot: SourceSnapshot
    row_count: int
    schema_label: str
    skipped: bool
    checksum_verified: bool
    first_open_ms: int | None
    last_close_ms: int | None


@dataclass(frozen=True, slots=True)
class AcquisitionFailure:
    """A file that could not be acquired or parsed (kept as evidence, never swallowed)."""

    label: str
    error_type: str
    message: str
    snapshot_id: str | None = None


@dataclass(frozen=True, slots=True)
class ConcurrencyPolicy:
    """Download concurrency: a start size, a ceiling, and the step/window of the adaptation.

    ``[G p.32]`` requires the worker count to be capped FROM a measurement ("Measure memory on a
    representative slice and cap concurrent workers"). The pool therefore starts at ``start`` and,
    after every completed ``window`` of files, steps up by ``step`` while nothing failed and steps
    down by ``step`` as soon as a retryable error (an exhausted 429/5xx/transport retry) appeared.
    A non-adaptive policy is one whose ``maximum`` equals its ``start``.
    """

    start: int = DEFAULT_WORKERS
    maximum: int = MAX_WORKERS
    minimum: int = 1
    step: int = 4
    window: int = 200

    @property
    def adaptive(self) -> bool:
        """True when the pool may move: room to grow above ``start``, or to fall below it."""
        return self.maximum > self.start or self.minimum < self.start

    def __post_init__(self) -> None:
        if self.window < 1:
            raise ValueError("window must be >= 1")
        if self.step < 1:
            raise ValueError("step must be >= 1")
        if not 1 <= self.minimum <= self.start <= self.maximum:
            raise ValueError("require 1 <= minimum <= start <= maximum")


@dataclass(frozen=True, slots=True)
class ProgressReport:
    """A progress snapshot handed to the callback after every completed window."""

    done: int
    total: int
    workers: int
    files_downloaded: int
    files_skipped: int
    bytes_downloaded: int
    elapsed_s: float
    retryable_errors: int
    other_errors: int

    @property
    def files_per_second(self) -> float:
        """Completed files per second so far."""
        return 0.0 if self.elapsed_s <= 0 else self.done / self.elapsed_s

    @property
    def bytes_per_second(self) -> float:
        """Downloaded bytes per second so far."""
        return 0.0 if self.elapsed_s <= 0 else self.bytes_downloaded / self.elapsed_s


@dataclass(frozen=True, slots=True)
class AcquisitionResult:
    """Result of :func:`download_and_ingest`."""

    items: tuple[AcquiredArchiveFile, ...]
    failures: tuple[AcquisitionFailure, ...]
    bytes_downloaded: int
    files_downloaded: int
    files_skipped: int
    seconds: float
    adapter_commit: str
    final_workers: int = DEFAULT_WORKERS
    retryable_errors: int = 0
    other_errors: int = 0
    worker_transitions: tuple[tuple[int, int], ...] = ()

    @property
    def bytes_per_second(self) -> float:
        """Measured throughput of this run (0.0 when nothing was downloaded)."""
        if self.files_downloaded == 0 or self.seconds <= 0:
            return 0.0
        return self.bytes_downloaded / self.seconds


_T = TypeVar("_T")


def retry_on_lock(
    operation: Callable[[], _T], *, sleep: Callable[[float], None] = time.sleep
) -> _T:
    """Run ``operation`` again when SQLite reports the registry as locked.

    The registry may be written by another process (the acquisition jobs share
    ``data/registry.sqlite``). The retry is bounded (``LOCK_ATTEMPTS``) and uses a fixed,
    deterministic backoff schedule; only ``sqlite3.OperationalError`` messages that name a lock
    are retried, and every other error propagates unchanged. Retrying is safe because
    ``SnapshotStore.ingest_file`` is write-once: a second attempt adopts the identical manifest
    and re-inserts only what is missing.

    Every retry is logged at WARNING, so a lock is never invisible in a run's output.

    Raises:
        sqlite3.OperationalError: the last attempt still saw a lock, or the error was not a lock.
    """
    for attempt in range(1, LOCK_ATTEMPTS + 1):
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == LOCK_ATTEMPTS:
                raise
            delay = LOCK_BACKOFF_S * attempt
            _LOG.warning(
                "registry is locked; retry %d/%d in %.1f s", attempt, LOCK_ATTEMPTS - 1, delay
            )
            sleep(delay)
    raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover


def download_one(
    client: HttpClient, target: ArchiveTarget, now: Callable[[], datetime] = utc_now
) -> DownloadedFile:
    """GET one zip and its ``.CHECKSUM``; a checksum mismatch is recorded, not raised.

    The bytes are always returned so the caller can preserve them as a failed result.
    """
    response = client.get(target.url, allowed_hosts=ARCHIVE_ALLOWED_HOSTS)
    fetched_at = now()
    checksum_response = client.get(target.checksum_url, allowed_hosts=ARCHIVE_ALLOWED_HOSTS)
    checksum_text = checksum_response.content.decode("utf-8")
    error_type: str | None = None
    message: str | None = None
    checksum_sha: str | None = None
    try:
        checksum_sha = verify_checksum(
            response.content, checksum_text, expected_name=target.file_name, label=target.label
        )
    except (ParseError, VendorChecksumMismatchError) as exc:
        error_type = type(exc).__name__
        message = str(exc)
    return DownloadedFile(
        target=target,
        content=response.content,
        checksum_text=checksum_text,
        fetched_at_utc=fetched_at,
        status_code=response.status_code,
        final_url=response.final_url,
        transfer_note=response.transfer_note(),
        checksum_sha256=checksum_sha,
        error_type=error_type,
        error_message=message,
    )


def _coverage_note(
    downloaded: DownloadedFile, parsed: ParsedArchiveFile | None, reason: str
) -> str:
    """The measured coverage note of one archive snapshot ([G p.13]; never "not measured")."""
    if parsed is None:
        return f"{reason}; {downloaded.transfer_note}"
    decision = parsed.decision
    parts = [f"measured after parse: {decision.row_count} rows", f"schema {decision.label}"]
    if isinstance(parsed, ParsedKlineFile):
        parts.append(f"first_open_time={_iso(parsed.rows[0].open_time_ms)}")
        parts.append(f"last_close_time={_iso(parsed.rows[-1].close_time_ms)}")
    else:
        parts.append(f"first_calc_time={_iso(parsed.rows[0].calc_time_ms)}")
        parts.append(f"last_calc_time={_iso(parsed.rows[-1].calc_time_ms)}")
    return f"{'; '.join(parts)}; {reason}; {downloaded.transfer_note}"


def ingest_downloaded(
    store: SnapshotStore, downloaded: DownloadedFile, *, adapter_commit: str
) -> tuple[SourceSnapshot, ParsedArchiveFile | None, AcquisitionFailure | None]:
    """Verify, detect and ingest one downloaded file (main thread only: registry writes).

    The bytes are ingested even when the checksum refuses them or the parse fails: failed results
    are preserved [G p.12] and the coverage note says which check failed.
    """
    target = downloaded.target
    parsed: ParsedArchiveFile | None = None
    parse_error: str | None = None
    if downloaded.checksum_verified:
        try:
            member_text = read_single_member_text(
                downloaded.content,
                target.member_name,
                target.label,
                max_bytes=MAX_UNCOMPRESSED_BYTES,
            )
            parsed = parse_archive_text(target.feed, member_text, target.label)
        except ParseError as exc:
            parse_error = str(exc)
    if not downloaded.checksum_verified:
        reason = f"CHECKSUM MISMATCH: {downloaded.error_message}"
    elif parse_error is not None:
        reason = f"PARSE FAILED: {parse_error}; coverage not measured"
    else:
        reason = "checksum .CHECKSUM sha256 verified"
    schema_version = (
        parsed.decision.label
        if parsed is not None
        else f"binance-{target.feed.value.replace('_', '-')}-unparsed-{SCHEMA_LABEL_SUFFIX}"
    )
    snapshot = retry_on_lock(
        partial(
            store.ingest_file,
            PROVIDER,
            downloaded.content,
            url=target.url,
            fetched_at_utc=downloaded.fetched_at_utc,
            schema_version=schema_version,
            license_note=LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=_coverage_note(downloaded, parsed, reason),
            original_filename=target.file_name,
            row_count=None if parsed is None else parsed.decision.row_count,
        )
    )
    failure: AcquisitionFailure | None = None
    if downloaded.error_type is not None:
        failure = AcquisitionFailure(
            target.label,
            downloaded.error_type,
            downloaded.error_message or "",
            snapshot.snapshot_id,
        )
    elif parse_error is not None:
        failure = AcquisitionFailure(target.label, "ParseError", parse_error, snapshot.snapshot_id)
    return snapshot, parsed, failure


def _items_by_url(store: SnapshotStore) -> dict[str, SourceSnapshot]:
    """The newest registered snapshot of this provider per URL (resumability lookup)."""
    by_url: dict[str, SourceSnapshot] = {}
    for snapshot in store.registry.list_snapshots(PROVIDER):
        by_url[snapshot.url] = snapshot
    return by_url


def _resume_item(
    store: SnapshotStore, target: ArchiveTarget, snapshot: SourceSnapshot
) -> AcquiredArchiveFile:
    """Re-measure an existing snapshot from the raw zone (only the download is skipped)."""
    content = store.snapshot_path(snapshot.snapshot_id).read_bytes()
    member_text = read_single_member_text(
        content, target.member_name, target.label, max_bytes=MAX_UNCOMPRESSED_BYTES
    )
    parsed = parse_archive_text(target.feed, member_text, target.label)
    first_open = last_close = None
    if isinstance(parsed, ParsedKlineFile):
        first_open = parsed.rows[0].open_time_ms
        last_close = parsed.rows[-1].close_time_ms
    return AcquiredArchiveFile(
        target=target,
        snapshot=snapshot,
        row_count=parsed.decision.row_count,
        schema_label=parsed.decision.label,
        skipped=True,
        checksum_verified=True,
        first_open_ms=first_open,
        last_close_ms=last_close,
    )


def _skip_check(
    store: SnapshotStore, by_url: Mapping[str, SourceSnapshot], target: ArchiveTarget
) -> SourceSnapshot | None:
    """The existing verified snapshot of ``target``, or ``None`` when it must be downloaded.

    An existing snapshot whose bytes no longer verify is NOT a skip: the file is re-downloaded and
    the broken local evidence surfaces as a failure instead of being silently reused.
    """
    existing = by_url.get(target.url)
    if existing is None:
        return None
    try:
        store.verify_snapshot(existing.snapshot_id)
    except StorageError:
        return None
    return existing


def download_and_ingest(
    store: SnapshotStore,
    clients: Sequence[HttpClient],
    targets: Sequence[ArchiveTarget],
    *,
    adapter_commit: str,
    refresh: bool = False,
    now: Callable[[], datetime] = utc_now,
    policy: ConcurrencyPolicy | None = None,
    progress: Callable[[ProgressReport], None] | None = None,
) -> AcquisitionResult:
    """Download, verify, detect and ingest archive files with bounded concurrency.

    Registry access happens on this (main) thread only; the worker threads do HTTP and CPU work,
    and results are ingested in target order, so the run is reproducible. An already-ingested file
    whose bytes verify is skipped unless ``refresh`` is true. A failure on one file never stops the
    batch.

    Files are processed in windows of ``policy.window``; after each window the pool size steps
    according to :class:`ConcurrencyPolicy` (up while nothing failed, down on a retryable error).

    Args:
        store: The WP1 raw zone and registry.
        clients: One client per worker, each with its own rate limiter; at least one. The pool can
            never exceed ``len(clients)``.
        targets: The files to acquire, in ingestion order.
        adapter_commit: ``git rev-parse HEAD`` (optionally ``-dirty``), recorded on every row.
        refresh: Re-download even when a verified snapshot with the same URL exists.
        now: UTC clock, injectable for tests.
        policy: The concurrency policy; ``None`` means a fixed pool of
            ``min(len(clients), MAX_WORKERS)`` workers.
        progress: Called once per completed window with a :class:`ProgressReport`.

    Raises:
        ValueError: ``clients`` is empty or the policy is impossible for the client count.
    """
    if not clients:
        raise ValueError("at least one HttpClient is required")
    total = len(targets)
    if policy is None:
        fixed = min(len(clients), MAX_WORKERS, max(total, 1))
        resolved = ConcurrencyPolicy(start=fixed, maximum=fixed, minimum=fixed)
    else:
        resolved = policy
        if resolved.start > len(clients):
            raise ValueError(
                f"policy start {resolved.start} exceeds the {len(clients)} supplied client(s)"
            )
    started = now()
    items: list[AcquiredArchiveFile] = []
    failures: list[AcquisitionFailure] = []
    pending: list[ArchiveTarget] = []
    by_url = {} if refresh else _items_by_url(store)
    for target in targets:
        existing = _skip_check(store, by_url, target)
        if existing is None:
            pending.append(target)
            continue
        try:
            items.append(_resume_item(store, target, existing))
        except (ParseError, StorageError, OSError) as exc:
            failures.append(
                AcquisitionFailure(target.label, type(exc).__name__, str(exc), existing.snapshot_id)
            )
    downloaded_bytes = 0
    files_downloaded = 0
    retryable_errors = 0
    other_errors = 0
    transitions: list[tuple[int, int]] = []
    if pending:
        workers = min(resolved.start, len(clients), total)
        window = resolved.window
        for start_index in range(0, total, window):
            chunk = pending[start_index : start_index + window]
            window_retryable = 0
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(download_one, clients[index % workers], target, now)
                    for index, target in enumerate(chunk)
                ]
                for target, future in zip(chunk, futures, strict=True):
                    try:
                        downloaded = future.result()
                    except RetryExhaustedError as exc:
                        window_retryable += 1
                        retryable_errors += 1
                        failures.append(
                            AcquisitionFailure(target.label, type(exc).__name__, str(exc))
                        )
                        continue
                    except (AdapterError, StorageError, OSError) as exc:
                        other_errors += 1
                        failures.append(
                            AcquisitionFailure(target.label, type(exc).__name__, str(exc))
                        )
                        continue
                    downloaded_bytes += len(downloaded.content)
                    files_downloaded += 1
                    try:
                        snapshot, parsed, failure = ingest_downloaded(
                            store, downloaded, adapter_commit=adapter_commit
                        )
                    except (AdapterError, StorageError, OSError) as exc:
                        other_errors += 1
                        failures.append(
                            AcquisitionFailure(target.label, type(exc).__name__, str(exc))
                        )
                        continue
                    if failure is not None or parsed is None:
                        if failure is None:  # pragma: no cover - paranoia, not reachable
                            failure = AcquisitionFailure(
                                target.label, "ParseError", "no parsed result", snapshot.snapshot_id
                            )
                        other_errors += 1
                        failures.append(failure)
                        continue
                    first_open = last_close = None
                    if isinstance(parsed, ParsedKlineFile):
                        first_open = parsed.rows[0].open_time_ms
                        last_close = parsed.rows[-1].close_time_ms
                    items.append(
                        AcquiredArchiveFile(
                            target=target,
                            snapshot=snapshot,
                            row_count=parsed.decision.row_count,
                            schema_label=parsed.decision.label,
                            skipped=False,
                            checksum_verified=True,
                            first_open_ms=first_open,
                            last_close_ms=last_close,
                        )
                    )
            if resolved.adaptive:
                previous = workers
                if window_retryable:
                    workers = max(resolved.minimum, workers - resolved.step)
                else:
                    workers = min(resolved.maximum, len(clients), workers + resolved.step)
                if workers != previous:
                    transitions.append((start_index + len(chunk), workers))
                    _LOG.warning(
                        "concurrency %d -> %d after %d files (%d retryable error(s) in the window)",
                        previous,
                        workers,
                        start_index + len(chunk),
                        window_retryable,
                    )
            if progress is not None:
                elapsed = (now() - started).total_seconds()
                progress(
                    ProgressReport(
                        done=start_index + len(chunk),
                        total=total,
                        workers=workers,
                        files_downloaded=files_downloaded,
                        files_skipped=sum(1 for item in items if item.skipped),
                        bytes_downloaded=downloaded_bytes,
                        elapsed_s=elapsed,
                        retryable_errors=retryable_errors,
                        other_errors=other_errors,
                    )
                )
    seconds = (now() - started).total_seconds()
    return AcquisitionResult(
        items=tuple(items),
        failures=tuple(failures),
        bytes_downloaded=downloaded_bytes,
        files_downloaded=files_downloaded,
        files_skipped=sum(1 for item in items if item.skipped),
        seconds=seconds,
        adapter_commit=adapter_commit,
        final_workers=min(resolved.start, len(clients), total) if not pending else workers,
        retryable_errors=retryable_errors,
        other_errors=other_errors,
        worker_transitions=tuple(transitions),
    )


# ---------------------------------------------------------------------------------------------
# Derived daily bars ([G p.13]; PD2, PD23, D86) and overlap reconciliation (ambiguity 7)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DailyBar:
    """One derived UTC daily bar, aggregated from a complete set of hourly observations."""

    day_open_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    count: int
    hour_count: int
    close_time_ms: int

    @property
    def usable(self) -> bool:
        """PD23: a complete 24/24 hourly set with a positive close."""
        return self.hour_count == 24 and self.close > 0


@dataclass(frozen=True, slots=True)
class DailyBarSet:
    """Derived daily bars plus the days that did not finalize (never zero-filled)."""

    bars: tuple[DailyBar, ...]
    dropped_incomplete_days: tuple[str, ...]


def derive_daily_bars(rows: Sequence[KlineRow], *, interval_ms: int = _HOUR_MS) -> DailyBarSet:
    """Aggregate hourly bars into UTC calendar-day bars; only a complete 24/24 day finalizes.

    The derived bar carries its LAST hourly bar's ``close_time`` (D86), so the previous UTC day
    satisfies ``close_time < 00:00`` at the next daily decision. An incomplete day is dropped and
    named, never zero-filled.

    Raises:
        ValueError: ``interval_ms`` is not one hour (day bars are derived from hour bars only).
    """
    if interval_ms != _HOUR_MS:
        raise ValueError("derive_daily_bars aggregates hourly bars only")
    by_day: dict[int, list[KlineRow]] = {}
    for row in rows:
        by_day.setdefault(row.open_time_ms - (row.open_time_ms % _DAY_MS), []).append(row)
    bars: list[DailyBar] = []
    dropped: list[str] = []
    for day_open in sorted(by_day):
        hours = sorted(by_day[day_open], key=lambda r: r.open_time_ms)
        slots = {row.open_time_ms - day_open for row in hours}
        if len(hours) != 24 or slots != set(range(0, _DAY_MS, _HOUR_MS)):
            dropped.append(_iso(day_open)[:10])
            continue
        bars.append(
            DailyBar(
                day_open_ms=day_open,
                open=hours[0].open,
                high=max(row.high for row in hours),
                low=min(row.low for row in hours),
                close=hours[-1].close,
                volume=math.fsum(row.volume for row in hours),
                quote_volume=math.fsum(row.quote_volume for row in hours),
                count=sum(row.count for row in hours),
                hour_count=len(hours),
                close_time_ms=hours[-1].close_time_ms,
            )
        )
    return DailyBarSet(bars=tuple(bars), dropped_incomplete_days=tuple(dropped))


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """Result of the monthly-vs-daily hourly overlap reconciliation."""

    compared: int
    only_in_monthly_ms: tuple[int, ...]
    only_in_daily_ms: tuple[int, ...]
    max_volume_rel_diff: float


_KLINE_EXACT_FIELDS: Final = ("close_time_ms", "open", "high", "low", "close", "count", "ignore")
_KLINE_VOLUME_FIELDS: Final = (
    "volume",
    "quote_volume",
    "taker_buy_volume",
    "taker_buy_quote_volume",
)


def reconcile_hourly_overlap(
    monthly_rows: Sequence[KlineRow], daily_rows: Sequence[KlineRow], *, label: str = "overlap"
) -> ReconcileReport:
    """Compare the hourly bars present in both the monthly and the daily archive (ambiguity 7).

    Prices, times and counts are compared exactly; summed float volumes with
    ``math.isclose(rel_tol=1e-9)`` (spec section 10.2). Rows present in only one source are
    reported (the daily tree covers recent days only), not treated as errors.

    Raises:
        ParseError: one ``open_time`` carries different values in the two sources.
    """
    monthly_by_open = {row.open_time_ms: row for row in monthly_rows}
    daily_by_open = {row.open_time_ms: row for row in daily_rows}
    compared = 0
    max_rel = 0.0
    for open_ms, monthly in sorted(monthly_by_open.items()):
        daily = daily_by_open.get(open_ms)
        if daily is None:
            continue
        compared += 1
        for field in _KLINE_EXACT_FIELDS:
            left = getattr(monthly, field)
            right = getattr(daily, field)
            if left != right:
                raise ParseError(
                    f"{label}: open_time {open_ms} field {field} differs between the monthly "
                    f"archive ({left!r}) and the daily archive ({right!r})"
                )
        for field in _KLINE_VOLUME_FIELDS:
            left = getattr(monthly, field)
            right = getattr(daily, field)
            if not math.isclose(left, right, rel_tol=_VOLUME_REL_TOL):
                raise ParseError(
                    f"{label}: open_time {open_ms} field {field} differs between the monthly "
                    f"archive ({left!r}) and the daily archive ({right!r})"
                )
            scale = max(abs(left), abs(right))
            if scale:
                max_rel = max(max_rel, abs(left - right) / scale)
    return ReconcileReport(
        compared=compared,
        only_in_monthly_ms=tuple(sorted(set(monthly_by_open) - set(daily_by_open))),
        only_in_daily_ms=tuple(sorted(set(daily_by_open) - set(monthly_by_open))),
        max_volume_rel_diff=max_rel,
    )


def settlement_mark_price(mark_rows: Sequence[KlineRow], settlement_ms: int) -> float:
    """The settlement mark of the FROZEN D86 convention: the close of the bar ending at ``T``.

    D86 reads "the 00:00 funding settlement uses the mark close of the 23:00-24:00 hourly mark
    bar", i.e. the close of the mark bar whose ``close_time`` is ``T`` minus one millisecond.

    This is NOT the value the venue settles on: Binance publishes the settlement mark at the exact
    settlement second, which is the OPEN of the bar that starts at ``T``
    (:func:`settlement_mark_price_venue`). The two differ by roughly 1e-4 of the mark in the
    measured slice; both are pinned by recorded fixtures (``test_settlement_mark_conventions``).
    PB3 owns the choice and the controller owns D86; this function stays as the decision reads.

    Binance does not always settle on the hour: the 2024-01 BTCUSDT archive contains settlements
    at ``...00.001Z`` (for example 1704412800001). For such an instant the literal ``T - 1``
    lookup below finds no bar at all, so this function raises; PB3 must decide how the frozen
    convention reads then.

    Raises:
        KeyError: no mark bar ends exactly one millisecond before the settlement.
    """
    target_close = settlement_ms - 1
    for row in mark_rows:
        if row.close_time_ms == target_close:
            return row.close
    raise KeyError(f"no mark bar with close_time={target_close} for settlement {settlement_ms}")


def settlement_mark_price_venue(mark_rows: Sequence[KlineRow], settlement_ms: int) -> float:
    """The settlement mark the VENUE actually uses: the open of the bar starting at ``T``.

    Verified 2026-10-11 by hand against ``GET /fapi/v1/fundingRate`` for BTCUSDT and ETHUSDT: the
    response's ``markPrice`` at a settlement equals the ``open`` of the ``markPriceKlines`` bar
    whose ``open_time`` is the settlement instant (the last sample inside the preceding hour, which
    is that bar's ``close``, differs). Recorded evidence: the 2024-01-01T00:00Z BTCUSDT settlement
    carries ``markPrice=42313.90000000``, and the 2024-01 mark file's first bar opens at
    ``42313.90000000``, while the 2023-12 bar ending at that instant closes at ``42310.0``.

    The bar starting at ``T`` must already be in hand, i.e. the settlement instant is inside the
    loaded window; otherwise use the published `markPrice` from the REST snapshot.

    Raises:
        KeyError: no mark bar starts exactly at the settlement instant.
    """
    for row in mark_rows:
        if row.open_time_ms == settlement_ms:
            return row.open
    raise KeyError(f"no mark bar starting at {settlement_ms} for the settlement")


# ---------------------------------------------------------------------------------------------
# Manifest and the source-by-instrument matrix
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SymbolCoverage:
    """One row of the source-by-instrument matrix ([G p.13])."""

    feed: Feed
    symbol: str
    kind: str
    files: int
    data_bytes: int
    first_period: str
    last_period: str
    first_open_ms: int | None
    last_close_ms: int | None
    row_count: int
    schema_labels: tuple[str, ...]
    missing_periods: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        """``feed/symbol/kind``: the matrix's unique key."""
        return f"{self.feed.value}/{self.symbol}/{self.kind}"

    def to_dict(self) -> dict[str, object]:
        """JSON-ready row (UTC ISO times, no Python objects)."""
        return {
            "feed": self.feed.value,
            "symbol": self.symbol,
            "kind": self.kind,
            "files": self.files,
            "data_bytes": self.data_bytes,
            "first_period": self.first_period,
            "last_period": self.last_period,
            "first_open_time_utc": None if self.first_open_ms is None else _iso(self.first_open_ms),
            "last_close_time_utc": (
                None if self.last_close_ms is None else _iso(self.last_close_ms)
            ),
            "row_count": self.row_count,
            "schema_labels": list(self.schema_labels),
            "missing_periods": list(self.missing_periods),
        }


_MONTH_LABEL_RE: Final = re.compile(r"^\d{4}-\d{2}$")


def missing_months(periods: Sequence[str]) -> tuple[str, ...]:
    """Months absent between the first and the last present month (an OBSERVED gap).

    The archive is not assumed to advertise every month for every instrument [G p.13]; a hole here
    is a measured gap that PB2 classifies, never a value that is filled in.
    """
    ordered = sorted(p for p in periods if _MONTH_LABEL_RE.match(p))
    if len(ordered) < 2:
        return ()
    year, month = int(ordered[0][:4]), int(ordered[0][5:])
    last_year, last_month = int(ordered[-1][:4]), int(ordered[-1][5:])
    present = set(ordered)
    gaps: list[str] = []
    while (year, month) <= (last_year, last_month):
        label = f"{year:04d}-{month:02d}"
        if label not in present:
            gaps.append(label)
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return tuple(gaps)


def build_matrix(
    items: Sequence[AcquiredArchiveFile], sizes_by_key: Mapping[str, int]
) -> tuple[SymbolCoverage, ...]:
    """The measured source-by-instrument matrix of the acquired files ([G p.13]).

    Rows are keyed by ``(feed, symbol, kind)`` so a monthly history and the daily files of the
    incomplete month never merge into one ambiguous range.
    """
    grouped: dict[tuple[Feed, str, str], list[AcquiredArchiveFile]] = {}
    for item in items:
        key = (item.target.feed, item.target.symbol, item.target.kind.value)
        grouped.setdefault(key, []).append(item)
    rows: list[SymbolCoverage] = []
    for (feed, symbol, kind), entries in sorted(
        grouped.items(), key=lambda kv: (kv[0][0].value, kv[0][1], kv[0][2])
    ):
        ordered = sorted(entries, key=lambda e: e.target.period)
        first_open = next((e.first_open_ms for e in ordered if e.first_open_ms is not None), None)
        last_close = next(
            (e.last_close_ms for e in reversed(ordered) if e.last_close_ms is not None), None
        )
        rows.append(
            SymbolCoverage(
                feed=feed,
                symbol=symbol,
                kind=kind,
                files=len(ordered),
                data_bytes=sum(sizes_by_key.get(e.target.key, 0) for e in ordered),
                first_period=ordered[0].target.period,
                last_period=ordered[-1].target.period,
                first_open_ms=first_open,
                last_close_ms=last_close,
                row_count=sum(e.row_count for e in ordered),
                schema_labels=tuple(sorted({e.schema_label for e in ordered})),
                missing_periods=missing_months([e.target.period for e in ordered]),
            )
        )
    return tuple(rows)


def build_manifest(
    result: AcquisitionResult,
    *,
    measurement: MeasurementReport | None,
    workers: int,
    min_interval_s: float,
    matrix: Sequence[SymbolCoverage],
    generated_at_utc: datetime,
) -> dict[str, object]:
    """The PB1 manifest: deterministic evidence plus the run-specific measurement.

    The ``entries``, ``symbols`` and ``failures`` sections are a pure function of the acquired
    evidence, so two runs over the same registry hash identically (:func:`entries_sha256`). The
    ``measurement`` section carries the measured throughput and byte sizes [G p.32] and is
    deliberately outside that hash.
    """
    entries = [
        {
            "url": item.target.url,
            "feed": item.target.feed.value,
            "symbol": item.target.symbol,
            "period": item.target.period,
            "period_kind": item.target.period_kind,
            "snapshot_id": item.snapshot.snapshot_id,
            "sha256": item.snapshot.sha256,
            "byte_size": item.snapshot.byte_size,
            "row_count": item.snapshot.row_count,
            "row_count_basis": item.snapshot.row_count_basis,
            "schema_version": item.snapshot.schema_version,
            "schema_label": item.schema_label,
            "checksum_verified": item.checksum_verified,
            "first_open_time_utc": None if item.first_open_ms is None else _iso(item.first_open_ms),
            "last_close_time_utc": (
                None if item.last_close_ms is None else _iso(item.last_close_ms)
            ),
        }
        for item in sorted(
            result.items, key=lambda i: (i.target.feed.value, i.target.symbol, i.target.period)
        )
    ]
    failures = [
        {
            "label": failure.label,
            "error_type": failure.error_type,
            "message": failure.message,
            "snapshot_id": failure.snapshot_id,
        }
        for failure in result.failures
    ]
    return {
        "schema": "pb1_archive_manifest_v1",
        "provider": PROVIDER,
        "adapter_commit": result.adapter_commit,
        "generated_at_utc": to_utc_iso_z(generated_at_utc),
        "entries": entries,
        "symbols": [row.to_dict() for row in matrix],
        "failures": failures,
        "measurement": {
            "workers_start": workers,
            "workers_final": result.final_workers,
            "worker_transitions": [list(pair) for pair in result.worker_transitions],
            "retryable_errors": result.retryable_errors,
            "other_errors": result.other_errors,
            "min_interval_s": min_interval_s,
            "files_downloaded": result.files_downloaded,
            "files_skipped": result.files_skipped,
            "bytes_downloaded": result.bytes_downloaded,
            "seconds": round(result.seconds, 6),
            "bytes_per_second": round(result.bytes_per_second, 3),
            "files_per_second": round(
                0.0 if result.seconds <= 0 else result.files_downloaded / result.seconds, 4
            ),
            "measured_data_bytes": None if measurement is None else measurement.data_bytes,
            "measured_checksum_bytes": (
                None if measurement is None else measurement.checksum_bytes
            ),
            "measured_files": None if measurement is None else len(measurement.targets),
            "measured_total_bytes": None if measurement is None else measurement.total_bytes,
            "measured_selections": (
                None
                if measurement is None
                else [[feed.value, symbol] for feed, symbol in measurement.selections]
            ),
            "daily_unsupported": (
                None
                if measurement is None
                else [feed.value for feed in measurement.daily_unsupported]
            ),
            "missing_periods": None if measurement is None else list(measurement.missing_periods),
        },
    }


def _row_int(row: Mapping[str, object], key: str) -> int:
    """One integer field of a JSON matrix row, or a refusal (never a silent zero)."""
    value = row.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ParseError(f"matrix row field {key} is not an integer: {value!r}")
    return value


def _row_str_list(row: Mapping[str, object], key: str) -> list[str]:
    """One list-of-strings field of a JSON matrix row."""
    value = row.get(key, [])
    if not isinstance(value, list):
        raise ParseError(f"matrix row field {key} is not a list: {value!r}")
    return [str(item) for item in value]


def matrix_report_from_dicts(
    rows: Sequence[Mapping[str, object]],
    *,
    adapter_commit: str,
    generated_at_utc: datetime,
    failures: Sequence[Mapping[str, object]] = (),
) -> dict[str, object]:
    """Build the source-by-instrument report from JSON matrix rows (the single builder).

    Reports the coverage a *measured* pass produced, counts and dates only: per feed/symbol/kind
    first and last period, first bar open time and last bar close time, file and byte counts, row
    counts, detected schema labels, the months absent between the first and the last present month,
    and the cross-feed coverage counts PB2's PD26 eligibility condition needs.
    """
    by_feed: dict[str, dict[str, int]] = {}
    symbols_by_feed: dict[str, set[str]] = {}
    for row in rows:
        feed = str(row["feed"])
        symbol = str(row["symbol"])
        entry = by_feed.setdefault(
            feed, {"rows": 0, "files": 0, "data_bytes": 0, "row_count": 0, "symbols": 0}
        )
        entry["rows"] += 1
        entry["files"] += _row_int(row, "files")
        entry["data_bytes"] += _row_int(row, "data_bytes")
        entry["row_count"] += _row_int(row, "row_count")
        symbols_by_feed.setdefault(feed, set()).add(symbol)
    for feed, symbols in symbols_by_feed.items():
        by_feed[feed]["symbols"] = len(symbols)
    klines = symbols_by_feed.get(Feed.UM_KLINES.value, set())
    marks = symbols_by_feed.get(Feed.UM_MARK_PRICE_KLINES.value, set())
    funding = symbols_by_feed.get(Feed.UM_FUNDING_RATE.value, set())
    # Keyed by feed/symbol/kind: a bare symbol would let one feed's row overwrite another's.
    gaps = {
        f"{row.get('feed')}/{row.get('symbol')}/{row.get('kind')}": _row_str_list(
            row, "missing_periods"
        )
        for row in rows
        if row.get("missing_periods")
    }
    return {
        "schema": "pb1_source_by_instrument_v1",
        "provider": PROVIDER,
        "adapter_commit": adapter_commit,
        "generated_at_utc": to_utc_iso_z(generated_at_utc),
        "feeds": by_feed,
        "coverage": {
            "um_klines_symbols": len(klines),
            "um_mark_price_klines_symbols": len(marks),
            "um_funding_rate_symbols": len(funding),
            "klines_without_mark": sorted(klines - marks),
            "mark_without_klines": sorted(marks - klines),
            "klines_without_funding": sorted(klines - funding),
            "funding_without_klines": sorted(funding - klines),
        },
        "instruments": [dict(row) for row in rows],
        "symbols_with_month_gaps": gaps,
        "failures": [dict(failure) for failure in failures],
        "archive_vs_api": (
            "fundingRate: the monthly archive and GET /fapi/v1/fundingRate agreed on every "
            "settlement compared in the BTC/ETH slice (93/93 per symbol, 2026-10-11)"
        ),
        "ambiguities": [
            "D98 (2026-10-11): the venue settles on the mark price at the settlement instant, "
            "read as the OPEN of the markPriceKlines bar whose open_time is floor-to-hour(T); the "
            "frozen D86 bar (close of the bar ending at T) is NOT the venue value.",
            "Some archived funding times are off the hour by a millisecond "
            "(e.g. 1704412800001); the REST markPrice is authoritative for those instants.",
            "The plan's facts table lists eleven names for its twelve-column kline layout; the "
            "detector follows the downloaded bytes (volume is column 6, close_time column 7).",
        ],
    }


def build_matrix_report(
    rows: Sequence[SymbolCoverage],
    *,
    adapter_commit: str,
    generated_at_utc: datetime,
    failures: Sequence[Mapping[str, object]] = (),
) -> dict[str, object]:
    """The source-by-instrument report of one run."""
    return matrix_report_from_dicts(
        [row.to_dict() for row in rows],
        adapter_commit=adapter_commit,
        generated_at_utc=generated_at_utc,
        failures=failures,
    )


def merge_matrix_reports(
    payloads: Sequence[Mapping[str, object]],
    *,
    adapter_commit: str,
    generated_at_utc: datetime,
) -> dict[str, object]:
    """Merge per-run matrix reports into one, refusing contradictory rows for one key."""
    seen: dict[str, Mapping[str, object]] = {}
    for payload in payloads:
        instruments = payload.get("instruments")
        if not isinstance(instruments, list):
            raise ParseError("matrix report without an instruments list")
        for row in instruments:
            if not isinstance(row, dict):
                raise ParseError("matrix report contains a non-object row")
            key = f"{row.get('feed')}/{row.get('symbol')}/{row.get('kind')}"
            if key in seen and seen[key] != row:
                raise ParseError(f"contradictory matrix rows for {key}")
            seen[key] = row
    ordered = sorted(
        seen.values(),
        key=lambda r: (str(r.get("feed")), str(r.get("symbol")), str(r.get("kind"))),
    )
    failures: list[Mapping[str, object]] = []
    for payload in payloads:
        raw = payload.get("failures")
        if isinstance(raw, list):
            failures.extend(item for item in raw if isinstance(item, dict))
    return matrix_report_from_dicts(
        ordered, adapter_commit=adapter_commit, generated_at_utc=generated_at_utc, failures=failures
    )


def entries_sha256(manifest: Mapping[str, object]) -> str:
    """SHA-256 of the deterministic evidence sections: the reproducibility value."""
    payload = {
        "schema": manifest["schema"],
        "provider": manifest["provider"],
        "adapter_commit": manifest["adapter_commit"],
        "entries": manifest["entries"],
        "symbols": manifest["symbols"],
        "failures": manifest["failures"],
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_canonical_json(path: Path, payload: Mapping[str, object]) -> str:
    """Write canonical JSON (sorted keys, 2-space indent, trailing newline); return its sha256."""
    text = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------


def _parse_feeds(values: Sequence[str] | None) -> tuple[Feed, ...]:
    if not values:
        return (Feed.UM_KLINES, Feed.UM_MARK_PRICE_KLINES, Feed.UM_FUNDING_RATE)
    return tuple(Feed(value) for value in values)


def _resolve_symbols(
    client: HttpClient, feeds: Sequence[Feed], symbols: Sequence[str] | None
) -> tuple[str, ...]:
    """The symbol scope: the request's symbols, else everything each feed advertises."""
    if symbols:
        return tuple(symbols)
    found: list[str] = []
    for feed in feeds:
        for symbol in list_symbols(client, feed):
            if symbol not in found:
                found.append(symbol)
    return tuple(found)


VERBOSE_ITEM_LIMIT: Final = 64


def _progress_printer(out: Callable[[str], object], every: int) -> Callable[[ProgressReport], None]:
    """A callback that prints a progress line every ``every`` completed files and at the end."""
    state = {"printed": 0, "started": False}

    def report(progress: ProgressReport) -> None:
        final = progress.done >= progress.total
        if not state["started"]:
            state["printed"] = 0
            state["started"] = True
        if not final and progress.done - state["printed"] < every:
            return
        state["printed"] = progress.done
        remaining = max(progress.total - progress.done, 0)
        rate = progress.files_per_second
        eta = 0.0 if rate <= 0 else remaining / rate
        out(
            f"progress {progress.done}/{progress.total} files "
            f"({progress.files_downloaded} downloaded, {progress.files_skipped} skipped, "
            f"{progress.bytes_downloaded} bytes, {rate:.2f} files/s, "
            f"{progress.bytes_per_second / 1024:.0f} KiB/s, {progress.workers} workers, "
            f"{progress.retryable_errors} retryable / {progress.other_errors} other errors, "
            f"eta {eta / 60:.1f} min)\n"
        )
        # Redirected stdout is block-buffered: a progress line nobody can read is not progress.
        sys.stdout.flush()

    return report


def _row_of(payload: Mapping[str, object], key: str) -> Mapping[str, object]:
    """One nested JSON object of a report, or a refusal."""
    value = payload.get(key)
    if not isinstance(value, dict):
        raise ParseError(f"matrix report field {key} is not an object")
    return value


def _metadata_evidence(registry_path: Path) -> list[dict[str, object]]:
    """The ``current_only`` snapshots the report cites as metadata evidence (exchangeInfo).

    [G p.14] forbids proving the historical universe from today's exchange-info, so the row is
    recorded as current-only evidence with its snapshot id, digest and coverage note.
    """
    evidence: list[dict[str, object]] = []
    with Registry(registry_path) as registry:
        for snapshot in registry.list_snapshots(PROVIDER):
            if CURRENT_ONLY_FLAG not in snapshot.schema_version:
                continue
            evidence.append(
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "sha256": snapshot.sha256,
                    "fetched_at_utc": snapshot.fetched_at,
                    "schema_version": snapshot.schema_version,
                    "coverage": snapshot.coverage,
                }
            )
    return evidence


def _run_matrix(args: argparse.Namespace, commit: str) -> int:
    """Merge the matrix reports named by ``--matrix-input`` into ``--matrix-out``."""
    inputs = list(args.matrix_input or [])
    if not inputs or args.matrix_out is None:
        sys.stderr.write("error: --matrix needs --matrix-input (repeatable) and --matrix-out\n")
        return 2
    out = sys.stdout.write
    payloads: list[Mapping[str, object]] = []
    for path in inputs:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"error: cannot read {path}: {type(exc).__name__}\n")
            return 2
        if not isinstance(payload, dict):
            sys.stderr.write(f"error: {path} is not a JSON object\n")
            return 2
        payloads.append(payload)
    try:
        merged = merge_matrix_reports(payloads, adapter_commit=commit, generated_at_utc=utc_now())
    except ParseError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    merged["metadata_evidence"] = _metadata_evidence(args.registry)
    digest = write_canonical_json(args.matrix_out, merged)
    out(f"matrix_out={args.matrix_out} sha256={digest}\n")
    feeds = _row_of(merged, "feeds")
    for feed in sorted(feeds):
        entry = _row_of(feeds, feed)
        out(
            f"  {feed}: {entry['symbols']} symbols, {entry['files']} files, "
            f"{entry['data_bytes']} bytes, {entry['row_count']} rows\n"
        )
    coverage = _row_of(merged, "coverage")
    out(
        f"  klines={coverage['um_klines_symbols']} mark={coverage['um_mark_price_klines_symbols']} "
        f"funding={coverage['um_funding_rate_symbols']} "
        f"klines_without_mark={len(_row_str_list(coverage, 'klines_without_mark'))} "
        f"mark_without_klines={len(_row_str_list(coverage, 'mark_without_klines'))} "
        f"klines_without_funding={len(_row_str_list(coverage, 'klines_without_funding'))}\n"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m aiquant.adapters.binance_archive``: enumerate, measure and download.

    Exit status: 0 on full success, 1 if any file failed, 2 for a configuration problem
    (User-Agent, adapter commit, arguments). Enumerating and measuring never download a file.
    """
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--enumerate", action="store_true", help="list symbol directories per feed")
    parser.add_argument("--measure", action="store_true", help="byte sizes from the listing only")
    parser.add_argument("--download", action="store_true", help="download, verify and ingest")
    parser.add_argument(
        "--slice",
        action="store_true",
        help="shorthand for --enumerate --measure --download on the selected filters",
    )
    parser.add_argument("--feed", action="append", choices=[f.value for f in Feed], default=None)
    parser.add_argument("--symbol", action="append", default=None)
    parser.add_argument("--month", action="append", default=None, help="YYYY-MM (repeatable)")
    parser.add_argument("--day", action="append", default=None, help="YYYY-MM-DD (repeatable)")
    parser.add_argument("--limit", type=int, default=None, help="cap the number of targets")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="start pool size")
    parser.add_argument(
        "--workers-max",
        type=int,
        default=DEFAULT_WORKERS,
        help=f"pool ceiling; above --workers the pool adapts (hard cap {MAX_WORKERS_CAP})",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=DEFAULT_PROGRESS_EVERY,
        help="print a progress line every N files",
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="merge matrix reports (--matrix-input) into --matrix-out; downloads nothing",
    )
    parser.add_argument("--matrix-input", action="append", default=None, type=Path)
    parser.add_argument("--matrix-out", type=Path, default=None)
    parser.add_argument("--min-interval-s", type=float, default=DEFAULT_MIN_INTERVAL_S)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pb1"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--user-agent", default=None)
    parser.add_argument("--refresh", action="store_true", help="re-download verified snapshots")
    parser.add_argument(
        "--targets",
        type=Path,
        default=None,
        help=(
            "backfill work list (pb1_backfill_targets_v1 JSON, the census's own output): its "
            "targets are unioned with the declared --month/--day selection. With --targets and no "
            "declared month or day the selection contributes nothing, so a backfill never falls "
            "back to re-targeting every monthly file"
        ),
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when adapter/storage/registry code is uncommitted",
    )
    args = parser.parse_args(argv)
    # A redirected stdout is block-buffered; every status line must be readable while the run
    # is in flight (the orchestrator watches this output).
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    if args.workers < 1 or args.workers_max < 1:
        sys.stderr.write("error: --workers and --workers-max must be >= 1\n")
        return 2
    workers = min(args.workers, MAX_WORKERS_CAP)
    workers_max = min(max(args.workers_max, workers), MAX_WORKERS_CAP)
    user_agent: str | None = args.user_agent or os.environ.get("AIQUANT_USER_AGENT")
    if not user_agent and not args.matrix:
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    selected: set[str] = set()
    if args.slice:
        selected = {"enumerate", "measure", "download"}
    elif not args.matrix:
        for name in ("enumerate", "measure", "download"):
            if getattr(args, name):
                selected.add(name)
    if not selected and not args.matrix:
        sys.stderr.write("error: choose at least one of --enumerate/--measure/--download/--slice\n")
        return 2
    try:
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
    except AdapterError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.matrix:
        return _run_matrix(args, commit)
    if user_agent is None:  # pragma: no cover - refused above unless --matrix was given
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    feeds = _parse_feeds(args.feed)
    target_list: tuple[ArchiveTarget, ...] = ()
    if args.targets is not None:
        try:
            target_list = read_work_list(args.targets)
        except ParseError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2
    out = sys.stdout.write
    generated_at = utc_now()
    failed = False
    config = HttpClientConfig(user_agent=user_agent, min_interval_s=args.min_interval_s)
    clients = [HttpClient(config) for _ in range(workers_max)]
    try:
        out(f"adapter_commit={commit}\n")
        with Registry(args.registry) as registry:
            store = SnapshotStore(registry, args.raw_root)
            if "enumerate" in selected:
                for feed in feeds:
                    count = len(list_symbols(clients[0], feed))
                    out(f"enumerate {feed.value}: {count} symbol directories\n")
            measurement: MeasurementReport | None = None
            result: AcquisitionResult | None = None
            if args.targets is not None:
                out(f"backfill work list {args.targets}: {len(target_list)} target(s)\n")
            if "measure" in selected or "download" in selected:
                declared_window = args.month is not None or args.day is not None
                if target_list and not declared_window:
                    out("no --month/--day declared; the selection contributes nothing\n")
                else:
                    symbols = _resolve_symbols(clients[0], feeds, args.symbol)
                    measurement = measure_targets(
                        clients[0], feeds, symbols, months=args.month, days=args.day
                    )
                if measurement is not None and measurement.missing_periods:
                    out(f"missing from the archive listing: {list(measurement.missing_periods)}\n")
                if measurement is not None and measurement.daily_unsupported:
                    names = [feed.value for feed in measurement.daily_unsupported]
                    out(f"no daily archive for {names}; monthly files only for those feeds\n")
                if measurement is not None and "measure" in selected:
                    out(
                        f"measure: {len(measurement.targets)} files, "
                        f"{measurement.data_bytes} data bytes, "
                        f"{measurement.checksum_bytes} checksum bytes\n"
                    )
                if "download" in selected:
                    selected_targets = () if measurement is None else measurement.targets
                    targets = union_targets(selected_targets, target_list)
                    if target_list:
                        out(
                            f"targets: {len(selected_targets)} from the selection, "
                            f"{len(targets) - len(selected_targets)} from the work list "
                            f"({len(target_list) - (len(targets) - len(selected_targets))} already "
                            f"in the selection)\n"
                        )
                    if args.limit is not None:
                        targets = targets[: args.limit]
                    out(
                        f"download: {len(targets)} files, pool {workers}->{workers_max} workers, "
                        f"min_interval {args.min_interval_s} s\n"
                    )
                    result = download_and_ingest(
                        store,
                        clients,
                        targets,
                        adapter_commit=commit,
                        refresh=args.refresh,
                        policy=ConcurrencyPolicy(start=workers, maximum=workers_max),
                        progress=_progress_printer(out, args.progress_every),
                    )
                    if len(result.items) <= VERBOSE_ITEM_LIMIT:
                        for item in result.items:
                            out(
                                f"  {'skip' if item.skipped else 'ok  '} {item.target.label} "
                                f"{item.snapshot.snapshot_id} sha256={item.snapshot.sha256} "
                                f"bytes={item.snapshot.byte_size} rows={item.row_count} "
                                f"schema={item.schema_label}\n"
                            )
                    for failure in result.failures:
                        failed = True
                        sys.stderr.write(
                            f"FAILED {failure.label}: {failure.error_type}: {failure.message}\n"
                        )
                    out(
                        f"download: {result.files_downloaded} downloaded, "
                        f"{result.files_skipped} skipped, {len(result.failures)} failed, "
                        f"{result.bytes_downloaded} bytes in {result.seconds:.3f} s "
                        f"({result.bytes_per_second:.0f} bytes/s, "
                        f"{result.final_workers} workers final, "
                        f"{result.retryable_errors} retryable / "
                        f"{result.other_errors} other errors)\n"
                    )
            if result is not None:
                sizes = {} if measurement is None else dict(measurement.size_by_key)
                # A work-list target is not in the listing's measured sizes; its own snapshot size
                # is the measured value, so a backfilled row is never reported as 0 bytes.
                for item in result.items:
                    sizes.setdefault(item.target.key, item.snapshot.byte_size)
                rows = build_matrix(result.items, sizes)
                manifest = build_manifest(
                    result,
                    measurement=measurement,
                    workers=workers,
                    min_interval_s=args.min_interval_s,
                    matrix=rows,
                    generated_at_utc=generated_at,
                )
                manifest_path = args.report_dir / "archive_manifest.json"
                file_hash = write_canonical_json(manifest_path, manifest)
                out(
                    f"archive_manifest.json sha256={file_hash} "
                    f"entries_sha256={entries_sha256(manifest)}\n"
                )
                matrix_path = args.report_dir / "matrix.json"
                matrix_hash = write_canonical_json(
                    matrix_path,
                    build_matrix_report(
                        rows,
                        adapter_commit=commit,
                        generated_at_utc=generated_at,
                        failures=manifest["failures"],  # type: ignore[arg-type]
                    ),
                )
                out(f"matrix.json sha256={matrix_hash}\n")
    finally:
        for client in clients:
            client.close()
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
