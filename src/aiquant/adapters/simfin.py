"""SimFin bulk-download acquisition (FREE tier): dataset specs, entitlement probe, archive
measurement, raw-snapshot ingestion and the acquisition CLI (WP4, [G p.4, p.5, p.7]).

The request layout was read from the pinned ``simfin`` 1.0.2 package (``download.py``,
``load.py``, ``paths.py``) and re-checked against the live server on 2026-10-04:

* ``GET https://prod.simfin.com/api/bulk-download/s3?dataset=<d>[&variant=<v>][&market=<m>]``
* the credential travels ONLY in the header ``Authorization: api-key <key>``;
* the answer is ``302`` to a pre-signed object-store URL (host
  ``simfin-bulk-prod.s3-eu-west-1.amazonaws.com``, first path segment = the account tier,
  e.g. ``free/``); the key is never sent to that host and the pre-signed query string is never
  stored or logged (``safe_url`` drops it);
* each archive is a ZIP with exactly one semicolon-separated CSV member.

Secret hygiene (``specs/wp4_design.md`` section 9): the key is read from the environment inside
the process, wrapped in :class:`ApiKey` (redacted ``repr``), used for one header and nothing else.
It never appears in a URL, a log line, an exception message, a manifest, the registry or a report.

Design: ``specs/wp4_design.md``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import IO, Final
from urllib.parse import urlencode, urlsplit
from zlib import error as zlib_error

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpClient, HttpClientConfig, HttpError
from aiquant.adapters.provenance import adapter_commit, utc_now
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "API_KEY_ENV",
    "MAX_MEMBER_BYTES",
    "PROVIDER",
    "SCHEMA_VERSION",
    "SIMFIN_ALLOWED_HOSTS",
    "SIMFIN_BULK_URL",
    "SIMFIN_TABLES",
    "AcquiredTable",
    "AcquisitionFailure",
    "ApiKey",
    "ArchiveMeasure",
    "ProbeOutcome",
    "SimfinAcquisition",
    "SimfinTable",
    "TableKind",
    "acquire_simfin",
    "build_entitlement_audit",
    "build_source_manifest",
    "main",
    "measure_archive",
    "probe_entitlement",
    "redact",
    "table_by_name",
    "table_url",
    "write_canonical_json",
]

PROVIDER: Final = "simfin"
API_KEY_ENV: Final = "SIMFIN_API_KEY"
SIMFIN_BULK_URL: Final = "https://prod.simfin.com/api/bulk-download/s3"
SIMFIN_ALLOWED_HOSTS: Final = (
    "prod.simfin.com",
    "simfin-bulk-prod.s3-eu-west-1.amazonaws.com",
)
_INFO_HOSTS: Final = ("simfin.com", "www.simfin.com")
_INFO_URL: Final = "https://simfin.com/api/bulk_info/datasets.php"
_INFO_URL_WWW: Final = "https://www.simfin.com/api/bulk_info/datasets.php"
SCHEMA_VERSION: Final = "simfin-bulk-csv-semicolon-v1"
SIMFIN_PACKAGE_PIN: Final = "simfin==1.0.2"

#: Engineering guard against a decompression bomb (largest observed member: 435,531,260 bytes).
MAX_MEMBER_BYTES: Final = 1024 * 1024 * 1024
_CHUNK_BYTES: Final = 1024 * 1024
_ISO_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DIGITS_RE: Final = re.compile(r"^\d+$")
_MEMBER_NAME_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.csv$")
_REDACTED: Final = "<redacted>"
_MESSAGE_CHARS: Final = 200

LICENSE_NOTE: Final = (
    "SimFin FREE tier export. Raw data must not be redistributed or committed; SimFin's pricing "
    "FAQ states downloaded data must be deleted when subscription validity ends ([G p.4]); "
    "applicable terms, API-key terms, rate limits and whether the deletion rule applies to FREE "
    "accounts: to be verified (docs/data_license_register.md, SimFin row). Only manifests and "
    "aggregate audit outputs are kept in git."
)
PERMITTED_USE: Final = (
    "Research use inside this project only; raw archives stay in the gitignored raw zone; "
    "committed outputs are aggregates, counts, dates, identifiers and hashes; no redistribution "
    "([G p.4], data license register). Terms not verified beyond what [G] quotes."
)


class TableKind(StrEnum):
    """What a SimFin table holds."""

    COMPANIES = "companies"
    INDUSTRIES = "industries"
    SHAREPRICES = "shareprices"
    STATEMENT = "statement"


_COMPANIES_COLUMNS: Final = (
    "Ticker",
    "SimFinId",
    "Company Name",
    "IndustryId",
    "ISIN",
    "End of financial year (month)",
    "Number Employees",
    "Business Summary",
    "Market",
    "CIK",
    "Main Currency",
)
_INDUSTRIES_COLUMNS: Final = ("IndustryId", "Industry", "Sector")
_SHAREPRICES_COLUMNS: Final = (
    "Ticker",
    "SimFinId",
    "Date",
    "Open",
    "High",
    "Low",
    "Close",
    "Adj. Close",
    "Volume",
    "Dividend",
    "Shares Outstanding",
)
_STATEMENT_HEAD: Final = (
    "Ticker",
    "SimFinId",
    "Currency",
    "Fiscal Year",
    "Fiscal Period",
    "Report Date",
    "Publish Date",
    "Restated Date",
    "Shares (Basic)",
    "Shares (Diluted)",
)
_INCOME_LINES: Final = (
    "Revenue",
    "Cost of Revenue",
    "Gross Profit",
    "Operating Expenses",
    "Selling, General & Administrative",
    "Research & Development",
    "Depreciation & Amortization",
    "Operating Income (Loss)",
    "Non-Operating Income (Loss)",
    "Interest Expense, Net",
    "Pretax Income (Loss), Adj.",
    "Abnormal Gains (Losses)",
    "Pretax Income (Loss)",
    "Income Tax (Expense) Benefit, Net",
    "Income (Loss) from Continuing Operations",
    "Net Extraordinary Gains (Losses)",
    "Net Income",
    "Net Income (Common)",
)
_BALANCE_LINES: Final = (
    "Cash, Cash Equivalents & Short Term Investments",
    "Accounts & Notes Receivable",
    "Inventories",
    "Total Current Assets",
    "Property, Plant & Equipment, Net",
    "Long Term Investments & Receivables",
    "Other Long Term Assets",
    "Total Noncurrent Assets",
    "Total Assets",
    "Payables & Accruals",
    "Short Term Debt",
    "Total Current Liabilities",
    "Long Term Debt",
    "Total Noncurrent Liabilities",
    "Total Liabilities",
    "Share Capital & Additional Paid-In Capital",
    "Treasury Stock",
    "Retained Earnings",
    "Total Equity",
    "Total Liabilities & Equity",
)
_INCOME_BANKS_LINES: Final = (
    "Revenue",
    "Provision for Loan Losses",
    "Net Revenue after Provisions",
    "Total Non-Interest Expense",
    "Operating Income (Loss)",
    "Non-Operating Income (Loss)",
    "Pretax Income (Loss)",
    "Income Tax (Expense) Benefit, Net",
    "Income (Loss) from Continuing Operations",
    "Net Extraordinary Gains (Losses)",
    "Net Income",
    "Net Income (Common)",
)
_BALANCE_BANKS_LINES: Final = (
    "Cash, Cash Equivalents & Short Term Investments",
    "Interbank Assets",
    "Short & Long Term Investments",
    "Accounts & Notes Receivable",
    "Net Loans",
    "Net Fixed Assets",
    "Total Assets",
    "Total Deposits",
    "Short Term Debt",
    "Long Term Debt",
    "Total Liabilities",
    "Preferred Equity",
    "Share Capital & Additional Paid-In Capital",
    "Treasury Stock",
    "Retained Earnings",
    "Total Equity",
    "Total Liabilities & Equity",
)
_INCOME_INSURANCE_LINES: Final = (
    "Revenue",
    "Total Claims & Losses",
    "Operating Income (Loss)",
    "Pretax Income (Loss)",
    "Income Tax (Expense) Benefit, Net",
    "Income (Loss) from Affiliates, Net of Taxes",
    "Income (Loss) from Continuing Operations",
    "Net Extraordinary Gains (Losses)",
    "Net Income",
    "Net Income (Common)",
)
_BALANCE_INSURANCE_LINES: Final = (
    "Total Investments",
    "Cash, Cash Equivalents & Short Term Investments",
    "Accounts & Notes Receivable",
    "Property, Plant & Equipment, Net",
    "Total Assets",
    "Insurance Reserves",
    "Short Term Debt",
    "Long Term Debt",
    "Total Liabilities",
    "Preferred Equity",
    "Policyholders Equity",
    "Share Capital & Additional Paid-In Capital",
    "Treasury Stock",
    "Retained Earnings",
    "Total Equity",
    "Total Liabilities & Equity",
)


@dataclass(frozen=True)
class SimfinTable:
    """One SimFin dataset requested from the bulk endpoint, with its schema contract.

    Attributes:
        logical_name: Stable name used in manifests and releases.
        dataset, variant, market: The query parameters (``None`` = parameter omitted).
        csv_member: The single CSV member the archive must hold.
        kind: What the table holds.
        family: Statement family (``income``, ``balance``, ``income-banks``, ...) or ``None``.
        columns: The exact CSV header (names and order) measured on 2026-10-04.
        fiscal_period_label: The vendor label every row of an annual statement table must carry
            (``FY`` for income tables, ``Q4`` for balance tables: the vendor's own, inconsistent
            labels for annual data); ``None`` for non-statement tables.
        date_columns: Columns holding ISO dates.
    """

    logical_name: str
    dataset: str
    variant: str | None
    market: str | None
    csv_member: str
    kind: TableKind
    family: str | None
    columns: tuple[str, ...]
    fiscal_period_label: str | None = None
    date_columns: tuple[str, ...] = ()

    @property
    def zip_name(self) -> str:
        """The vendor archive name (``us-income-annual.zip``)."""
        return self.csv_member.removesuffix(".csv") + ".zip"

    @property
    def id_column(self) -> str:
        """The column counted as 'distinct instruments' in the archive measurement."""
        return "IndustryId" if self.kind is TableKind.INDUSTRIES else "SimFinId"


def _statement(
    family: str, label: str, lines: tuple[str, ...], dataset: str, member: str
) -> SimfinTable:
    return SimfinTable(
        logical_name=f"{dataset.replace('-', '_')}_annual",
        dataset=dataset,
        variant="annual",
        market="us",
        csv_member=member,
        kind=TableKind.STATEMENT,
        family=family,
        columns=_STATEMENT_HEAD + lines,
        fiscal_period_label=label,
        date_columns=("Report Date", "Publish Date", "Restated Date"),
    )


SIMFIN_TABLES: Final[tuple[SimfinTable, ...]] = (
    SimfinTable(
        "companies",
        "companies",
        None,
        "us",
        "us-companies.csv",
        TableKind.COMPANIES,
        None,
        _COMPANIES_COLUMNS,
    ),
    SimfinTable(
        "industries",
        "industries",
        None,
        None,
        "industries.csv",
        TableKind.INDUSTRIES,
        None,
        _INDUSTRIES_COLUMNS,
    ),
    SimfinTable(
        "shareprices_daily",
        "shareprices",
        "daily",
        "us",
        "us-shareprices-daily.csv",
        TableKind.SHAREPRICES,
        None,
        _SHAREPRICES_COLUMNS,
        date_columns=("Date",),
    ),
    _statement("income", "FY", _INCOME_LINES, "income", "us-income-annual.csv"),
    _statement("balance", "Q4", _BALANCE_LINES, "balance", "us-balance-annual.csv"),
    _statement(
        "income-banks", "FY", _INCOME_BANKS_LINES, "income-banks", "us-income-banks-annual.csv"
    ),
    _statement(
        "balance-banks", "Q4", _BALANCE_BANKS_LINES, "balance-banks", "us-balance-banks-annual.csv"
    ),
    _statement(
        "income-insurance",
        "FY",
        _INCOME_INSURANCE_LINES,
        "income-insurance",
        "us-income-insurance-annual.csv",
    ),
    _statement(
        "balance-insurance",
        "Q4",
        _BALANCE_INSURANCE_LINES,
        "balance-insurance",
        "us-balance-insurance-annual.csv",
    ),
)


def table_by_name(logical_name: str) -> SimfinTable:
    """The :class:`SimfinTable` with this logical name (``KeyError`` if unknown)."""
    for table in SIMFIN_TABLES:
        if table.logical_name == logical_name:
            return table
    raise KeyError(f"unknown SimFin table {logical_name!r}")


def table_url(table: SimfinTable) -> str:
    """The bulk URL of a table, in the parameter order of the ``simfin`` package. No key."""
    params: list[tuple[str, str]] = [("dataset", table.dataset)]
    if table.variant is not None:
        params.append(("variant", table.variant))
    if table.market is not None:
        params.append(("market", table.market))
    return f"{SIMFIN_BULK_URL}?{urlencode(params)}"


# ---------------------------------------------------------------------------------------------
# Secret handling
# ---------------------------------------------------------------------------------------------


class ApiKey:
    """A vendor credential that cannot be printed by accident.

    ``repr``/``str`` are redacted and the value is reachable only through :meth:`reveal`, which
    is called in exactly one place (building the request header).
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise AdapterError("the API key is empty")
        if value != value.strip() or not value.isprintable() or any(c.isspace() for c in value):
            raise AdapterError("the API key contains whitespace or non-printable characters")
        self._value = value

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ApiKey:
        """Read ``SIMFIN_API_KEY`` from the environment (never from an argument or a file)."""
        source = os.environ if environ is None else environ
        value = source.get(API_KEY_ENV)
        if value is None or not value.strip():
            raise AdapterError(f"environment variable {API_KEY_ENV} is not set")
        return cls(value.strip())

    def reveal(self) -> str:
        """The secret value. Only the request-header builder may call this."""
        return self._value

    def authorization_header(self) -> dict[str, str]:
        """The one request header that carries the credential (scheme as in ``simfin``)."""
        return {"Authorization": f"api-key {self._value}"}

    def __repr__(self) -> str:
        return "ApiKey(<redacted>)"

    __str__ = __repr__

    def __reduce__(self) -> tuple[object, ...]:
        raise TypeError("ApiKey must not be pickled or copied")


def redact(text: str, key: ApiKey) -> str:
    """Replace every occurrence of the key in ``text`` (defence for server text we store)."""
    return text.replace(key.reveal(), _REDACTED)


# ---------------------------------------------------------------------------------------------
# Archive measurement (parse after download; nothing is extracted to disk)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ArchiveMeasure:
    """What a downloaded archive contains, measured by streaming its CSV member.

    ``date_ranges`` maps each date column to ``(first, last)`` ISO dates (``None`` when the
    column has no value). ``distinct_ids`` counts distinct SimFinIds (IndustryIds for the
    industries table). ``currencies`` is the sorted set of currency codes found.
    """

    member_name: str
    uncompressed_bytes: int
    row_count: int
    header: tuple[str, ...]
    crlf: bool
    date_ranges: Mapping[str, tuple[str, str] | None]
    distinct_ids: int
    currencies: tuple[str, ...]
    fiscal_periods: tuple[str, ...] = field(default=())

    def coverage_note(self) -> str:
        """The measured-after-parse coverage text stored in the snapshot."""
        ranges = "; ".join(
            f"{name} {span[0]}..{span[1]}" if span else f"{name} no values"
            for name, span in self.date_ranges.items()
        )
        parts = [
            f"measured after parse: {self.row_count} records, {len(self.header)} columns, "
            f"{self.distinct_ids} distinct ids",
            ranges or "no date columns",
            f"currencies {','.join(self.currencies) or 'n/a'}",
        ]
        if self.fiscal_periods:
            parts.append(f"fiscal period labels {','.join(self.fiscal_periods)}")
        parts.append(f"member {self.member_name} ({self.uncompressed_bytes} bytes, ';' separated")
        parts[-1] += ", CRLF)" if self.crlf else ", LF)"
        return "; ".join(parts)


class _CappedReader(io.RawIOBase):
    """Read-only stream over a ZIP member that stops at a hard size cap (zip-bomb guard)."""

    def __init__(self, inner: IO[bytes], cap: int) -> None:
        self._inner = inner
        self._cap = cap
        self._seen = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self._inner.read(len(buffer))
        self._seen += len(data)
        if self._seen > self._cap:
            raise ParseError(f"archive member exceeds the {self._cap}-byte cap")
        buffer[: len(data)] = data
        return len(data)


def _open_single_member(zf: zipfile.ZipFile, expected_name: str) -> zipfile.ZipInfo:
    infos = zf.infolist()
    if len(infos) != 1:
        raise ParseError(f"archive must hold exactly one member, found {len(infos)}")
    info = infos[0]
    name = info.filename
    if "/" in name or "\\" in name or ".." in name or not _MEMBER_NAME_RE.fullmatch(name):
        raise ParseError("archive member name is not a plain CSV file name")
    if name != expected_name:
        raise ParseError(f"archive member {name!r} is not the expected {expected_name!r}")
    if info.flag_bits & 0x1:
        raise ParseError("archive member is encrypted")
    if info.file_size > MAX_MEMBER_BYTES:
        raise ParseError(f"archive member declares {info.file_size} bytes, above the cap")
    return info


def measure_archive(zip_bytes: bytes, table: SimfinTable) -> ArchiveMeasure:
    """Stream the single CSV member of ``zip_bytes`` and measure it against ``table``.

    Checks: ZIP integrity, one member with the expected name, size cap, UTF-8 (strict), the
    header equals ``table.columns`` exactly, every record has the header's width, ISO dates in
    the date columns, digit-only ids, and (statements) the vendor fiscal-period label. Counts
    records with a quote-aware reader: the companies file has multi-line text fields, so physical
    lines are not records.

    Raises:
        ParseError: any violation (the message never contains cell contents).
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise ParseError("not a valid ZIP archive") from None
    with zf:
        info = _open_single_member(zf, table.csv_member)
        try:
            return _measure_member(zf, info, table)
        except (zipfile.BadZipFile, zlib_error, UnicodeDecodeError, csv.Error, EOFError) as exc:
            raise ParseError(f"archive member unreadable ({type(exc).__name__})") from None


def _measure_member(
    zf: zipfile.ZipFile, info: zipfile.ZipInfo, table: SimfinTable
) -> ArchiveMeasure:
    columns = table.columns
    width = len(columns)
    date_idx = {name: columns.index(name) for name in table.date_columns}
    id_idx = columns.index(table.id_column)
    currency_idx: int | None = None
    if table.kind is TableKind.STATEMENT:
        currency_idx = columns.index("Currency")
    elif table.kind is TableKind.COMPANIES:
        currency_idx = columns.index("Main Currency")
    period_idx = columns.index("Fiscal Period") if table.kind is TableKind.STATEMENT else None
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    ids: set[str] = set()
    currencies: set[str] = set()
    periods: set[str] = set()
    rows = 0
    with zf.open(info) as raw_member:
        head = raw_member.read(_CHUNK_BYTES)
    crlf = b"\r\n" in head
    with zf.open(info) as member:
        capped = io.BufferedReader(_CappedReader(member, MAX_MEMBER_BYTES), _CHUNK_BYTES)
        text = io.TextIOWrapper(capped, encoding="utf-8", errors="strict", newline="")
        reader = csv.reader(text, delimiter=";", quotechar='"')
        try:
            header = tuple(next(reader))
        except StopIteration:
            raise ParseError("archive CSV is empty") from None
        if header != columns:
            raise ParseError(
                f"header differs from the contract for {table.logical_name}: expected "
                f"{width} columns, found {len(header)}"
                + (
                    f"; first differing position {_first_difference(header, columns)}"
                    if header != columns
                    else ""
                )
            )
        for record in reader:
            rows += 1
            if len(record) != width:
                raise ParseError(
                    f"record {rows} has {len(record)} fields, expected {width} "
                    f"({table.logical_name})"
                )
            for name, idx in date_idx.items():
                value = record[idx]
                if value:
                    if not _ISO_DATE_RE.fullmatch(value):
                        raise ParseError(f"record {rows}: {name} is not an ISO date")
                    if name not in first or value < first[name]:
                        first[name] = value
                    if name not in last or value > last[name]:
                        last[name] = value
            ident = record[id_idx]
            if not _DIGITS_RE.fullmatch(ident):
                raise ParseError(f"record {rows}: {table.id_column} is not an integer")
            ids.add(ident)
            if currency_idx is not None and record[currency_idx]:
                currencies.add(record[currency_idx])
            if period_idx is not None:
                periods.add(record[period_idx])
    if table.fiscal_period_label is not None and periods and periods != {table.fiscal_period_label}:
        raise ParseError(
            f"{table.logical_name}: fiscal period labels {sorted(periods)} differ from the "
            f"annual label {table.fiscal_period_label!r} (a quarterly row inside an annual table?)"
        )
    ranges: dict[str, tuple[str, str] | None] = {
        name: (first[name], last[name]) if name in first else None for name in table.date_columns
    }
    return ArchiveMeasure(
        member_name=info.filename,
        uncompressed_bytes=info.file_size,
        row_count=rows,
        header=header,
        crlf=crlf,
        date_ranges=ranges,
        distinct_ids=len(ids),
        currencies=tuple(sorted(currencies)),
        fiscal_periods=tuple(sorted(periods)),
    )


def _first_difference(found: Sequence[str], expected: Sequence[str]) -> int:
    for position, (a, b) in enumerate(zip(found, expected, strict=False)):
        if a != b:
            return position
    return min(len(found), len(expected))


# ---------------------------------------------------------------------------------------------
# Entitlement probes
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _ProbeSpec:
    probe_id: str
    purpose: str
    url: str
    hosts: tuple[str, ...]
    dataset: str | None = None
    variant: str | None = None
    market: str | None = None
    send_key: bool = True


def _bulk_probe(
    probe_id: str, purpose: str, dataset: str, variant: str | None, market: str | None
) -> _ProbeSpec:
    params: list[tuple[str, str]] = [("dataset", dataset)]
    if variant is not None:
        params.append(("variant", variant))
    if market is not None:
        params.append(("market", market))
    return _ProbeSpec(
        probe_id,
        purpose,
        f"{SIMFIN_BULK_URL}?{urlencode(params)}",
        ("prod.simfin.com",),
        dataset,
        variant,
        market,
    )


#: Probes of names that are NOT acquired. Candidate premium names were found by trying names
#: (no listing endpoint works); a premium answer proves entitlement, not what the dataset is.
ENTITLEMENT_PROBES: Final[tuple[_ProbeSpec, ...]] = (
    _bulk_probe(
        "control_unknown_variant", "control: a name that must not exist", "income", "bogus", "us"
    ),
    _bulk_probe(
        "income_annual_asreported",
        "candidate as-reported / original-vintage name",
        "income",
        "annual-asreported",
        "us",
    ),
    _bulk_probe(
        "income_annual_full", "candidate premium full-detail name", "income", "annual-full", "us"
    ),
    _bulk_probe(
        "balance_annual_full", "candidate premium full-detail name", "balance", "annual-full", "us"
    ),
    _ProbeSpec(
        "package_info_endpoint",
        "dataset listing endpoint used by simfin 1.0.2 (first hop)",
        _INFO_URL,
        _INFO_HOSTS,
        send_key=False,
    ),
    _ProbeSpec(
        "package_info_endpoint_www",
        "dataset listing endpoint after its redirect",
        _INFO_URL_WWW,
        _INFO_HOSTS,
        send_key=False,
    ),
)


@dataclass(frozen=True)
class ProbeOutcome:
    """The recorded HTTP outcome of one entitlement probe (redacted, no query strings)."""

    probe_id: str
    purpose: str
    dataset: str | None
    variant: str | None
    market: str | None
    status_code: int | None
    redirect_target: str | None
    tier_prefix: str | None
    message: str | None
    interpretation: str

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {
            "probe_id": self.probe_id,
            "purpose": self.purpose,
            "dataset": self.dataset,
            "variant": self.variant,
            "market": self.market,
            "status_code": self.status_code,
            "redirect_target": self.redirect_target,
            "tier_prefix": self.tier_prefix,
            "message": self.message,
            "interpretation": self.interpretation,
        }


def _tier_prefix(url: str) -> str | None:
    """First path segment of an object-store download URL (the account tier), else ``None``.

    Only the bulk object-store host is considered, and only ``<tier>/<file>`` paths.
    """
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != SIMFIN_ALLOWED_HOSTS[1]:
        return None
    segments = [seg for seg in parts.path.split("/") if seg]
    return segments[0] if len(segments) == 2 else None


def _interpret(status: int, message: str | None, tier_prefix: str | None) -> str:
    if 300 <= status < 400 and tier_prefix is not None:
        return "obtainable_on_this_tier"
    if message and "Premium dataset" in message:
        return "premium_not_entitled"
    if message and "Dataset not found" in message:
        return "unknown_dataset_name"
    if status == 404:
        return "endpoint_not_found"
    if 300 <= status < 400:
        return "redirect"
    return "other"


def _scrub_message(raw: str, key: ApiKey) -> str | None:
    text = " ".join(redact(raw, key).split())
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return text[:_MESSAGE_CHARS]
    if isinstance(parsed, dict):
        candidate = parsed.get("message") or parsed.get("error") or parsed.get("statusMessage")
        if isinstance(candidate, str):
            return candidate[:_MESSAGE_CHARS]
    return text[:_MESSAGE_CHARS]


def probe_entitlement(
    client: HttpClient,
    key: ApiKey,
    probes: Sequence[_ProbeSpec] = ENTITLEMENT_PROBES,
) -> tuple[ProbeOutcome, ...]:
    """Run each probe once (no redirect following, no retry) and record the HTTP outcome.

    The credential header is sent to the probed host only. A transport failure is recorded as an
    outcome with ``status_code`` ``None`` and the exception class name, never raised, so a single
    unreachable probe does not hide the others; the failure is itself evidence.
    """
    outcomes: list[ProbeOutcome] = []
    for spec in probes:
        try:
            result = client.probe(
                spec.url,
                allowed_hosts=spec.hosts,
                headers=key.authorization_header() if spec.send_key else None,
            )
        except HttpError as exc:
            outcomes.append(
                ProbeOutcome(
                    spec.probe_id,
                    spec.purpose,
                    spec.dataset,
                    spec.variant,
                    spec.market,
                    None,
                    None,
                    None,
                    f"{type(exc).__name__}",
                    "probe_failed",
                )
            )
            continue
        target_path: str | None = None
        tier: str | None = None
        if result.location_safe is not None:
            target_path = result.location_safe
            tier = _tier_prefix(result.location_safe)
        message = _scrub_message(result.body_excerpt, key)
        outcomes.append(
            ProbeOutcome(
                spec.probe_id,
                spec.purpose,
                spec.dataset,
                spec.variant,
                spec.market,
                result.status_code,
                target_path,
                tier,
                message,
                _interpret(result.status_code, message, tier),
            )
        )
    return tuple(outcomes)


# ---------------------------------------------------------------------------------------------
# Acquisition
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AcquiredTable:
    """One ingested archive: the snapshot, what was measured, where it came from."""

    table: SimfinTable
    snapshot: SourceSnapshot
    measure: ArchiveMeasure
    http_status: int
    final_url: str
    tier_prefix: str | None


@dataclass(frozen=True)
class AcquisitionFailure:
    """A table that could not be acquired or parsed (kept as evidence; never swallowed)."""

    logical_name: str
    error_type: str
    message: str
    snapshot_id: str | None = None


@dataclass(frozen=True)
class SimfinAcquisition:
    """Result of :func:`acquire_simfin`."""

    items: tuple[AcquiredTable, ...]
    failures: tuple[AcquisitionFailure, ...]
    probes: tuple[ProbeOutcome, ...]
    adapter_commit: str
    acquired_at_utc: datetime


def acquire_simfin(
    store: SnapshotStore,
    client: HttpClient,
    key: ApiKey,
    *,
    adapter_commit: str,
    tables: Sequence[SimfinTable] = SIMFIN_TABLES,
    probes: Sequence[_ProbeSpec] = ENTITLEMENT_PROBES,
    now: Callable[[], datetime] = utc_now,
) -> SimfinAcquisition:
    """Probe entitlements, then download and ingest each table as one raw snapshot.

    A table that fails (HTTP error, bad archive) is recorded in ``failures``; the remaining
    tables are still attempted. An archive that downloaded but failed to parse is still ingested
    (failed results are kept, [G p.12]) with a ``PARSE FAILED`` coverage note.
    """
    started = now()
    outcomes = probe_entitlement(client, key, probes)
    items: list[AcquiredTable] = []
    failures: list[AcquisitionFailure] = []
    for table in tables:
        url = table_url(table)
        try:
            response = client.get(
                url, allowed_hosts=SIMFIN_ALLOWED_HOSTS, headers=key.authorization_header()
            )
        except AdapterError as exc:
            failures.append(
                AcquisitionFailure(table.logical_name, type(exc).__name__, redact(str(exc), key))
            )
            continue
        fetched_at = now()
        try:
            measure = measure_archive(response.content, table)
        except ParseError as exc:
            reason = redact(str(exc), key)
            snapshot = store.ingest_file(
                PROVIDER,
                response.content,
                url=url,
                fetched_at_utc=fetched_at,
                schema_version=SCHEMA_VERSION,
                license_note=LICENSE_NOTE,
                adapter_commit=adapter_commit,
                coverage_note=f"PARSE FAILED: {reason}; coverage not measured; "
                + response.transfer_note(),
                original_filename=table.zip_name,
                row_count=None,
            )
            failures.append(
                AcquisitionFailure(table.logical_name, "ParseError", reason, snapshot.snapshot_id)
            )
            continue
        snapshot = store.ingest_file(
            PROVIDER,
            response.content,
            url=url,
            fetched_at_utc=fetched_at,
            schema_version=SCHEMA_VERSION,
            license_note=LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=measure.coverage_note() + "; " + response.transfer_note(),
            original_filename=table.zip_name,
            row_count=measure.row_count,
        )
        items.append(
            AcquiredTable(
                table=table,
                snapshot=snapshot,
                measure=measure,
                http_status=response.status_code,
                final_url=response.final_url,
                tier_prefix=_tier_prefix(response.final_url),
            )
        )
    return SimfinAcquisition(
        items=tuple(items),
        failures=tuple(failures),
        probes=outcomes,
        adapter_commit=adapter_commit,
        acquired_at_utc=started,
    )


# ---------------------------------------------------------------------------------------------
# Manifest and entitlement audit (committed, aggregates and identifiers only)
# ---------------------------------------------------------------------------------------------


def build_source_manifest(acquisition: SimfinAcquisition) -> dict[str, object]:
    """``source_manifest``: logical table to exact snapshot (no data values) [G p.5]."""
    tables: dict[str, object] = {}
    for item in sorted(acquisition.items, key=lambda i: i.table.logical_name):
        snap = item.snapshot
        tables[item.table.logical_name] = {
            "snapshot_id": snap.snapshot_id,
            "sha256": snap.sha256,
            "byte_size": snap.byte_size,
            "row_count": snap.row_count,
            "url": snap.url,
            "fetched_at": snap.fetched_at,
            "adapter_commit": snap.adapter_commit,
            "schema_version": snap.schema_version,
        }
    return {
        "schema": "simfin_source_manifest_v1",
        "provider": PROVIDER,
        "tables": tables,
        "failures": [
            {
                "logical_name": f.logical_name,
                "error_type": f.error_type,
                "message": f.message,
                "snapshot_id": f.snapshot_id,
            }
            for f in acquisition.failures
        ],
    }


def _date_span(
    items: Sequence[AcquiredTable], logical_name: str, column: str
) -> tuple[str, str] | None:
    for item in items:
        if item.table.logical_name == logical_name:
            return item.measure.date_ranges.get(column)
    return None


def _years_between(first: str, last: str) -> float:
    return round((date.fromisoformat(last) - date.fromisoformat(first)).days / 365.25, 2)


def build_entitlement_audit(acquisition: SimfinAcquisition) -> dict[str, object]:
    """``entitlement_audit`` [G p.5 step 1]: tier as observed, variants, window, use.

    Everything is an observation from this acquisition. The tier is inferred from the
    pre-signed download path prefix and from the upgrade message of premium names; SimFin's
    account page was not consulted (``[G p.37]``: vendor facts are not an audit of entitlements).
    """
    items = sorted(acquisition.items, key=lambda i: i.table.logical_name)
    prefixes = sorted({i.tier_prefix for i in items if i.tier_prefix})
    premium_seen = any(p.interpretation == "premium_not_entitled" for p in acquisition.probes)
    price_span = _date_span(items, "shareprices_daily", "Date")
    statement_spans = {
        name: _date_span(items, name, "Report Date") for name in ("income_annual", "balance_annual")
    }
    window: dict[str, object] = {"prices": None, "statements_report_date": statement_spans}
    if price_span is not None:
        window["prices"] = {
            "first": price_span[0],
            "last": price_span[1],
            "years": _years_between(*price_span),
            "last_date_age_days_at_acquisition": (
                acquisition.acquired_at_utc.date() - date.fromisoformat(price_span[1])
            ).days,
        }
    currencies = sorted({c for i in items for c in i.measure.currencies})
    tables: list[dict[str, object]] = []
    for item in items:
        t = item.table
        tables.append(
            {
                "logical_name": t.logical_name,
                "dataset": t.dataset,
                "variant": t.variant,
                "market": t.market,
                "requested_window": "not selectable: the bulk endpoint has no start or end date "
                "parameter, so the full file the tier allows is returned",
                "returned_date_ranges": {
                    k: list(v) if v else None for k, v in item.measure.date_ranges.items()
                },
                "http_status_final": item.http_status,
                "download_path_tier_prefix": item.tier_prefix,
                "snapshot_id": item.snapshot.snapshot_id,
                "sha256": item.snapshot.sha256,
                "byte_size": item.snapshot.byte_size,
                "row_count": item.snapshot.row_count,
                "fetched_at": item.snapshot.fetched_at,
                "currencies": list(item.measure.currencies),
            }
        )
    obtained_variants = sorted(
        {f"{i.table.dataset}/{i.table.variant or '-'}/{i.table.market or '-'}" for i in items}
    )
    not_obtainable = [
        {
            "dataset": p.dataset,
            "variant": p.variant,
            "market": p.market,
            "status_code": p.status_code,
            "interpretation": p.interpretation,
            "message": p.message,
        }
        for p in acquisition.probes
        if p.interpretation in ("premium_not_entitled", "unknown_dataset_name")
    ]
    return {
        "schema": "simfin_entitlement_audit_v1",
        "acquisition_date_utc": acquisition.acquired_at_utc.astimezone(UTC).date().isoformat(),
        "account_tier_observed": "FREE" if prefixes == ["free"] else "UNCONFIRMED",
        "tier_evidence": {
            "download_path_tier_prefixes_observed": prefixes,
            "premium_upgrade_message_seen_for_candidate_names": premium_seen,
            "note": "inferred from the pre-signed download path and the upgrade message; the "
            "SimFin account page was not consulted",
        },
        "endpoint": {
            "bulk_url": SIMFIN_BULK_URL,
            "allowed_hosts": list(SIMFIN_ALLOWED_HOSTS),
            "authentication": "HTTP header 'Authorization' with scheme 'api-key' "
            "(value never recorded)",
            "client_library_read": SIMFIN_PACKAGE_PIN,
        },
        "tables": tables,
        "variants_obtained": obtained_variants,
        "variants_not_obtainable_on_this_tier_or_unknown": not_obtainable,
        "as_reported_original_vintage": {
            "obtainable_on_free": False,
            "evidence": "the candidate names annual-asreported and annual-full answer HTTP 500 "
            "'Premium dataset selected, please upgrade to at least a BASIC subscription'; the "
            "package documents no as-reported variant, so the names are candidates found by "
            "probing and the response proves only that they are premium ([G p.4]: BASIC is the "
            "first tier with as-reported downloads)",
        },
        "probes": [p.to_dict() for p in acquisition.probes],
        "history_window": window,
        "currency": currencies,
        "permitted_use": PERMITTED_USE,
        "retention": "downloaded data must be deleted when subscription validity ends "
        "([G p.4], pricing FAQ; to be verified)",
        "failures": [
            {"logical_name": f.logical_name, "error_type": f.error_type, "message": f.message}
            for f in acquisition.failures
        ],
    }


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


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m aiquant.adapters.simfin``: probe, acquire, write manifest and entitlement audit.

    The key is read from ``SIMFIN_API_KEY`` (never from an argument). Exit status: 0 on full
    success, 1 if any table failed, 2 for a configuration problem (key, User-Agent, commit).
    """
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--user-agent", default=None, help="identifying User-Agent (required)")
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/wp4"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--min-interval-s", type=float, default=1.0)
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when adapter/storage/registry code is uncommitted",
    )
    args = parser.parse_args(argv)
    user_agent: str | None = args.user_agent or os.environ.get("AIQUANT_USER_AGENT")
    if not user_agent:
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    try:
        key = ApiKey.from_env()
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
        config = HttpClientConfig(user_agent=user_agent, min_interval_s=args.min_interval_s)
    except (AdapterError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    out = sys.stdout.write
    with Registry(args.registry) as registry, HttpClient(config) as client:
        store = SnapshotStore(registry, args.raw_root)
        acquisition = acquire_simfin(store, client, key, adapter_commit=commit)
    out(f"adapter_commit={commit}\n")
    for item in acquisition.items:
        snap = item.snapshot
        out(
            f"  {item.table.logical_name}: {snap.snapshot_id} sha256={snap.sha256} "
            f"bytes={snap.byte_size} rows={snap.row_count}\n    {snap.coverage}\n"
        )
    for failure in acquisition.failures:
        sys.stderr.write(
            f"FAILED {failure.logical_name}: {failure.error_type}: {failure.message}\n"
        )
    for probe in acquisition.probes:
        out(
            f"  probe {probe.probe_id}: status={probe.status_code} "
            f"interpretation={probe.interpretation}\n"
        )
    manifest_hash = write_canonical_json(
        args.report_dir / "source_manifest.json", build_source_manifest(acquisition)
    )
    entitlement_hash = write_canonical_json(
        args.report_dir / "entitlement_audit.json", build_entitlement_audit(acquisition)
    )
    out(
        f"source_manifest.json sha256={manifest_hash}\n"
        f"entitlement_audit.json sha256={entitlement_hash}\n"
    )
    return 1 if acquisition.failures else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
