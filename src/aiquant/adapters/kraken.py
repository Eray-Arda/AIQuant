"""Kraken spot fallback client: public OHLC REST and the downloadable OHLCVT history.

Guide basis: [G p.13] ("Kraken supplies downloadable historical spot OHLCVT files; its
documentation says intervals without trades are absent. These can support independent spot trend
checks, but they are not substitutes for perpetual funding, margin or short execution. If perpetual
history is inadequate, complete a clearly labeled spot long/cash study and leave the perpetual
branch unvalidated").

This module is SPOT ONLY. It never claims perpetual funding, margin or short execution, and no
Kraken data is acquired in Phase 0B: the [G p.13] spot branch fires only on the PD29 measurable
trigger, and until then this client exists so the branch is implementable without guessing a URL
later. The exact OHLCVT archive host and file-naming convention are NOT in the verified fact list,
so they are caller-supplied (:func:`build_ohlcvt_url`); no URL is invented here.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final
from urllib.parse import quote, urlencode, urlsplit

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.adapters.provenance import adapter_commit, utc_now
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "KRAKEN_ALLOWED_HOSTS",
    "KRAKEN_API_BASE_URL",
    "KRAKEN_OHLC_PATH",
    "PROVIDER",
    "KrakenOhlc",
    "KrakenOhlcRow",
    "build_ohlcvt_url",
    "fetch_spot_ohlc",
    "ingest_spot_ohlc",
    "main",
    "parse_ohlc_payload",
    "parse_ohlcvt_csv",
]

KRAKEN_API_BASE_URL: Final = "https://api.kraken.com"
KRAKEN_OHLC_PATH: Final = "/0/public/OHLC"
KRAKEN_ALLOWED_HOSTS: Final[tuple[str, ...]] = ("api.kraken.com",)
PROVIDER: Final = "kraken"
SCHEMA_VERSION: Final = "kraken-spot-ohlc-json-v1"
OHLCVT_SCHEMA_VERSION: Final = "kraken-spot-ohlcvt-csv-v1"
LICENSE_NOTE: Final = (
    "Kraken public REST and downloadable historical spot OHLCVT files; public data, no "
    "credentials used; SPOT ONLY, not a substitute for perpetual funding, margin or short "
    "execution ([G p.13]); raw data is never committed."
)
_OHLC_COLUMNS: Final = 8
_OHLCVT_COLUMNS: Final = 8
_MIN_INTERVAL_MIN: Final = 1


@dataclass(frozen=True, slots=True)
class KrakenOhlcRow:
    """One spot OHLC interval: ``time_s`` is the interval start in Unix seconds."""

    time_s: int
    open: float
    high: float
    low: float
    close: float
    vwap: float
    volume: float
    count: int


@dataclass(frozen=True, slots=True)
class KrakenOhlc:
    """One parsed Kraken OHLC response (spot only)."""

    pair: str
    rows: tuple[KrakenOhlcRow, ...]
    last_s: int | None


def _finite(value: object, label: str, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ParseError(f"{label}: field {field} is not a number: {value!r}")
    try:
        number = float(value)
    except ValueError:
        raise ParseError(f"{label}: field {field} is not a number: {value!r}") from None
    if not math.isfinite(number):
        raise ParseError(f"{label}: field {field} is not finite: {value!r}")
    return number


def _row(fields: Sequence[object], label: str) -> KrakenOhlcRow:
    if len(fields) < _OHLC_COLUMNS:
        raise ParseError(f"{label}: expected {_OHLC_COLUMNS} fields, got {len(fields)}")
    time_s = _finite(fields[0], label, "time")
    return KrakenOhlcRow(
        time_s=int(time_s),
        open=_finite(fields[1], label, "open"),
        high=_finite(fields[2], label, "high"),
        low=_finite(fields[3], label, "low"),
        close=_finite(fields[4], label, "close"),
        vwap=_finite(fields[5], label, "vwap"),
        volume=_finite(fields[6], label, "volume"),
        count=int(_finite(fields[7], label, "count")),
    )


def parse_ohlc_payload(body: bytes, label: str = "kraken OHLC") -> KrakenOhlc:
    """Parse one ``/0/public/OHLC`` response body.

    The response shape is ``{"error": [...], "result": {"<PAIR>": [[...]], "last": <int>}}``.

    Raises:
        ParseError: not JSON, a non-empty Kraken ``error`` array (its own strings are carried),
            a missing result, or a malformed row.
    """
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ParseError(f"{label}: response is not JSON") from None
    if not isinstance(payload, dict):
        raise ParseError(f"{label}: expected a JSON object, got {type(payload).__name__}")
    errors = payload.get("error")
    if isinstance(errors, list) and errors:
        raise ParseError(f"{label}: venue error(s) {[str(e) for e in errors]}")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise ParseError(f"{label}: missing the result object")
    series = {
        key: value for key, value in result.items() if key != "last" and isinstance(value, list)
    }
    if len(series) != 1:
        raise ParseError(f"{label}: expected one pair series, found {sorted(series)}")
    pair, raw_rows = next(iter(series.items()))
    rows: list[KrakenOhlcRow] = []
    for index, raw in enumerate(raw_rows):
        if not isinstance(raw, list):
            raise ParseError(f"{label} {pair} row {index}: expected a JSON array")
        rows.append(_row(raw, f"{label} {pair} row {index}"))
    last_raw = result.get("last")
    last = int(last_raw) if isinstance(last_raw, int) and not isinstance(last_raw, bool) else None
    return KrakenOhlc(pair=pair, rows=tuple(rows), last_s=last)


def fetch_spot_ohlc(
    client: HttpClient,
    pair: str,
    *,
    interval_min: int = 60,
    since_s: int | None = None,
) -> KrakenOhlc:
    """Fetch spot OHLC for one pair from the public Kraken REST endpoint.

    Args:
        client: The shared HTTP client (rate limiting and retries are its job).
        pair: Kraken pair name, e.g. ``XBTUSD``.
        interval_min: Candle interval in minutes (Kraken's own allowed set).
        since_s: Optional ``since`` bound in Unix seconds.

    Raises:
        ValueError: ``interval_min`` is not positive.
        ParseError: the response is unreadable or carries a venue error.
    """
    if interval_min < _MIN_INTERVAL_MIN:
        raise ValueError(f"interval_min must be >= {_MIN_INTERVAL_MIN}")
    params: dict[str, str] = {"pair": pair, "interval": str(interval_min)}
    if since_s is not None:
        params["since"] = str(since_s)
    url = f"{KRAKEN_API_BASE_URL}{KRAKEN_OHLC_PATH}?{urlencode(params)}"
    response = client.get(url, allowed_hosts=KRAKEN_ALLOWED_HOSTS)
    return parse_ohlc_payload(response.content, label=f"kraken OHLC {pair}")


def parse_ohlcvt_csv(text: str, label: str = "kraken OHLCVT") -> tuple[KrakenOhlcRow, ...]:
    """Parse a downloadable Kraken OHLCVT CSV body (headerless, documented column order).

    Columns are ``time,open,high,low,close,vwap,volume,count`` with ``time`` in Unix seconds; per
    [G p.13] the interval documentation states that intervals without trades are absent, so the
    series has genuine holes and they are reported by the caller, never filled here.

    Raises:
        ParseError: a header line, a wrong column count, a non-numeric cell, non-increasing times,
            or an empty body.
    """
    lines = [line for line in text.split("\n") if line.strip() != ""]
    if not lines:
        raise ParseError(f"{label}: empty body")
    rows: list[KrakenOhlcRow] = []
    previous: int | None = None
    for index, line in enumerate(lines):
        fields = [field.strip() for field in line.split(",")]
        if not fields[0].lstrip("-").isdigit():
            raise ParseError(f"{label} row {index}: expected a numeric time, got {fields[0]!r}")
        row = _row(fields, f"{label} row {index}")
        if previous is not None and row.time_s <= previous:
            raise ParseError(f"{label} row {index}: time {row.time_s} is not after {previous}")
        previous = row.time_s
        rows.append(row)
    return tuple(rows)


def build_ohlcvt_url(base_url: str, path: str) -> str:
    """Join a caller-supplied OHLCVT base URL and relative path, validating both.

    The archive host and naming convention are not in the verified facts, so they are never
    guessed: the caller passes them and this function refuses anything unsafe.

    Raises:
        ValueError: the base is not https without user-info/query/fragment, or the path is
            absolute, traversing, or contains a scheme.
    """
    parts = urlsplit(base_url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("the OHLCVT base URL must be an absolute https URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("the OHLCVT base URL must not carry user-info")
    if parts.query or parts.fragment:
        raise ValueError("the OHLCVT base URL must not carry a query or fragment")
    if not path or path.startswith("/") or ".." in path.split("/") or ":" in path:
        raise ValueError(f"unsafe OHLCVT path {path!r}")
    quoted = "/".join(quote(segment, safe="-._") for segment in path.split("/"))
    return f"{base_url.rstrip('/')}/{quoted}"


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m aiquant.adapters.kraken``: the [G p.13] SPOT fallback client.

    The fallback fires only on the PD29 measurable trigger; this CLI never pretends the result is
    a perpetual series. Exit status: 0 on success, 1 on a request/parse failure, 2 for a
    configuration problem.
    """
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--ohlc", default=None, help="spot pair, e.g. XBTUSD (required)")
    parser.add_argument("--interval-min", type=int, default=60)
    parser.add_argument("--since", type=int, default=None, help="Unix seconds")
    parser.add_argument("--min-interval-s", type=float, default=1.0)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--user-agent", default=None)
    parser.add_argument("--ingest", action="store_true", help="store the raw JSON as a snapshot")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    if not args.ohlc:
        sys.stderr.write("error: --ohlc PAIR is required\n")
        return 2
    user_agent: str | None = args.user_agent or os.environ.get("AIQUANT_USER_AGENT")
    if not user_agent:
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    try:
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
    except AdapterError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    out = sys.stdout.write
    config = HttpClientConfig(user_agent=user_agent, min_interval_s=args.min_interval_s)
    try:
        with Registry(args.registry) as registry, HttpClient(config) as client:
            params: dict[str, str] = {"pair": args.ohlc, "interval": str(args.interval_min)}
            if args.since is not None:
                params["since"] = str(args.since)
            url = f"{KRAKEN_API_BASE_URL}{KRAKEN_OHLC_PATH}?{urlencode(params)}"
            response = client.get(url, allowed_hosts=KRAKEN_ALLOWED_HOSTS)
            ohlc = parse_ohlc_payload(response.content, label=f"kraken OHLC {args.ohlc}")
            out(f"kraken spot {ohlc.pair}: {len(ohlc.rows)} candles, last={ohlc.last_s}\n")
            if args.ingest:
                store = SnapshotStore(registry, args.raw_root)
                snapshot = ingest_spot_ohlc(
                    store, response.content, url=url, adapter_commit=commit, now=utc_now
                )
                out(f"  {snapshot.snapshot_id} sha256={snapshot.sha256}\n")
    except (AdapterError, OSError) as exc:
        sys.stderr.write(f"FAILED: {type(exc).__name__}: {exc}\n")
        return 1
    return 0


def ingest_spot_ohlc(
    store: SnapshotStore,
    body: bytes,
    *,
    url: str,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
    coverage_note: str = "not applicable: spot fallback probe",
) -> SourceSnapshot:
    """Store one raw Kraken spot OHLC response as an immutable snapshot."""
    return store.ingest_file(
        PROVIDER,
        body,
        url=url,
        fetched_at_utc=now(),
        schema_version=SCHEMA_VERSION,
        license_note=LICENSE_NOTE,
        adapter_commit=adapter_commit,
        coverage_note=coverage_note,
        original_filename="kraken_spot_ohlc.json",
        row_count=None,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
