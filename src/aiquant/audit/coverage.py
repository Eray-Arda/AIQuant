"""Per-table coverage rows of the first acquisition audit (WP4, [G p.5]).

[G p.5]: "Produce one row per table showing earliest/latest usable date, distinct instruments,
missingness by year, duplicate keys, restated rows and records without usable availability
timestamps." One :class:`TableCoverage` per table; everything is a count, a date or a name.
"Usable" means: a price row with ``quote_status == ok``; a statement row whose availability
timestamp could be derived and does not precede its information event (D10).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

import polars as pl

__all__ = [
    "TableCoverage",
    "absent_session_counts",
    "bars_coverage",
    "companies_coverage",
    "industries_coverage",
    "statements_coverage",
]


@dataclass(frozen=True)
class TableCoverage:
    """One row of the coverage report. ``None`` marks a column that does not apply."""

    table: str
    rows: int
    earliest_usable_date: str | None
    latest_usable_date: str | None
    distinct_instruments: int
    duplicate_key_groups: int
    duplicate_key_rows: int
    restated_rows: int | None
    rows_without_usable_availability: int | None
    missingness_by_year: dict[str, dict[str, int]]
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {
            "table": self.table,
            "rows": self.rows,
            "earliest_usable_date": self.earliest_usable_date,
            "latest_usable_date": self.latest_usable_date,
            "distinct_instruments": self.distinct_instruments,
            "duplicate_key_groups": self.duplicate_key_groups,
            "duplicate_key_rows": self.duplicate_key_rows,
            "restated_rows": self.restated_rows,
            "rows_without_usable_availability": self.rows_without_usable_availability,
            "missingness_by_year": {
                k: dict(v) for k, v in sorted(self.missingness_by_year.items())
            },
            "notes": list(self.notes),
        }


def _iso(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _dup_stats(frame: pl.DataFrame, columns: Sequence[str]) -> tuple[int, int]:
    """``(duplicate key groups, rows in those groups)``."""
    dup = frame.group_by(list(columns)).agg(n=pl.len()).filter(pl.col("n") > 1)
    return dup.height, int(dup["n"].sum()) if dup.height else 0


def absent_session_counts(bars: pl.DataFrame) -> pl.DataFrame:
    """Rows absent inside each instrument's own span, against the dates present in the file.

    The calendar is the set of dates on which ANY instrument has a row (the file's own session
    list). Returns ``SimFinId``, ``Date`` of every absent (instrument, date) pair.
    """
    calendar = bars.select("Date").unique().sort("Date")
    spans = bars.group_by("SimFinId").agg(first=pl.col("Date").min(), last=pl.col("Date").max())
    expected = (
        spans.join(calendar, how="cross")
        .filter((pl.col("Date") >= pl.col("first")) & (pl.col("Date") <= pl.col("last")))
        .select("SimFinId", "Date")
    )
    return expected.join(bars.select("SimFinId", "Date"), on=["SimFinId", "Date"], how="anti").sort(
        ["SimFinId", "Date"]
    )


def bars_coverage(
    bars: pl.DataFrame, absent: pl.DataFrame, nyse_sessions: Sequence[date]
) -> TableCoverage:
    """Coverage row of ``simfin_equity_bar``.

    ``absent`` is the output of :func:`absent_session_counts`; ``nyse_sessions`` the NYSE
    sessions between the first and last file date (from the project calendar), compared with the
    dates present in the file.
    """
    usable = bars.filter(pl.col("quote_status") == "ok")
    dup_groups, dup_rows = _dup_stats(bars, ("SimFinId", "Date"))
    by_year: dict[str, dict[str, int]] = {}
    yearly = (
        bars.with_columns(year=pl.col("Date").dt.year())
        .group_by("year")
        .agg(
            rows=pl.len(),
            missing_quotes=(pl.col("quote_status") == "missing").sum(),
            missing_no_trade=(pl.col("missing_reason") == "no_trade").sum(),
            missing_unknown=(pl.col("missing_reason") == "unknown").sum(),
            zero_volume_quotes=pl.col("flag_zero_volume").sum(),
            partial_zero_price_rows=pl.col("flag_partial_zero_price").sum(),
            shares_outstanding_null=pl.col("Shares Outstanding").is_null().sum(),
            dividend_events=pl.col("Dividend").is_not_null().sum(),
            dividends_rounded_to_zero=pl.col("flag_dividend_rounded_to_zero").sum(),
        )
        .sort("year")
    )
    absent_year = (
        absent.with_columns(year=pl.col("Date").dt.year()).group_by("year").agg(n=pl.len())
    )
    absent_by_year = {int(y): int(n) for y, n in absent_year.iter_rows()}
    for rec in yearly.iter_rows(named=True):
        year = int(rec.pop("year"))
        entry = {k: int(v) for k, v in rec.items()}
        entry["absent_rows_within_instrument_span"] = absent_by_year.get(year, 0)
        by_year[str(year)] = entry
    file_dates = set(bars["Date"].unique().to_list())
    sessions = set(nyse_sessions)
    notes = (
        f"file dates not NYSE sessions: {len(file_dates - sessions)}",
        f"NYSE sessions between the first and last file date absent from the file: "
        f"{len(sessions - file_dates)}",
        "absent rows = instrument-dates inside an instrument's own first..last span on dates "
        "present in the file; their reason is unknown (no_trade, outage and halts are not "
        "distinguishable in the export)",
    )
    return TableCoverage(
        table="simfin_equity_bar",
        rows=bars.height,
        earliest_usable_date=_iso(usable["Date"].min()),
        latest_usable_date=_iso(usable["Date"].max()),
        distinct_instruments=int(bars["SimFinId"].n_unique()),
        duplicate_key_groups=dup_groups,
        duplicate_key_rows=dup_rows,
        restated_rows=None,
        rows_without_usable_availability=None,
        missingness_by_year=by_year,
        notes=notes,
    )


def statements_coverage(
    annotated: pl.DataFrame, table_name: str, value_columns: Sequence[str]
) -> TableCoverage:
    """Coverage row of one annual statement table (wide, annotated with clocks and rejects).

    Earliest and latest usable date are the dates of ``available_at`` of accepted rows. Restated
    rows follow the guide's definition (``Restated Date != Publish Date``). Missingness by year
    (year of ``Report Date``) counts blank value cells.
    """
    accepted = annotated.filter(pl.col("reject_reason").is_null())
    rejected = annotated.filter(pl.col("reject_reason").is_not_null())
    groups1, rows1 = _dup_stats(annotated, ("SimFinId", "Report Date"))
    _, rows2 = _dup_stats(annotated, ("SimFinId", "Fiscal Year"))
    restated = annotated.filter(pl.col("Restated Date") != pl.col("Publish Date")).height
    blank_expr = [pl.col(c).is_null().cast(pl.Int64) for c in value_columns]
    yearly = (
        annotated.with_columns(year=pl.col("Report Date").dt.year())
        .with_columns(blank_cells=pl.sum_horizontal(*blank_expr))
        .group_by("year")
        .agg(
            rows=pl.len(),
            value_cells=pl.len() * len(value_columns),
            blank_cells=pl.col("blank_cells").sum(),
            rejected_rows=pl.col("reject_reason").is_not_null().sum(),
            restated_rows=(pl.col("Restated Date") != pl.col("Publish Date")).sum(),
        )
        .sort("year")
    )
    by_year = {
        str(int(rec["year"])): {k: int(v) for k, v in rec.items() if k != "year"}
        for rec in yearly.iter_rows(named=True)
    }
    reject_counts = {
        str(reason): int(n)
        for reason, n in rejected.group_by("reject_reason")
        .agg(n=pl.len())
        .sort("reject_reason")
        .iter_rows()
    }
    blank_by_column = {
        c: int(annotated[c].null_count()) for c in value_columns if annotated[c].null_count() > 0
    }
    notes = (
        "rejected rows by reason: "
        + (", ".join(f"{k}={v}" for k, v in reject_counts.items()) or "none"),
        f"blank cells by column (columns with any): {blank_by_column}",
        f"duplicate (SimFinId, Fiscal Year) rows: {rows2}",
    )
    first_avail = accepted.select(pl.col("available_at").min()).item()
    last_avail = accepted.select(pl.col("available_at").max()).item()
    return TableCoverage(
        table=table_name,
        rows=annotated.height,
        earliest_usable_date=_iso(first_avail),
        latest_usable_date=_iso(last_avail),
        distinct_instruments=int(annotated["SimFinId"].n_unique()),
        duplicate_key_groups=groups1,
        duplicate_key_rows=rows1,
        restated_rows=restated,
        rows_without_usable_availability=rejected.height,
        missingness_by_year=by_year,
        notes=notes,
    )


def companies_coverage(
    companies: pl.DataFrame, price_ids: set[int], statement_ids: set[int]
) -> TableCoverage:
    """Coverage row of the companies table (identifiers, not a time series)."""
    dup_groups, dup_rows = _dup_stats(companies, ("SimFinId",))
    ids = set(companies["SimFinId"].to_list())
    null_counts = {
        c: int(companies[c].null_count())
        for c in ("Ticker", "Company Name", "IndustryId", "ISIN", "CIK", "Main Currency")
    }
    notes = (
        f"null counts: {null_counts}",
        f"ids with price history: {len(ids & price_ids)}",
        f"ids with an annual statement row: {len(ids & statement_ids)}",
        f"ids with a price history but no company record: {len(price_ids - ids)}",
    )
    return TableCoverage(
        table="simfin_company",
        rows=companies.height,
        earliest_usable_date=None,
        latest_usable_date=None,
        distinct_instruments=len(ids),
        duplicate_key_groups=dup_groups,
        duplicate_key_rows=dup_rows,
        restated_rows=None,
        rows_without_usable_availability=None,
        missingness_by_year={},
        notes=notes,
    )


def industries_coverage(industries: pl.DataFrame) -> TableCoverage:
    """Coverage row of the industries table."""
    dup_groups, dup_rows = _dup_stats(industries, ("IndustryId",))
    return TableCoverage(
        table="simfin_industry",
        rows=industries.height,
        earliest_usable_date=None,
        latest_usable_date=None,
        distinct_instruments=int(industries["IndustryId"].n_unique()),
        duplicate_key_groups=dup_groups,
        duplicate_key_rows=dup_rows,
        restated_rows=None,
        rows_without_usable_availability=None,
        missingness_by_year={},
        notes=(f"sectors: {industries['Sector'].n_unique()}",),
    )
