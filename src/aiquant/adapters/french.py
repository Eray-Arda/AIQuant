"""Kenneth R. French Data Library: frozen benchmark acquisition and exact CSV block parsing.

Guide basis: [G p.5] step 5 ("Download one fixed release of French momentum, five-factor and
relevant sorted-portfolio files ... Preserve downloaded metadata and sign/weight conventions"),
[G p.12] ("convert percentage returns to decimal exactly once", "A published long-short factor
should not have the risk-free rate subtracted a second time", "Freeze the release"), [G p.37]
[S4]-[S6]. Design: ``specs/wp5_design.md`` sections 2.1, 4.3-4.4, 5.

Each ZIP is ingested unchanged as its own raw snapshot; parsing happens in memory (members are
never extracted to disk). Percent returns become decimals exactly once inside the parser.

Benchmark frames have no ``available_at`` and must never feed decision logic (see
``aiquant.adapters``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Final, Literal
from urllib.parse import urljoin, urlsplit

import polars as pl

from aiquant.adapters.errors import (
    ConventionError,
    DiscoveryError,
    ParseError,
    QuarantinedBlockError,
)
from aiquant.adapters.http import HttpClient, HttpResponse
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.units import (
    SeriesConvention,
    UnitFrame,
    ValueUnit,
    mark_percent,
    percent_to_decimal,
)
from aiquant.adapters.ziputil import MAX_UNCOMPRESSED_BYTES, read_single_member_text
from aiquant.registry.sqlite_events import SourceSnapshot
from aiquant.storage.reasons import MissingReason
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "DATA_LIBRARY_URL",
    "FACTOR_CONVENTIONS",
    "FRENCH_ALLOWED_HOSTS",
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
# Redirects are followed only within this host (observed: no redirect on any French URL).
FRENCH_ALLOWED_HOSTS: Final = frozenset({"mba.tuck.dartmouth.edu"})
DATA_LIBRARY_URL: Final = FRENCH_BASE_URL + "data_library.html"
_FTP_URL: Final = FRENCH_BASE_URL + "ftp/"

FRENCH_LICENSE_NOTE: Final = (
    "Copyright Eugene F. Fama and Kenneth R. French (as printed in the file/page). No usage terms "
    "published on the data library page or in the files at 2026-10-04; redistribution/quotation "
    "terms unverified; raw data not committed ([G p.4], docs/data_license_register.md)."
)

SCHEMA_VERSION_ZIP: Final = "french-csv-blocks-v1"
SCHEMA_VERSION_HTML: Final = "html-page-v1"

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
# for these titles; elsewhere a field-count mismatch raises. A ragged block is QUARANTINED: the
# mapping of its fields to the header names is UNKNOWN upstream, so it exposes only raw positional
# columns ``field_1..field_N`` and refuses name-based access. See specs/wp5_design.md section 2.1.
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

_LONG_ONLY = SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN
_FACTOR = SeriesConvention.FACTOR_OR_LONG_SHORT
_NOT_RETURN = SeriesConvention.NOT_A_RETURN
_UNSPEC = SeriesConvention.UNSPECIFIED

# Title (normalized: lower case, single spaces) -> (unit kind, expected frequency or None, series
# convention). The untitled and "Annual Factors" blocks of the factor files hold published factors
# (Mkt-RF is already excess, SMB/HML/RMW/CMA/Mom are long-short, RF is the risk-free rate): none of
# them may be RF-adjusted. Only the average portfolio-return blocks are long-only returns.
_TITLE_TABLE: Final[dict[str, tuple[UnitKind, Frequency | None, SeriesConvention]]] = {
    "": ("return_percent", None, _FACTOR),
    "annual factors: january-december": ("return_percent", "annual", _FACTOR),
    "average value weighted returns -- monthly": ("return_percent", "monthly", _LONG_ONLY),
    "average equal weighted returns -- monthly": ("return_percent", "monthly", _LONG_ONLY),
    "average value weighted returns -- annual": ("return_percent", "annual", _LONG_ONLY),
    "average equal weighted returns -- annual": ("return_percent", "annual", _LONG_ONLY),
    "number of firms in portfolios": ("count", "monthly", _NOT_RETURN),
    "average firm size": ("unspecified", "monthly", _NOT_RETURN),
    "equally-weighted average of prior returns": ("return_percent", "monthly", _UNSPEC),
    "value-weighted average of prior returns": ("return_percent", "monthly", _UNSPEC),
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


def excess_return_over_rf(
    returns: UnitFrame, column: str, rf: UnitFrame, rf_column: str = "RF"
) -> pl.Series:
    """``returns[column] - rf[rf_column]`` for a long-only portfolio return; refuses all else.

    This is an allow-list: only a decimal frame tagged ``LONG_ONLY_PORTFOLIO_RETURN`` may be
    RF-adjusted. Mkt-RF is already excess; SMB, HML, RMW, CMA and Mom are long-short, zero-cost
    spreads; every other French, OSAP or JKP series is either one of those or of unknown kind,
    and subtracting RF would subtract it a second time or without a basis [G p.12]. The two
    frames are aligned on their ``month`` (or ``year``) key by a left join; a key without an RF
    value gives null (missing is never zero).

    Raises:
        ConventionError: the frame is not a decimal long-only portfolio return, the column is
            not one of its value columns, ``rf_column`` is not a published risk-free column in
            decimals, or the key columns differ.
    """
    if returns.convention is not SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN:
        raise ConventionError(
            f"refusing to subtract RF from {column!r}: series convention is "
            f"{returns.convention.value!r}; only long_only_portfolio_return frames may be "
            "RF-adjusted (factor and long-short series are never RF-adjusted)"
        )
    if column not in returns.value_columns:
        raise ConventionError(f"refusing to subtract RF: {column!r} is not a value column")
    if returns.unit is not ValueUnit.DECIMAL:
        raise ConventionError(
            f"refusing to subtract RF from {column!r}: unit is {returns.unit.value!r}, not decimal"
        )
    risk_free = FACTOR_CONVENTIONS.get(rf_column)
    if (
        risk_free is None
        or risk_free.kind != "risk_free_rate"
        or rf_column not in rf.value_columns
        or rf.unit is not ValueUnit.DECIMAL
    ):
        raise ConventionError(
            f"refusing to subtract RF: {rf_column!r} is not a decimal risk-free value column"
        )
    key = "month" if "month" in returns.frame.columns else "year"
    if key not in rf.frame.columns:
        raise ConventionError(f"refusing to subtract RF: the RF frame has no {key!r} key")
    joined = returns.frame.select(key, column).join(
        rf.frame.select(key, rf_column), on=key, how="left", maintain_order="left"
    )
    values = [
        None if r is None or f is None else r - f
        for r, f in zip(joined[column].to_list(), joined[rf_column].to_list(), strict=True)
    ]
    return pl.Series(column, values, dtype=pl.Float64)


# --------------------------------------------------------------------------- parse results


@dataclass(frozen=True, slots=True)
class FrenchBlock:
    """One block of a French CSV (title kept verbatim).

    A block with ``layout_anomaly`` is QUARANTINED: its rows have a different number of fields
    than its header, and the mapping of fields to header names is UNKNOWN upstream. It exposes
    only the raw positional columns ``field_1..field_N`` (``columns``; ``header_columns`` keeps
    the header text as provenance only). ``frame``, ``values`` and :meth:`get_frame` raise
    :class:`QuarantinedBlockError` unless ``allow_quarantined=True`` is passed explicitly, and
    even then return positional fields only.
    """

    index: int
    title: str
    slug: str
    frequency: Frequency
    unit_kind: UnitKind
    columns: tuple[str, ...]
    header_columns: tuple[str, ...]
    unit_frame: UnitFrame
    missing: pl.DataFrame
    header_line: int
    first_key: str
    last_key: str
    row_count: int
    gap_count: int
    field_count_histogram: tuple[tuple[int, int], ...]
    layout_anomaly: str | None

    @property
    def quarantined(self) -> bool:
        """True when the header-to-field mapping of this block is unknown."""
        return self.layout_anomaly is not None

    @property
    def unit(self) -> ValueUnit:
        """Unit of the value columns (metadata; safe on a quarantined block)."""
        return self.unit_frame.unit

    def get_values(self, *, allow_quarantined: bool = False) -> UnitFrame:
        """The unit-tagged frame; a quarantined block needs an explicit ``allow_quarantined``.

        Raises:
            QuarantinedBlockError: the block is quarantined and ``allow_quarantined`` is false.
        """
        if self.quarantined and not allow_quarantined:
            raise QuarantinedBlockError(
                f"block {self.title!r} is quarantined (layout anomaly: header-to-field mapping "
                "unknown upstream); pass allow_quarantined=True to read its positional "
                "field_1..field_N columns, never by header name"
            )
        return self.unit_frame

    def get_frame(self, *, allow_quarantined: bool = False) -> pl.DataFrame:
        """The typed frame (``month``/``year`` key plus value columns); see :meth:`get_values`."""
        return self.get_values(allow_quarantined=allow_quarantined).frame

    @property
    def values(self) -> UnitFrame:
        """The unit-tagged frame (raises for a quarantined block)."""
        return self.get_values()

    @property
    def frame(self) -> pl.DataFrame:
        """The typed frame (raises for a quarantined block)."""
        return self.get_frame()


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
        anomalous = [b.slug for b in self.blocks if b.quarantined]
        if anomalous:
            parts.append(
                f"LAYOUT ANOMALY (ragged rows) in {anomalous}: QUARANTINED, header-to-field "
                "mapping UNKNOWN upstream, positional field_1..field_N only"
            )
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


_BLOCK_TAGS: Final = frozenset(
    {
        "p", "div", "table", "tr", "td", "th", "ul", "ol", "li", "hr", "h1", "h2", "h3", "h4",
        "h5", "h6", "body", "html", "head", "title",
    }
)  # fmt: skip


class _TextExtractor(HTMLParser):
    """Visible text, kept both flat (``chunks``) and as block-level paragraphs.

    A paragraph is the run of text between block-level tag boundaries (``p``, ``div``, table
    cells, list items, headings, ...). ``br`` does not end a paragraph. The real library page
    leaves ``<p>`` unclosed, so a new ``<p>`` start tag ends the previous paragraph.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.chunks: list[str] = []
        self.paragraphs: list[str] = []
        self._current: list[str] = []

    def flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._current)).strip()
        if text:
            self.paragraphs.append(text)
        self._current = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "br":
            self._current.append(" ")
        elif tag in _BLOCK_TAGS:
            self.flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.chunks.append(data)
            self._current.append(data)


def _extract(html_text: str) -> _TextExtractor:
    parser = _TextExtractor()
    parser.feed(html_text)
    parser.close()
    parser.flush()
    return parser


def html_to_text(html_text: str) -> str:
    """Visible text of an HTML page with whitespace collapsed to single spaces."""
    return re.sub(r"\s+", " ", " ".join(_extract(html_text).chunks)).strip()


@dataclass(frozen=True, slots=True)
class LibraryNotes:
    """Statements extracted from ``data_library.html`` that bear on the frozen release.

    The FIZ/CIZ and revision statements are whole paragraphs (whitespace-collapsed), never
    fragments cut at punctuation: "(FIZ)" appears in the middle of sentences.
    """

    missing_codes: tuple[float, ...] | None
    fiz_ciz_paragraphs: tuple[str, ...]
    revision_paragraphs: tuple[str, ...]


def extract_library_notes(html_text: str) -> LibraryNotes:
    """Missing-code sentence, full FIZ/CIZ paragraph(s) and revision paragraph(s) of the page."""
    parsed = _extract(html_text)
    text = re.sub(r"\s+", " ", " ".join(parsed.chunks)).strip()
    fiz_ciz = tuple(
        para for para in parsed.paragraphs if re.search(r"\b(?:FIZ|CIZ)\b", para) is not None
    )
    revision = tuple(
        para
        for para in parsed.paragraphs
        if "Historical returns can change" in para or "reconstruct the full" in para
    )
    return LibraryNotes(
        missing_codes=parse_missing_codes(text),
        fiz_ciz_paragraphs=fiz_ciz,
        revision_paragraphs=revision,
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


def _classify(title: str, index: int) -> tuple[UnitKind, Frequency | None, SeriesConvention]:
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
    unit_kind, expected_freq, convention = _classify(title, index)
    header_fields = [f.strip() for f in raw.header.split(",")]
    if header_fields[0] != "":
        raise ParseError(f"line {raw.header_line}: header must start with an empty first field")
    columns = tuple(header_fields[1:])
    if not columns or any(c == "" for c in columns) or len(set(columns)) != len(columns):
        raise ParseError(f"line {raw.header_line}: invalid or duplicate column names {columns}")
    if not raw.rows:
        raise ParseError(f"line {raw.header_line}: block {title!r} has no data rows")

    ragged_allowed = _normalize_title(title) in _RAGGED_ALLOWED_TITLES
    widths = {len(tokens) for _, _, tokens in raw.rows}
    # A ragged block is quarantined: no header-derived names, raw positional fields only.
    quarantined = ragged_allowed and widths != {len(columns)}
    all_columns = tuple(f"field_{k}" for k in range(1, max(widths) + 1)) if quarantined else columns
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

    if quarantined:
        convention = SeriesConvention.UNSPECIFIED  # an unmapped block is never RF-adjustable
    unit_frame: UnitFrame
    if unit_kind == "return_percent":
        # the one conversion
        unit_frame = percent_to_decimal(mark_percent(frame, all_columns, convention))
    elif unit_kind == "count":
        unit_frame = UnitFrame(
            frame=frame, unit=ValueUnit.COUNT, value_columns=all_columns, convention=convention
        )
    else:
        unit_frame = UnitFrame(
            frame=frame,
            unit=ValueUnit.UNSPECIFIED,
            value_columns=all_columns,
            convention=convention,
        )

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
    if quarantined:
        anomaly = (
            f"data rows have {sorted(histogram)} fields but the header names {len(columns)} "
            "columns; the mapping of fields to header names is UNKNOWN upstream (see "
            "specs/wp5_design.md section 2.1), so only the raw positional columns "
            f"{all_columns[0]}..{all_columns[-1]} are kept and name-based access is refused "
            "unless allow_quarantined=True; absent trailing fields are null with reason "
            "schema_error"
        )
    return FrenchBlock(
        index=index,
        title=title,
        slug=slug,
        frequency=freq,
        unit_kind=unit_kind,
        columns=all_columns,
        header_columns=columns,
        unit_frame=unit_frame,
        missing=missing,
        header_line=raw.header_line,
        first_key=keys[0],
        last_key=keys[-1],
        row_count=len(keys),
        gap_count=gap_count,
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
    text = read_single_member_text(
        zip_bytes, spec.csv_name, spec.zip_name, max_bytes=MAX_UNCOMPRESSED_BYTES
    )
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


def _library_coverage(notes: LibraryNotes, response: HttpResponse) -> str:
    """Coverage note of the library page: the full FIZ/CIZ and revision paragraphs and the
    transfer facts (final URL, ETag, Last-Modified)."""
    parts = ["not applicable: documentation page (not a data series)"]
    for label, paragraphs in (
        ("FIZ/CIZ paragraph", notes.fiz_ciz_paragraphs),
        ("revision paragraph", notes.revision_paragraphs),
    ):
        for number, paragraph in enumerate(paragraphs, start=1):
            parts.append(f"{label} {number} (full text): {paragraph}")
    parts.append(response.transfer_note())
    return "; ".join(parts)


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

    def ingest_html(url: str, coverage: Callable[[HttpResponse], str]) -> HttpResponse:
        response = client.get(url, allowed_hosts=FRENCH_ALLOWED_HOSTS)
        fetched = now()
        snapshot = store.ingest_file(
            "french",
            response.content,
            url=url,
            fetched_at_utc=fetched,
            schema_version=SCHEMA_VERSION_HTML,
            license_note=FRENCH_LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=coverage(response),
            original_filename=_last_segment(url),
            row_count=None,
        )
        items.append(FrenchItem("html", _last_segment(url), snapshot, None))
        return response

    def page_note(response: HttpResponse) -> str:
        return f"not applicable: documentation page (not a data series); {response.transfer_note()}"

    # The library page's own coverage note carries the FIZ/CIZ paragraphs, which are only known
    # after the page is read; parse first, ingest with the finished note.
    library_response = client.get(DATA_LIBRARY_URL, allowed_hosts=FRENCH_ALLOWED_HOSTS)
    library_html = library_response.content.decode("utf-8", errors="replace")
    notes = extract_library_notes(library_html)
    library_snapshot = store.ingest_file(
        "french",
        library_response.content,
        url=DATA_LIBRARY_URL,
        fetched_at_utc=now(),
        schema_version=SCHEMA_VERSION_HTML,
        license_note=FRENCH_LICENSE_NOTE,
        adapter_commit=adapter_commit,
        coverage_note=_library_coverage(notes, library_response),
        original_filename=_last_segment(DATA_LIBRARY_URL),
        row_count=None,
    )
    items.append(FrenchItem("html", _last_segment(DATA_LIBRARY_URL), library_snapshot, None))
    detail_urls = discover_detail_urls(library_html, tuple(s.zip_name for s in FRENCH_FILES))

    for spec in FRENCH_FILES:
        response = client.get(spec.url, allowed_hosts=FRENCH_ALLOWED_HOSTS)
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
                coverage_note=(
                    f"PARSE FAILED: {type(exc).__name__}: {exc}; coverage not measured; "
                    f"{response.transfer_note()}"
                ),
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
            coverage_note=f"{parsed.coverage_note()}; {response.transfer_note()}",
            original_filename=spec.zip_name,
            row_count=parsed.row_count,
        )
        _LOG.info("ingested %s as %s", spec.zip_name, snapshot.snapshot_id)
        items.append(FrenchItem("zip", spec.zip_name, snapshot, parsed))

    for url in detail_urls.values():
        ingest_html(url, page_note)
    return FrenchAcquisition(items=tuple(items), library_notes=notes, detail_urls=detail_urls)
