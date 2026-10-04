"""Open Source Asset Pricing (Chen and Zimmermann): definitions and published portfolios.

Guide basis: [G p.5] step 5 (OSAP definitions and selected portfolios), [G p.12] (OSAP
characteristics do not supply an identifier map), [G p.37-38] [S7] (version 2.0.0, October 2025
release; 212 predictor portfolio-return series). Design: ``specs/wp5_design.md`` section 2.2.

Investigation result: the public data page links Google Drive files that need no credentials
(this is what ``openassetpricing==0.0.2`` scrapes). Only the three CRSP characteristics (Price,
Size, STreversal) need a WRDS account; that path raises :class:`NotPubliclyAvailableError`. The
GPLv2 package is not imported: links are discovered from the data page with the shared client.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Final

import polars as pl

from aiquant.adapters.errors import DiscoveryError, NotPubliclyAvailableError, ParseError
from aiquant.adapters.http import HttpClient, HttpResponse
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.units import UnitFrame, mark_percent, percent_to_decimal
from aiquant.registry.sqlite_events import SourceSnapshot
from aiquant.storage.reasons import MissingReason
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "OSAP_DATA_PAGE_URL",
    "OSAP_LICENSE_NOTE",
    "OSAP_RELEASE",
    "OSAP_SELECTED_SIGNALS",
    "OsapAcquisition",
    "OsapItem",
    "OsapLsWide",
    "PortsFullSummary",
    "acquire_osap",
    "discover_osap_links",
    "fetch_osap_crsp_characteristics",
    "parse_osap_ls_wide",
    "parse_osap_signal_doc",
    "scan_osap_ports_full",
]

_LOG: Final = logging.getLogger("aiquant.adapters.osap")

OSAP_DATA_PAGE_URL: Final = "https://www.openassetpricing.com/data/"
OSAP_RELEASE: Final = "2.0.0"
OSAP_PACKAGE_PIN: Final = "openassetpricing==0.0.2"
_DRIVE_DOWNLOAD: Final = "https://drive.google.com/uc?id="

OSAP_LICENSE_NOTE: Final = (
    "Open Source Asset Pricing (Chen and Zimmermann), data release 2.0.0 (October 2025) per the "
    "data page and [G p.38]; the page states no data license and asks for citation of the paper; "
    "code repository is GPLv2; redistribution terms unverified; raw data not committed "
    "(docs/data_license_register.md)."
)

# Signals recorded for the later momentum / low-risk / value / profitability / investment
# comparisons. Names were checked against the downloaded SignalDoc.csv and PredictorLSretWide.csv
# header at acquisition (nothing guessed); acquisition re-checks them on every run.
OSAP_SELECTED_SIGNALS: Final[tuple[str, ...]] = (
    "Mom12m",
    "Mom6m",
    "IdioVol3F",
    "RealizedVol",
    "BetaFP",
    "Beta",
    "BM",
    "BMdec",
    "OperProf",
    "GP",
    "AssetGrowth",
    "Investment",
)

_SIGNAL_DOC_COLUMNS: Final = (
    "Acronym",
    "Cat.Signal",
    "LongDescription",
    "Sign",
    "Stock Weight",
    "LS Quantile",
    "Quantile Filter",
    "Portfolio Period",
    "Start Month",
    "Filter",
    "SampleStartYear",
    "SampleEndYear",
)

# (key, anchor text prefix, expected file name)
_LINK_TARGETS: Final = (
    ("signal_doc", "Signal Documentation csv file", "SignalDoc.csv"),
    (
        "ls_wide",
        "Monthly long-short returns of 212 predictors following OPs (wide csv)",
        "PredictorLSretWide.csv",
    ),
    (
        "ports_full",
        "All 212 predictor portfolio sort csvs in a single file",
        "PredictorPortsFull.csv",
    ),
)
_DRIVE_FILE_RE: Final = re.compile(r"^https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)/")
_RELEASE_RE: Final = re.compile(r"current data release is version (\d+\.\d+\.\d+)", re.IGNORECASE)
_NA_TOKENS: Final = frozenset({"NA", ""})


class _AnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self.text_chunks: list[str] = []
        self._href: str | None = None
        self._text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "a" and self._href is not None:
            self.anchors.append((self._href, re.sub(r"\s+", " ", "".join(self._text)).strip()))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.text_chunks.append(data)
        if self._href is not None:
            self._text.append(data)


def discover_osap_links(page_html: str) -> tuple[str, dict[str, tuple[str, str]]]:
    """Read the release number and the Drive file links from the OSAP data page.

    Returns:
        ``(release, {key: (download_url, expected_file_name)})``.

    Raises:
        DiscoveryError: if the page lists a release other than the pinned one, or a link or its
            Drive file id cannot be found.
    """
    collector = _AnchorCollector()
    collector.feed(page_html)
    collector.close()
    page_text = re.sub(r"\s+", " ", " ".join(collector.text_chunks))
    release_match = _RELEASE_RE.search(page_text)
    if release_match is None:
        raise DiscoveryError("OSAP data page does not state 'current data release is version X'")
    release = release_match.group(1)
    if release != OSAP_RELEASE:
        raise DiscoveryError(
            f"OSAP data page lists release {release}; this adapter is pinned to {OSAP_RELEASE}. "
            "A new release is a new decision, not a silent refresh."
        )
    links: dict[str, tuple[str, str]] = {}
    for key, prefix, file_name in _LINK_TARGETS:
        for href, text in collector.anchors:
            if text.startswith(prefix):
                match = _DRIVE_FILE_RE.match(href)
                if match is None:
                    raise DiscoveryError(f"OSAP link for {key!r} is not a Drive file link")
                links[key] = (_DRIVE_DOWNLOAD + match.group(1), file_name)
                break
        else:
            raise DiscoveryError(f"OSAP data page has no link with text starting {prefix!r}")
    return release, links


def fetch_osap_crsp_characteristics() -> None:
    """Price, Size and STreversal come from CRSP through WRDS; no public download exists.

    Raises:
        NotPubliclyAvailableError: always. ``openassetpricing==0.0.2`` opens ``wrds.Connection()``
            for these three series, which needs a WRDS account; nothing is fabricated.
    """
    raise NotPubliclyAvailableError(
        "OSAP Price, Size and STreversal characteristics are built from CRSP via WRDS "
        "(subscription and credentials required); not publicly downloadable"
    )


def _ensure_not_html(response: HttpResponse, file_name: str) -> None:
    head = response.content[:512].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")):
        raise NotPubliclyAvailableError(
            f"{file_name}: Google Drive returned an HTML page (confirmation, quota or login) "
            "instead of the file; not downloadable without interaction"
        )
    disposition = response.content_disposition or ""
    if file_name not in disposition:
        raise DiscoveryError(
            f"{file_name}: response content-disposition {disposition!r} names a different file"
        )


# --------------------------------------------------------------------------- parsers


def _csv_reader(content: bytes) -> Iterator[list[str]]:
    return csv.reader(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8", newline=""))


def parse_osap_signal_doc(content: bytes, signals: tuple[str, ...]) -> pl.DataFrame:
    """Selected rows of ``SignalDoc.csv`` with the sign/weight convention columns (strings).

    Raises:
        ParseError: if a required column or a selected signal is absent.
    """
    reader = csv.DictReader(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8", newline=""))
    fields = reader.fieldnames or []
    missing_cols = [c for c in _SIGNAL_DOC_COLUMNS if c not in fields]
    if missing_cols:
        raise ParseError(f"SignalDoc.csv lacks columns {missing_cols}")
    by_acronym: dict[str, dict[str, str]] = {}
    for row in reader:
        acronym = row["Acronym"]
        if acronym in by_acronym:
            raise ParseError(f"SignalDoc.csv: duplicate Acronym {acronym!r}")
        by_acronym[acronym] = {c: row[c] for c in _SIGNAL_DOC_COLUMNS}
    absent = [s for s in signals if s not in by_acronym]
    if absent:
        raise ParseError(f"SignalDoc.csv lacks selected signals {absent}")
    return pl.DataFrame(
        [by_acronym[s] for s in signals], schema=dict.fromkeys(_SIGNAL_DOC_COLUMNS, pl.String)
    )


def signal_doc_row_count(content: bytes) -> int:
    """Number of data rows of ``SignalDoc.csv``."""
    reader = csv.DictReader(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8", newline=""))
    return sum(1 for _ in reader)


@dataclass(frozen=True, slots=True)
class OsapLsWide:
    """Selected columns of ``PredictorLSretWide.csv`` as decimals, with coverage."""

    values: UnitFrame
    missing: pl.DataFrame
    row_count: int
    n_columns_total: int
    first_month: date
    last_month: date
    signal_ranges: dict[str, tuple[date, date] | None]


def parse_osap_ls_wide(content: bytes, signals: tuple[str, ...]) -> OsapLsWide:
    """Parse the wide long-short file; ``NA`` becomes null with reason ``unknown``.

    Percent values (OSAP convention, inferred from magnitude) are converted to decimals once.

    Raises:
        ParseError: on layout deviations or when a selected signal is not a column.
    """
    reader = _csv_reader(content)
    try:
        header = next(reader)
    except StopIteration:
        raise ParseError("PredictorLSretWide.csv is empty") from None
    if not header or header[0] != "date":
        raise ParseError("PredictorLSretWide.csv: first column must be 'date'")
    absent = [s for s in signals if s not in header]
    if absent:
        raise ParseError(f"PredictorLSretWide.csv lacks selected signals {absent}")
    positions = {s: header.index(s) for s in signals}
    dates: list[date] = []
    months: list[date] = []
    cols: dict[str, list[float | None]] = {s: [] for s in signals}
    missing: list[tuple[str, str]] = []
    previous: date | None = None
    for line_no, row in enumerate(reader, start=2):
        if len(row) != len(header):
            raise ParseError(f"line {line_no}: {len(row)} fields, header has {len(header)}")
        try:
            day = date.fromisoformat(row[0])
        except ValueError:
            raise ParseError(f"line {line_no}: invalid date {row[0]!r}") from None
        if previous is not None and day <= previous:
            raise ParseError(f"line {line_no}: dates not strictly increasing")
        previous = day
        dates.append(day)
        months.append(day.replace(day=1))
        for signal, position in positions.items():
            token = row[position].strip()
            if token in _NA_TOKENS:
                cols[signal].append(None)
                missing.append((row[0], signal))
                continue
            try:
                value = float(token)
            except ValueError:
                raise ParseError(f"line {line_no}, {signal}: non-numeric {token!r}") from None
            if value != value or value in (float("inf"), float("-inf")):
                raise ParseError(f"line {line_no}, {signal}: non-finite {token!r}")
            cols[signal].append(value)
    if not dates:
        raise ParseError("PredictorLSretWide.csv has no data rows")
    frame = pl.DataFrame(
        {"month": months, "date_orig": dates, **{s: cols[s] for s in signals}},
        schema={"month": pl.Date, "date_orig": pl.Date, **dict.fromkeys(signals, pl.Float64)},
    )
    unit_frame = percent_to_decimal(mark_percent(frame, signals))  # the one conversion
    missing_frame = pl.DataFrame(
        {
            "date": [m[0] for m in missing],
            "signal": [m[1] for m in missing],
            "reason": [MissingReason.UNKNOWN.value] * len(missing),
        },
        schema={"date": pl.String, "signal": pl.String, "reason": pl.String},
    )
    ranges: dict[str, tuple[date, date] | None] = {}
    for signal in signals:
        valid = frame.filter(pl.col(signal).is_not_null()).get_column("month")
        ranges[signal] = None if valid.len() == 0 else (valid.min(), valid.max())  # type: ignore[assignment]
    return OsapLsWide(
        values=unit_frame,
        missing=missing_frame,
        row_count=len(dates),
        n_columns_total=len(header) - 1,
        first_month=months[0],
        last_month=months[-1],
        signal_ranges=ranges,
    )


@dataclass(frozen=True, slots=True)
class PortsFullSummary:
    """Coverage of ``PredictorPortsFull.csv`` (long format; not loaded into a frame)."""

    row_count: int
    n_signals: int
    first_date: date
    last_date: date


def scan_osap_ports_full(content: bytes) -> PortsFullSummary:
    """Stream the 77 MB portfolio file once for row count, signal count and date range.

    Raises:
        ParseError: on a layout deviation.
    """
    reader = _csv_reader(content)
    try:
        header = next(reader)
    except StopIteration:
        raise ParseError("PredictorPortsFull.csv is empty") from None
    expected = ["signalname", "port", "date", "ret", "signallag", "Nlong", "Nshort"]
    if header != expected:
        raise ParseError(f"PredictorPortsFull.csv header {header} differs from {expected}")
    names: set[str] = set()
    rows = 0
    first: str | None = None
    last: str | None = None
    for line_no, row in enumerate(reader, start=2):
        if len(row) != len(header):
            raise ParseError(f"line {line_no}: {len(row)} fields, header has {len(header)}")
        rows += 1
        names.add(row[0])
        day = row[2]
        if first is None or day < first:
            first = day
        if last is None or day > last:
            last = day
    if rows == 0 or first is None or last is None:
        raise ParseError("PredictorPortsFull.csv has no data rows")
    try:
        return PortsFullSummary(
            rows, len(names), date.fromisoformat(first), date.fromisoformat(last)
        )
    except ValueError:
        raise ParseError("PredictorPortsFull.csv has an invalid date") from None


# --------------------------------------------------------------------------- acquisition


@dataclass(frozen=True, slots=True)
class OsapItem:
    """One acquired file."""

    name: str
    snapshot: SourceSnapshot
    detail: str


@dataclass(frozen=True, slots=True)
class OsapAcquisition:
    """Everything one OSAP acquisition run produced."""

    release: str
    items: tuple[OsapItem, ...]
    selected_signal_doc: pl.DataFrame
    ls_wide: OsapLsWide


def _month(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def acquire_osap(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> OsapAcquisition:
    """Download the OSAP data page, SignalDoc, the wide long-short file and the portfolio file."""
    items: list[OsapItem] = []
    schema = f"osap-{OSAP_RELEASE}-csv-v1 (cross-check package {OSAP_PACKAGE_PIN})"

    def ingest(
        content: bytes,
        url: str,
        file_name: str,
        schema_version: str,
        coverage: str,
        rows: int | None,
    ) -> SourceSnapshot:
        return store.ingest_file(
            "osap",
            content,
            url=url,
            fetched_at_utc=now(),
            schema_version=schema_version,
            license_note=OSAP_LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=coverage,
            original_filename=file_name,
            row_count=rows,
        )

    page = client.get(OSAP_DATA_PAGE_URL)
    page_html = page.content.decode("utf-8", errors="replace")
    release, links = discover_osap_links(page_html)
    snapshot = ingest(
        page.content,
        OSAP_DATA_PAGE_URL,
        "data.html",
        "html-page-v1",
        f"not applicable: documentation page; states current data release version {release}",
        None,
    )
    items.append(OsapItem("data.html", snapshot, f"release {release}"))

    responses: dict[str, HttpResponse] = {}
    for key, (url, file_name) in links.items():
        response = client.get(url)
        _ensure_not_html(response, file_name)
        responses[key] = response

    doc_bytes = responses["signal_doc"].content
    try:
        selected_doc = parse_osap_signal_doc(doc_bytes, OSAP_SELECTED_SIGNALS)
        ls = parse_osap_ls_wide(responses["ls_wide"].content, OSAP_SELECTED_SIGNALS)
        ports = scan_osap_ports_full(responses["ports_full"].content)
    except Exception as exc:
        # Failed results are kept [G p.12]: the downloaded bytes are still preserved.
        for key, (url, file_name) in links.items():
            ingest(
                responses[key].content,
                url,
                file_name,
                schema,
                f"PARSE FAILED: {type(exc).__name__}: {exc}; coverage not measured",
                None,
            )
        raise

    doc_rows = signal_doc_row_count(doc_bytes)
    plan = (
        (
            "signal_doc",
            doc_rows,
            f"measured after parse: {doc_rows} signal rows (definitions, signs, weights); "
            f"selected signals present: {len(OSAP_SELECTED_SIGNALS)}/{len(OSAP_SELECTED_SIGNALS)}",
        ),
        (
            "ls_wide",
            ls.row_count,
            f"measured after parse: {_month(ls.first_month)}..{_month(ls.last_month)} monthly; "
            f"{ls.n_columns_total} predictor columns; units percent (inferred, to be confirmed); "
            "selected signals first..last non-missing month: "
            + ", ".join(
                f"{sig}={'none' if rng is None else _month(rng[0]) + '..' + _month(rng[1])}"
                for sig, rng in ls.signal_ranges.items()
            ),
        ),
        (
            "ports_full",
            ports.row_count,
            f"measured after parse: {_month(ports.first_date)}..{_month(ports.last_date)} "
            f"monthly; {ports.n_signals} signals; {ports.row_count} portfolio-month rows",
        ),
    )
    for key, rows, coverage in plan:
        url, file_name = links[key]
        snapshot = ingest(responses[key].content, url, file_name, schema, coverage, rows)
        items.append(OsapItem(file_name, snapshot, coverage))
        _LOG.info("ingested %s as %s", file_name, snapshot.snapshot_id)
    return OsapAcquisition(
        release=release, items=tuple(items), selected_signal_doc=selected_doc, ls_wide=ls
    )
