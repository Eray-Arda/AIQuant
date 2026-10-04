"""Jensen, Kelly and Pedersen (JKP) Global Factor Data: public US factor portfolios.

Guide basis: [G p.5] step 5 (appropriate US JKP factor portfolios), [G p.12] (JKP's public
download separates factor portfolios from WRDS stock-level data), [G p.38] [S8] (data license
CC BY-NC 4.0, code MIT; confirm terms for redistribution or commercial use). Design:
``specs/wp5_design.md`` section 2.3.

Investigation result: ``jkpfactors.com/data`` is a form over a public S3 bucket (no login); the
URL pattern and the available combinations come from the page script and
``public/availability.json``. Stock-level data is only via WRDS: that path raises
:class:`NotPubliclyAvailableError`. Returns are decimals: corroborated (correlation 0.964 and
slope 0.959 against the French momentum factor), not explicitly documented by JKP (the page
says only "excess returns in USD"). The frames are tagged as factor series: RF is never
subtracted. Benchmark frames have no ``available_at`` and must never feed decision logic.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

import polars as pl

from aiquant.adapters.errors import NotPubliclyAvailableError, ParseError
from aiquant.adapters.http import HttpClient
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.units import SeriesConvention, UnitFrame, mark_decimal
from aiquant.adapters.ziputil import MAX_UNCOMPRESSED_BYTES, read_single_member_text
from aiquant.registry.sqlite_events import SourceSnapshot
from aiquant.storage.reasons import MissingReason
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "JKP_ALLOWED_HOSTS",
    "JKP_DATA_PAGE_URL",
    "JKP_FACTORS",
    "JKP_FACTOR_DETAILS_COMMIT",
    "JKP_LICENSE_NOTE",
    "JKP_THEMES",
    "JkpAcquisition",
    "JkpItem",
    "JkpSeries",
    "acquire_jkp",
    "check_availability",
    "fetch_jkp_stock_characteristics",
    "jkp_file_url",
    "parse_jkp_zip",
]

_LOG: Final = logging.getLogger("aiquant.adapters.jkp")

JKP_DATA_PAGE_URL: Final = "https://jkpfactors.com/data"
_S3_BASE: Final = "https://jkpfactors-data.s3.amazonaws.com"
JKP_AVAILABILITY_URL: Final = f"{_S3_BASE}/public/availability.json"
JKP_DOCUMENTATION_URL: Final = f"{_S3_BASE}/documents/Documentation.pdf"
# The page links github.com/.../raw/main/..., which the environment's egress policy blocks; this
# is the same repository path on the raw host, pinned to the commit that was ``main`` on
# 2026-10-04 (git ls-remote). The bytes at this commit equal the first-acquisition snapshot
# (sha256 4c579e4dcb93eed0897941d8f5f84e9cc784a2d3fc696be68a29a24e68206141).
JKP_FACTOR_DETAILS_COMMIT: Final = "666e8960ed81a664f1e9f189f92925ab2eeffcd5"
JKP_FACTOR_DETAILS_URL: Final = (
    f"https://raw.githubusercontent.com/bkelly-lab/jkp-data/{JKP_FACTOR_DETAILS_COMMIT}/"
    "src/jkp/data/resources/factor_details.xlsx"
)

# Hosts a request or redirect may use (observed 2026-10-04: no redirect on any JKP URL; the S3
# files are served directly by jkpfactors-data.s3.amazonaws.com).
JKP_ALLOWED_HOSTS: Final = frozenset(
    {"jkpfactors.com", "jkpfactors-data.s3.amazonaws.com", "raw.githubusercontent.com"}
)

_DECIMAL_NOTE: Final = (
    "returns decimal excess USD (corroborated: corr 0.964, slope 0.959 vs French Mom; not "
    "explicitly documented by JKP)"
)

JKP_LICENSE_NOTE: Final = (
    "Jensen, Kelly and Pedersen Global Factor Data; data licensed CC BY-NC 4.0, code MIT (as "
    "stated on jkpfactors.com/data footer at 2026-10-04); non-commercial: no redistribution or "
    "commercial use assumed; raw data not committed ([G p.38], docs/data_license_register.md)."
)

REGION: Final = "usa"
FREQUENCY: Final = "monthly"
WEIGHTING: Final = "vw_cap"  # the page default, "Capped Value Weighted"

# Exact names found in availability.json for region "usa" (verified at acquisition).
JKP_THEMES: Final[tuple[str, ...]] = (
    "momentum",
    "low_risk",
    "value",
    "profitability",
    "investment",
)
JKP_FACTORS: Final[tuple[str, ...]] = (
    "ret_12_1",  # momentum
    "betabab_1260d",  # low risk (beta)
    "ivol_capm_252d",  # low risk (idiosyncratic volatility)
    "rvol_21d",  # low risk (realized volatility)
    "be_me",  # value
    "ope_be",  # profitability
    "at_gr1",  # investment
)

_NAME_RE: Final = re.compile(r"^[a-z0-9_]+$")
_THEME_COLUMNS: Final = ("location", "name", "freq", "weighting", "n_factors", "date", "ret")
_FACTOR_COLUMNS: Final = (
    "location",
    "name",
    "freq",
    "weighting",
    "direction",
    "n_stocks",
    "n_stocks_min",
    "date",
    "ret",
)


def jkp_file_url(region: str, name: str, frequency: str, weighting: str) -> str:
    """The S3 URL the data page builds: ``public/[region]_[name]_[frequency]_[weighting].zip``.

    Raises:
        ValueError: if a part is not ``[a-z0-9_]+`` (no URL injection).
    """
    for label, part in (
        ("region", region),
        ("name", name),
        ("frequency", frequency),
        ("weighting", weighting),
    ):
        if not _NAME_RE.fullmatch(part):
            raise ValueError(f"invalid {label} {part!r}: must match [a-z0-9_]+")
    return f"{_S3_BASE}/public/%5B{region}%5D_%5B{name}%5D_%5B{frequency}%5D_%5B{weighting}%5D.zip"


def check_availability(
    availability: dict[str, object], region: str, names: tuple[str, ...]
) -> None:
    """Verify each name is listed for ``region`` in the availability manifest.

    Raises:
        NotPubliclyAvailableError: if a name is not listed (nothing is fabricated).
    """
    factors = availability.get("factors")
    if not isinstance(factors, dict) or not isinstance(factors.get(region), list):
        raise NotPubliclyAvailableError(f"availability manifest has no factor list for {region!r}")
    listed = set(factors[region])
    absent = [n for n in names if n not in listed]
    if absent:
        raise NotPubliclyAvailableError(
            f"names {absent} are not listed for region {region!r} in the JKP availability manifest"
        )


def fetch_jkp_stock_characteristics() -> None:
    """Monthly stock-level JKP data is distributed through WRDS only.

    Raises:
        NotPubliclyAvailableError: always (subscription and credentials required; [G p.4, 38]).
    """
    raise NotPubliclyAvailableError(
        "JKP stock-level returns and characteristics are available through WRDS only "
        "(institutional subscription and credentials); not publicly downloadable"
    )


@dataclass(frozen=True, slots=True)
class JkpSeries:
    """One JKP factor or theme file: monthly decimal excess returns plus its metadata."""

    name: str
    kind: str
    values: UnitFrame
    missing: pl.DataFrame
    row_count: int
    first_month: date
    last_month: date
    csv_name: str


def parse_jkp_zip(
    zip_bytes: bytes, *, region: str, name: str, frequency: str, weighting: str, kind: str
) -> JkpSeries:
    """Parse a JKP ZIP in memory (never extracted) into a decimal series.

    ``kind`` is ``"theme"`` or ``"factor"``. The ``location``, ``name``, ``freq`` and
    ``weighting`` columns must equal the requested values (mislabelled files raise). Empty ``ret``
    cells become null with reason ``unknown``.

    Raises:
        ParseError: on any layout deviation.
    """
    expected_member = f"[{region}]_[{name}]_[{frequency}]_[{weighting}].csv"
    text = read_single_member_text(
        zip_bytes, expected_member, expected_member, max_bytes=MAX_UNCOMPRESSED_BYTES
    )
    columns_expected = _THEME_COLUMNS if kind == "theme" else _FACTOR_COLUMNS
    try:
        all_rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise ParseError(f"{expected_member}: malformed CSV ({exc})") from None
    if not all_rows:
        raise ParseError(f"{expected_member}: empty file")
    header = all_rows[0]
    if tuple(header) != columns_expected:
        raise ParseError(f"{expected_member}: header {header} differs from {columns_expected}")
    labels = {"location": region, "name": name, "freq": frequency, "weighting": weighting}
    int_columns = [
        c for c in columns_expected if c in ("n_factors", "direction", "n_stocks", "n_stocks_min")
    ]
    dates: list[date] = []
    months: list[date] = []
    rets: list[float | None] = []
    ints: dict[str, list[int | None]] = {c: [] for c in int_columns}
    missing: list[str] = []
    previous: date | None = None
    for line_no, row in enumerate(all_rows[1:], start=2):
        if len(row) != len(header):
            raise ParseError(f"line {line_no}: {len(row)} fields, header has {len(header)}")
        record = dict(zip(header, row, strict=True))
        for label, expected in labels.items():
            if record[label] != expected:
                raise ParseError(
                    f"line {line_no}: {label}={record[label]!r}, expected {expected!r}"
                )
        try:
            day = date.fromisoformat(record["date"])
        except ValueError:
            raise ParseError(f"line {line_no}: invalid date {record['date']!r}") from None
        if previous is not None and day <= previous:
            raise ParseError(f"line {line_no}: dates not strictly increasing")
        previous = day
        dates.append(day)
        months.append(day.replace(day=1))
        token = record["ret"].strip()
        if token == "":
            rets.append(None)
            missing.append(record["date"])
        else:
            try:
                value = float(token)
            except ValueError:
                raise ParseError(f"line {line_no}: non-numeric ret {token!r}") from None
            if value != value or value in (float("inf"), float("-inf")):
                raise ParseError(f"line {line_no}: non-finite ret {token!r}")
            rets.append(value)
        for column in int_columns:
            cell = record[column].strip()
            try:
                ints[column].append(int(float(cell)) if cell else None)
            except (ValueError, OverflowError):
                raise ParseError(f"line {line_no}: non-numeric {column} {cell!r}") from None
    if not dates:
        raise ParseError(f"{expected_member}: no data rows")
    schema: dict[str, pl.DataType | type[pl.DataType]] = {
        "month": pl.Date,
        "date_orig": pl.Date,
        "ret": pl.Float64,
    }
    data: dict[str, list[object]] = {
        "month": list(months),
        "date_orig": list(dates),
        "ret": list(rets),
    }
    for column in int_columns:
        schema[column] = pl.Int64
        data[column] = list(ints[column])
    frame = pl.DataFrame(data, schema=schema)
    missing_frame = pl.DataFrame(
        {
            "date": missing,
            "column": ["ret"] * len(missing),
            "reason": [MissingReason.UNKNOWN.value] * len(missing),
        },
        schema={"date": pl.String, "column": pl.String, "reason": pl.String},
    )
    return JkpSeries(
        name=name,
        kind=kind,
        # already decimal: never convert again; a factor/long-short series: never RF-adjusted
        values=mark_decimal(frame, ("ret",), SeriesConvention.FACTOR_OR_LONG_SHORT),
        missing=missing_frame,
        row_count=len(dates),
        first_month=months[0],
        last_month=months[-1],
        csv_name=expected_member,
    )


@dataclass(frozen=True, slots=True)
class JkpItem:
    """One acquired file."""

    name: str
    snapshot: SourceSnapshot
    series: JkpSeries | None


@dataclass(frozen=True, slots=True)
class JkpAcquisition:
    """Everything one JKP acquisition run produced."""

    items: tuple[JkpItem, ...]
    low_risk_like_names: tuple[str, ...]


def _month(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def acquire_jkp(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> JkpAcquisition:
    """Download the JKP metadata files and the US theme and factor portfolios."""
    items: list[JkpItem] = []

    def ingest(
        content: bytes,
        url: str,
        file_name: str,
        schema_version: str,
        coverage: str,
        rows: int | None,
    ) -> SourceSnapshot:
        return store.ingest_file(
            "jkp",
            content,
            url=url,
            fetched_at_utc=now(),
            schema_version=schema_version,
            license_note=JKP_LICENSE_NOTE,
            adapter_commit=adapter_commit,
            coverage_note=coverage,
            original_filename=file_name,
            row_count=rows,
        )

    availability_response = client.get(JKP_AVAILABILITY_URL, allowed_hosts=JKP_ALLOWED_HOSTS)
    try:
        availability = json.loads(availability_response.content)
    except ValueError:
        raise ParseError("availability.json is not valid JSON") from None
    if not isinstance(availability, dict):
        raise ParseError("availability.json top level is not an object")
    check_availability(availability, REGION, (*JKP_THEMES, *JKP_FACTORS))
    n_usa = len(availability["factors"][REGION])
    snap = ingest(
        availability_response.content,
        JKP_AVAILABILITY_URL,
        "availability.json",
        "json-availability-v1",
        f"not applicable: availability manifest; {n_usa} names listed for region {REGION}; "
        f"{availability_response.transfer_note()}",
        None,
    )
    items.append(JkpItem("availability.json", snap, None))

    for url, file_name, schema_version in (
        (JKP_DATA_PAGE_URL, "data.html", "html-page-v1"),
        (JKP_DOCUMENTATION_URL, "Documentation.pdf", "pdf-document-v1"),
        (JKP_FACTOR_DETAILS_URL, "factor_details.xlsx", "xlsx-factor-details-v1"),
    ):
        response = client.get(url, allowed_hosts=JKP_ALLOWED_HOSTS)
        snap = ingest(
            response.content,
            url,
            file_name,
            schema_version,
            "not applicable: documentation/metadata file (not a data series); "
            f"{response.transfer_note()}",
            None,
        )
        items.append(JkpItem(file_name, snap, None))

    schema = f"jkp-{FREQUENCY}-{WEIGHTING}-csv-v1"
    for kind, names in (("theme", JKP_THEMES), ("factor", JKP_FACTORS)):
        for name in names:
            url = jkp_file_url(REGION, name, FREQUENCY, WEIGHTING)
            response = client.get(url, allowed_hosts=JKP_ALLOWED_HOSTS)
            file_name = f"[{REGION}]_[{name}]_[{FREQUENCY}]_[{WEIGHTING}].zip"
            try:
                series = parse_jkp_zip(
                    response.content,
                    region=REGION,
                    name=name,
                    frequency=FREQUENCY,
                    weighting=WEIGHTING,
                    kind=kind,
                )
            except Exception as exc:
                ingest(
                    response.content,
                    url,
                    file_name,
                    schema,
                    f"PARSE FAILED: {type(exc).__name__}: {exc}; coverage not measured; "
                    f"{response.transfer_note()}",
                    None,
                )
                raise
            coverage = (
                f"measured after parse: {_month(series.first_month)}..{_month(series.last_month)} "
                f"monthly; {kind} {name}; region {REGION}; {WEIGHTING}; {_DECIMAL_NOTE}; "
                f"{response.transfer_note()}"
            )
            snap = ingest(response.content, url, file_name, schema, coverage, series.row_count)
            _LOG.info("ingested %s as %s", file_name, snap.snapshot_id)
            items.append(JkpItem(name, snap, series))
    risk_like = tuple(
        n
        for n in availability["factors"][REGION]
        if any(k in n for k in ("beta", "ivol", "rvol", "low_risk"))
    )
    return JkpAcquisition(items=tuple(items), low_risk_like_names=risk_like)
