"""Kenneth R. French Data Library: frozen benchmark acquisition and exact CSV block parsing.

Guide basis: [G p.5] step 5 ("Download one fixed release of French momentum, five-factor and
relevant sorted-portfolio files ... Preserve downloaded metadata and sign/weight conventions"),
[G p.12] ("convert percentage returns to decimal exactly once", "A published long-short factor
should not have the risk-free rate subtracted a second time", "Freeze the release"), [G p.37]
[S4]-[S6]. Design: ``specs/wp5_design.md`` sections 2.1, 4.3-4.4, 5.

Each ZIP is ingested unchanged as its own raw snapshot; parsing happens in memory (members are
never extracted to disk). Percent returns become decimals exactly once inside the parser.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Final, Literal
from urllib.parse import urljoin, urlsplit

import polars as pl

from aiquant.adapters.errors import ConventionError, DiscoveryError, ParseError
from aiquant.adapters.http import HttpClient
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.units import (
    UnitFrame,
    ValueUnit,
    mark_percent,
    percent_to_decimal,
)
from aiquant.registry.sqlite_events import SourceSnapshot
from aiquant.storage.reasons import MissingReason
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "DATA_LIBRARY_URL",
    "FACTOR_CONVENTIONS",
    "FRENCH_BASE_URL",
    "FRENCH_FILES",
    "FRENCH_LICENSE_NOTE",
    "FactorConvention",
    "FrenchAcquisition",
    "FrenchBlock",
    "FrenchFileSpec",
    "FrenchItem",
    "LibraryNotes",
    "ParsedFrenchFile",
    "acquire_french",
    "discover_detail_urls",
    "excess_return_over_rf",
    "extract_library_notes",
    "html_to_text",
    "parse_french_csv",
    "parse_french_zip",
    "parse_missing_codes",
    "parse_release_line",
]

_LOG: Final = logging.getLogger("aiquant.adapters.french")

FRENCH_BASE_URL: Final = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/"
DATA_LIBRARY_URL: Final = FRENCH_BASE_URL + "data_library.html"
_FTP_URL: Final = FRENCH_BASE_URL + "ftp/"

FRENCH_LICENSE_NOTE: Final = (
    "Copyright Eugene F. Fama and Kenneth R. French (as printed in the file/page). No usage terms "
    "published on the data library page or in the files at 2026-10-04; redistribution/quotation "
    "terms unverified; raw data not committed ([G p.4], docs/data_license_register.md)."
)

SCHEMA_VERSION_ZIP: Final = "french-csv-blocks-v1"
SCHEMA_VERSION_HTML: Final = "html-page-v1"

# Engineering guard against a decompression bomb (real files are at most about 0.5 MB).
MAX_UNCOMPRESSED_BYTES: Final = 64 * 1024 * 1024

# Values that look like the French missing codes. They are applied only when the file or the
# library page confirms them; unconfirmed, they raise (invariant I4 of the design document).
_SUSPECT_SENTINELS: Final = (-99.99, -999.0)
# A simple return cannot be below -100 percent (arithmetic floor, not a calibrated number).
_RETURN_PERCENT_FLOOR: Final = -100.0

_KEY_RE: Final = re.compile(r"^\s*(\d{4}|\d{6})\s*,")
_RELEASE_RE: Final = re.compile(
    r"created\s+(?:by\s+)?(?:using\s+)?(?:the\s+)?(\d{6})\s+CRSP\s+database", re.IGNORECASE
)
_MISSING_RE: Final = re.compile(
    r"Missing\s+data\s+are\s+indicated\s+by\s+(-?\d+(?:\.\d+)?)\s+or\s+(-?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_LINE_SPLIT_RE: Final = re.compile(r"\r\n|\n|\r")
_SLUG_RE: Final = re.compile(r"[^a-z0-9]+")

# Blocks whose data rows are known to carry MORE fields than the header names (an upstream defect
# of the 202608 release, present in both the CSV and the TXT file). Ragged rows are accepted only
# for these titles; elsewhere a field-count mismatch raises. See specs/wp5_design.md section 2.1.
_RAGGED_ALLOWED_TITLES: Final = frozenset(
    {
        "average equal weighted returns -- monthly",
        "average equal weighted returns -- annual",
    }
)

UnitKind = Literal["return_percent", "count", "unspecified"]
Frequency = Literal["monthly", "annual"]


@dataclass(frozen=True, slots=True)
class FrenchFileSpec:
    """One ZIP the adapter downloads and the layout it must have."""

    zip_name: str
    csv_name: str
    first_block_columns: tuple[str, ...]

    @property
    def url(self) -> str:
        """Download URL under ``ftp/``."""
        return _FTP_URL + self.zip_name


FRENCH_FILES: Final[tuple[FrenchFileSpec, ...]] = (
    FrenchFileSpec("F-F_Momentum_Factor_CSV.zip", "F-F_Momentum_Factor.csv", ("Mom",)),
    FrenchFileSpec(
        "F-F_Research_Data_Factors_CSV.zip",
        "F-F_Research_Data_Factors.csv",
        ("Mkt-RF", "SMB", "HML", "RF"),
    ),
    FrenchFileSpec(
        "F-F_Research_Data_5_Factors_2x3_CSV.zip",
        "F-F_Research_Data_5_Factors_2x3.csv",
        ("Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"),
    ),
    FrenchFileSpec(
        "6_Portfolios_ME_Prior_12_2_CSV.zip",
        "6_Portfolios_ME_Prior_12_2.csv",
        (
            "SMALL LoPRIOR",
            "ME1 PRIOR2",
            "SMALL HiPRIOR",
            "BIG LoPRIOR",
            "ME2 PRIOR2",
            "BIG HiPRIOR",
        ),
    ),
)

# Title (normalized: lower case, single spaces) -> (unit kind, expected frequency or None).
_TITLE_TABLE: Final[dict[str, tuple[UnitKind, Frequency | None]]] = {
    "": ("return_percent", None),
    "annual factors: january-december": ("return_percent", "annual"),
    "average value weighted returns -- monthly": ("return_percent", "monthly"),
    "average equal weighted returns -- monthly": ("return_percent", "monthly"),
    "average value weighted returns -- annual": ("return_percent", "annual"),
    "average equal weighted returns -- annual": ("return_percent", "annual"),
    "number of firms in portfolios": ("count", "monthly"),
    "average firm size": ("unspecified", "monthly"),
    "equally-weighted average of prior returns": ("return_percent", "monthly"),
    "value-weighted average of prior returns": ("return_percent", "monthly"),
}


# --------------------------------------------------------------------------- conventions


@dataclass(frozen=True, slots=True)
class FactorConvention:
    """Sign/weight convention of a published column, with its source."""

    name: str
    kind: Literal["excess_return_over_rf", "long_short_zero_cost", "risk_free_rate"]
    source_note: str


FACTOR_CONVENTIONS: Final[dict[str, FactorConvention]] = {
    "Mkt-RF": FactorConvention(
        "Mkt-RF",
        "excess_return_over_rf",
        "five-factor and three-factor detail pages: Rm-Rf is the value-weight market return "
        "minus the one-month Treasury bill rate (already an excess return).",
    ),
    "SMB": FactorConvention(
        "SMB", "long_short_zero_cost", "detail pages: small minus big (long-short combination)."
    ),
    "HML": FactorConvention(
        "HML", "long_short_zero_cost", "detail pages: high minus low book-to-market."
    ),
    "RMW": FactorConvention(
        "RMW", "long_short_zero_cost", "five-factor page: robust minus weak profitability."
    ),
    "CMA": FactorConvention(
        "CMA",
        "long_short_zero_cost",
        "five-factor page: conservative minus aggressive investment.",
    ),
    "Mom": FactorConvention(
        "Mom",
        "long_short_zero_cost",
        "momentum detail page and file preamble: average of the two high prior-return "
        "portfolios minus the average of the two low prior-return portfolios.",
    ),
    "RF": FactorConvention(
        "RF", "risk_free_rate", "one-month Treasury bill rate (percent per month in the file)."
    ),
}


def excess_return_over_rf(name: str, ret_decimal: pl.Series, rf_decimal: pl.Series) -> pl.Series:
    """``ret - rf`` for a long-only portfolio column; refuses the published factor columns.

    Mkt-RF is already excess; SMB, HML, RMW, CMA and Mom are long-short, zero-cost spreads;
    subtracting RF from any of them would subtract it a second time [G p.12].

    Raises:
        ConventionError: if ``name`` is one of the published factor columns.
    """
    convention = FACTOR_CONVENTIONS.get(name)
    if convention is not None:
        raise ConventionError(
            f"refusing to subtract RF from {name!r}: {convention.kind} ({convention.source_note})"
        )
    return ret_decimal - rf_decimal


# --------------------------------------------------------------------------- parse results


@dataclass(frozen=True, slots=True)
class FrenchBlock:
    """One block of a French CSV (title kept verbatim)."""

    index: int
    title: str
    slug: str
    frequency: Frequency
    unit_kind: UnitKind
    columns: tuple[str, ...]
    values: UnitFrame
    missing: pl.DataFrame
    header_line: int
    first_key: str
    last_key: str
    row_count: int
    gap_count: int
    extra_columns: tuple[str, ...]
    field_count_histogram: tuple[tuple[int, int], ...]
    layout_anomaly: str | None

    @property
    def frame(self) -> pl.DataFrame:
        """The typed frame (``month``/``year`` key plus value columns)."""
        return self.values.frame


@dataclass(frozen=True, slots=True)
class ParsedFrenchFile:
    """A parsed French CSV with its metadata."""

    zip_name: str
    csv_name: str
    release_id: str
    release_line: str
    copyright_line: str
    preamble: str
    missing_codes: tuple[float, ...]
    missing_codes_source: Literal["file_preamble", "data_library_note", "none"]
    blocks: tuple[FrenchBlock, ...]

    @property
    def row_count(self) -> int:
        """Total data rows over all blocks (monthly and annual)."""
        return sum(b.row_count for b in self.blocks)

    def block(self, slug: str) -> FrenchBlock:
        """The block with this slug (``KeyError`` if absent)."""
        for block in self.blocks:
            if block.slug == slug:
                return block
        raise KeyError(slug)

    def coverage_note(self) -> str:
        """``measured after parse: <first>..<last> monthly`` plus annual range and release."""
        monthly = [b for b in self.blocks if b.frequency == "monthly"]
        annual = [b for b in self.blocks if b.frequency == "annual"]
        if monthly:
            first = min(b.first_key for b in monthly)
            last = max(b.last_key for b in monthly)
            head = f"measured after parse: {_fmt_month(first)}..{_fmt_month(last)} monthly"
        else:
            head = "measured after parse: no monthly block"
        parts = [head]
        if annual:
            parts.append(
                f"annual {min(b.first_key for b in annual)}..{max(b.last_key for b in annual)}"
            )
        parts.append(f"release {self.release_id} CRSP database")
        parts.append(
            f"{len(self.blocks)} blocks, {self.row_count} data rows "
            f"({', '.join(f'{b.slug}={b.row_count}' for b in self.blocks)})"
        )
        parts.append(f"missing codes {list(self.missing_codes)} from {self.missing_codes_source}")
        anomalous = [b.slug for b in self.blocks if b.layout_anomaly is not None]
        if anomalous:
            parts.append(f"LAYOUT ANOMALY (ragged rows, extra unnamed fields) in {anomalous}")
        return "; ".join(parts)


def _fmt_month(key: str) -> str:
    return f"{key[:4]}-{key[4:6]}"


# --------------------------------------------------------------------------- small parsers


def parse_release_line(text: str) -> tuple[str, str]:
    """Find ``created [by] [using] the YYYYMM CRSP database`` and return ``(id, full line)``.

    Raises:
        ParseError: if no such line exists (the release must be identifiable to be frozen).
    """
    for raw in _LINE_SPLIT_RE.split(text):
        match = _RELEASE_RE.search(raw)
        if match is not None:
            return match.group(1), raw.strip()
    raise ParseError("no 'created ... <YYYYMM> CRSP database' release line found")


def parse_missing_codes(text: str) -> tuple[float, ...] | None:
    """The codes in 'Missing data are indicated by -99.99 or -999.' (whitespace-insensitive)."""
    match = _MISSING_RE.search(text)
    if match is None:
        return None
    return (float(match.group(1)), float(match.group(2)))


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.chunks.append(data)


def html_to_text(html_text: str) -> str:
    """Visible text of an HTML page with whitespace collapsed to single spaces."""
    parser = _TextExtractor()
    parser.feed(html_text)
    parser.close()
    return re.sub(r"\s+", " ", " ".join(parser.chunks)).strip()


@dataclass(frozen=True, slots=True)
class LibraryNotes:
    """Statements extracted from ``data_library.html`` that bear on the frozen release."""

    missing_codes: tuple[float, ...] | None
    fiz_ciz_sentences: tuple[str, ...]
    revision_sentences: tuple[str, ...]


def extract_library_notes(html_text: str) -> LibraryNotes:
    """Missing-code sentence, FIZ/CIZ sentences and revision sentences of the library page."""
    text = html_to_text(html_text)
    sentences = re.split(r"(?<=[.)])\s+", text)
    fiz_ciz = tuple(s for s in sentences if "FIZ" in s or "CIZ" in s)
    revision = tuple(
        s for s in sentences if "Historical returns can change" in s or "reconstruct the full" in s
    )
    return LibraryNotes(
        missing_codes=parse_missing_codes(text),
        fiz_ciz_sentences=fiz_ciz,
        revision_sentences=revision,
    )


_ANCHOR_RE: Final = re.compile(
    r'<a\s+href="(?P<href>[^"]+)"[^>]*>(?P<body>.*?)</a>', re.IGNORECASE | re.DOTALL
)


def discover_detail_urls(library_html: str, zip_names: tuple[str, ...]) -> dict[str, str]:
    """Map each ZIP name to the absolute URL of its 'Details' page, read from the library page.

    The 'Details' anchor is the first anchor with that text after the ZIP's own link and before
    the next line break of the listing. Nothing is guessed.

    Raises:
        DiscoveryError: if a ZIP link or its Details link cannot be found.
    """
    found: dict[str, str] = {}
    for zip_name in zip_names:
        marker = f'href="ftp/{zip_name}"'
        start = library_html.find(marker)
        if start < 0:
            raise DiscoveryError(f"{zip_name}: link not found on the data library page")
        end = library_html.find("<br", start)
        segment = library_html[start : end if end >= 0 else len(library_html)]
        for match in _ANCHOR_RE.finditer(segment):
            body = re.sub(r"<[^>]+>", "", match.group("body")).strip()
            href = match.group("href")
            if body.lower() == "details":
                if not href.startswith("Data_Library/") or ".." in href or "://" in href:
                    raise DiscoveryError(f"{zip_name}: unexpected Details link {href!r}")
                found[zip_name] = urljoin(FRENCH_BASE_URL, href)
                break
        else:
            raise DiscoveryError(f"{zip_name}: no Details link next to the download link")
    return found


# --------------------------------------------------------------------------- CSV parsing


@dataclass(slots=True)
class _RawBlock:
    title_lines: list[str]
    header_line: int
    header: str
    rows: list[tuple[int, str, list[str]]]


def _normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.strip()).lower()


def _parse_key(key: str, line_no: int) -> tuple[Frequency, date | int, int]:
    """``(frequency, frame key value, sortable ordinal)`` for a ``YYYYMM`` or ``YYYY`` key."""
    if len(key) == 6:
        year, month = int(key[:4]), int(key[4:])
        try:
            return "monthly", date(year, month, 1), year * 12 + month
        except ValueError:
            raise ParseError(f"line {line_no}: invalid month key {key!r}") from None
    return "annual", int(key), int(key)


def _split_blocks(
    lines: list[str],
) -> tuple[list[str], list[_RawBlock], list[str]]:
    """Walk the lines once; return (preamble lines, raw blocks, trailing text lines)."""
    loose: list[str] = []
    buffer: list[str] = []
    blocks: list[_RawBlock] = []
    current: _RawBlock | None = None
    preamble: list[str] | None = None
    for line_no, raw in enumerate(lines, start=1):
        line = raw.rstrip()
        if not line.strip():
            if current is not None:
                current = None
            else:
                loose.extend(buffer)
                buffer = []
            continue
        if line.startswith(","):
            if current is not None:
                raise ParseError(f"line {line_no}: block header without a preceding blank line")
            if preamble is None:
                preamble = list(loose)
                loose = []
            current = _RawBlock(
                title_lines=[t.strip() for t in buffer],
                header_line=line_no,
                header=line,
                rows=[],
            )
            blocks.append(current)
            buffer = []
        elif _KEY_RE.match(line):
            if current is None:
                raise ParseError(f"line {line_no}: data row outside any block")
            key_text, _, rest = line.partition(",")
            current.rows.append((line_no, key_text.strip(), [t.strip() for t in rest.split(",")]))
        else:
            if current is not None:
                raise ParseError(f"line {line_no}: text directly after data rows (no blank line)")
            buffer.append(line)
    if preamble is None:
        raise ParseError("no block header (line starting with ',') found")
    return preamble, blocks, [*loose, *buffer]


def _classify(title: str, index: int) -> tuple[UnitKind, Frequency | None]:
    normalized = _normalize_title(title)
    if normalized == "" and index != 0:
        raise ParseError(f"block {index}: untitled block after the first block")
    try:
        return _TITLE_TABLE[normalized]
    except KeyError:
        raise ParseError(
            f"block {index}: unknown block title {title!r}; add it to the title table with an "
            "explicit unit before parsing this layout"
        ) from None


def _build_block(
    raw: _RawBlock,
    index: int,
    codes: tuple[float, ...],
    seen_slugs: set[str],
) -> FrenchBlock:
    title = " ".join(raw.title_lines)
    unit_kind, expected_freq = _classify(title, index)
    header_fields = [f.strip() for f in raw.header.split(",")]
    if header_fields[0] != "":
        raise ParseError(f"line {raw.header_line}: header must start with an empty first field")
    columns = tuple(header_fields[1:])
    if not columns or any(c == "" for c in columns) or len(set(columns)) != len(columns):
        raise ParseError(f"line {raw.header_line}: invalid or duplicate column names {columns}")
    if not raw.rows:
        raise ParseError(f"line {raw.header_line}: block {title!r} has no data rows")

    ragged_allowed = _normalize_title(title) in _RAGGED_ALLOWED_TITLES
    width = max(len(tokens) for _, _, tokens in raw.rows)
    if not ragged_allowed:
        width = len(columns)
    extra_columns = tuple(f"unnamed_{k}" for k in range(len(columns) + 1, width + 1))
    all_columns = (*columns, *extra_columns)
    histogram: dict[int, int] = {}

    freq: Frequency | None = None
    keys: list[str] = []
    key_values: list[date | int] = []
    cells: dict[str, list[float | None]] = {c: [] for c in all_columns}
    missing_rows: list[tuple[str, str, float | None, MissingReason]] = []
    previous: int | None = None
    first_ordinal = 0
    last_ordinal = 0
    for line_no, key, tokens in raw.rows:
        row_freq, parsed_key, ordinal = _parse_key(key, line_no)
        if freq is None:
            freq = row_freq
        elif row_freq != freq:
            raise ParseError(f"line {line_no}: key width changes inside a block")
        if previous is not None and ordinal <= previous:
            raise ParseError(f"line {line_no}: keys not strictly increasing at {key!r}")
        if previous is None:
            first_ordinal = ordinal
        previous = ordinal
        last_ordinal = ordinal
        histogram[len(tokens)] = histogram.get(len(tokens), 0) + 1
        if len(tokens) != len(columns) and not (ragged_allowed and len(tokens) >= len(columns)):
            raise ParseError(
                f"line {line_no}: {len(tokens)} fields, header has {len(columns)} columns"
            )
        keys.append(key)
        key_values.append(parsed_key)
        for position, column in enumerate(all_columns):
            if position >= len(tokens):
                # Ragged short row: the field is structurally absent, not a French missing code.
                missing_rows.append((key, column, None, MissingReason.SCHEMA_ERROR))
                cells[column].append(None)
                continue
            token = tokens[position]
            value = _parse_cell(token, line_no, column, unit_kind, codes)
            if value is None:
                missing_rows.append((key, column, float(token), MissingReason.UNKNOWN))
            cells[column].append(value)
    if freq is None:  # unreachable: rows is non-empty
        raise ParseError(f"line {raw.header_line}: block {title!r} has no data rows")
    if expected_freq is not None and expected_freq != freq:
        raise ParseError(f"block {title!r}: keys are {freq} but the title says {expected_freq}")

    key_name = "month" if freq == "monthly" else "year"
    if key_name in columns:
        raise ParseError(f"column name {key_name!r} collides with the key column")
    value_dtype = pl.Int64 if unit_kind == "count" else pl.Float64
    schema: dict[str, pl.DataType | type[pl.DataType]] = {
        key_name: pl.Date if freq == "monthly" else pl.Int32
    }
    data: dict[str, list[object]] = {key_name: list(key_values)}
    for column in all_columns:
        schema[column] = value_dtype
        data[column] = [
            None if v is None else (int(v) if unit_kind == "count" else v) for v in cells[column]
        ]
    frame = pl.DataFrame(data, schema=schema)

    unit_frame: UnitFrame
    if unit_kind == "return_percent":
        unit_frame = percent_to_decimal(mark_percent(frame, all_columns))  # the one conversion
    elif unit_kind == "count":
        unit_frame = UnitFrame(frame=frame, unit=ValueUnit.COUNT, value_columns=all_columns)
    else:
        unit_frame = UnitFrame(frame=frame, unit=ValueUnit.UNSPECIFIED, value_columns=all_columns)

    missing = pl.DataFrame(
        {
            "key": [m[0] for m in missing_rows],
            "column": [m[1] for m in missing_rows],
            "raw_value": [m[2] for m in missing_rows],
            "reason": [m[3].value for m in missing_rows],
        },
        schema={
            "key": pl.String,
            "column": pl.String,
            "raw_value": pl.Float64,
            "reason": pl.String,
        },
    )

    slug = _SLUG_RE.sub("_", _normalize_title(title)).strip("_") or "monthly"
    if slug in seen_slugs:
        raise ParseError(f"duplicate block title {title!r}")
    seen_slugs.add(slug)

    gap_count = 0
    if freq == "monthly":
        gap_count = (last_ordinal - first_ordinal + 1) - len(keys)
    anomaly: str | None = None
    if extra_columns or len({n for n in histogram if n != len(columns)}) > 0:
        anomaly = (
            f"data rows have {sorted(histogram)} fields but the header names {len(columns)} "
            f"columns; fields beyond the header are kept as {list(extra_columns)} (meaning "
            "unknown, do not use without review); absent trailing fields are null with reason "
            "schema_error"
        )
    return FrenchBlock(
        index=index,
        title=title,
        slug=slug,
        frequency=freq,
        unit_kind=unit_kind,
        columns=columns,
        values=unit_frame,
        missing=missing,
        header_line=raw.header_line,
        first_key=keys[0],
        last_key=keys[-1],
        row_count=len(keys),
        gap_count=gap_count,
        extra_columns=extra_columns,
        field_count_histogram=tuple(sorted(histogram.items())),
        layout_anomaly=anomaly,
    )


def _parse_cell(
    token: str,
    line_no: int,
    column: str,
    unit_kind: UnitKind,
    codes: tuple[float, ...],
) -> float | None:
    """One cell: the float, or ``None`` for a confirmed missing code (reason ``unknown``)."""
    try:
        value = float(token)
    except ValueError:
        raise ParseError(f"line {line_no}, column {column!r}: non-numeric cell {token!r}") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise ParseError(f"line {line_no}, column {column!r}: non-finite cell {token!r}")
    if value in codes:
        return None
    if value in _SUSPECT_SENTINELS:
        raise ParseError(
            f"line {line_no}, column {column!r}: value {token!r} looks like a missing-data code "
            "but the code is not confirmed by the file or the library page"
        )
    if unit_kind == "return_percent" and value <= _RETURN_PERCENT_FLOOR:
        raise ParseError(
            f"line {line_no}, column {column!r}: return {token!r} percent is at or below -100"
        )
    if unit_kind in ("count", "unspecified") and value < 0:
        raise ParseError(f"line {line_no}, column {column!r}: negative value {token!r}")
    if unit_kind == "count" and not value.is_integer():
        raise ParseError(f"line {line_no}, column {column!r}: non-integer count {token!r}")
    return value


def parse_french_csv(
    text: str,
    *,
    zip_name: str = "",
    csv_name: str = "",
    fallback_missing_codes: tuple[float, ...] | None = None,
) -> ParsedFrenchFile:
    """Split a French CSV into its blocks exactly and convert percent returns to decimals once.

    Args:
        text: The decoded CSV text (CRLF or LF).
        zip_name: Name of the ZIP it came from (metadata only).
        csv_name: Name of the CSV member (metadata only).
        fallback_missing_codes: Codes confirmed by the library page, used only when the file
            preamble does not state them.

    Raises:
        ParseError: on any layout deviation (see the design document, section 7).
    """
    lines = _LINE_SPLIT_RE.split(text)
    preamble_lines, raw_blocks, trailing = _split_blocks(lines)
    preamble = "\n".join(line.rstrip() for line in preamble_lines)
    release_id, release_line = parse_release_line(preamble)

    trailing_text = [t.strip() for t in trailing if t.strip()]
    if len(trailing_text) != 1 or not trailing_text[0].lower().startswith("copyright"):
        raise ParseError(
            f"expected exactly one trailing 'Copyright ...' line, found {trailing_text!r}"
        )
    copyright_line = trailing_text[0]

    file_codes = parse_missing_codes(preamble)
    codes: tuple[float, ...]
    source: Literal["file_preamble", "data_library_note", "none"]
    if file_codes is not None:
        codes, source = file_codes, "file_preamble"
    elif fallback_missing_codes is not None:
        codes, source = fallback_missing_codes, "data_library_note"
    else:
        codes, source = (), "none"

    seen: set[str] = set()
    blocks = tuple(_build_block(raw, i, codes, seen) for i, raw in enumerate(raw_blocks))
    return ParsedFrenchFile(
        zip_name=zip_name,
        csv_name=csv_name,
        release_id=release_id,
        release_line=release_line,
        copyright_line=copyright_line,
        preamble=preamble,
        missing_codes=codes,
        missing_codes_source=source,
        blocks=blocks,
    )


def parse_french_zip(
    zip_bytes: bytes,
    spec: FrenchFileSpec,
    *,
    fallback_missing_codes: tuple[float, ...] | None = None,
) -> ParsedFrenchFile:
    """Parse a French ZIP entirely in memory (no member is ever extracted to disk).

    Raises:
        ParseError: bad ZIP, wrong member layout, oversize member, or any CSV deviation.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise ParseError(f"{spec.zip_name}: not a ZIP archive") from None
    with archive:
        infos = archive.infolist()
        if len(infos) != 1:
            raise ParseError(f"{spec.zip_name}: expected exactly one member, found {len(infos)}")
        info = infos[0]
        name = info.filename
        if name != spec.csv_name or "/" in name or "\\" in name or ".." in name:
            raise ParseError(
                f"{spec.zip_name}: unexpected member name {name!r}, expected {spec.csv_name!r}"
            )
        if info.file_size > MAX_UNCOMPRESSED_BYTES:
            raise ParseError(f"{spec.zip_name}: member declares {info.file_size} bytes, too large")
        with archive.open(info) as member:
            raw = member.read(MAX_UNCOMPRESSED_BYTES + 1)
    if len(raw) > MAX_UNCOMPRESSED_BYTES:
        raise ParseError(f"{spec.zip_name}: member exceeds {MAX_UNCOMPRESSED_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ParseError(f"{spec.zip_name}: member is not valid UTF-8/ASCII text") from None
    parsed = parse_french_csv(
        text,
        zip_name=spec.zip_name,
        csv_name=spec.csv_name,
        fallback_missing_codes=fallback_missing_codes,
    )
    first = parsed.blocks[0]
    if first.columns != spec.first_block_columns:
        raise ParseError(
            f"{spec.zip_name}: first block columns {first.columns} differ from the expected "
            f"{spec.first_block_columns}"
        )
    return parsed


# --------------------------------------------------------------------------- acquisition


@dataclass(frozen=True, slots=True)
class FrenchItem:
    """One acquired file."""

    kind: Literal["zip", "html"]
    name: str
    snapshot: SourceSnapshot
    parsed: ParsedFrenchFile | None


@dataclass(frozen=True, slots=True)
class FrenchAcquisition:
    """Everything one French acquisition run produced."""

    items: tuple[FrenchItem, ...]
    library_notes: LibraryNotes
    detail_urls: dict[str, str]


def _last_segment(url: str) -> str:
    return urlsplit(url).path.rsplit("/", 1)[-1]


def acquire_french(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> FrenchAcquisition:
    """Download the four ZIPs and their documentation pages into the raw zone.

    A parse failure still ingests the raw bytes (failed results are kept) with a coverage note
    saying so, then re-raises.
    """
    items: list[FrenchItem] = []

    def ingest_html(url: str) -> tuple[bytes, SourceSnapshot]:
        response = client.get(url)
        fetched = now()
        snapshot = store.ingest_file(
            "french",
            response.content,
            url=url,
            fetched_at_utc=fetched,
            schema_version=SCHEMA_VERSION_HTML,
            license_note=FRENCH_LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note="not applicable: documentation page (not a data series)",
            original_filename=_last_segment(url),
            row_count=None,
        )
        items.append(FrenchItem("html", _last_segment(url), snapshot, None))
        return response.content, snapshot

    library_bytes, _ = ingest_html(DATA_LIBRARY_URL)
    library_html = library_bytes.decode("utf-8", errors="replace")
    notes = extract_library_notes(library_html)
    detail_urls = discover_detail_urls(library_html, tuple(s.zip_name for s in FRENCH_FILES))

    for spec in FRENCH_FILES:
        response = client.get(spec.url)
        fetched = now()
        try:
            parsed = parse_french_zip(
                response.content, spec, fallback_missing_codes=notes.missing_codes
            )
        except Exception as exc:
            store.ingest_file(
                "french",
                response.content,
                url=spec.url,
                fetched_at_utc=fetched,
                schema_version=SCHEMA_VERSION_ZIP,
                license_note=FRENCH_LICENSE_NOTE,
                adapter_commit=adapter_commit,
                coverage_note=f"PARSE FAILED: {type(exc).__name__}: {exc}; coverage not measured",
                original_filename=spec.zip_name,
                row_count=None,
            )
            raise
        snapshot = store.ingest_file(
            "french",
            response.content,
            url=spec.url,
            fetched_at_utc=fetched,
            schema_version=SCHEMA_VERSION_ZIP,
            license_note=FRENCH_LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=parsed.coverage_note(),
            original_filename=spec.zip_name,
            row_count=parsed.row_count,
        )
        _LOG.info("ingested %s as %s", spec.zip_name, snapshot.snapshot_id)
        items.append(FrenchItem("zip", spec.zip_name, snapshot, parsed))

    for url in detail_urls.values():
        ingest_html(url)
    return FrenchAcquisition(items=tuple(items), library_notes=notes, detail_urls=detail_urls)
