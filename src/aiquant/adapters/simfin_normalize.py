"""Lossless typed loading and normalization of the SimFin tables (WP4, [G p.5, p.6, p.7]).

* Every source column is kept under its vendor name; derived columns are added next to them and
  never overwrite one ([G p.5] "Normalize without losing source columns").
* Missing is never zero: the vendor's zero encoding of "no quote" becomes a missing quote with a
  reason code; blank statement cells become rows of ``simfin_statement_missing``.
* Units: any currency other than ``USD`` (or more than one currency) raises ``UnitsError`` until
  an explicit conversion exists ([G p.5]); no conversion is applied.
* Statements are mapped to the WP7 ``statement_version`` shape. Availability follows D9 (filing
  date only): the D9 availability of the Publish Date for a row never restated, and of the
  RESTATED DATE for a restated row (``Restated Date`` later than ``Publish Date``): the value in
  hand was published at the restated date, so it cannot be used earlier even in the exploratory
  panel. The availability of the Publish Date is kept separately (``publish_available_at``).
  Every row is ``restated_unknown_vintage`` (see ``specs/wp4_design.md`` 3.4).

Design: ``specs/wp4_design.md`` sections 3 and 4.3.
"""

from __future__ import annotations

import csv
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import polars as pl

from aiquant.adapters.errors import ParseError, UnitsError
from aiquant.adapters.simfin import MAX_MEMBER_BYTES, SimfinTable, TableKind
from aiquant.pit.availability import derive_clocks_from_filing_date, event_time_from_period_end
from aiquant.pit.model import (
    FiscalPeriod,
    PublishedAtPrecision,
    StatementVersion,
    VintageStatus,
    period_key,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "ACCEPTED_CURRENCY",
    "BAR_BASIS_ADJ_CLOSE",
    "BAR_BASIS_PRICE",
    "BAR_BASIS_SHARES",
    "SHARE_COUNT_COLUMNS",
    "STATEMENT_MISSING_COLUMNS",
    "STATEMENT_VERSION_COLUMNS",
    "StatementLong",
    "annotate_statement_clocks",
    "check_units",
    "classify_vintage",
    "extract_member",
    "normalize_bars",
    "polars_schema",
    "read_table",
    "statements_to_long",
    "to_statement_versions",
]

ACCEPTED_CURRENCY: Final = "USD"
SHARE_COUNT_COLUMNS: Final = ("Shares (Basic)", "Shares (Diluted)")
BAR_BASIS_PRICE: Final = "split_adjusted_not_raw_as_of_download"
BAR_BASIS_ADJ_CLOSE: Final = "split_and_dividend_adjusted_anchored_at_download_date"
BAR_BASIS_SHARES: Final = "vendor_daily_shares_outstanding_unverified_asof_date_absent"
PERIOD_START_BASIS: Final = "nominal_12_months_not_from_vendor"
STATEMENT_VERSION_COLUMNS: Final = (
    "row_id",
    "entity",
    "concept",
    "period",
    "version",
    "value",
    "units",
    "value_basis",
    "form",
    "form_missing_reason",
    "accession",
    "accession_missing_reason",
    "fiscal_period_type",
    "period_start",
    "period_end",
    "period_start_basis",
    "vintage_status",
    "vendor_vintage_evidence",
    "event_time",
    "published_at",
    "published_at_precision",
    "available_at",
    "ingested_at",
    "restated_available_at",
    "publish_available_at",
    "availability_basis",
    "source_family",
    "source_column",
    "simfin_id",
    "ticker",
    "currency",
    "fiscal_year",
    "fiscal_period_vendor",
    "report_date",
    "publish_date",
    "restated_date",
    "source_snapshot_id",
)
STATEMENT_MISSING_COLUMNS: Final = (
    "scope",
    "source_family",
    "simfin_id",
    "ticker",
    "report_date",
    "source_column",
    "reason",
    "detail",
    "source_snapshot_id",
)
_CHUNK: Final = 1024 * 1024
_UTC_DT: Final = pl.Datetime("us", "UTC")
_DECIMAL: Final = pl.Decimal(38, 0)

_NON_VALUE_STATEMENT_COLUMNS: Final = frozenset(
    {
        "Ticker",
        "SimFinId",
        "Currency",
        "Fiscal Year",
        "Fiscal Period",
        "Report Date",
        "Publish Date",
        "Restated Date",
    }
)


# ---------------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------------


def polars_schema(table: SimfinTable) -> dict[str, pl.DataType | type[pl.DataType]]:
    """The exact Polars schema (column names in file order and dtypes) of a table."""
    schema: dict[str, pl.DataType | type[pl.DataType]] = {}
    for name in table.columns:
        schema[name] = _dtype_of(table, name)
    return schema


def _dtype_of(table: SimfinTable, name: str) -> pl.DataType | type[pl.DataType]:
    if name in table.date_columns:
        return pl.Date
    if table.kind is TableKind.COMPANIES:
        integer = {
            "SimFinId",
            "IndustryId",
            "End of financial year (month)",
            "Number Employees",
            "CIK",
        }
        return pl.Int64 if name in integer else pl.Utf8
    if table.kind is TableKind.INDUSTRIES:
        return pl.Int64 if name == "IndustryId" else pl.Utf8
    if table.kind is TableKind.SHAREPRICES:
        if name in ("Ticker",):
            return pl.Utf8
        if name in ("SimFinId", "Volume", "Shares Outstanding"):
            return pl.Int64
        return pl.Float64
    # statements
    if name in ("Ticker", "Currency", "Fiscal Period"):
        return pl.Utf8
    return pl.Int64


def _check_header(csv_path: Path, table: SimfinTable) -> None:
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter=";", quotechar='"')
        try:
            header = tuple(next(reader))
        except StopIteration:
            raise ParseError(f"{csv_path.name} is empty") from None
    if header != table.columns:
        raise ParseError(
            f"header of {csv_path.name} differs from the contract for {table.logical_name}: "
            f"expected {len(table.columns)} columns, found {len(header)}"
        )


def read_table(csv_path: Path, table: SimfinTable) -> pl.DataFrame:
    """Load one extracted CSV with the exact schema; a malformed cell raises ``ParseError``.

    The header must equal the contract; ``SimFinId`` may not be null; the rows keep file order.
    """
    _check_header(csv_path, table)
    try:
        frame = pl.read_csv(
            csv_path,
            separator=";",
            quote_char='"',
            has_header=True,
            schema=polars_schema(table),
            null_values=[""],
        )
    except pl.exceptions.PolarsError as exc:
        raise ParseError(
            f"{csv_path.name}: a cell does not match the schema ({type(exc).__name__})"
        ) from None
    id_col = table.id_column
    if frame[id_col].null_count() > 0:
        raise ParseError(f"{csv_path.name}: {id_col} has null values")
    return frame


def extract_member(zip_path: Path, table: SimfinTable, dest_dir: Path) -> Path:
    """Stream the CSV member of a snapshot ZIP into ``dest_dir`` (a disposable derived copy).

    The ZIP stays the evidence. The member name, size cap and CRC-32 are verified; the file is
    written to a temporary name and renamed. An existing copy with the same size and CRC is
    reused. Returns the path of the CSV.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) != 1 or infos[0].filename != table.csv_member:
            raise ParseError(f"{zip_path.name}: archive must hold exactly {table.csv_member}")
        info = infos[0]
        if info.file_size > MAX_MEMBER_BYTES:
            raise ParseError(f"{zip_path.name}: member above the size cap")
        target = dest_dir / table.csv_member
        if target.is_file() and target.stat().st_size == info.file_size:
            crc = 0
            with target.open("rb") as existing:
                while chunk := existing.read(_CHUNK):
                    crc = zlib.crc32(chunk, crc)
            if crc == info.CRC:
                return target
        tmp = dest_dir / f".{table.csv_member}.partial"
        crc = 0
        written = 0
        with zf.open(info) as member, tmp.open("wb") as out:
            while chunk := member.read(_CHUNK):
                written += len(chunk)
                if written > MAX_MEMBER_BYTES:
                    tmp.unlink(missing_ok=True)
                    raise ParseError(f"{zip_path.name}: member above the size cap")
                crc = zlib.crc32(chunk, crc)
                out.write(chunk)
        if crc != info.CRC or written != info.file_size:
            tmp.unlink(missing_ok=True)
            raise ParseError(f"{zip_path.name}: member CRC or size mismatch")
        tmp.replace(target)
        return target


def check_units(frame: pl.DataFrame, table: SimfinTable) -> None:
    """Reject a table whose currency is not USD throughout (no conversion exists, [G p.5]).

    Raises:
        UnitsError: more than one currency, or a currency other than ``USD``.
    """
    column = {TableKind.STATEMENT: "Currency", TableKind.COMPANIES: "Main Currency"}.get(table.kind)
    if column is None:
        return
    found = sorted(str(v) for v in frame[column].drop_nulls().unique().to_list())
    if found != [ACCEPTED_CURRENCY] and found != []:
        raise UnitsError(
            f"{table.logical_name}: currencies {found} found; only {ACCEPTED_CURRENCY} is "
            "accepted and no explicit conversion exists (mixed units are rejected, [G p.5])"
        )


# ---------------------------------------------------------------------------------------------
# Bars
# ---------------------------------------------------------------------------------------------

_PRICE_COLS: Final = ("Open", "High", "Low", "Close")


def normalize_bars(bars: pl.DataFrame) -> pl.DataFrame:
    """Add ``security_id``, ``quote_status``, missing reasons and quality flags to the bars.

    Source columns are untouched (a zero in the vendor file stays a zero in its own column); the
    derived ``quote_status`` says whether the row is a usable quote. Rules:

    * all of Open/High/Low/Close equal 0: missing; reason ``no_trade`` if ``Volume == 0``
      (detail ``zero_ohlc_zero_volume``), else ``unknown`` (detail
      ``zero_ohlc_with_positive_volume``);
    * any of Open/High/Low/Close null: missing, ``unknown``, detail ``blank_price_field``;
    * quality flags (rows stay usable): zero volume with a quote, a partial zero price,
      ``Adj. Close`` 0 with ``Close`` > 0 (cent rounding), ``Dividend`` exactly 0 (an adjusted
      dividend rounded to zero, not "no dividend").
    """
    zero_all = (
        (pl.col("Open") == 0)
        & (pl.col("High") == 0)
        & (pl.col("Low") == 0)
        & (pl.col("Close") == 0)
    )
    any_null = pl.any_horizontal(*(pl.col(c).is_null() for c in _PRICE_COLS))
    any_zero = pl.any_horizontal(*(pl.col(c) == 0 for c in _PRICE_COLS))
    missing = zero_all | any_null
    out = bars.sort(["SimFinId", "Date"]).with_columns(
        security_id=pl.format("simfin:{}", pl.col("SimFinId")),
        quote_status=pl.when(missing).then(pl.lit("missing")).otherwise(pl.lit("ok")),
        missing_reason=pl.when(any_null)
        .then(pl.lit(MissingReason.UNKNOWN.value))
        .when(zero_all & (pl.col("Volume") == 0))
        .then(pl.lit(MissingReason.NO_TRADE.value))
        .when(zero_all)
        .then(pl.lit(MissingReason.UNKNOWN.value))
        .otherwise(pl.lit(None, dtype=pl.Utf8)),
        missing_detail=pl.when(any_null)
        .then(pl.lit("blank_price_field"))
        .when(zero_all & (pl.col("Volume") == 0))
        .then(pl.lit("zero_ohlc_zero_volume"))
        .when(zero_all)
        .then(pl.lit("zero_ohlc_with_positive_volume"))
        .otherwise(pl.lit(None, dtype=pl.Utf8)),
        flag_zero_volume=(pl.col("Volume") == 0) & ~missing,
        flag_partial_zero_price=any_zero & ~zero_all & ~any_null,
        flag_adj_close_zero_with_close=(pl.col("Adj. Close") == 0) & (pl.col("Close") > 0),
        flag_dividend_rounded_to_zero=pl.col("Dividend") == 0,
        price_basis=pl.lit(BAR_BASIS_PRICE),
        adj_close_basis=pl.lit(BAR_BASIS_ADJ_CLOSE),
        shares_basis=pl.lit(BAR_BASIS_SHARES),
    )
    return out


# ---------------------------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------------------------


def classify_vintage(publish_date: date | None, restated_date: date | None) -> tuple[str, str]:
    """``(vintage_status, vendor_vintage_evidence)`` for a statement row (design 3.4).

    Always ``restated_unknown_vintage``: the export has one latest vintage per period, no
    accession and no form, so no row meets the WP7 P3 definition of a verified vintage. The
    evidence string keeps what the vendor's own dates say.
    """
    status = VintageStatus.RESTATED_UNKNOWN_VINTAGE.value
    if publish_date is None or restated_date is None:
        return status, "restated_date_missing"
    if restated_date > publish_date:
        return status, "restated_after_publish"
    if restated_date == publish_date:
        return status, "never_restated_per_vendor"
    return status, "restated_date_before_publish_date"


def _clock(day: date) -> tuple[datetime | None, datetime | None, str | None]:
    try:
        derived = derive_clocks_from_filing_date(day)
    except ValueError as exc:  # CalendarBoundsError and clock errors are ValueError subclasses
        return None, None, type(exc).__name__
    return derived.published_at, derived.available_at, None


def annotate_statement_clocks(
    wide: pl.DataFrame, table: SimfinTable, *, ingested_at: datetime
) -> pl.DataFrame:
    """Add the clocks, vintage evidence and reject reason to a wide statement table.

    Added columns: ``event_time``, ``published_at`` (the clock of the Publish Date, the original
    filing), ``publish_available_at`` (D9 availability of the Publish Date),
    ``restated_available_at`` (D9 availability of the Restated Date; null when it equals the
    Publish Date), ``available_at``, ``availability_basis``, ``vintage_status``,
    ``vendor_vintage_evidence``, ``reject_reason`` (null = accepted), ``ingested_at``.

    ``available_at`` is the D9 availability of the Restated Date for a restated row
    (``availability_basis = restated_date``: the value in hand was published then, so it cannot
    be used earlier, not even in the exploratory panel) and ``publish_available_at`` otherwise
    (``publish_date``; this includes the inconsistent ``Restated Date < Publish Date`` rows,
    where the later of the two applies). Clocks are derived once per distinct date. A row is
    rejected when its Report or Publish Date is null (``no_usable_availability_timestamp``), the
    availability of its Publish or Restated Date cannot be derived
    (``availability_not_derivable``) or the availability of the Publish Date would precede the
    event (``publish_date_before_period_end``, D10: a vendor date anomaly, kept rejected whatever
    the restated date says).
    """
    if table.kind is not TableKind.STATEMENT:
        raise ValueError(f"{table.logical_name} is not a statement table")
    if ingested_at.tzinfo is None or ingested_at.utcoffset() != timedelta(0):
        raise ValueError("ingested_at must be timezone-aware UTC")
    publish_days = sorted(wide["Publish Date"].drop_nulls().unique().to_list())
    restated_days = sorted(wide["Restated Date"].drop_nulls().unique().to_list())
    report_days = sorted(wide["Report Date"].drop_nulls().unique().to_list())
    pub_rows = [(d, *_clock(d)) for d in publish_days]
    pub = pl.DataFrame(
        {
            "Publish Date": [r[0] for r in pub_rows],
            "published_at": [r[1] for r in pub_rows],
            "available_at": [r[2] for r in pub_rows],
            "clock_error": [r[3] for r in pub_rows],
        },
        schema={
            "Publish Date": pl.Date,
            "published_at": _UTC_DT,
            "available_at": _UTC_DT,
            "clock_error": pl.Utf8,
        },
    )
    res_rows = [(d, *_clock(d)) for d in restated_days]
    res = pl.DataFrame(
        {
            "Restated Date": [r[0] for r in res_rows],
            "restated_available_at": [r[2] for r in res_rows],
            "restated_clock_error": [r[3] for r in res_rows],
        },
        schema={
            "Restated Date": pl.Date,
            "restated_available_at": _UTC_DT,
            "restated_clock_error": pl.Utf8,
        },
    )
    ev = pl.DataFrame(
        {
            "Report Date": report_days,
            "event_time": [event_time_from_period_end(d) for d in report_days],
        },
        schema={"Report Date": pl.Date, "event_time": _UTC_DT},
    )
    pairs = (
        wide.select("Publish Date", "Restated Date")
        .unique()
        .sort(["Publish Date", "Restated Date"])
    )
    classified = [classify_vintage(p, r) for p, r in pairs.iter_rows()]
    vint = pairs.with_columns(
        vintage_status=pl.Series([c[0] for c in classified], dtype=pl.Utf8),
        vendor_vintage_evidence=pl.Series([c[1] for c in classified], dtype=pl.Utf8),
    )
    annotated = (
        wide.join(pub, on="Publish Date", how="left")
        .join(res, on="Restated Date", how="left")
        .join(ev, on="Report Date", how="left")
        .join(vint, on=["Publish Date", "Restated Date"], how="left", nulls_equal=True)
    )
    never_restated = pl.col("Restated Date") == pl.col("Publish Date")
    annotated = (
        annotated.with_columns(
            restated_available_at=pl.when(never_restated)
            .then(pl.lit(None, dtype=_UTC_DT))
            .otherwise(pl.col("restated_available_at")),
            restated_clock_error=pl.when(never_restated)
            .then(pl.lit(None, dtype=pl.Utf8))
            .otherwise(pl.col("restated_clock_error")),
            publish_available_at=pl.col("available_at"),
        )
        .with_columns(
            use_restated=pl.col("restated_available_at").is_not_null()
            & (pl.col("restated_available_at") > pl.col("publish_available_at")),
        )
        .with_columns(
            available_at=pl.when(pl.col("use_restated"))
            .then(pl.col("restated_available_at"))
            .otherwise(pl.col("publish_available_at")),
            availability_basis=pl.when(pl.col("use_restated"))
            .then(pl.lit("restated_date"))
            .otherwise(pl.lit("publish_date")),
        )
        .with_columns(
            reject_reason=pl.when(
                pl.col("Report Date").is_null() | pl.col("Publish Date").is_null()
            )
            .then(pl.lit("no_usable_availability_timestamp"))
            .when(
                pl.col("clock_error").is_not_null() | pl.col("restated_clock_error").is_not_null()
            )
            .then(pl.lit("availability_not_derivable"))
            .when(pl.col("publish_available_at") < pl.col("event_time"))
            .then(pl.lit("publish_date_before_period_end"))
            .otherwise(pl.lit(None, dtype=pl.Utf8)),
            ingested_at=pl.lit(ingested_at, dtype=_UTC_DT),
        )
        .drop("clock_error", "restated_clock_error", "use_restated")
    )
    return annotated.sort(["SimFinId", "Report Date"])


@dataclass(frozen=True)
class StatementLong:
    """Long-form statement output: usable versions and missing/rejected records."""

    versions: pl.DataFrame
    missing: pl.DataFrame


def statements_to_long(
    annotated: pl.DataFrame, table: SimfinTable, *, snapshot_id: str
) -> StatementLong:
    """Unpivot an annotated wide table into ``statement_version`` rows and missing records."""
    family = table.family
    if family is None:
        raise ValueError(f"{table.logical_name} has no statement family")
    value_cols = [c for c in table.columns if c not in _NON_VALUE_STATEMENT_COLUMNS]
    meta = [
        "SimFinId",
        "Ticker",
        "Currency",
        "Fiscal Year",
        "Fiscal Period",
        "Report Date",
        "Publish Date",
        "Restated Date",
        "event_time",
        "published_at",
        "available_at",
        "restated_available_at",
        "publish_available_at",
        "availability_basis",
        "vintage_status",
        "vendor_vintage_evidence",
        "ingested_at",
    ]
    rejected = annotated.filter(pl.col("reject_reason").is_not_null())
    accepted = annotated.filter(pl.col("reject_reason").is_null())
    long = accepted.select(meta + value_cols).unpivot(
        index=meta, on=value_cols, variable_name="source_column", value_name="value_int"
    )
    present = long.filter(pl.col("value_int").is_not_null())
    blank = long.filter(pl.col("value_int").is_null())
    versions = present.select(
        row_id=pl.format(
            "{}|{}|{}|{}",
            pl.lit(family),
            pl.col("SimFinId"),
            pl.col("Report Date"),
            pl.col("source_column"),
        ),
        entity=pl.format("simfin:{}", pl.col("SimFinId")),
        concept=pl.format("simfin:{}:{}", pl.lit(family), pl.col("source_column")),
        period=pl.format("FY:{}", pl.col("Report Date")),
        version=pl.lit(1, dtype=pl.Int64),
        value=pl.col("value_int").cast(_DECIMAL),
        units=pl.when(pl.col("source_column").is_in(SHARE_COUNT_COLUMNS))
        .then(pl.lit("shares"))
        .otherwise(pl.col("Currency")),
        value_basis=pl.when(pl.col("source_column").is_in(SHARE_COUNT_COLUMNS))
        .then(pl.lit("weighted_average"))
        .otherwise(pl.lit("reported_statement_line")),
        form=pl.lit(None, dtype=pl.Utf8),
        form_missing_reason=pl.lit(MissingReason.UNKNOWN.value),
        accession=pl.lit(None, dtype=pl.Utf8),
        accession_missing_reason=pl.lit(MissingReason.UNKNOWN.value),
        fiscal_period_type=pl.lit("FY"),
        period_start=pl.col("Report Date").dt.offset_by("-1y") + pl.duration(days=1),
        period_end=pl.col("Report Date"),
        period_start_basis=pl.lit(PERIOD_START_BASIS),
        vintage_status=pl.col("vintage_status"),
        vendor_vintage_evidence=pl.col("vendor_vintage_evidence"),
        event_time=pl.col("event_time"),
        published_at=pl.col("published_at"),
        published_at_precision=pl.lit(PublishedAtPrecision.DATE.value),
        available_at=pl.col("available_at"),
        ingested_at=pl.col("ingested_at"),
        restated_available_at=pl.col("restated_available_at"),
        publish_available_at=pl.col("publish_available_at"),
        availability_basis=pl.col("availability_basis"),
        source_family=pl.lit(family),
        source_column=pl.col("source_column"),
        simfin_id=pl.col("SimFinId"),
        ticker=pl.col("Ticker"),
        currency=pl.col("Currency"),
        fiscal_year=pl.col("Fiscal Year"),
        fiscal_period_vendor=pl.col("Fiscal Period"),
        report_date=pl.col("Report Date"),
        publish_date=pl.col("Publish Date"),
        restated_date=pl.col("Restated Date"),
        source_snapshot_id=pl.lit(snapshot_id),
    ).sort(["simfin_id", "period_end", "source_column"])
    cell_missing = blank.select(
        scope=pl.lit("cell"),
        source_family=pl.lit(family),
        simfin_id=pl.col("SimFinId"),
        ticker=pl.col("Ticker"),
        report_date=pl.col("Report Date"),
        source_column=pl.col("source_column"),
        reason=pl.lit(MissingReason.UNKNOWN.value),
        detail=pl.lit("vendor_blank"),
        source_snapshot_id=pl.lit(snapshot_id),
    )
    row_missing = rejected.select(
        scope=pl.lit("row"),
        source_family=pl.lit(family),
        simfin_id=pl.col("SimFinId"),
        ticker=pl.col("Ticker"),
        report_date=pl.col("Report Date"),
        source_column=pl.lit(None, dtype=pl.Utf8),
        reason=pl.lit(MissingReason.SCHEMA_ERROR.value),
        detail=pl.col("reject_reason"),
        source_snapshot_id=pl.lit(snapshot_id),
    )
    missing = pl.concat([cell_missing, row_missing]).sort(
        ["simfin_id", "report_date", "scope", "source_column"], nulls_last=True
    )
    return StatementLong(versions=versions, missing=missing)


def to_statement_versions(versions: pl.DataFrame) -> Iterator[StatementVersion]:
    """Build :class:`aiquant.pit.StatementVersion` rows from ``simfin_statement_version``.

    Raises:
        aiquant.pit.StatementVersionSchemaError: on any WP7 W01 violation (the dataset would be
            invalid, so this is also the loadability check).
    """
    for row in versions.iter_rows(named=True):
        period_end: date = row["period_end"]
        fiscal = FiscalPeriod("FY", row["period_start"], period_end)
        value = row["value"]
        yield StatementVersion(
            row_id=row["row_id"],
            entity=row["entity"],
            concept=row["concept"],
            period=period_key(fiscal),
            version=int(row["version"]),
            value=value if isinstance(value, Decimal) else Decimal(value),
            units=row["units"],
            form=row["form"],
            accession=row["accession"],
            fiscal_period=fiscal,
            vintage_status=VintageStatus(row["vintage_status"]),
            event_time=_utc(row["event_time"]),
            published_at=_utc(row["published_at"]),
            published_at_precision=PublishedAtPrecision(row["published_at_precision"]),
            available_at=_utc(row["available_at"]),
            ingested_at=_utc(row["ingested_at"]),
            form_missing_reason=MissingReason(row["form_missing_reason"]),
            accession_missing_reason=MissingReason(row["accession_missing_reason"]),
        )


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)
