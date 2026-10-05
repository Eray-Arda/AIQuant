"""First acquisition audit of the SimFin export: pipeline, audit items, reports (WP4, [G p.5]).

``python -m aiquant.audit.acquisition_audit --manifest reports/wp4/source_manifest.json``

Reads exact snapshot ids from the source manifest (no implicit "latest"), verifies each archive
hash, normalizes every table, runs the domain invariants ([G p.7]) and produces

* one coverage row per table, the survivor/disappeared report, the identifier map;
* the four explicit audit items of the plan (raw vs adjusted prices, ``Adj. Close`` methodology,
  shares basis, vintage);
* the ten audit companies chosen from the export, with recorded gaps;
* detailed per-row outputs under ``data/reports/wp4/`` (gitignored; may hold vendor values);
* the committed report ``reports/wp4/acquisition_audit.json`` and ``.md``: aggregates, counts,
  dates, identifiers, hashes and findings ONLY, with no vendor price, volume, share count or
  statement value (licence). The report is a pure function of the input snapshot hashes: no
  wall clock, no randomness; two runs give byte-identical files.

Design: ``specs/wp4_design.md`` section 4.4.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

import polars as pl

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.provenance import adapter_commit, utc_now
from aiquant.adapters.simfin import (
    SIMFIN_TABLES,
    SimfinTable,
    TableKind,
    write_canonical_json,
)
from aiquant.adapters.simfin_normalize import (
    SHARE_COUNT_COLUMNS,
    STATEMENT_MISSING_COLUMNS,
    STATEMENT_VERSION_COLUMNS,
    StatementLong,
    annotate_statement_clocks,
    check_units,
    extract_member,
    normalize_bars,
    read_table,
    statements_to_long,
    to_statement_versions,
)
from aiquant.audit.coverage import (
    TableCoverage,
    absent_session_counts,
    bars_coverage,
    companies_coverage,
    industries_coverage,
    statements_coverage,
)
from aiquant.audit.invariants import (
    InvariantResult,
    check_availability_order,
    check_monotonic_intervals,
    check_non_overlapping_intervals,
    check_unique_keys,
    run_bar_invariants,
)
from aiquant.audit.selection import Selection, select_audit_companies
from aiquant.audit.split_audit import SplitAudit, build_split_audit, load_verifications
from aiquant.audit.survivorship import survivorship_report
from aiquant.calendar import nyse
from aiquant.equity.corporate_actions import (
    MIN_DIVISIBLE_RUN,
    assess_split_unadjustment,
    compare_adj_close,
    max_price_decimals,
    share_count_change_profile,
    split_probe_continuity,
)
from aiquant.equity.identifiers import (
    IDENTIFIER_MAP_COLUMNS,
    MIN_ALIAS_COMMON_DATES,
    alias_evidence,
    build_identifier_map,
    summarize_identifier_map,
)
from aiquant.pit.model import validate_dataset
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.catalog import RunManifest, resolve_run
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import parse_utc_iso_z

__all__ = [
    "EXTERNAL_SPLIT_PROBES",
    "REPORT_SCHEMA",
    "AuditConfig",
    "AuditOutcome",
    "main",
    "render_markdown",
    "run_audit",
]

REPORT_SCHEMA: Final = "simfin_acquisition_audit_v2"

#: key columns that are legitimately null (a row-level reject has no source column); null counts
#: as a value in the duplicate check, so the key stays unique.
_NULLABLE_KEYS: Final = frozenset({("simfin_statement_missing", "source_column")})

#: Publicly reported stock splits (first post-split trading day) used ONLY as cross-checks of the
#: detected events and as continuity probes of the adjusted ``Close`` (audit item 1). They are
#: analyst knowledge, NOT export evidence and NOT verified by any project source on their own;
#: the SEC verification of the DETECTED factors is a separate check
#: (``audit.split_sec_verification``). They never select the "split" audit company: that is
#: chosen by rule from the detected, SEC-verified events.
EXTERNAL_SPLIT_PROBES: Final[tuple[tuple[str, date], ...]] = (
    ("AMZN", date(2022, 6, 6)),
    ("AVGO", date(2024, 7, 15)),
    ("CMG", date(2024, 6, 26)),
    ("GOOG", date(2022, 7, 18)),
    ("NVDA", date(2024, 6, 10)),
    ("TSLA", date(2022, 8, 25)),
    ("WMT", date(2024, 2, 26)),
)
_SIBLING_CLASS_TICKERS: Final = ("GOOGL", "BRK-B", "BF-B")
_FINANCIAL_SECTOR: Final = "Financial Services"
_SIGN_COLUMNS: Final = (
    "Cost of Revenue",
    "Operating Expenses",
    "Selling, General & Administrative",
    "Research & Development",
    "Interest Expense, Net",
    "Income Tax (Expense) Benefit, Net",
)


@dataclass(frozen=True)
class AuditConfig:
    """Paths and switches of one audit run."""

    manifest_path: Path
    registry_path: Path = Path("data/registry.sqlite")
    raw_root: Path = Path("data/raw")
    work_root: Path = Path("data/work")
    normalized_root: Path = Path("data/normalized")
    detail_dir: Path = Path("data/reports/wp4")
    report_dir: Path = Path("reports/wp4")
    repo_root: Path = Path(".")
    publish_releases: bool = False
    allow_dirty: bool = False
    #: minimum common dates of an alias pair (decision log D42; tests with a short synthetic
    #: window pass a smaller value explicitly)
    alias_min_common_dates: int = MIN_ALIAS_COMMON_DATES
    #: minimum divisible run of the split detection (decision log D42)
    split_min_run: int = MIN_DIVISIBLE_RUN
    #: SEC verification files written by ``audit.split_sec_verification``; ``None`` means the two
    #: default files of ``report_dir`` (read when present)
    split_verification_files: tuple[Path, ...] | None = None


@dataclass(frozen=True)
class AuditOutcome:
    """What a run produced."""

    report: dict[str, object]
    json_path: Path
    md_path: Path
    json_sha256: str
    md_sha256: str
    release_version: str
    releases: tuple[str, ...] = ()


@dataclass
class _Loaded:
    run: RunManifest
    snapshots: dict[str, SourceSnapshot]
    companies: pl.DataFrame
    industries: pl.DataFrame
    bars_raw: pl.DataFrame
    wide: dict[str, pl.DataFrame] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------------


def _table_by_logical(name: str) -> SimfinTable:
    for table in SIMFIN_TABLES:
        if table.logical_name == name:
            return table
    raise KeyError(name)


def _load(
    store: SnapshotStore, registry: Registry, manifest_doc: Mapping[str, object], work_root: Path
) -> _Loaded:
    tables = manifest_doc.get("tables")
    if not isinstance(tables, dict):
        raise AdapterError("source manifest has no 'tables' mapping")
    requests: dict[str, str] = {}
    for table in SIMFIN_TABLES:
        entry = tables.get(table.logical_name)
        if not isinstance(entry, dict) or not isinstance(entry.get("snapshot_id"), str):
            raise AdapterError(f"source manifest lacks table {table.logical_name!r}")
        requests[table.logical_name] = str(entry["snapshot_id"])
    run = resolve_run(registry, requests)
    snapshots: dict[str, SourceSnapshot] = {}
    frames: dict[str, pl.DataFrame] = {}
    for table in SIMFIN_TABLES:
        snapshot_id = run.get(table.logical_name).resolved_id
        snapshots[table.logical_name] = store.verify_snapshot(snapshot_id)
        csv_path = extract_member(
            store.snapshot_path(snapshot_id), table, work_root / "simfin" / snapshot_id
        )
        frame = read_table(csv_path, table)
        check_units(frame, table)
        if table.fiscal_period_label is not None:
            labels = sorted(frame["Fiscal Period"].drop_nulls().unique().to_list())
            if labels != [table.fiscal_period_label]:
                raise ParseError(
                    f"{table.logical_name}: fiscal period labels {labels} differ from "
                    f"{table.fiscal_period_label!r}"
                )
        frames[table.logical_name] = frame
    loaded = _Loaded(
        run=run,
        snapshots=snapshots,
        companies=frames["companies"],
        industries=frames["industries"],
        bars_raw=frames["shareprices_daily"],
    )
    loaded.wide = {
        t.logical_name: frames[t.logical_name]
        for t in SIMFIN_TABLES
        if t.kind is TableKind.STATEMENT
    }
    return loaded


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------


def _jsonable(value: object) -> object:
    """Recursively convert to JSON-safe values (dates to ISO text, NaN/inf to None)."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            return _jsonable(to_dict())
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return [_jsonable(v) for v in value]
    if isinstance(value, set | frozenset):
        return [_jsonable(v) for v in sorted(value, key=str)]
    raise TypeError(f"cannot serialize {type(value).__name__}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _iso(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _as_float(value: object) -> float:
    if isinstance(value, int | float):
        return float(value)
    raise TypeError(f"expected a number, got {type(value).__name__}")


def _escape_md(text: str | None) -> str:
    if text is None:
        return ""
    return text.replace("|", "\\|").replace("\n", " ").replace("\r", " ")


# ---------------------------------------------------------------------------------------------
# Statement analysis
# ---------------------------------------------------------------------------------------------


def _restatement_pattern(annotated: pl.DataFrame) -> pl.DataFrame:
    """Classify each row's ``Restated Date`` against the publish dates of the next periods.

    Columns added: ``pattern`` and ``lag_days`` (Restated minus Publish). A mechanical
    comparative-filing update equals the Publish Date of the next annual period (balance
    sheets) or of the one after (income statements with three years); an OFF-CYCLE candidate is
    a Restated Date strictly between the row's Publish Date and the next annual Publish Date.
    """
    ordered = annotated.sort(["SimFinId", "Report Date"]).with_columns(
        pd1=pl.col("Publish Date").shift(-1).over("SimFinId"),
        pd2=pl.col("Publish Date").shift(-2).over("SimFinId"),
        pd3=pl.col("Publish Date").shift(-3).over("SimFinId"),
    )
    restated = pl.col("Restated Date")
    return ordered.with_columns(
        lag_days=(restated - pl.col("Publish Date")).dt.total_days(),
        pattern=pl.when(restated.is_null() | pl.col("Publish Date").is_null())
        .then(pl.lit("date_missing"))
        .when(restated < pl.col("Publish Date"))
        .then(pl.lit("restated_before_publish"))
        .when(restated == pl.col("Publish Date"))
        .then(pl.lit("equals_publish_never_restated_per_vendor"))
        .when(restated == pl.col("pd1"))
        .then(pl.lit("equals_publish_of_period_plus_1"))
        .when(restated == pl.col("pd2"))
        .then(pl.lit("equals_publish_of_period_plus_2"))
        .when(restated == pl.col("pd3"))
        .then(pl.lit("equals_publish_of_period_plus_3"))
        .when(pl.col("pd1").is_null())
        .then(pl.lit("no_later_period_in_export"))
        .when(restated < pl.col("pd1"))
        .then(pl.lit("before_next_annual_publish_off_cycle"))
        .otherwise(pl.lit("after_next_annual_publish_other")),
    )


def _quantiles(values: pl.Series) -> dict[str, int | None]:
    clean = values.drop_nulls()
    if clean.len() == 0:
        return {"p05": None, "p25": None, "p50": None, "p75": None, "p95": None}
    out: dict[str, int | None] = {}
    for label, q in (("p05", 0.05), ("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p95", 0.95)):
        value = clean.quantile(q, interpolation="nearest")
        out[label] = None if value is None else int(value)
    return out


def _vintage_evidence(
    annotated: dict[str, pl.DataFrame], patterns: dict[str, pl.DataFrame]
) -> dict[str, object]:
    per_table: dict[str, object] = {}
    total_rows = total_restated = 0
    for name in sorted(annotated):
        frame = annotated[name]
        pattern = patterns[name]
        total_rows += frame.height
        restated = frame.filter(pl.col("Restated Date") != pl.col("Publish Date")).height
        total_restated += restated
        counts = {
            str(p): int(n)
            for p, n in pattern.group_by("pattern").agg(n=pl.len()).sort("pattern").iter_rows()
        }
        later = pattern.filter(
            pl.col("pattern").is_in(
                [
                    "equals_publish_of_period_plus_1",
                    "equals_publish_of_period_plus_2",
                    "equals_publish_of_period_plus_3",
                    "before_next_annual_publish_off_cycle",
                    "after_next_annual_publish_other",
                    "no_later_period_in_export",
                ]
            )
        )
        latest_per_id = pattern.group_by("SimFinId").agg(last=pl.col("Report Date").max())
        latest_rows = pattern.join(latest_per_id, on="SimFinId").filter(
            pl.col("Report Date") == pl.col("last")
        )
        per_table[name] = {
            "rows": frame.height,
            "restated_rows_guide_definition": restated,
            "restated_share": round(restated / frame.height, 6) if frame.height else None,
            "restated_rows_in_latest_period_of_company": latest_rows.filter(
                pl.col("Restated Date") != pl.col("Publish Date")
            ).height,
            "latest_period_rows": latest_rows.height,
            "pattern_counts": counts,
            "lag_days_restated_after_publish": _quantiles(
                later.get_column("lag_days") if later.height else pl.Series([], dtype=pl.Int64)
            ),
            "restated_date_before_publish_rows": int(counts.get("restated_before_publish", 0)),
        }
    return {
        "per_table": per_table,
        "rows_total": total_rows,
        "restated_rows_total": total_restated,
        "restated_share_total": round(total_restated / total_rows, 6) if total_rows else None,
    }


def _balance_identity(
    wide: dict[str, pl.DataFrame],
) -> tuple[dict[str, object], pl.DataFrame]:
    """Scale-consistency evidence (not a gate): balance-sheet identities on the vendor values.

    The export has no unit or scale column; a row whose components were scaled differently
    (the USD versus thousands-of-USD case of [G p.5]) breaks ``Total Liabilities + Total Equity
    = Total Liabilities & Equity``. Counts are descriptive; ``rows_difference_exceeds_total``
    counts rows where the difference is larger than the total itself. Returns the aggregate
    evidence and a per-row detail frame (ids and dates, relative difference) for the
    gitignored output.
    """
    out: dict[str, object] = {}
    details: list[pl.DataFrame] = []
    for name in sorted(wide):
        frame = wide[name]
        if not {"Total Liabilities", "Total Equity", "Total Liabilities & Equity"} <= set(
            frame.columns
        ):
            continue
        both = frame.filter(
            pl.col("Total Liabilities").is_not_null()
            & pl.col("Total Equity").is_not_null()
            & pl.col("Total Liabilities & Equity").is_not_null()
        ).with_columns(
            diff=(
                pl.col("Total Liabilities")
                + pl.col("Total Equity")
                - pl.col("Total Liabilities & Equity")
            ).abs()
        )
        nonzero = both.filter(pl.col("diff") != 0)
        rel = nonzero.filter(pl.col("Total Liabilities & Equity") != 0).with_columns(
            rel=pl.col("diff") / pl.col("Total Liabilities & Equity").abs()
        )
        worst = rel.sort(["rel", "SimFinId"], descending=[True, False])
        exceeds = rel.filter(pl.col("rel") > 1.0)
        entry: dict[str, object] = {
            "rows_with_all_three": both.height,
            "exact_identity_violations": nonzero.height,
            "violation_share": round(nonzero.height / both.height, 6) if both.height else None,
            "max_relative_difference": _as_float(rel["rel"].max()) if rel.height else 0.0,
            "rows_difference_exceeds_total": exceeds.height,
            "simfin_ids_with_difference_exceeding_total": sorted(
                int(i) for i in exceeds["SimFinId"].unique().to_list()
            )[:20],
            "worst_simfin_ids": list(dict.fromkeys(int(i) for i in worst["SimFinId"].to_list()))[
                :5
            ],
        }
        if "Total Assets" in frame.columns:
            ta = frame.filter(
                pl.col("Total Assets").is_not_null()
                & pl.col("Total Liabilities & Equity").is_not_null()
            )
            entry["assets_vs_liabilities_and_equity_violations"] = ta.filter(
                pl.col("Total Assets") != pl.col("Total Liabilities & Equity")
            ).height
        out[name] = entry
        details.append(
            rel.select(
                pl.lit(name).alias("table"),
                pl.col("SimFinId"),
                pl.col("Report Date"),
                pl.col("rel").alias("relative_difference"),
            )
        )
    detail = (
        pl.concat(details).sort(["table", "SimFinId", "Report Date"])
        if details
        else pl.DataFrame(
            schema={
                "table": pl.Utf8,
                "SimFinId": pl.Int64,
                "Report Date": pl.Date,
                "relative_difference": pl.Float64,
            }
        )
    )
    return out, detail


def _sign_convention(wide: dict[str, pl.DataFrame]) -> dict[str, object]:
    out: dict[str, object] = {}
    for name in sorted(wide):
        frame = wide[name]
        cols: dict[str, object] = {}
        for column in _SIGN_COLUMNS:
            if column not in frame.columns:
                continue
            nn = frame.filter(pl.col(column).is_not_null())
            if nn.height == 0:
                continue
            cols[column] = {
                "non_null": nn.height,
                "share_negative": round(nn.filter(pl.col(column) < 0).height / nn.height, 6),
                "share_positive": round(nn.filter(pl.col(column) > 0).height / nn.height, 6),
            }
        if cols:
            out[name] = cols
    return out


# ---------------------------------------------------------------------------------------------
# Audit items
# ---------------------------------------------------------------------------------------------


def _item1_raw_vs_adjusted(
    bars: pl.DataFrame,
    companies: pl.DataFrame,
    columns: Sequence[str],
    split: SplitAudit,
) -> dict[str, object]:
    usable = bars.filter(pl.col("quote_status") == "ok")
    close_decimals = max_price_decimals(usable["Close"])
    dividend_decimals = max_price_decimals(usable["Dividend"], cap=8)
    evidence = assess_split_unadjustment(columns, price_decimals=close_decimals)
    ticker_to_id = {
        str(t): int(i)
        for i, t in zip(companies["SimFinId"].to_list(), companies["Ticker"].to_list(), strict=True)
        if t is not None
    }
    accepted = split.events.filter(
        (pl.col("status") == "accepted") & (pl.col("event_kind") == "forward_split")
    )
    probes: list[dict[str, object]] = []
    for ticker, probe_date in EXTERNAL_SPLIT_PROBES:
        sid = ticker_to_id.get(ticker)
        entry: dict[str, object] = {
            "ticker": ticker,
            "effective_date": probe_date.isoformat(),
            "source": "analyst knowledge of a publicly reported split; NOT export evidence and "
            "NOT verified by a project source on its own (the DETECTED factor is SEC-verified "
            "separately, see split_detection.sec_verification)",
            "simfin_id": sid,
        }
        if sid is None:
            entry["abs_return_percentile_in_own_history"] = None
            entry["detected_event"] = None
            entry["note"] = "ticker not present in the export"
        else:
            series = usable.filter(pl.col("SimFinId") == sid).sort("Date")
            entry["abs_return_percentile_in_own_history"] = split_probe_continuity(
                series["Date"].to_list(), series["Close"].to_list(), probe_date
            )
            near = [
                rec
                for rec in accepted.filter(pl.col("simfin_id") == sid).iter_rows(named=True)
                if abs((rec["effective_date"] - probe_date).days) <= 31
            ]
            near.sort(key=lambda rec: abs((rec["effective_date"] - probe_date).days))
            entry["detected_event"] = (
                None
                if not near
                else {
                    "effective_date": near[0]["effective_date"].isoformat(),
                    "factor": near[0]["factor"],
                    "days_detected_after_reported_date": (
                        near[0]["effective_date"] - probe_date
                    ).days,
                    "date_uncertainty_rows": near[0]["date_uncertainty_rows"],
                    "sec_verification_status": near[0]["sec_verification_status"],
                }
            )
        probes.append(entry)
    siblings = {t: (t in ticker_to_id) for t in _SIBLING_CLASS_TICKERS}
    return {
        "verdict": evidence.verdict,
        "exact_unadjustment_possible": evidence.exact_unadjustment_possible,
        "approximate_reconstruction_possible": evidence.approximate_reconstruction_possible,
        "split_columns_found": list(evidence.split_columns_found),
        "columns_checked": list(evidence.columns_checked),
        "close_max_decimals": close_decimals,
        "dividend_max_decimals": dividend_decimals,
        "reasons": list(evidence.reasons),
        "adjustment_basis": "Close, Open, High, Low, Volume and Dividend are split-adjusted to "
        "the download date (simfin names.py; probes below); Adj. Close is also dividend-adjusted",
        "split_detection": split.section,
        "external_split_probes": probes,
        "share_classes_present_in_export": siblings,
        "consequence": "D41: the raw close is rebuilt as Close x cumulative split factor with a "
        "cent-rounding band of 0.005 x factor and is used for the prior-raw-close screen ONLY "
        "(returns use the adjusted series); the $5 screen of [G p.9] is applied to it and names "
        "whose band straddles $5, with an unsupported (reverse or ambiguous) split pattern, or "
        "with too short a history are flagged, never guessed (exception E2, narrowed)",
    }


def _series_for(usable: pl.DataFrame, simfin_id: int) -> pl.DataFrame:
    return usable.filter(pl.col("SimFinId") == simfin_id).sort("Date")


def _item2_adj_close(
    bars: pl.DataFrame, security_ids: Sequence[tuple[int, str | None]]
) -> dict[str, object]:
    usable = bars.filter(pl.col("quote_status") == "ok")
    per_name: list[dict[str, object]] = []
    max_abs = 0.0
    max_rel = 0.0
    for sid, ticker in security_ids:
        series = _series_for(usable, sid)
        if series.height < 2:
            per_name.append({"simfin_id": sid, "ticker": ticker, "note": "fewer than 2 quotes"})
            continue
        cmp_ = compare_adj_close(
            series["Date"].to_list(),
            series["Close"].to_list(),
            series["Dividend"].to_list(),
            series["Adj. Close"].to_list(),
        )
        max_abs = max(max_abs, cmp_.max_abs_dev)
        if math.isfinite(cmp_.max_rel_dev):
            max_rel = max(max_rel, cmp_.max_rel_dev)
        per_name.append(
            {
                "simfin_id": sid,
                "ticker": ticker,
                "n_obs": cmp_.n_obs,
                "dividend_events_used": cmp_.n_dividend_events_used,
                "dividends_rounded_to_zero": cmp_.n_dividends_rounded_to_zero,
                "dividends_unusable": cmp_.n_dividends_unusable,
                "fitted_scale_vendor_over_reconstruction": round(cmp_.scale, 8),
                "last_row_adj_close_over_close": round(cmp_.last_row_vendor_over_close, 8),
                "max_abs_deviation_usd": round(cmp_.max_abs_dev, 6),
                "max_rel_deviation": round(cmp_.max_rel_dev, 8),
                "median_abs_deviation_usd": round(cmp_.median_abs_dev, 6),
                "max_vendor_ratio_step_rel": round(cmp_.max_ratio_step_rel, 8),
                "max_vendor_ratio_step_date": cmp_.max_ratio_step_date,
                "max_dividend_over_prior_close": round(cmp_.max_dividend_over_prior_close, 6),
            }
        )
    anchored = [
        r
        for r in per_name
        if isinstance(r.get("last_row_adj_close_over_close"), float)
        and r["last_row_adj_close_over_close"] != 1.0
    ]
    stepped = [r for r in per_name if isinstance(r.get("max_vendor_ratio_step_rel"), float)]
    largest = max(stepped, key=lambda r: float(str(r["max_vendor_ratio_step_rel"])), default=None)
    others_abs = [
        float(str(r["max_abs_deviation_usd"]))
        for r in per_name
        if largest is not None
        and r is not largest
        and isinstance(r.get("max_abs_deviation_usd"), float)
    ]
    largest_step: dict[str, object] | None = None
    if largest is not None:
        second = max(
            (float(str(r["max_vendor_ratio_step_rel"])) for r in stepped if r is not largest),
            default=0.0,
        )
        largest_step = {
            "ticker": largest["ticker"],
            "simfin_id": largest["simfin_id"],
            "date": largest["max_vendor_ratio_step_date"],
            "relative_step": largest["max_vendor_ratio_step_rel"],
            "second_largest_relative_step_among_audit_names": round(second, 8),
            "dividend_over_prior_close_max": largest["max_dividend_over_prior_close"],
            "reading": "the largest day-to-day change, among the audit names, of the ratio of the "
            "vendor Adj. Close to the Close + Dividend reconstruction: at this date the vendor "
            "adjustment differs from the Close + Dividend rule (compare the second-largest step; a "
            "large Dividend-column distribution, for example a spin-off, is the usual cause)",
        }
    return {
        "method": "adj_t = close_t * prod_{s>t}(1 - dividend_s / close_{s-1}) on usable quotes "
        "sorted by date; one scale (median vendor/reconstruction ratio) is fitted per name "
        "because the vendor series is anchored at the download date, not at the last file row",
        "audit_names": len(per_name),
        "max_abs_deviation_usd_over_names": round(max_abs, 6),
        "max_rel_deviation_over_names": round(max_rel, 8),
        "max_abs_deviation_usd_excluding_largest_step_name": round(max(others_abs, default=0.0), 6),
        "largest_vendor_ratio_step": largest_step,
        "price_rounding_granularity_usd": 0.01,
        "names_where_last_row_adj_close_differs_from_close": len(anchored),
        "per_name": per_name,
        "finding": "Adj. Close is a backward dividend adjustment anchored AFTER the last file row "
        "(its ratio to Close is not 1 at the last row); it equals the Close + Dividend "
        "reconstruction up to one fitted scale and the cent rounding of Close and Dividend, except "
        "where the Dividend column carries a large special distribution; dividends rounded to "
        "zero (zero is not 'no dividend') cannot be reproduced. No pass/fail threshold exists in "
        "[G]; the deviations are evidence for WP8/WP9 to judge. Use Adj. Close alone for total "
        "return, never add Dividend to it ([G p.8]).",
    }


def _item3_shares(
    bars: pl.DataFrame,
    wide: dict[str, pl.DataFrame],
    selected: Selection,
) -> dict[str, object]:
    profile = share_count_change_profile(bars)
    usable = bars.filter(pl.col("quote_status") == "ok").select(
        "SimFinId", "Date", "Shares Outstanding"
    )
    usable = usable.filter(pl.col("Shares Outstanding").is_not_null()).sort(["SimFinId", "Date"])
    per_company: list[dict[str, object]] = []
    for company in selected.companies:
        for sid, ticker in company.securities:
            rows: list[pl.DataFrame] = []
            for name in ("income_annual", "income_banks_annual", "income_insurance_annual"):
                frame = wide[name]
                part = frame.filter(
                    (pl.col("SimFinId") == sid) & pl.col("Publish Date").is_not_null()
                ).select(
                    "SimFinId",
                    pl.col("Publish Date").alias("Date"),
                    pl.col("Shares (Basic)"),
                    pl.col("Shares (Diluted)"),
                )
                rows.append(part)
            stmt = pl.concat(rows).sort("Date")
            if stmt.height == 0:
                per_company.append(
                    {"simfin_id": sid, "ticker": ticker, "category": company.category, "rows": 0}
                )
                continue
            joined = stmt.join_asof(
                usable.filter(pl.col("SimFinId") == sid),
                on="Date",
                by="SimFinId",
                strategy="backward",
                check_sortedness=False,
            ).filter(pl.col("Shares Outstanding").is_not_null())
            basic = joined.filter(
                pl.col("Shares (Basic)").is_not_null() & (pl.col("Shares (Basic)") > 0)
            ).with_columns(ratio=pl.col("Shares Outstanding") / pl.col("Shares (Basic)"))
            per_company.append(
                {
                    "simfin_id": sid,
                    "ticker": ticker,
                    "category": company.category,
                    "statement_rows_compared": basic.height,
                    "daily_over_weighted_basic_ratio_min": None
                    if basic.height == 0
                    else round(_as_float(basic["ratio"].min()), 4),
                    "daily_over_weighted_basic_ratio_max": None
                    if basic.height == 0
                    else round(_as_float(basic["ratio"].max()), 4),
                }
            )
    return {
        "daily_shares_outstanding_field": {
            "present": True,
            "dated_by": "the price date; no as-of date of the share count is supplied",
            "rows": profile.rows,
            "null_rows": profile.null_rows,
            "null_share": round(profile.null_rows / profile.rows, 6) if profile.rows else None,
            "ids_with_any_value": profile.ids_with_any_value,
            "ids_with_change": profile.ids_with_change,
            "change_events": profile.change_events,
            "change_ratio_buckets": profile.ratio_buckets,
            "large_changes_with_continuous_price": profile.large_changes_with_continuous_price,
            "basis": "split-adjusted to the download date (consistent with Close and Volume)",
        },
        "statement_share_columns": {
            "columns": list(SHARE_COUNT_COLUMNS),
            "basis": "weighted average for the period, not period-end shares outstanding "
            "([G p.8]); restated to the latest split basis",
        },
        "audit_company_comparison": per_company,
        "verdict": "LIMITED: a dated daily Shares Outstanding field exists but its as-of date, "
        "point-in-time status and share-class basis are unverified and it shows large step "
        "changes with continuous price; statement shares are weighted averages. Market equity "
        "from SimFin is UNRESOLVED/LIMITED until a bounded SEC check (WP6) validates the field "
        "on the audit names; value-weight and size comparisons stay incomplete ([G p.8, p.9]).",
    }


def _share_basis_probes(
    wide: dict[str, pl.DataFrame], bars: pl.DataFrame, companies: pl.DataFrame
) -> list[dict[str, object]]:
    """Export-derived test that statement share counts are on the latest split basis.

    For each externally reported split probe, take the last annual statement published before
    the split date and compare its weighted-average basic shares with the daily
    ``Shares Outstanding`` on that publish date. Both would differ by the split ratio if the
    statement were the original filing's; a ratio near 1 means the statement is on the post-split
    basis (a later vintage than its Publish Date).
    """
    usable = bars.filter(pl.col("quote_status") == "ok").select(
        "SimFinId", "Date", "Shares Outstanding"
    )
    usable = usable.filter(pl.col("Shares Outstanding").is_not_null()).sort(["SimFinId", "Date"])
    out: list[dict[str, object]] = []
    ticker_to_id = {
        str(t): int(i)
        for i, t in zip(companies["SimFinId"].to_list(), companies["Ticker"].to_list(), strict=True)
        if t is not None
    }
    for ticker, split_date in EXTERNAL_SPLIT_PROBES:
        sid = ticker_to_id.get(ticker)
        entry: dict[str, object] = {
            "ticker": ticker,
            "split_effective_date": split_date.isoformat(),
        }
        if sid is None:
            entry["note"] = "ticker not present in the export"
            out.append(entry)
            continue
        stmt = (
            wide["income_annual"]
            .filter(
                (pl.col("SimFinId") == sid)
                & (pl.col("Publish Date") < split_date)
                & pl.col("Shares (Basic)").is_not_null()
            )
            .sort("Publish Date")
        )
        if stmt.height == 0:
            entry["note"] = "no annual statement published before the split date in the export"
            out.append(entry)
            continue
        last = stmt.tail(1).select(
            pl.col("SimFinId"),
            pl.col("Publish Date").alias("Date"),
            pl.col("Shares (Basic)"),
            pl.col("Report Date"),
        )
        joined = last.join_asof(
            usable.filter(pl.col("SimFinId") == sid),
            on="Date",
            by="SimFinId",
            strategy="backward",
            check_sortedness=False,
        )
        row = joined.row(0, named=True)
        daily = row["Shares Outstanding"]
        entry["statement_report_date"] = _iso(row["Report Date"])
        entry["statement_publish_date"] = _iso(row["Date"])
        entry["daily_over_statement_basic_shares"] = (
            None if daily is None else round(float(daily) / float(row["Shares (Basic)"]), 4)
        )
        out.append(entry)
    return out


def _item4_vintage(
    annotated: dict[str, pl.DataFrame],
    patterns: dict[str, pl.DataFrame],
    share_probes: list[dict[str, object]],
    entitlement: Mapping[str, object] | None,
) -> dict[str, object]:
    evidence = _vintage_evidence(annotated, patterns)
    premium: list[object] = []
    if entitlement is not None:
        raw = entitlement.get("variants_not_obtainable_on_this_tier_or_unknown")
        if isinstance(raw, list):
            premium = [p for p in raw if isinstance(p, dict)]
    return {
        "verdict": "ONLY LATEST RESTATEMENTS: the FREE export holds one row per company and fiscal "
        "year with the latest vendor values; original vintages are absent; fundamental-panel "
        "evidence LIMITED ([G p.11]).",
        "one_row_per_company_and_fiscal_year": True,
        "accession_and_form_available": False,
        "restatement_evidence": evidence,
        "share_basis_probes_external_split_dates": share_probes,
        "premium_probe_outcomes_from_entitlement_audit": premium,
        "routing": "every statement row is restated_unknown_vintage: exploratory panel only, "
        "flagged exclude_from_PIT_claim; no SimFin row enters the PIT panel",
        "interpretation": "Restated Date differs from Publish Date on most rows with the lag of "
        "the next annual filing(s) (about one year for balance sheets, about two for income "
        "statements): a mechanical latest-comparative-filing date, not an isolated restatement "
        "event. A row with Restated Date equal to Publish Date is vendor-asserted never "
        "restated, unverified (no accession).",
    }


# ---------------------------------------------------------------------------------------------
# Features for the audit-company selection
# ---------------------------------------------------------------------------------------------


def _features(
    *,
    companies: pl.DataFrame,
    industries: pl.DataFrame,
    bars: pl.DataFrame,
    absent: pl.DataFrame,
    id_map: pl.DataFrame,
    wide: dict[str, pl.DataFrame],
    patterns: dict[str, pl.DataFrame],
    split_features: pl.DataFrame,
) -> pl.DataFrame:
    usable = bars.filter(pl.col("quote_status") == "ok")
    prices = usable.group_by("SimFinId").agg(
        n_quotes=pl.len(), first_price=pl.col("Date").min(), last_price=pl.col("Date").max()
    )
    missing = (
        bars.filter(pl.col("quote_status") == "missing")
        .group_by("SimFinId")
        .agg(n_missing_quotes=pl.len())
    )
    absent_counts = absent.group_by("SimFinId").agg(n_absent_rows=pl.len())
    feat = (
        companies.select(
            pl.col("SimFinId").alias("simfin_id"),
            pl.col("Ticker").alias("ticker"),
            pl.col("Company Name").alias("company_name"),
            pl.col("CIK").alias("cik"),
            "IndustryId",
        )
        .join(
            industries.select("IndustryId", pl.col("Sector").alias("sector")),
            on="IndustryId",
            how="left",
        )
        .drop("IndustryId")
        .join(prices.rename({"SimFinId": "simfin_id"}), on="simfin_id", how="left")
        .join(missing.rename({"SimFinId": "simfin_id"}), on="simfin_id", how="left")
        .join(absent_counts.rename({"SimFinId": "simfin_id"}), on="simfin_id", how="left")
        .join(id_map.select("simfin_id", "status"), on="simfin_id", how="left")
    )
    feat = feat.join(split_features, on="simfin_id", how="left")
    for column in (
        "n_quotes",
        "n_missing_quotes",
        "n_absent_rows",
        "n_split_events_accepted",
        "n_split_events_unsupported",
        "n_split_events_verified",
    ):
        feat = feat.with_columns(pl.col(column).fill_null(0).cast(pl.Int64))
    family_cols = {
        "income_annual": "n_income",
        "balance_annual": "n_balance",
        "income_banks_annual": "n_income_banks",
        "balance_banks_annual": "n_balance_banks",
        "income_insurance_annual": "n_income_insurance",
        "balance_insurance_annual": "n_balance_insurance",
    }
    for logical, column in family_cols.items():
        counts = (
            wide[logical]
            .group_by("SimFinId")
            .agg(n=pl.len())
            .rename({"SimFinId": "simfin_id", "n": column})
        )
        feat = feat.join(counts, on="simfin_id", how="left").with_columns(
            pl.col(column).fill_null(0).cast(pl.Int64)
        )
    restated_rows = pl.concat(
        [
            patterns[name].select(
                "SimFinId",
                (pl.col("Restated Date") > pl.col("Publish Date")).alias("restated"),
                (pl.col("pattern") == "before_next_annual_publish_off_cycle").alias("off_cycle"),
            )
            for name in ("income_annual", "balance_annual")
        ]
    )
    flags = restated_rows.group_by("SimFinId").agg(
        restated_all_rows=pl.col("restated").all(),
        off_cycle_rows=pl.col("off_cycle").sum(),
    )
    feat = feat.join(
        flags.rename({"SimFinId": "simfin_id"}), on="simfin_id", how="left"
    ).with_columns(
        restated_all_rows=pl.col("restated_all_rows").fill_null(False),
        off_cycle_rows=pl.col("off_cycle_rows").fill_null(0).cast(pl.Int64),
    )
    # same-CIK siblings
    cik_counts = companies.filter(pl.col("CIK").is_not_null()).group_by("CIK").agg(n=pl.len())
    sib = (
        companies.select(pl.col("SimFinId").alias("simfin_id"), pl.col("CIK").alias("cik"))
        .join(cik_counts.rename({"CIK": "cik"}), on="cik", how="left")
        .with_columns(sibling_ids=(pl.col("n").fill_null(1) - 1).cast(pl.Int64))
        .select("simfin_id", "sibling_ids")
    )
    feat = feat.join(sib, on="simfin_id", how="left")
    # a sibling (same CIK) whose last usable quote is later than this id's last quote
    last_by_id = {
        int(i): d
        for i, d in zip(prices["SimFinId"].to_list(), prices["last_price"].to_list(), strict=True)
    }
    members: dict[int, list[int]] = {}
    for sid, cik in zip(companies["SimFinId"].to_list(), companies["CIK"].to_list(), strict=True):
        if cik is not None:
            members.setdefault(int(cik), []).append(int(sid))
    later: list[bool] = []
    for sid, cik in zip(feat["simfin_id"].to_list(), feat["cik"].to_list(), strict=True):
        mine = last_by_id.get(int(sid))
        if cik is None or mine is None:
            later.append(False)
            continue
        later.append(
            any(
                last_by_id.get(o) is not None and last_by_id[o] > mine
                for o in members.get(int(cik), [])
                if o != int(sid)
            )
        )
    feat = feat.with_columns(has_later_sibling=pl.Series(later, dtype=pl.Boolean))
    return feat.sort("simfin_id")


# ---------------------------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------------------------


def _schema_check(
    name: str,
    frame: pl.DataFrame,
    expected_prefix: Sequence[str],
    *,
    exact: bool,
    key_columns: Sequence[str],
) -> CheckResult:
    """Release schema check: the contract columns (as a prefix, or exactly) and non-null keys.

    A source table keeps the vendor columns first and may append derived columns (``exact`` is
    False); the derived tables must match their documented column list exactly.
    """
    columns = frame.columns
    prefix_ok = columns[: len(expected_prefix)] == list(expected_prefix)
    exact_ok = columns == list(expected_prefix)
    null_keys = {c: int(frame[c].null_count()) for c in key_columns if c in columns}
    missing_keys = [c for c in key_columns if c not in columns]
    passed = (
        frame.height > 0
        and (exact_ok if exact else prefix_ok)
        and not missing_keys
        and all(n == 0 for n in null_keys.values())
    )
    return CheckResult(
        passed=passed,
        summary=f"{name}: {frame.height} rows, {len(columns)} columns; contract columns "
        f"{'exact' if exact else 'prefix'} match: {exact_ok if exact else prefix_ok}; "
        f"null key cells: {sum(null_keys.values())}",
        details={
            "rows": frame.height,
            "columns": len(columns),
            "expected_columns": len(expected_prefix),
            "mode": "exact" if exact else "prefix",
            "missing_key_columns": missing_keys,
            "null_key_cells": null_keys,
        },
    )


def _duplicate_check(name: str, frame: pl.DataFrame, key: Sequence[str]) -> CheckResult:
    result = check_unique_keys(frame, key, name)
    return CheckResult(
        passed=result.passed,
        summary=f"{name}: {result.violations} duplicate-key rows on ({', '.join(key)})",
        details=result.to_dict(),
    )


def run_audit(config: AuditConfig, *, now_utc: datetime | None = None) -> AuditOutcome:
    """Run the whole audit and write the detail outputs and the committed reports.

    Raises:
        AdapterError: the manifest is incomplete.
        ChecksumMismatchError: an archive no longer matches its registered hash.
    """
    manifest_bytes = config.manifest_path.read_bytes()
    manifest_doc = json.loads(manifest_bytes)
    entitlement_path = config.report_dir / "entitlement_audit.json"
    entitlement: dict[str, object] | None = (
        json.loads(entitlement_path.read_text("utf-8")) if entitlement_path.is_file() else None
    )
    config.detail_dir.mkdir(parents=True, exist_ok=True)
    config.report_dir.mkdir(parents=True, exist_ok=True)

    with Registry(config.registry_path) as registry:
        store = SnapshotStore(registry, config.raw_root)
        loaded = _load(store, registry, manifest_doc, config.work_root)
        report, detail, tables_for_release = _analyse(loaded, entitlement, manifest_bytes, config)
        for filename, content in detail.items():
            path = config.detail_dir / filename
            if isinstance(content, pl.DataFrame):
                content.write_parquet(path)
            else:
                path.write_text(
                    json.dumps(_jsonable(content), sort_keys=True, indent=2) + "\n",
                    encoding="utf-8",
                )
        # the committed report is final before anything is published: the release version is
        # derived from its hash (a changed report is a new version, never an overwrite), and the
        # registry records the hash of exactly the file that stays committed
        json_path, md_path, json_sha, md_sha = _write_reports(report, config)
        (config.detail_dir / "report_sha256.txt").write_text(
            f"{json_sha}  acquisition_audit.json\n{md_sha}  acquisition_audit.md\n",
            encoding="utf-8",
        )
        releases: tuple[str, ...] = ()
        version = _release_version(json_sha)
        if config.publish_releases:
            commit = adapter_commit(config.repo_root, allow_dirty=config.allow_dirty)
            releases = _publish(
                registry,
                tables_for_release,
                loaded,
                report,
                json_path,
                commit,
                config.work_root,
                store.raw_root,
                config.normalized_root,
                version,
                now_utc or utc_now(),
            )
    return AuditOutcome(report, json_path, md_path, json_sha, md_sha, version, releases)


def _write_reports(report: dict[str, object], config: AuditConfig) -> tuple[Path, Path, str, str]:
    json_path = config.report_dir / "acquisition_audit.json"
    md_path = config.report_dir / "acquisition_audit.md"
    payload = _jsonable(report)
    if not isinstance(payload, dict):
        raise TypeError("report must serialize to a mapping")
    json_sha = write_canonical_json(json_path, payload)
    # render from the canonical bytes that were written, so the Markdown is a pure function of
    # the committed JSON (key order and number formatting included)
    canonical = json.loads(json_path.read_text("utf-8"))
    md_text = render_markdown(canonical, json_sha)
    md_bytes = md_text.encode("utf-8")
    md_path.write_bytes(md_bytes)
    return json_path, md_path, json_sha, hashlib.sha256(md_bytes).hexdigest()


def _analyse(
    loaded: _Loaded,
    entitlement: Mapping[str, object] | None,
    manifest_bytes: bytes,
    config: AuditConfig,
) -> tuple[dict[str, object], dict[str, object], dict[str, pl.DataFrame]]:
    companies = loaded.companies
    industries = loaded.industries
    ingested = {name: parse_utc_iso_z(snap.fetched_at) for name, snap in loaded.snapshots.items()}
    bars = normalize_bars(loaded.bars_raw)
    bar_invariants = list(run_bar_invariants(bars))
    export_first = bars.filter(pl.col("quote_status") == "ok")["Date"].min()
    export_last = bars.filter(pl.col("quote_status") == "ok")["Date"].max()
    if not isinstance(export_first, date) or not isinstance(export_last, date):
        raise ParseError("the price table has no usable quote")
    absent = absent_session_counts(bars)
    sessions = nyse.sessions(export_first, export_last)
    coverage: dict[str, TableCoverage] = {
        "shareprices_daily": bars_coverage(bars, absent, sessions),
    }

    annotated: dict[str, pl.DataFrame] = {}
    longs: dict[str, StatementLong] = {}
    statement_invariants: dict[str, list[InvariantResult]] = {}
    all_versions: list[pl.DataFrame] = []
    for table in SIMFIN_TABLES:
        if table.kind is not TableKind.STATEMENT:
            continue
        name = table.logical_name
        ann = annotate_statement_clocks(loaded.wide[name], table, ingested_at=ingested[name])
        annotated[name] = ann
        long = statements_to_long(ann, table, snapshot_id=loaded.snapshots[name].snapshot_id)
        longs[name] = long
        all_versions.append(long.versions)
        value_cols = [
            c
            for c in table.columns
            if c
            not in {
                "Ticker",
                "SimFinId",
                "Currency",
                "Fiscal Year",
                "Fiscal Period",
                "Report Date",
                "Publish Date",
                "Restated Date",
            }
        ]
        coverage[name] = statements_coverage(ann, name, value_cols)
        statement_invariants[name] = [
            check_unique_keys(ann, ("SimFinId", "Report Date"), "unique_simfinid_report_date"),
            check_unique_keys(ann, ("SimFinId", "Fiscal Year"), "unique_simfinid_fiscal_year"),
            check_unique_keys(long.versions, ("row_id",), "unique_statement_version_row_id"),
            check_availability_order(long.versions),
        ]
    versions = pl.concat(all_versions)
    versions_loadable = _check_loadable(versions)

    patterns = {name: _restatement_pattern(frame) for name, frame in annotated.items()}
    identity_evidence, identity_detail = _balance_identity(loaded.wide)
    statement_ids: set[int] = {
        int(i) for frame in loaded.wide.values() for i in frame["SimFinId"].unique().to_list()
    }
    price_ids = {int(i) for i in bars["SimFinId"].unique().to_list()}
    coverage["companies"] = companies_coverage(companies, price_ids, statement_ids)
    coverage["industries"] = industries_coverage(industries)

    # identifiers
    evidence = alias_evidence(bars, companies, min_common_dates=config.alias_min_common_dates)
    spans = (
        pl.concat(
            [
                frame.group_by("SimFinId").agg(
                    first_report_date=pl.col("Report Date").min(),
                    last_report_date=pl.col("Report Date").max(),
                )
                for frame in loaded.wide.values()
            ]
        )
        .group_by("SimFinId")
        .agg(
            first_report_date=pl.col("first_report_date").min(),
            last_report_date=pl.col("last_report_date").max(),
        )
    )
    id_map = build_identifier_map(
        companies,
        bars,
        spans,
        evidence,
        export_last_date=export_last,
        export_first_date=export_first,
    )
    id_summary = summarize_identifier_map(id_map, evidence)
    included = id_map.filter(pl.col("status") == "included")
    map_invariants = [
        check_unique_keys(id_map, ("simfin_id",), "identifier_map_unique_simfin_id"),
        check_unique_keys(
            id_map.filter(pl.col("ticker").is_not_null()),
            ("ticker",),
            "identifier_map_unique_ticker",
        ),
        check_monotonic_intervals(
            id_map, "valid_from", "valid_to", ("simfin_id",), "identifier_map_monotonic_intervals"
        ),
        check_non_overlapping_intervals(
            included,
            "ticker",
            "valid_from",
            "valid_to",
            "simfin_id",
            "included_mappings_no_overlap_per_ticker",
        ),
        check_non_overlapping_intervals(
            included,
            "cik",
            "valid_from",
            "valid_to",
            "simfin_id",
            "included_mappings_no_overlap_per_cik",
        ),
    ]

    survivors, surv_detail = survivorship_report(
        bars, companies, evidence, total_company_ids=companies.height
    )

    verification_files = (
        config.split_verification_files
        if config.split_verification_files is not None
        else (
            config.report_dir / "split_sec_verification.json",
            config.report_dir / "split_sec_verification_all_accepted.json",
        )
    )
    split = build_split_audit(
        bars,
        export_first=export_first,
        export_last=export_last,
        verification_paths=verification_files,
        min_run=config.split_min_run,
    )
    features = _features(
        companies=companies,
        industries=industries,
        bars=bars,
        absent=absent,
        id_map=id_map,
        wide=loaded.wide,
        patterns=patterns,
        split_features=split.features,
    )
    selection = select_audit_companies(
        features, evidence, export_first_date=export_first, export_last_date=export_last
    )
    security_ids = [(sid, tick) for c in selection.companies for sid, tick in c.securities]

    item1 = _item1_raw_vs_adjusted(bars, companies, loaded.bars_raw.columns, split)
    item2 = _item2_adj_close(bars, security_ids)
    item3 = _item3_shares(bars, loaded.wide, selection)
    probes = _share_basis_probes(loaded.wide, bars, companies)
    item4 = _item4_vintage(annotated, patterns, probes, entitlement)

    fetched_prices = ingested["shareprices_daily"].date()
    age_days = (fetched_prices - export_last).days
    findings = _findings(
        coverage=coverage,
        survivors=survivors.to_dict(),
        id_summary=asdict(id_summary),
        item1=item1,
        item2=item2,
        item3=item3,
        item4=item4,
        identity=identity_evidence,
        selection=selection,
        age_days=age_days,
        bar_invariants=bar_invariants,
        versions_loadable=versions_loadable,
    )
    report: dict[str, object] = {
        "schema": REPORT_SCHEMA,
        "inputs": {
            "source_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "run_manifest_data_version": loaded.run.data_version,
            "snapshots": {
                name: {
                    "snapshot_id": snap.snapshot_id,
                    "sha256": snap.sha256,
                    "byte_size": snap.byte_size,
                    "row_count": snap.row_count,
                    "fetched_at": snap.fetched_at,
                    "adapter_commit": snap.adapter_commit,
                }
                for name, snap in sorted(loaded.snapshots.items())
            },
            "entitlement_audit_present": entitlement is not None,
            "split_sec_verification_sha256": dict(
                sorted(load_verifications(verification_files)[1].items())
            ),
            "alias_min_common_dates": config.alias_min_common_dates,
            "split_min_run": config.split_min_run,
        },
        "window": {
            "price_first_date": export_first.isoformat(),
            "price_last_date": export_last.isoformat(),
            "price_last_date_age_days_at_fetch": age_days,
            "statement_rows_by_report_year": {
                str(int(y)): int(n)
                for y, n in annotated["income_annual"]
                .group_by(pl.col("Report Date").dt.year().alias("y"))
                .agg(n=pl.len())
                .sort("y")
                .iter_rows()
            },
        },
        "units": {
            "currencies_found": {
                name: sorted(
                    str(v) for v in loaded.wide[name]["Currency"].drop_nulls().unique().to_list()
                )
                for name in sorted(loaded.wide)
            },
            "companies_main_currency": sorted(
                str(v) for v in companies["Main Currency"].drop_nulls().unique().to_list()
            ),
            "mixed_units_rejected": "any currency other than USD raises UnitsError; none found",
            "balance_sheet_identity_evidence": identity_evidence,
            "scale_column_in_export": False,
        },
        "fiscal_period_labels": {
            name: sorted(str(v) for v in loaded.wide[name]["Fiscal Period"].unique().to_list())
            for name in sorted(loaded.wide)
        },
        "sign_convention": _sign_convention(loaded.wide),
        "coverage": {name: cov.to_dict() for name, cov in sorted(coverage.items())},
        "invariants": {
            "equity_bar": [r.to_dict() for r in bar_invariants],
            "statements": {
                name: [r.to_dict() for r in results]
                for name, results in sorted(statement_invariants.items())
            },
            "identifier_map": [r.to_dict() for r in map_invariants],
            "statement_versions_loadable_into_pit": versions_loadable,
        },
        "identifier_map": id_summary,
        "survivorship": survivors,
        "audit_items": {
            "1_raw_vs_split_adjusted_prices": item1,
            "2_adj_close_methodology": item2,
            "3_shares_basis": item3,
            "4_vintage": item4,
        },
        "audit_companies": {
            "selection_rules": "specs/wp4_design.md section 4.7 (deterministic; lowest SimFinId "
            "breaks ties; categories never borrow from each other)",
            "companies": list(selection.companies),
            "gaps": list(selection.gaps),
        },
        "findings": findings,
    }
    detail: dict[str, object] = {
        "identifier_map.parquet": id_map,
        "alias_evidence.parquet": evidence,
        "survivorship_detail.parquet": surv_detail,
        "statement_missing.parquet": pl.concat([lg.missing for lg in longs.values()]),
        "balance_identity_violations.parquet": identity_detail,
        "audit_companies_detail.json": _company_detail(selection, loaded, bars),
        "split_events.parquet": split.events,
        "split_assessment.parquet": split.detection.assessment,
        "raw_close_reconstruction.parquet": split.raw_close,
        "dollar_volume_split_invariance.parquet": split.invariance_detail,
        "invariants.json": {
            "equity_bar": [r.to_dict() for r in bar_invariants],
            "statements": {n: [r.to_dict() for r in v] for n, v in statement_invariants.items()},
            "identifier_map": [r.to_dict() for r in map_invariants],
        },
    }
    release_tables: dict[str, pl.DataFrame] = {
        "simfin_company": companies.with_columns(
            security_id=pl.format("simfin:{}", pl.col("SimFinId"))
        ),
        "simfin_industry": industries,
        "simfin_equity_bar": bars,
        "simfin_statement_version": versions,
        "simfin_statement_missing": pl.concat([lg.missing for lg in longs.values()]),
        "simfin_identifier_map": id_map,
    }
    report["release"] = {
        "tables": sorted(release_tables),
        "invariants_failed": sorted(
            [r.name for r in bar_invariants if not r.passed]
            + [r.name for rs in statement_invariants.values() for r in rs if not r.passed]
            + [r.name for r in map_invariants if not r.passed]
        ),
        "note": "published as WP1 releases only with --publish-releases; the release version is "
        "'v1-' plus the first 16 hex characters of this report's sha256 (printed by the CLI and "
        "stored in the registry)",
    }
    return report, detail, release_tables


def _release_version(report_json_sha256: str) -> str:
    """Release version: derived from the committed report's hash (the coverage evidence), so a
    changed report or changed inputs give a new version and a published version is never reused
    for different content."""
    return f"v1-{report_json_sha256[:16]}"


def _check_loadable(versions: pl.DataFrame) -> dict[str, object]:
    """Build every row as an ``aiquant.pit.StatementVersion`` and validate the dataset."""
    rows = validate_dataset(to_statement_versions(versions))
    return {"rows_built_and_validated": len(rows), "loadable": True}


def _company_detail(selection: Selection, loaded: _Loaded, bars: pl.DataFrame) -> dict[str, object]:
    """Per-company detail for the gitignored output (MAY contain vendor values)."""
    out: list[dict[str, object]] = []
    for company in selection.companies:
        for sid, ticker in company.securities:
            series = bars.filter(pl.col("SimFinId") == sid)
            statements: dict[str, list[dict[str, object]]] = {}
            for name, frame in sorted(loaded.wide.items()):
                rows = frame.filter(pl.col("SimFinId") == sid).sort("Report Date")
                if rows.height:
                    statements[name] = rows.to_dicts()
            out.append(
                {
                    "category": company.category,
                    "simfin_id": sid,
                    "ticker": ticker,
                    "price_rows": series.height,
                    "first_date": series["Date"].min(),
                    "last_date": series["Date"].max(),
                    "statements": statements,
                }
            )
    return {"companies": out}


def _publish(
    registry: Registry,
    tables: Mapping[str, pl.DataFrame],
    loaded: _Loaded,
    report: Mapping[str, object],
    coverage_path: Path,
    commit: str,
    work_root: Path,
    raw_root: Path,
    normalized_root: Path,
    version: str,
    published_at: datetime,
) -> tuple[str, ...]:
    """Publish the normalized tables as WP1 releases (idempotent per input snapshot set)."""
    snapshot_ids = sorted({snap.snapshot_id for snap in loaded.snapshots.values()})
    release_info = _mapping(report.get("release"))
    failed_names = [str(x) for x in _seq(release_info.get("invariants_failed"))]
    staging = work_root / "wp4_release_staging" / version
    staging.mkdir(parents=True, exist_ok=True)
    published: list[str] = []
    keys: dict[str, tuple[str, ...]] = {
        "simfin_company": ("SimFinId",),
        "simfin_industry": ("IndustryId",),
        "simfin_equity_bar": ("SimFinId", "Date"),
        "simfin_statement_version": ("row_id",),
        "simfin_statement_missing": (
            "scope",
            "source_family",
            "simfin_id",
            "report_date",
            "source_column",
        ),
        "simfin_identifier_map": ("simfin_id",),
    }
    contracts: dict[str, tuple[tuple[str, ...], bool]] = {
        "simfin_company": (_table_by_logical("companies").columns, False),
        "simfin_industry": (_table_by_logical("industries").columns, True),
        "simfin_equity_bar": (_table_by_logical("shareprices_daily").columns, False),
        "simfin_statement_version": (STATEMENT_VERSION_COLUMNS, True),
        "simfin_statement_missing": (STATEMENT_MISSING_COLUMNS, True),
        "simfin_identifier_map": (IDENTIFIER_MAP_COLUMNS, True),
    }
    for table_name in sorted(tables):
        release_id = f"{table_name}@{version}"
        if registry.release_exists(table_name, version):
            published.append(release_id)
            continue
        frame = tables[table_name]
        path = staging / f"{table_name}.parquet"
        frame.write_parquet(path)
        expected, exact = contracts[table_name]
        required = tuple(c for c in keys[table_name] if (table_name, c) not in _NULLABLE_KEYS)
        schema = _schema_check(table_name, frame, expected, exact=exact, key_columns=required)
        duplicate = _duplicate_check(table_name, frame, keys[table_name])
        if table_name == "simfin_equity_bar" and failed_names:
            schema = CheckResult(
                passed=False,
                summary="invariants failed: " + ", ".join(failed_names),
                details={"failed": failed_names},
            )
        publish_release(
            registry,
            table_name=table_name,
            version=version,
            parquet_files=[path],
            input_snapshot_ids=snapshot_ids,
            schema_check=schema,
            duplicate_reconciliation=duplicate,
            coverage_report_path=coverage_path,
            code_commit=commit,
            published_at_utc=published_at,
            raw_root=raw_root,
            normalized_root=normalized_root,
        )
        published.append(release_id)
    return tuple(published)


# ---------------------------------------------------------------------------------------------
# Findings and Markdown
# ---------------------------------------------------------------------------------------------


def _findings(
    *,
    coverage: Mapping[str, TableCoverage],
    survivors: Mapping[str, object],
    id_summary: Mapping[str, object],
    item1: Mapping[str, object],
    item2: Mapping[str, object],
    item3: Mapping[str, object],
    item4: Mapping[str, object],
    identity: Mapping[str, object],
    selection: Selection,
    age_days: int,
    bar_invariants: Sequence[InvariantResult],
    versions_loadable: Mapping[str, object],
) -> list[str]:
    bars_cov = coverage["shareprices_daily"]
    by_year = bars_cov.missingness_by_year.values()
    zero_rows = sum(v.get("missing_quotes", 0) for v in by_year)
    dividends = sum(v.get("dividend_events", 0) for v in by_year)
    rounded = sum(v.get("dividends_rounded_to_zero", 0) for v in by_year)
    failing = sum(1 for r in bar_invariants if not r.passed)
    step = item2.get("largest_vendor_ratio_step")
    step_text = ""
    if isinstance(step, Mapping):
        step_text = (
            f" The largest vendor/reconstruction step is {step['ticker']} on {step['date']} "
            f"({step['relative_step']} relative; the Dividend column holds a distribution of "
            f"{step['dividend_over_prior_close_max']} of the prior close there); without that "
            "name the maximum deviation is "
            f"{item2['max_abs_deviation_usd_excluding_largest_step_name']} USD."
        )
    shares = _mapping(item3.get("daily_shares_outstanding_field"))
    vintage = _mapping(_mapping(item4.get("restatement_evidence")))
    income = coverage["income_annual"]
    balance = coverage["balance_annual"]
    identity_balance = _mapping(identity.get("balance_annual"))
    out: list[str] = [
        f"Prices cover {bars_cov.earliest_usable_date} to {bars_cov.latest_usable_date}; the last "
        f"price date is {age_days} days before the download (FREE history ends about a year "
        "back).",
        f"{zero_rows} of {bars_cov.rows} price rows use zero OHLC for 'no quote'; they are "
        "missing observations (reason codes), never prices.",
        _split_finding(item1),
        "Adj. Close is anchored at the download date, after the last file row; maximum deviation "
        f"of the Close + Dividend reconstruction on the audit names: "
        f"{item2['max_abs_deviation_usd_over_names']} USD "
        f"({item2['max_rel_deviation_over_names']} relative) after one fitted scale per name."
        + step_text,
        f"Dividend is rounded to cents after split adjustment: {rounded} of {dividends} dividend "
        "rows are exactly 0.0 (a rounding artefact, not 'no dividend').",
        "Shares: a daily Shares Outstanding field exists without an as-of date "
        f"({shares.get('null_share')} null share, {shares.get('change_events')} changes, "
        f"{shares.get('large_changes_with_continuous_price')} large changes with a continuous "
        "price); statement shares are weighted averages: market equity is UNRESOLVED/LIMITED.",
        f"Vintage: {item4['verdict']} Restated Date differs from Publish Date on "
        f"{vintage.get('restated_share_total')} of all statement rows (a mechanical "
        "latest-comparative-filing date).",
        "Restated statement rows (Restated Date later than Publish Date) carry availability at "
        "the D9 availability of the Restated Date, not of the Publish Date: the value in hand was "
        "published then and cannot be used earlier even in the exploratory panel; the publish "
        "availability is kept in publish_available_at.",
        "Statement rows without a usable availability timestamp: "
        f"{income.rows_without_usable_availability} (income) and "
        f"{balance.rows_without_usable_availability} (balance), all because Publish Date "
        "precedes the period end; they are not statement_version rows.",
        "Annual statement tables use different vendor period labels (income FY, balance Q4) "
        "for the same annual concept.",
        f"Balance-sheet scale evidence: {identity_balance.get('rows_difference_exceeds_total')} "
        "balance rows break Total Liabilities + Total Equity = Total Liabilities & Equity by more "
        "than the total itself (the USD versus thousands case cannot be excluded at row level; "
        "currency is USD everywhere).",
        f"Identifier map: {id_summary.get('included')} of {id_summary.get('securities')} ids "
        f"included; exclusions {id_summary.get('exclusion_reason_counts')}; "
        f"{id_summary.get('alias_pairs')} same-CIK alias pairs (renamed companies carry identical "
        "Open, High, Low and Close under two SimFinIds on at least the minimum number of common "
        f"dates), {id_summary.get('distinct_security_pairs')} distinct-security pairs (share "
        f"classes) and {id_summary.get('insufficient_common_date_pairs')} pairs with identical "
        "series over too few common dates to prove an alias (both ids excluded when their "
        "observation intervals overlap).",
        f"Survivors {survivors.get('survivors')}, disappeared {survivors.get('disappeared')} "
        f"(of which {survivors.get('alias_continues')} continue as an alias); unresolved terminal "
        f"observations: {survivors.get('unresolved_terminal_observation')} (no delisting evidence "
        "in the export; never a zero return); "
        f"{survivors.get('disappeared_with_zero_ohlc_row_on_last_date')} of the disappeared have a "
        "zero-OHLC (missing) row on the last file date: still listed by the vendor, so not "
        "evidence of termination.",
        f"Invariants on usable price rows: {failing} failing of {len(bar_invariants)} checks.",
        f"{versions_loadable['rows_built_and_validated']} statement_version rows were built as "
        "aiquant.pit.StatementVersion and passed validate_dataset.",
        f"Audit companies: {len(selection.companies)} selected; gaps: "
        + "; ".join(g["category"] for g in selection.gaps),
    ]
    return out


def _split_finding(item1: Mapping[str, object]) -> str:
    section = _mapping(item1.get("split_detection"))
    detection = _mapping(section.get("detection"))
    raw = _mapping(section.get("raw_close_reconstruction"))
    verification = _mapping(section.get("sec_verification"))
    screen = _mapping(_mapping(raw.get("price_screen_at_month_end_sessions")))
    by_screen = _mapping(screen.get("ok_rows_by_screen_status"))
    names = [
        f"{n.get('ticker')} {n.get('detected_factor')}x {n.get('status')}"
        for n in (_mapping(x) for x in _seq(verification.get("audit_names")))
    ]
    return (
        f"Splits (D41): {item1['verdict']}. "
        f"{detection.get('accepted_dated_forward_split_events')} dated forward-split events on "
        f"{detection.get('securities_with_accepted_forward_split')} securities and "
        f"{detection.get('accepted_post_export_split_events')} post-export factors were accepted "
        "from adjusted-volume divisibility; "
        f"{detection.get('securities_with_unsupported_split_pattern')} securities carry an "
        "unsupported (reverse or ambiguous) pattern, flagged and never guessed. "
        f"SEC verification of the audit-name events: {'; '.join(names) or 'none run'}; over "
        f"all {verification.get('events_checked_in_any_file')} checked events: "
        f"{verification.get('status_counts_over_all_checked_events')}. The raw close is rebuilt as "
        "Close x cumulative factor within 0.005 x factor and used for the $5 screen only; at "
        f"month-end sessions the screen gives {dict(by_screen)} (straddles = band contains $5, "
        "flagged)."
    )


def render_markdown(report: Mapping[str, object], json_sha256: str) -> str:
    """Human-readable report from the canonical report dict (aggregates only)."""
    lines: list[str] = ["# WP4 acquisition audit (SimFin FREE tier)", ""]
    lines.append(
        "Generated by `python -m aiquant.audit.acquisition_audit`. Aggregates, counts, dates, "
        "identifiers, hashes and findings only: no vendor price, volume, share count or statement "
        "value (licence, `docs/data_license_register.md`). The machine-readable twin is "
        f"`acquisition_audit.json` (sha256 `{json_sha256}`)."
    )
    lines.append("")
    inputs = _mapping(report.get("inputs"))
    lines.append("## Source snapshots")
    lines.append("")
    lines.append("| table | snapshot_id | sha256 | bytes | rows | fetched_at |")
    lines.append("|---|---|---|---|---|---|")
    for name, snap in sorted(_mapping(inputs.get("snapshots")).items()):
        s = _mapping(snap)
        lines.append(
            f"| {name} | {s.get('snapshot_id')} | `{s.get('sha256')}` | {s.get('byte_size')} | "
            f"{s.get('row_count')} | {s.get('fetched_at')} |"
        )
    lines.append("")
    lines.append("## Findings")
    lines.append("")
    lines.extend(f"* {_escape_md(str(finding))}" for finding in _seq(report.get("findings")))
    lines.append("")
    window = _mapping(report.get("window"))
    lines.append("## Window")
    lines.append("")
    lines.append(
        f"Prices {window.get('price_first_date')} to {window.get('price_last_date')} "
        f"({window.get('price_last_date_age_days_at_fetch')} days before the download). "
        f"Income-statement rows by report year: {window.get('statement_rows_by_report_year')}."
    )
    lines.append("")
    lines.append("## Coverage: one row per table")
    lines.append("")
    lines.append(
        "| table | rows | earliest usable | latest usable | instruments | dup key groups | "
        "dup key rows | restated rows | rows without usable availability |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for name, raw in sorted(_mapping(report.get("coverage")).items()):
        c = _mapping(raw)
        lines.append(
            f"| {name} | {c.get('rows')} | {c.get('earliest_usable_date')} | "
            f"{c.get('latest_usable_date')} | {c.get('distinct_instruments')} | "
            f"{c.get('duplicate_key_groups')} | {c.get('duplicate_key_rows')} | "
            f"{c.get('restated_rows')} | {c.get('rows_without_usable_availability')} |"
        )
    lines.append("")
    lines.append("### Missingness by year")
    lines.append("")
    for name, raw in sorted(_mapping(report.get("coverage")).items()):
        years = _mapping(_mapping(raw).get("missingness_by_year"))
        if not years:
            continue
        columns = sorted({k for entry in years.values() for k in _mapping(entry)})
        lines.append(f"**{name}**")
        lines.append("")
        lines.append("| year | " + " | ".join(columns) + " |")
        lines.append("|---|" + "---|" * len(columns))
        for year, entry in sorted(years.items()):
            e = _mapping(entry)
            lines.append(f"| {year} | " + " | ".join(str(e.get(c, "")) for c in columns) + " |")
        lines.append("")
    lines.append("### Coverage notes")
    lines.append("")
    lines.extend(
        f"* {name}: {_escape_md(str(note))}"
        for name, raw in sorted(_mapping(report.get("coverage")).items())
        for note in _seq(_mapping(raw).get("notes"))
    )
    lines.append("")
    lines.append("## Domain invariants [G p.7]")
    lines.append("")
    inv = _mapping(report.get("invariants"))
    lines.append("| group | check | checked | violations |")
    lines.append("|---|---|---|---|")
    for item in _seq(inv.get("equity_bar")):
        r = _mapping(item)
        lines.append(
            f"| equity_bar | {r.get('name')} | {r.get('checked')} | {r.get('violations')} |"
        )
    for name, results in sorted(_mapping(inv.get("statements")).items()):
        for item in _seq(results):
            r = _mapping(item)
            lines.append(
                f"| {name} | {r.get('name')} | {r.get('checked')} | {r.get('violations')} |"
            )
    for item in _seq(inv.get("identifier_map")):
        r = _mapping(item)
        lines.append(
            f"| identifier_map | {r.get('name')} | {r.get('checked')} | {r.get('violations')} |"
        )
    lines.append("")
    lines.append(
        "statement_version loadable into aiquant.pit: "
        f"{inv.get('statement_versions_loadable_into_pit')}"
    )
    lines.append("")
    lines.append("## Identifier map")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("identifier_map"))))
    lines.append("")
    lines.append("## Survivors versus names that disappear")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("survivorship"))))
    lines.append("")
    lines.append("## The four audit items")
    lines.append("")
    items = _mapping(report.get("audit_items"))
    for key, raw in sorted(items.items()):
        lines.append(f"### {key}")
        lines.append("")
        lines.extend(_md_dict(_mapping(raw)))
        lines.append("")
    lines.append("## Audit companies")
    lines.append("")
    companies = _mapping(report.get("audit_companies"))
    lines.append("| category | SimFinId | ticker | company | CIK | sector | securities |")
    lines.append("|---|---|---|---|---|---|---|")
    for raw in _seq(companies.get("companies")):
        c = _mapping(raw)
        secs = ", ".join(
            f"{_mapping(s).get('ticker')} ({_mapping(s).get('simfin_id')})"
            for s in _seq(c.get("securities"))
        )
        lines.append(
            f"| {c.get('category')} | {c.get('simfin_id')} | {c.get('ticker')} | "
            f"{_escape_md(str(c.get('company_name')))} | {c.get('cik')} | {c.get('sector')} | "
            f"{_escape_md(secs)} |"
        )
    lines.append("")
    lines.append("Gaps (recorded, never substituted):")
    lines.append("")
    for raw in _seq(companies.get("gaps")):
        g = _mapping(raw)
        lines.append(f"* **{g.get('category')}**: {_escape_md(str(g.get('reason')))}")
    lines.append("")
    lines.append("## Other measured facts")
    lines.append("")
    lines.append("### Units")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("units"))))
    lines.append("")
    lines.append("### Fiscal period labels per table")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("fiscal_period_labels"))))
    lines.append("")
    lines.append("### Sign convention (share of negative values)")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("sign_convention"))))
    lines.append("")
    lines.append("### Release (WP1 normalized tables)")
    lines.append("")
    lines.extend(_md_dict(_mapping(report.get("release"))))
    lines.append("")
    return "\n".join(lines) + "\n"


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _seq(value: object) -> Sequence[object]:
    return value if isinstance(value, list | tuple) else []


def _md_dict(data: Mapping[str, object], depth: int = 0) -> list[str]:
    """Render a nested mapping as an indented bullet list (long lists stay in the JSON)."""
    out: list[str] = []
    pad = "  " * depth
    for key, value in data.items():
        if isinstance(value, Mapping):
            out.append(f"{pad}* **{key}**")
            out.extend(_md_dict(value, depth + 1))
        elif isinstance(value, list) and value and isinstance(value[0], Mapping):
            out.append(f"{pad}* **{key}** ({len(value)} entries; see the JSON)")
            for entry in value[:12]:
                brief = ", ".join(
                    f"{k}={v}" for k, v in entry.items() if not isinstance(v, Mapping | list)
                )
                out.append(f"{pad}  * {_escape_md(brief)}")
        else:
            out.append(f"{pad}* **{key}**: {_escape_md(str(value))}")
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: run the audit. Exit 0 on success, 2 for a configuration problem."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("reports/wp4/source_manifest.json"))
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--work-root", type=Path, default=Path("data/work"))
    parser.add_argument("--normalized-root", type=Path, default=Path("data/normalized"))
    parser.add_argument("--detail-dir", type=Path, default=Path("data/reports/wp4"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/wp4"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--publish-releases", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    config = AuditConfig(
        manifest_path=args.manifest,
        registry_path=args.registry,
        raw_root=args.raw_root,
        work_root=args.work_root,
        normalized_root=args.normalized_root,
        detail_dir=args.detail_dir,
        report_dir=args.report_dir,
        repo_root=args.repo_root,
        publish_releases=args.publish_releases,
        allow_dirty=args.allow_dirty,
    )
    try:
        outcome = run_audit(config)
    except (AdapterError, ParseError, OSError, ValueError) as exc:
        sys.stderr.write(f"error: {type(exc).__name__}: {exc}\n")
        return 2
    sys.stdout.write(
        f"acquisition_audit.json sha256={outcome.json_sha256}\n"
        f"acquisition_audit.md sha256={outcome.md_sha256}\n"
        f"release version: {outcome.release_version}\n"
        f"releases: {', '.join(outcome.releases) or 'none published'}\n"
    )
    for finding in _seq(outcome.report.get("findings")):
        sys.stdout.write(f"- {finding}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
