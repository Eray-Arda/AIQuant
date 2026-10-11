"""Binance REST client: funding gap-fill and the one-shot ``exchangeInfo`` snapshots.

Two venues' ``exchangeInfo`` snapshots: the USD-M futures endpoint (``fapi.binance.com``; the
perpetual lot steps and minimum notional) and the SPOT endpoint (``api.binance.com``; the [G p.16]
carry legs' spot lot step and minimum notional, which the USD-M payload does not carry). Both are
flagged ``current_only``: today's response documents the CURRENT specifications and cannot prove
the past universe.

Guide basis: [G p.13] ("Use REST for supported gaps or recent records with explicit pagination,
retry/backoff and rate limits. Record query bounds and last returned timestamp; deduplicate at the
event key. Binance's documented open-interest statistics endpoint exposes only the latest month, so
do not make long historical open interest a required feature... Funding records and funding-interval
information have distinct endpoints"; "A downloaded finalized funding rate is an outcome for
settlement accounting. It is not automatically the forecast available to a trader before that
settlement"), [G p.14] ("Today's exchange-info response is useful for current specifications but
cannot prove the past universe"), [G p.7] (``source_snapshot`` payload).

Design: ``specs/pb1_design.md`` section 5.4. The archived fundingRate CSV carries
``funding_interval_hours`` per settlement and this endpoint does not return it (the two are distinct
endpoints); nothing here fabricates an interval. No key is read: every endpoint used is public.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Final
from urllib.parse import urlencode

from aiquant.adapters.binance_archive import LICENSE_NOTE, retry_on_lock
from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.adapters.provenance import adapter_commit, utc_now
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import to_utc_iso_z

__all__ = [
    "CURRENT_ONLY_SCHEMA_VERSION",
    "DEFAULT_MIN_INTERVAL_S",
    "DEFAULT_PAGE_SIZE",
    "EXCHANGE_INFO_URL",
    "FAPI_ALLOWED_HOSTS",
    "FAPI_BASE_URL",
    "MAX_PAGES",
    "PROVIDER",
    "SPOT_ALLOWED_HOSTS",
    "SPOT_BASE_URL",
    "SPOT_CURRENT_ONLY_SCHEMA_VERSION",
    "SPOT_EXCHANGE_INFO_URL",
    "ExchangeInfoSnapshot",
    "FundingGapFill",
    "FundingRateEvent",
    "SpotExchangeInfoSnapshot",
    "exchange_info_snapshot",
    "funding_rate_gapfill",
    "funding_rate_url",
    "main",
    "parse_funding_payload",
    "parse_utc_ms",
    "spot_exchange_info_snapshot",
]

FAPI_BASE_URL: Final = "https://fapi.binance.com"
FAPI_ALLOWED_HOSTS: Final[tuple[str, ...]] = ("fapi.binance.com",)
PROVIDER: Final = "binance"
EXCHANGE_INFO_URL: Final = f"{FAPI_BASE_URL}/fapi/v1/exchangeInfo"
# The SPOT endpoint is a different host and path from the USD-M one; its payload's rows carry no
# ``contractType``, so the two are never interchangeable (PB5's carry legs read the spot rows only).
SPOT_BASE_URL: Final = "https://api.binance.com"
SPOT_ALLOWED_HOSTS: Final[tuple[str, ...]] = ("api.binance.com",)
SPOT_EXCHANGE_INFO_URL: Final = f"{SPOT_BASE_URL}/api/v3/exchangeInfo"
# The endpoint rejects limit > 1000 ("illegal params", verified 2026-10-11), so 1000 is its
# maximum page size; the adapter never asks for more.
DEFAULT_PAGE_SIZE: Final = 1000
# Conservative: two requests per second, far below the venue's own published REQUEST_WEIGHT budget
# (2400 per minute), which the exchangeInfo snapshot stores as evidence. Engineering default (D24).
DEFAULT_MIN_INTERVAL_S: Final = 0.5
MAX_PAGES: Final = 2000
FUNDING_SCHEMA_VERSION: Final = "binance-um-fundingrate-json-v1"
CURRENT_ONLY_FLAG: Final = "current_only"
CURRENT_ONLY_SCHEMA_VERSION: Final = f"binance-um-exchangeinfo-json-{CURRENT_ONLY_FLAG}-v1"
SPOT_CURRENT_ONLY_SCHEMA_VERSION: Final = f"binance-spot-exchangeinfo-json-{CURRENT_ONLY_FLAG}-v1"

_MS_DIGITS: Final = 13
_SAFE_NAME: Final = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class FundingRateEvent:
    """One realized funding settlement returned by ``GET /fapi/v1/fundingRate``.

    ``funding_rate_decimal`` is a decimal fraction (``0.00037409`` is 0.037409 percent per
    interval): the venue publishes it in decimal form, so this adapter applies NO conversion and
    there is no double scaling. The rate is a settlement OUTCOME, never a forecast [G p.13].
    """

    symbol: str
    funding_time_ms: int
    funding_rate_decimal: float
    mark_price: float | None
    rate_type: str | None


@dataclass(frozen=True, slots=True)
class FundingGapFill:
    """Result of one paginated funding gap-fill, with its query bounds recorded."""

    symbol: str
    start_ms: int
    end_ms: int
    page_size: int
    pages: int
    events: tuple[FundingRateEvent, ...]
    duplicates_dropped: int
    last_returned_funding_time_ms: int | None
    snapshots: tuple[SourceSnapshot, ...]


@dataclass(frozen=True, slots=True)
class ExchangeInfoSnapshot:
    """The one-shot ``exchangeInfo`` snapshot: current specifications only."""

    snapshot: SourceSnapshot
    symbol_count: int
    perpetual_count: int
    server_time_ms: int | None


@dataclass(frozen=True, slots=True)
class SpotExchangeInfoSnapshot:
    """The one-shot SPOT ``exchangeInfo`` snapshot: current specifications only."""

    snapshot: SourceSnapshot
    symbol_count: int
    spot_count: int
    server_time_ms: int | None


def _int_field(value: object, label: str, field: str) -> int:
    if isinstance(value, bool):
        raise ParseError(f"{label}: field {field} must not be a boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.lstrip("-").isdigit():
        return int(value)
    raise ParseError(f"{label}: field {field} is not an integer: {value!r}")


def _float_field(value: object, label: str, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ParseError(f"{label}: field {field} is not a number: {value!r}")
    try:
        number = float(value)
    except ValueError:
        raise ParseError(f"{label}: field {field} is not a number: {value!r}") from None
    if not math.isfinite(number):
        raise ParseError(f"{label}: field {field} is not finite: {value!r}")
    return number


def parse_funding_payload(body: bytes, label: str) -> tuple[FundingRateEvent, ...]:
    """Parse one ``/fapi/v1/fundingRate`` page into typed events.

    Raises:
        ParseError: the body is not JSON, is an error envelope rather than a list, or a record is
            missing ``symbol``/``fundingTime``/``fundingRate``, or ``fundingTime`` is not a
            millisecond timestamp.
    """
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ParseError(f"{label}: response is not JSON") from None
    if isinstance(payload, dict):
        raise ParseError(f"{label}: error envelope from the venue: {sorted(payload)[:6]}")
    if not isinstance(payload, list):
        raise ParseError(f"{label}: expected a JSON list, got {type(payload).__name__}")
    events: list[FundingRateEvent] = []
    for index, record in enumerate(payload):
        where = f"{label} record {index}"
        if not isinstance(record, dict):
            raise ParseError(f"{where}: expected a JSON object")
        symbol = record.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            raise ParseError(f"{where}: missing symbol")
        funding_time = _int_field(record.get("fundingTime"), where, "fundingTime")
        digits = len(str(funding_time))
        if digits != _MS_DIGITS:
            raise ParseError(
                f"{where}: fundingTime {funding_time} has {digits} digits; expected {_MS_DIGITS} "
                "(milliseconds)"
            )
        rate = _float_field(record.get("fundingRate"), where, "fundingRate")
        mark_raw = record.get("markPrice")
        mark = None if mark_raw is None else _float_field(mark_raw, where, "markPrice")
        rate_type = record.get("rateType")
        if rate_type is not None and not isinstance(rate_type, str):
            raise ParseError(f"{where}: rateType is not a string")
        events.append(
            FundingRateEvent(
                symbol=symbol,
                funding_time_ms=funding_time,
                funding_rate_decimal=rate,
                mark_price=mark,
                rate_type=rate_type,
            )
        )
    return tuple(events)


def funding_rate_url(symbol: str, *, start_ms: int, end_ms: int, limit: int) -> str:
    """Explicit query bounds: the URL always carries symbol, startTime, endTime and limit."""
    if limit < 1 or limit > DEFAULT_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {DEFAULT_PAGE_SIZE}")
    params = {
        "symbol": symbol,
        "startTime": str(start_ms),
        "endTime": str(end_ms),
        "limit": str(limit),
    }
    return f"{FAPI_BASE_URL}/fapi/v1/fundingRate?{urlencode(params)}"


def _page_filename(symbol: str, start_ms: int, end_ms: int, page_index: int) -> str:
    return f"fundingRate_{_SAFE_NAME.sub('_', symbol)}_{start_ms}_{end_ms}_p{page_index}.json"


def funding_rate_gapfill(
    store: SnapshotStore,
    client: HttpClient,
    symbol: str,
    *,
    start_ms: int,
    end_ms: int,
    adapter_commit: str,
    page_size: int = DEFAULT_PAGE_SIZE,
    now: Callable[[], datetime] = utc_now,
) -> FundingGapFill:
    """Page ``/fapi/v1/fundingRate`` over ``[start_ms, end_ms]`` and ingest every raw page.

    Events are deduplicated at the event key ``(symbol, fundingTime)``; the cursor advances to the
    last returned timestamp plus one millisecond, so an overlapping page cannot duplicate an event.
    Each page's raw body is ingested unchanged as its own snapshot (the evidence of exactly what
    the venue returned), and the query bounds and last returned timestamp are recorded.

    Retries, backoff and rate limiting come from ``HttpClient`` (429/5xx/transport only).

    Raises:
        ValueError: ``start_ms`` is not before ``end_ms``, or ``page_size`` is out of range.
        ParseError: a page is unreadable, does not advance the cursor, mixes symbols, or the
            pagination guard trips.
    """
    if start_ms >= end_ms:
        raise ValueError(f"start_ms {start_ms} must be before end_ms {end_ms}")
    if page_size < 1 or page_size > DEFAULT_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {DEFAULT_PAGE_SIZE}")
    seen: dict[tuple[str, int], FundingRateEvent] = {}
    duplicates = 0
    snapshots: list[SourceSnapshot] = []
    cursor = start_ms
    pages = 0
    last_returned: int | None = None
    while True:
        if pages >= MAX_PAGES:
            raise ParseError(f"{symbol}: funding pagination exceeded {MAX_PAGES} pages")
        url = funding_rate_url(symbol, start_ms=cursor, end_ms=end_ms, limit=page_size)
        response = client.get(url, allowed_hosts=FAPI_ALLOWED_HOSTS)
        fetched_at = now()
        label = f"fundingRate {symbol} page {pages + 1}"
        page_events = parse_funding_payload(response.content, label)
        first = page_events[0].funding_time_ms if page_events else None
        last = page_events[-1].funding_time_ms if page_events else None
        coverage = (
            f"measured after parse: {len(page_events)} funding events; "
            f"query symbol={symbol} startTime={cursor} endTime={end_ms} limit={page_size}; "
            f"first_funding_time_ms={first}; last_funding_time_ms={last}; "
            f"funding_interval_hours is not returned by this endpoint (distinct endpoints "
            f"[G p.13]); {response.transfer_note()}"
        )
        snapshots.append(
            retry_on_lock(
                partial(
                    store.ingest_file,
                    PROVIDER,
                    response.content,
                    url=url,
                    fetched_at_utc=fetched_at,
                    schema_version=FUNDING_SCHEMA_VERSION,
                    license_note=LICENSE_NOTE,
                    adapter_commit=adapter_commit,
                    coverage_note=coverage,
                    original_filename=_page_filename(symbol, cursor, end_ms, pages + 1),
                    row_count=len(page_events),
                )
            )
        )
        pages += 1
        for event in page_events:
            if event.symbol != symbol:
                raise ParseError(f"{label}: returned symbol {event.symbol!r}, expected {symbol!r}")
            key = (event.symbol, event.funding_time_ms)
            if key in seen:
                duplicates += 1
                continue
            seen[key] = event
        if not page_events:
            break
        if last is None:  # pragma: no cover - guarded by the empty-page check above
            break
        last_returned = last if last_returned is None else max(last_returned, last)
        if last < cursor:
            raise ParseError(
                f"{label}: last fundingTime {last} did not advance the cursor {cursor}; "
                "refusing to loop"
            )
        cursor = last + 1
        if len(page_events) < page_size or last >= end_ms:
            break
    events = tuple(sorted(seen.values(), key=lambda e: e.funding_time_ms))
    return FundingGapFill(
        symbol=symbol,
        start_ms=start_ms,
        end_ms=end_ms,
        page_size=page_size,
        pages=pages,
        events=events,
        duplicates_dropped=duplicates,
        last_returned_funding_time_ms=last_returned,
        snapshots=tuple(snapshots),
    )


def exchange_info_snapshot(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> ExchangeInfoSnapshot:
    """Take the one-shot ``exchangeInfo`` snapshot, flagged ``current_only``.

    The response describes the CURRENT contract specifications and universe; [G p.14] forbids
    using it to prove the historical universe, and the flag is carried in both the
    ``schema_version`` and the coverage note.

    Raises:
        ParseError: the body is not the expected JSON object, or has no ``symbols`` array.
    """
    response = client.get(EXCHANGE_INFO_URL, allowed_hosts=FAPI_ALLOWED_HOSTS)
    fetched_at = now()
    try:
        payload = json.loads(response.content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ParseError("exchangeInfo: response is not JSON") from None
    if not isinstance(payload, dict):
        raise ParseError(f"exchangeInfo: expected a JSON object, got {type(payload).__name__}")
    symbols = payload.get("symbols")
    if not isinstance(symbols, list):
        raise ParseError("exchangeInfo: missing the symbols array")
    perpetuals = [
        item
        for item in symbols
        if isinstance(item, dict) and item.get("contractType") == "PERPETUAL"
    ]
    server_time_raw = payload.get("serverTime")
    server_time = None
    if isinstance(server_time_raw, int) and not isinstance(server_time_raw, bool):
        server_time = server_time_raw
    if server_time is None:
        server_time_text = "none"
    else:
        moment = datetime.fromtimestamp(server_time / 1000.0, tz=UTC)
        server_time_text = to_utc_iso_z(moment)
    rate_limits = payload.get("rateLimits")
    limits_text = json.dumps(rate_limits, sort_keys=True) if rate_limits else "none"
    coverage = (
        f"{CURRENT_ONLY_FLAG}: today's exchange-info response documents the CURRENT specifications "
        f"and universe only and cannot prove the historical universe [G p.14]; symbols="
        f"{len(symbols)}; per_contracts={len(perpetuals)}; serverTime={server_time_text}; "
        f"venue_rate_limits={limits_text}; {response.transfer_note()}"
    )
    snapshot = retry_on_lock(
        partial(
            store.ingest_file,
            PROVIDER,
            response.content,
            url=EXCHANGE_INFO_URL,
            fetched_at_utc=fetched_at,
            schema_version=CURRENT_ONLY_SCHEMA_VERSION,
            license_note=LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=coverage,
            original_filename="exchangeInfo.json",
            row_count=len(symbols),
        )
    )
    return ExchangeInfoSnapshot(
        snapshot=snapshot,
        symbol_count=len(symbols),
        perpetual_count=len(perpetuals),
        server_time_ms=server_time,
    )


def spot_exchange_info_snapshot(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> SpotExchangeInfoSnapshot:
    """Take the one-shot SPOT ``exchangeInfo`` snapshot, flagged ``current_only``.

    The spot payload is the venue's own spot universe ([G p.16]'s carry legs: a matched
    long-spot/short-perp pair needs the spot instrument's own lot step and minimum notional) and it
    is a different endpoint and shape from the USD-M one: a spot row carries no ``contractType``
    (or the explicit ``SPOT``). A USD-M payload - every row typed ``PERPETUAL``/``CURRENT_QUARTER``
    and so on - therefore declares no spot row at all and is **refused here** rather than ingested
    as spot metadata; the carry legs' venue numbers are never substituted ([G p.13]).

    Raises:
        ParseError: the body is not the expected JSON object, has no ``symbols`` array, or declares
            no spot row.
    """
    response = client.get(SPOT_EXCHANGE_INFO_URL, allowed_hosts=SPOT_ALLOWED_HOSTS)
    fetched_at = now()
    try:
        payload = json.loads(response.content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ParseError("spot exchangeInfo: response is not JSON") from None
    if not isinstance(payload, dict):
        raise ParseError(f"spot exchangeInfo: expected a JSON object, got {type(payload).__name__}")
    symbols = payload.get("symbols")
    if not isinstance(symbols, list):
        raise ParseError("spot exchangeInfo: missing the symbols array")
    spot = [
        item
        for item in symbols
        if isinstance(item, dict) and item.get("contractType") in (None, "SPOT")
    ]
    if not spot:
        raise ParseError(
            "spot exchangeInfo: the payload declares no spot row (every row carries a USD-M "
            "contractType); a USD-M payload is never ingested as the spot snapshot and the carry "
            "legs' spot metadata is never substituted"
        )
    server_time_raw = payload.get("serverTime")
    server_time = None
    if isinstance(server_time_raw, int) and not isinstance(server_time_raw, bool):
        server_time = server_time_raw
    if server_time is None:
        server_time_text = "none"
    else:
        moment = datetime.fromtimestamp(server_time / 1000.0, tz=UTC)
        server_time_text = to_utc_iso_z(moment)
    rate_limits = payload.get("rateLimits")
    limits_text = json.dumps(rate_limits, sort_keys=True) if rate_limits else "none"
    coverage = (
        f"{CURRENT_ONLY_FLAG}: today's spot exchange-info response documents the CURRENT "
        f"specifications and universe only and cannot prove the historical universe [G p.14]; "
        f"symbols={len(symbols)}; spot_symbols={len(spot)}; serverTime={server_time_text}; "
        f"venue_rate_limits={limits_text}; {response.transfer_note()}"
    )
    snapshot = retry_on_lock(
        partial(
            store.ingest_file,
            PROVIDER,
            response.content,
            url=SPOT_EXCHANGE_INFO_URL,
            fetched_at_utc=fetched_at,
            schema_version=SPOT_CURRENT_ONLY_SCHEMA_VERSION,
            license_note=LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=coverage,
            original_filename="spotExchangeInfo.json",
            row_count=len(symbols),
        )
    )
    return SpotExchangeInfoSnapshot(
        snapshot=snapshot,
        symbol_count=len(symbols),
        spot_count=len(spot),
        server_time_ms=server_time,
    )


def parse_utc_ms(text: str) -> int:
    """Parse an ISO-8601 UTC instant (``2024-01-01T00:00:00Z``) into epoch milliseconds.

    Raises:
        ValueError: the text is not an ISO-8601 instant with a UTC offset, or carries a
            sub-millisecond fraction.
    """
    normalised = text[:-1] + "+00:00" if text.endswith("Z") else text
    moment = datetime.fromisoformat(normalised)
    if moment.tzinfo is None:
        raise ValueError(f"{text!r} has no UTC offset; supply an explicit Z or offset")
    offset = moment.utcoffset()
    if offset is None or offset.total_seconds() != 0:
        raise ValueError(f"{text!r} is not UTC; supply an explicit Z or +00:00")
    micros = moment.microsecond
    if micros % 1000 != 0:
        raise ValueError(f"{text!r} has a sub-millisecond fraction; milliseconds are the unit")
    return int(moment.timestamp() * 1000)


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m aiquant.adapters.binance_rest``: the exchangeInfo snapshots and the funding
    gap-fill.

    Exit status: 0 on success, 1 on a request or parse failure, 2 for a configuration problem
    (User-Agent, adapter commit, arguments).
    """
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--exchange-info", action="store_true", help="snapshot exchangeInfo once")
    parser.add_argument(
        "--spot-exchange-info",
        action="store_true",
        help="snapshot the SPOT exchangeInfo once (the carry legs' spot metadata)",
    )
    parser.add_argument("--funding", action="store_true", help="gap-fill the fundingRate endpoint")
    parser.add_argument("--symbol", default=None, help="contract symbol, e.g. BTCUSDT")
    parser.add_argument("--start", default=None, help="ISO-8601 UTC instant (inclusive)")
    parser.add_argument("--end", default=None, help="ISO-8601 UTC instant (inclusive)")
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    parser.add_argument("--min-interval-s", type=float, default=DEFAULT_MIN_INTERVAL_S)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--user-agent", default=None)
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when adapter/storage/registry code is uncommitted",
    )
    args = parser.parse_args(argv)
    if not args.exchange_info and not args.spot_exchange_info and not args.funding:
        sys.stderr.write("error: choose --exchange-info, --spot-exchange-info and/or --funding\n")
        return 2
    if args.funding and not (args.symbol and args.start and args.end):
        sys.stderr.write("error: --funding needs --symbol, --start and --end\n")
        return 2
    user_agent: str | None = args.user_agent or os.environ.get("AIQUANT_USER_AGENT")
    if not user_agent:
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    try:
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
        start_ms = None if args.start is None else parse_utc_ms(args.start)
        end_ms = None if args.end is None else parse_utc_ms(args.end)
    except (AdapterError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    out = sys.stdout.write
    config = HttpClientConfig(user_agent=user_agent, min_interval_s=args.min_interval_s)
    try:
        with Registry(args.registry) as registry, HttpClient(config) as client:
            store = SnapshotStore(registry, args.raw_root)
            out(f"adapter_commit={commit}\n")
            if args.exchange_info:
                info = exchange_info_snapshot(store, client, adapter_commit=commit)
                out(
                    f"exchangeInfo {info.snapshot.snapshot_id} sha256={info.snapshot.sha256} "
                    f"bytes={info.snapshot.byte_size} symbols={info.symbol_count} "
                    f"perpetuals={info.perpetual_count} current_only={CURRENT_ONLY_FLAG}\n"
                )
            if args.spot_exchange_info:
                spot_info = spot_exchange_info_snapshot(store, client, adapter_commit=commit)
                out(
                    f"spot exchangeInfo {spot_info.snapshot.snapshot_id} "
                    f"sha256={spot_info.snapshot.sha256} bytes={spot_info.snapshot.byte_size} "
                    f"symbols={spot_info.symbol_count} spot_symbols={spot_info.spot_count} "
                    f"current_only={CURRENT_ONLY_FLAG}\n"
                )
            if args.funding:
                if args.symbol is None or start_ms is None or end_ms is None:  # pragma: no cover
                    sys.stderr.write("error: --funding needs --symbol, --start and --end\n")
                    return 2
                fill = funding_rate_gapfill(
                    store,
                    client,
                    args.symbol,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    adapter_commit=commit,
                    page_size=args.page_size,
                )
                out(
                    f"fundingRate {fill.symbol}: {len(fill.events)} events over {fill.pages} "
                    f"page(s), duplicates dropped={fill.duplicates_dropped}, "
                    f"last_returned_funding_time_ms={fill.last_returned_funding_time_ms}, "
                    f"query=[{fill.start_ms}, {fill.end_ms}]\n"
                )
                for event in fill.events:
                    out(
                        f"  {event.funding_time_ms} rate={event.funding_rate_decimal!r} "
                        f"mark={event.mark_price!r} type={event.rate_type!r}\n"
                    )
    except (AdapterError, OSError) as exc:
        sys.stderr.write(f"FAILED: {type(exc).__name__}: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
