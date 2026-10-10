"""Deterministic builders for the PB1 (Binance archive) adapter tests.

Two kinds of fixture live here:

* ``recorded/`` holds tiny REAL samples (a header line and one or two data rows) taken from the
  live archive and the public REST API on 2026-10-11, with the exact source URL in ``README.md``.
  They pin the verified facts (header presence per file, column count, timestamp unit) against the
  bytes the vendor actually serves, instead of against a recollection of them.
* the functions below build invented, deterministic payloads for the rejection paths (wrong column
  count, ambiguous units, checksum mismatch, zip bombs, pagination) and for the aggregation
  helpers. Their numbers are fictional and their ZIPs are byte-stable (``ZIP_STORED``, fixed
  timestamps), so a fixture hash never depends on the clock.

No project code is imported: this module is test scaffolding.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import httpx

RECORDED: Path = Path(__file__).resolve().parent / "recorded"

KLINE_COLUMNS: tuple[str, ...] = (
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
FUNDING_COLUMNS: tuple[str, ...] = ("calc_time", "funding_interval_hours", "last_funding_rate")

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
# 2024-01-01T00:00:00Z, the first hour of the verified slice.
DAY0_MS = 1_704_067_200_000

ZIP_MEMBER_DATE: tuple[int, int, int, int, int, int] = (2024, 1, 1, 0, 0, 0)


def recorded(name: str) -> str:
    """Text of one recorded fixture."""
    return (RECORDED / name).read_text(encoding="utf-8")


def kline_line(
    open_ms: int,
    *,
    unit: str = "ms",
    price: float = 100.0,
    close_offset: int = 0,
    volume: float = 1.0,
    quote_volume: float = 100.0,
    count: int = 10,
    interval_ms: int = HOUR_MS,
) -> str:
    """One twelve-field kline row whose ``close_time`` is the last millisecond of its interval."""
    scale = 1000 if unit == "us" else 1
    open_value = open_ms * scale
    close_value = (open_ms + interval_ms - 1) * scale
    close_price = price + close_offset
    return ",".join(
        str(value)
        for value in (
            open_value,
            f"{price:.8f}",
            f"{max(price, close_price):.8f}",
            f"{min(price, close_price):.8f}",
            f"{close_price:.8f}",
            f"{volume:.8f}",
            close_value,
            f"{quote_volume:.8f}",
            count,
            f"{volume / 2:.8f}",
            f"{quote_volume / 2:.8f}",
            0,
        )
    )


def kline_text(rows: Sequence[str], *, header: bool) -> str:
    """CSV body of a kline file, with or without its header line."""
    lines = [",".join(KLINE_COLUMNS)] if header else []
    lines.extend(rows)
    return "\n".join(lines) + "\n"


def funding_text(rows: Sequence[tuple[int, int, str]], *, header: bool = True) -> str:
    """CSV body of a fundingRate file."""
    lines = [",".join(FUNDING_COLUMNS)] if header else []
    lines.extend(f"{calc},{hours},{rate}" for calc, hours, rate in rows)
    return "\n".join(lines) + "\n"


def zip_bytes(member_name: str, text: str) -> bytes:
    """One-member ZIP, byte-stable across runs (stored, not deflated, fixed timestamp)."""
    buffer = io.BytesIO()
    info = zipfile.ZipInfo(member_name, date_time=ZIP_MEMBER_DATE)
    info.compress_type = zipfile.ZIP_STORED
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(info, text)
    return buffer.getvalue()


def zip_bomb_bytes(member_name: str, declared_bytes: int = 65 * 1024 * 1024) -> bytes:
    """One-member ZIP whose member exceeds the 64 MiB cap (deflated zeros, ~65 KB on the wire)."""
    buffer = io.BytesIO()
    info = zipfile.ZipInfo(member_name, date_time=ZIP_MEMBER_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buffer, "w", compresslevel=1) as archive:
        archive.writestr(info, b"\0" * declared_bytes)
    return buffer.getvalue()


def checksum_text(content: bytes, file_name: str) -> str:
    """A standard ``sha256sum -c`` line for ``content``."""
    return f"{hashlib.sha256(content).hexdigest()}  {file_name}\n"


def listing_xml(
    *,
    prefix: str,
    prefixes: Sequence[str] = (),
    objects: Sequence[tuple[str, int]] = (),
    truncated: bool = False,
    next_marker: str | None = None,
    delimiter: bool = False,
) -> str:
    """A ``ListBucketResult`` page in the archive's S3-style shape."""
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
        "<Name>data.binance.vision</Name>",
        f"<Prefix>{prefix}</Prefix>",
    ]
    if truncated and next_marker is not None:
        parts.append(f"<NextMarker>{next_marker}</NextMarker>")
    parts.append("<MaxKeys>1000</MaxKeys>")
    if delimiter:
        parts.append("<Delimiter>/</Delimiter>")
    parts.append(f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>")
    parts.extend(f"<CommonPrefixes><Prefix>{c}</Prefix></CommonPrefixes>" for c in prefixes)
    parts.extend(
        f"<Contents><Key>{key}</Key>"
        f"<LastModified>2024-01-01T00:00:00.000Z</LastModified>"
        f"<Size>{size}</Size></Contents>"
        for key, size in objects
    )
    parts.append("</ListBucketResult>")
    return "".join(parts)


def make_handler(
    routes: Mapping[str, bytes],
    *,
    statuses: Mapping[str, int] | None = None,
    seen: list[str] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """A request handler serving exact bodies per URL; an unknown URL answers 404.

    ``seen`` (when given) collects every requested URL in order, so a test can prove that the
    measure pass downloaded nothing and that a resumed run issued no request at all. Handlers are
    passed to the ``make_client`` fixture, which wraps them in an ``httpx.MockTransport``.
    """
    status_map = dict(statuses or {})

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        body = routes.get(url)
        if body is None:
            return httpx.Response(404, content=b"not found")
        return httpx.Response(
            status_map.get(url, 200),
            content=body,
            headers={"content-type": "application/octet-stream"},
        )

    return handler
