"""PB2 universe audit: the committed B1 evidence for the frozen starter eligibility ledger.

Guide basis: [G p.14] ("Plot eligible counts, entrants/exits, rank turnover and excluded notional
over time. Compare a current-survivor universe against the reconstructed universe as a bias
diagnostic, never as an alternative to select by Sharpe. Log each membership decision with its
source cutoff so an auditor can answer: why was this exact instrument tradable on this exact
date?"), [G p.13] (the source-by-instrument matrix: first/last bar, funding coverage, mark
coverage, metadata evidence, observed gaps, conflicts, ambiguities; coverage is a MEASURED output),
[G p.33] Days 9-10 ("Estimate runtime for 100 matched-budget certification campaigns before
committing to a search budget"; "If acquisition runs longer, move the schedule; never skip
point-in-time or ledger tests to preserve an arbitrary calendar milestone").

Artefacts written by :func:`main` (``make crypto-audit``):

* ``reports/pb2/universe.json`` and ``reports/pb2/universe.md`` - the committed aggregates, kept
  SMALL: per decision the counts, the membership size and its lagged-rank-band histogram, the
  benchmark state, the bias-diagnostic counts, the PD14 total with the not-computable counts, the
  turnover and the PD22/PD17 rows; the static prose lives once in a top-level ``definitions`` block.
  The per-instrument detail (the eligible ids with their ranks among it) goes to the gitignored
  membership log (above). Measured at the real scale the per-decision block is ~2.2 KB, so the
  projected 2,376-decision report is 7,269,092 B rather than the 276 MB full-detail shape the first
  real run produced - under the repo-hygiene 10 MiB data budget. They contain no
  wall-clock value and no random input, so two runs on the same registry and specs are
  byte-identical (the CLI prints both SHA-256 values). ``reports/pb2/universe_runtime.json`` holds
  the measured timings of the run and the [G p.33] extrapolation: a MEASUREMENT, deliberately kept
  out of the deterministic pair (the same split PB1 uses for its ``entries`` hash).
* ``data/reports/pb2/membership_log.jsonl.gz`` (gitignored detail): the per-decision membership log
  ([G p.7] ``universe_member`` rows), one row per screened instrument, its SHA-256 recorded in the
  committed report so a later audit can verify the detail against the aggregates.

Every input file is read read-only and its SHA-256 recorded in the report header; the registry is
queried with parameterized, read-only SQL.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:  # pragma: no cover
    from aiquant.registry.sqlite_events import SourceSnapshot

from aiquant.crypto.eligibility import (
    CoverageFlags,
    CryptoBar,
    DecisionLedger,
    EligibilityEngine,
    EligibilityParameters,
    EntryStop,
    InstrumentSpec,
    Turnover,
    day_is_available,
)
from aiquant.crypto.instruments import (
    DERIVED_SPECS_BASIS,
    ArchiveFamily,
    InstrumentError,
    MetadataSource,
    SymbolMetadata,
    archive_derived_metadata,
    build_instrument,
    classify_archive_family,
    instrument_id,
    metadata_from_exchange_info_row,
    same_quote_defaults,
    settlement_currency_for_quote,
    split_base_quote,
)
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.storage.reasons import MissingReason

__all__ = [
    "CERTIFICATION_CAMPAIGNS",
    "DEFAULT_ARCHIVE_ROOT",
    "DEFAULT_DETAIL_DIR",
    "DEFAULT_OUT_DIR",
    "DEFAULT_REGISTRY",
    "LIMITATIONS",
    "REPORT_SCHEMA",
    "ArchiveFeedFacts",
    "CoverageSummary",
    "UniverseRun",
    "build_report",
    "coverage_summaries",
    "exact_from_float",
    "feed_facts_from_manifest",
    "load_feed_manifests",
    "main",
    "metadata_map_from_exchange_info",
    "read_json_file",
    "render_markdown",
    "runtime_estimate",
    "sha256_file",
    "write_report",
]

REPORT_SCHEMA: Final = "pb2_universe_audit_v1"
DEFAULT_ARCHIVE_ROOT: Final = Path("data/reports/pb1")
DEFAULT_REGISTRY: Final = Path("data/registry.sqlite")
DEFAULT_RAW_ROOT: Final = Path("data/raw")
DEFAULT_OUT_DIR: Final = Path("reports/pb2")
DEFAULT_DETAIL_DIR: Final = Path("data/reports/pb2")
#: 0C's four designs x 100 certification campaigns (D91/D94); the extrapolation assumption is one
#: universe build per campaign, reused across that campaign's evaluations. A planning number.
CERTIFICATION_CAMPAIGNS: Final = 400
#: The feeds whose PB1 manifests feed the PD26 coverage condition.
_FEEDS: Final = ("klines", "mark", "funding")
LIMITATIONS: Final = (
    "Diagnostic only: the current-survivor versus reconstructed-universe comparison is a bias "
    "diagnostic, never an alternative to select by Sharpe ([G p.14]).",
    "The headline universe is the RECONSTRUCTED universe (the frozen rule applied at each "
    "decision from the data before it); the survivor view is published beside it.",
    "Metadata confidence (two-tier): an instrument with an exchangeInfo row is the current tier "
    "(PD8); a delisted instrument absent from the snapshot keeps archive-derived metadata "
    "(identity from the archive, first archived bar as observed history, conservative derived "
    "tick/lot/min-notional from the same-quote maxima of the current instruments, each flagged) "
    "and is RETAINED, so the reconstructed universe is not survivor-biased ([G p.14]). The "
    "derived specifications are execution-conservative defaults, not per-instrument historical "
    "values (the flag and note travel with every record; PB2 follow-up; D-row pending). An "
    "instrument that cannot be classified, quoted or defaulted still fails closed with "
    "invalid_or_missing_metadata.",
    "The in-scope quote assets are the frozen stablecoin list (E-PB2-1); a quote outside it is "
    "excluded with invalid_or_missing_metadata / quote_asset_not_stablecoin_margined because the "
    "frozen ten-code vocabulary has no dedicated code.",
    "Zero-volume days are usable stale bars with reason no_trade (PD23) and contribute exactly 0 "
    "to the liquidity median; they are not gaps.",
    "A PD17 entry stop is the first decision where the instrument fails the PD3 completeness "
    "rule (no delisting-notice feed exists): entries stop no later than a notice-based rule would "
    "allow (conservative, disclosed).",
    "What happens to existing holdings when the cross-sectional benchmark is suspended is NOT "
    "decided here: the book is marked and reported separately from the new-entry question, and "
    "the two questions stay separate ([G p.14], fixture U-B2-5).",
    "Float-derived real data is converted exactly once with Fraction(Decimal(repr(x))) (the 0A "
    "D53 rule, specs/pb2_design.md section 8.9); no float decides a threshold.",
)


def sha256_file(path: Path) -> str:
    """SHA-256 (hex) of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json_file(path: Path) -> Any:
    """Parse a UTF-8 JSON file (raises on a malformed document, never best-effort)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InstrumentError(f"{path}: not valid JSON: {exc}") from exc


def exact_from_float(value: float) -> Fraction:
    """The vendor's decimal string of a float64 as an exact Fraction (D53; the 0A rule)."""
    if value != value or value in (float("inf"), float("-inf")):
        raise InstrumentError("a float value must be finite")
    return Fraction(Decimal(repr(value)))


# --- inputs -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ArchiveFeedFacts:
    """One PB1 manifest's per-symbol coverage facts (the source-by-instrument matrix basis)."""

    feed: str
    symbol: str
    files: int
    row_count: int | None
    first_period: str | None
    last_period: str | None
    first_open_time_utc: str | None
    last_close_time_utc: str | None
    schema_labels: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.files < 0:
            raise InstrumentError(f"{self.feed}/{self.symbol}: files must be non-negative")


def feed_facts_from_manifest(feed: str, payload: Mapping[str, Any]) -> dict[str, ArchiveFeedFacts]:
    """Per-symbol facts of one PB1 manifest (``symbols`` aggregation, else the ``entries``)."""
    symbols = payload.get("symbols")
    facts: dict[str, ArchiveFeedFacts] = {}
    if isinstance(symbols, list) and symbols:
        for row in symbols:
            if not isinstance(row, Mapping):
                raise InstrumentError(f"{feed}: a symbols row must be a mapping")
            symbol = row.get("symbol")
            if not isinstance(symbol, str) or not symbol:
                raise InstrumentError(f"{feed}: a symbols row has no symbol")
            facts[symbol] = ArchiveFeedFacts(
                feed=feed,
                symbol=symbol,
                files=_int_or_zero(row.get("files")),
                row_count=(
                    _int_or_zero(row.get("row_count")) if row.get("row_count") is not None else None
                ),
                first_period=row.get("first_period"),
                last_period=row.get("last_period"),
                first_open_time_utc=row.get("first_open_time_utc"),
                last_close_time_utc=row.get("last_close_time_utc"),
                schema_labels=tuple(str(x) for x in row.get("schema_labels") or ()),
            )
        return facts
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise InstrumentError(f"{feed}: the manifest has neither symbols nor entries")
    for row in entries:
        if not isinstance(row, Mapping):
            raise InstrumentError(f"{feed}: an entries row must be a mapping")
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            raise InstrumentError(f"{feed}: an entries row has no symbol")
        previous = facts.get(symbol)
        first = row.get("first_open_time_utc")
        last = row.get("last_close_time_utc")
        facts[symbol] = ArchiveFeedFacts(
            feed=feed,
            symbol=symbol,
            files=(previous.files if previous else 0) + 1,
            row_count=(previous.row_count if previous and previous.row_count is not None else 0)
            + _int_or_zero(row.get("row_count")),
            first_period=_min_text(previous.first_period if previous else None, row.get("period")),
            last_period=_max_text(previous.last_period if previous else None, row.get("period")),
            first_open_time_utc=_min_text(
                previous.first_open_time_utc if previous else None, first
            ),
            last_close_time_utc=_max_text(previous.last_close_time_utc if previous else None, last),
            schema_labels=tuple(
                sorted(
                    {
                        *(previous.schema_labels if previous else ()),
                        *(
                            [str(row["schema_label"])]
                            if row.get("schema_label") is not None
                            else []
                        ),
                    }
                )
            ),
        )
    return facts


def _text_or_none(value: Any) -> str | None:
    """A manifest field as text or ``None`` (never a coerced non-string)."""
    return value if isinstance(value, str) and value else None


def _int_or_zero(value: Any) -> int:
    """A manifest count as an int (bools rejected, anything non-numeric raises)."""
    if value is None:
        return 0
    if isinstance(value, bool):
        raise InstrumentError("a manifest count is not a bool")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise InstrumentError(f"a manifest count is not an integer: {value!r}")


def _min_text(left: str | None, right: Any) -> str | None:
    values = [v for v in (left, _text_or_none(right)) if v is not None]
    return min(values) if values else None


def _max_text(left: str | None, right: Any) -> str | None:
    values = [v for v in (left, _text_or_none(right)) if v is not None]
    return max(values) if values else None


def load_feed_manifests(
    root: Path, *, paths: Mapping[str, Path] | None = None
) -> dict[str, dict[str, ArchiveFeedFacts]]:
    """Load the PB1 per-feed manifests (default ``<root>/<feed>/archive_manifest.json``).

    ``paths`` overrides one or more feed manifests when PB1 chose different directory names; a
    manifest that cannot be read is a loud failure - an absent coverage input is never silently
    treated as "no data".

    Raises:
        FileNotFoundError: a feed directory or manifest is absent.
    """
    manifests: dict[str, dict[str, ArchiveFeedFacts]] = {}
    for feed in _FEEDS:
        path = (paths or {}).get(feed, root / feed / "archive_manifest.json")
        if not path.is_file():
            raise FileNotFoundError(f"{feed}: missing PB1 archive manifest {path}")
        payload = read_json_file(path)
        if not isinstance(payload, Mapping):
            raise InstrumentError(f"{path}: the manifest must be a mapping")
        manifests[feed] = feed_facts_from_manifest(feed, payload)
    return manifests


def metadata_map_from_exchange_info(payload: Mapping[str, Any]) -> dict[str, SymbolMetadata]:
    """Every ``exchangeInfo`` symbol entry as :class:`SymbolMetadata` (PD8, current-only)."""
    symbols = payload.get("symbols")
    if not isinstance(symbols, list):
        raise InstrumentError("the exchangeInfo payload has no 'symbols' list")
    out: dict[str, SymbolMetadata] = {}
    for row in symbols:
        if not isinstance(row, Mapping):
            raise InstrumentError("an exchangeInfo symbol entry must be a mapping")
        metadata = metadata_from_exchange_info_row(row)
        if metadata.symbol in out:
            raise InstrumentError(f"duplicate exchangeInfo symbol {metadata.symbol!r}")
        out[metadata.symbol] = metadata
    return out


def resolve_exchange_info_snapshot(
    registry_path: Path, snapshot_id: str, raw_root: Path = DEFAULT_RAW_ROOT
) -> tuple[Path, SourceSnapshot]:
    """Read the raw file path of an ingested ``exchangeInfo`` snapshot (read-only registry)."""
    from aiquant.registry.sqlite_events import Registry

    with Registry(registry_path) as registry:
        snapshot = registry.get_snapshot(snapshot_id)
        if snapshot is None:
            raise InstrumentError(f"no snapshot {snapshot_id!r} in {registry_path}")
    # the provider segment is the row's own provider (WP1 layout raw/<provider>/<snapshot_id>)
    return _raw_file_for_snapshot(raw_root, snapshot_id, snapshot.provider), snapshot


# --- coverage (PD26) ----------------------------------------------------------------------------
@dataclass(frozen=True)
class CoverageSummary:
    """The per-instrument source-by-instrument matrix row ([G p.13])."""

    instrument_id: str
    symbol: str
    archive_family: str
    klines_files: int
    mark_files: int
    funding_files: int
    klines: bool
    marks: bool
    funding: bool
    first_period: str | None
    last_period: str | None
    rows: int
    usable_days: int
    unusable_days: int
    absent_days_by_reason: Mapping[str, int]


def coverage_summaries(
    instruments: Sequence[InstrumentSpec],
    manifests: Mapping[str, Mapping[str, ArchiveFeedFacts]],
    *,
    engine: EligibilityEngine | None = None,
    cutoff_day: date | None = None,
) -> tuple[CoverageSummary, ...]:
    """One row per instrument: file counts per feed, the PD26 booleans and the day census.

    ``engine`` (optional) contributes the observed day counts up to its current position; the
    day census is what the run has measured so far.
    """
    rows: list[CoverageSummary] = []
    for spec in instruments:
        symbol = spec.record.symbol
        klines = manifests.get("klines", {}).get(symbol)
        marks = manifests.get("mark", {}).get(symbol)
        funding = manifests.get("funding", {}).get(symbol)
        census_rows = 0
        census_usable = 0
        census_unusable = 0
        census_absent: dict[str, int] = {}
        if engine is not None:
            window = engine.window_state(spec.instrument_id)
            census_rows = window.rows
            census_usable = window.usable_days
            census_unusable = window.unusable_days
            census_absent = dict(window.absent_days_by_reason)
        rows.append(
            CoverageSummary(
                instrument_id=spec.instrument_id,
                symbol=symbol,
                archive_family=str(spec.record.archive_family),
                klines_files=klines.files if klines else 0,
                mark_files=marks.files if marks else 0,
                funding_files=funding.files if funding else 0,
                klines=bool(klines and klines.files),
                marks=bool(marks and marks.files),
                funding=bool(funding and funding.files),
                first_period=klines.first_period if klines else None,
                last_period=klines.last_period if klines else None,
                rows=census_rows,
                usable_days=census_usable,
                unusable_days=census_unusable,
                absent_days_by_reason=census_absent,
            )
        )
    _ = cutoff_day
    return tuple(rows)


# --- the report ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class UniverseRun:
    """Everything the report needs, independent of where the inputs came from."""

    ledgers: tuple[DecisionLedger, ...]
    instruments: tuple[InstrumentSpec, ...]
    coverage: tuple[CoverageSummary, ...]
    parameters: EligibilityParameters
    spec_text: Mapping[str, Any]
    inputs: Mapping[str, str] = field(default_factory=dict)
    survivor_status: Mapping[str, str] = field(default_factory=dict)
    survivor_basis: str = ""
    #: The gitignored per-instrument detail artifact (file name, SHA-256, row count) that carries
    #: the per-decision detail the committed summary drops.
    detail_path: str | None = None
    detail_sha256: str | None = None
    detail_rows: int | None = None


def _fraction_text(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _turnover_json(turnover: Turnover | None) -> dict[str, Any] | None:
    if turnover is None:
        return None
    return {
        "rank_turnover": _fraction_text(turnover.rank_turnover),
        "symmetric_difference_size": len(turnover.symmetric_difference),
        "union_size": turnover.union_size,
        "intersection_size": len(turnover.intersection),
        "entered_ids": list(turnover.entered),
        "left_ids": list(turnover.left),
    }


def _stop_json(stop: EntryStop) -> dict[str, Any]:
    return {
        "instrument_id": stop.instrument_id,
        "stop_decision_day": stop.stop_decision_day.isoformat(),
        "previous_decision_day": stop.previous_decision_day.isoformat(),
        "primary_reason": stop.primary_reason,
        "failing_reasons": list(stop.failing_reasons),
        "policy": (
            "no delisting-notice feed exists: entries stop at the first PD3 completeness failure, "
            "the earliest observable point, conservative relative to a notice-based rule (PD17)"
        ),
    }


def _decision_json(ledger: DecisionLedger, survivor_ids: frozenset[str]) -> dict[str, Any]:
    """The SUMMARY row of one decision (the committed artefact stays small).

    The per-instrument per-decision detail (the eligible ids in lagged-rank order, the
    excluded-notional contributors with their medians, the order-sensitive ids and the
    per-instrument membership evidence) lives in the gitignored membership log
    (``data/reports/pb2/membership_log.jsonl.gz``, referenced by path, SHA-256 and row count in the
    report header). The summary keeps the counts, the membership size and its rank-band histogram
    (``membership_count``/``membership_by_rank_band``), the benchmark state, the bias-diagnostic
    counts, the turnover, the PD14 total with the not-computable counts and the PD22 skips.
    """
    survivors = sorted(
        instrument_id for instrument_id in ledger.eligible_ids if instrument_id in survivor_ids
    )
    by_rank = {row.instrument_id: row.rank for row in ledger.ranked}
    missing_ranks = [iid for iid in ledger.eligible_ids if iid not in by_rank]
    if missing_ranks:
        raise InstrumentError(f"an eligible instrument is not ranked: {missing_ranks[:3]}")
    rank_bands = [0, 0, 0, 0, 0]  # 1-10, 11-20, 21-30, 31-40, 41-50
    for iid in ledger.eligible_ids:
        rank_bands[min((by_rank[iid] - 1) // 10, 4)] += 1
    return {
        "decision_time_utc": ledger.decision_utc.isoformat().replace("+00:00", "Z"),
        "decision_day": ledger.decision_day.isoformat(),
        "information_cutoff_day": ledger.cutoff_day.isoformat(),
        "counts": {
            "instruments_screened": ledger.instruments_screened,
            "eligible": ledger.eligible_count,
            "excluded": ledger.excluded_count,
            "candidates_passing_every_condition_before_the_top_50_cut": (
                ledger.candidates_before_cut
            ),
            "excluded_by_the_top_50_cut": len(ledger.cut_ids),
            "not_computable_median_count": ledger.not_computable.count,
            "order_sensitive_count": len(ledger.order_sensitive),
            "by_primary_reason": dict(ledger.by_primary_reason),
            "failing_reason_incidence": dict(ledger.failing_reason_incidence),
            "eligible_by_metadata_source": {
                source: len(ids) for source, ids in ledger.eligible_by_metadata_source.items()
            },
        },
        "benchmark": {
            "status": ledger.benchmark_status,
            "reason": ledger.suspension_reason,
        },
        "membership_count": len(ledger.eligible_ids),
        "membership_by_rank_band": rank_bands,
        "excluded_notional": {
            "value_usd": _fraction_text(ledger.excluded_notional),
            "contributor_count": len(ledger.excluded_notional_contributions),
            "not_computable": {
                "count": ledger.not_computable.count,
                "by_reason_code": {
                    k: len(v) for k, v in ledger.not_computable.by_reason_code.items()
                },
                "by_cause": {k: len(v) for k, v in ledger.not_computable.by_cause.items()},
            },
        },
        "turnover": _turnover_json(ledger.turnover),
        "entry_stops": [_stop_json(stop) for stop in ledger.entry_stops],
        "pd22_warmup": {
            "trend_signal_skipped_ids": list(ledger.trend_signal_skipped_ids),
            "xsmom_signal_skipped_ids": list(ledger.xsmom_signal_skipped_ids),
        },
        "bias_diagnostic": {
            "survivor_eligible_count": len(survivors),
            "reconstructed_eligible_count": ledger.eligible_count,
            "delisted_with_archive_metadata_retained": len(
                ledger.eligible_by_metadata_source.get(str(MetadataSource.ARCHIVE_DERIVED), ())
            ),
        },
    }


def build_report(run: UniverseRun) -> dict[str, Any]:
    """The committed aggregates (deterministic: no wall-clock, no random input, sorted keys)."""
    ledgers = run.ledgers
    if not ledgers:
        raise InstrumentError("the report needs at least one decision")
    survivor_ids = frozenset(
        instrument_id(symbol)
        for symbol, status in run.survivor_status.items()
        if status == "TRADING"
    )
    decisions = [_decision_json(ledger, survivor_ids) for ledger in ledgers]
    instrument_rows = [spec.record.as_row() for spec in run.instruments]
    family_counts: dict[str, int] = {}
    for spec in run.instruments:
        key = str(spec.record.contract_family)
        family_counts[key] = family_counts.get(key, 0) + 1
    coverage_rows = [
        {
            "instrument_id": row.instrument_id,
            "symbol": row.symbol,
            "archive_family": row.archive_family,
            "klines": row.klines,
            "marks": row.marks,
            "funding": row.funding,
            "klines_files": row.klines_files,
            "mark_files": row.mark_files,
            "funding_files": row.funding_files,
            "first_period": row.first_period,
            "last_period": row.last_period,
            "rows": row.rows,
            "usable_days": row.usable_days,
            "unusable_days": row.unusable_days,
            "absent_days_by_reason": dict(row.absent_days_by_reason),
        }
        for row in run.coverage
    ]
    return {
        "schema": REPORT_SCHEMA,
        "header": {
            "spec": dict(run.spec_text),
            "inputs": dict(sorted(run.inputs.items())),
            "parameters": {
                "eligibility.min_observed_days": run.parameters.min_observed_days,
                "eligibility.liquidity_window_days": run.parameters.liquidity_window_days,
                "eligibility.median_daily_quote_volume_min": str(
                    run.parameters.median_daily_quote_volume_min.numerator
                ),
                "eligibility.liquidity_threshold_boundary": "inclusive_greater_than_or_equal",
                "eligibility.max_contracts": run.parameters.max_contracts,
                "eligibility.min_qualifying_contracts": run.parameters.min_qualifying_contracts,
                "eligibility.median_rule": "mean_of_the_two_middle_ordered_values",
                "eligibility.stablecoin_underlying_list": list(run.parameters.stablecoin_list),
                "eligibility.leveraged_token_pattern_list": list(
                    run.parameters.leveraged_pattern_list
                ),
                "baselines.trend_warmup_closes": run.parameters.trend_warmup_closes,
                "baselines.xsmom_warmup_closes": run.parameters.xsmom_warmup_closes,
                "decision.decision_cutoff": ("close_time_strictly_before_the_decision_instant"),
                "eligibility.attribution_order": list(_attribution_order()),
            },
            "dataset": {
                "decisions": len(ledgers),
                "first_decision_day": ledgers[0].decision_day.isoformat(),
                "last_decision_day": ledgers[-1].decision_day.isoformat(),
                "instruments": len(run.instruments),
                "membership_log": {
                    "file": run.detail_path,
                    "default_directory": str(DEFAULT_DETAIL_DIR),
                    "sha256": run.detail_sha256,
                    "rows": run.detail_rows,
                    "note": (
                        "gitignored per-instrument per-decision detail: one row per (decision, "
                        "screened instrument) with eligibility, lagged rank, observed usable days, "
                        "the 30-day median, every failing reason, the order-sensitive flag and the "
                        "not-computable flag/reason; the committed summary keeps the counts and "
                        "the rank-ordered eligible set only. The file name is published (not the "
                        "--detail-dir path) so the committed pair stays byte-identical for any "
                        "detail directory."
                    ),
                },
            },
            "runtime_estimate": {
                "campaigns": CERTIFICATION_CAMPAIGNS,
                "assumption": (
                    "one universe build per campaign, reused across the campaign's evaluations "
                    "(0C: four designs x 100 certification campaigns, D91/D94); a planning number, "
                    "not a threshold"
                ),
                "measured_timings": "reports/pb2/universe_runtime.json",
            },
        },
        "definitions": {
            "membership": (
                "membership_count is the size of the eligible set; membership_by_rank_band is its "
                "histogram over the PD5 lagged-rank bands 1-10, 11-20, 21-30, 31-40, 41-50 (an "
                "eligible instrument's band is its lagged rank). The ids themselves, with their "
                "ranks, medians, observed-day counts, failing reasons, the order-sensitive flag "
                "and the excluded-notional contributors, are in the membership log "
                "(header.dataset.membership_log)"
            ),
            "turnover": (
                "PD15 rank turnover between the previous decision of this file and this decision "
                "(the first decision publishes none - the previous decision day is the preceding "
                "row's decision_day); entered_ids/left_ids name the membership changes"
            ),
            "series": (
                "the per-decision series (eligible counts, excluded notional, rank turnover, "
                "suspension flags, entry stops) IS the sequence of per_decision rows; no duplicate "
                "series block is published"
            ),
            "excluded_notional": (
                "PD14 v2: sum over instruments failing the starter rule of their 30-day median "
                "daily quote volume; an instrument without a computable median, or from an "
                "excluded archive family, is a separate reason-coded not-computable count and is "
                "never zero-filled; top-50-cut instruments contribute; the contributor medians "
                "are in the membership log"
            ),
            "benchmark": (
                "[G p.14]: with fewer than min_qualifying_contracts eligible the cross-sectional "
                "benchmark is suspended for that decision, single-instrument trend tests continue, "
                "and the existing holdings are reported separately from the new-entry question"
            ),
            "pd22_warmup": (
                "an eligible instrument whose signal window is incomplete is SKIPPED for that "
                "decision, not ineligible; it stays in the eligible universe and in the benchmark "
                "membership (PD22)"
            ),
            "archive_derived_specs": (
                "every instrument row whose metadata_source is archive_derived carries "
                "derived_spec_defaults=true and these conservative derived specifications: "
                + DERIVED_SPECS_BASIS
            ),
        },
        "bias_diagnostic": {
            "label": "diagnostic_only",
            "headline_universe": "reconstructed",
            "statement": (
                "the current-survivor comparison is a bias diagnostic only and is never an "
                "alternative to select by Sharpe ([G p.14]); delisted instruments with "
                "archive-derived metadata are RETAINED in the reconstructed universe"
            ),
            "metadata_tiers": {
                str(MetadataSource.CURRENT_EXCHANGE_INFO): (
                    "the instrument has an exchangeInfo row (PD8: current specifications applied "
                    "to history, flagged)"
                ),
                str(MetadataSource.ARCHIVE_DERIVED): (
                    "the instrument is absent from the snapshot (delisted): identity from archive "
                    "evidence, first archived bar as observed-history onboard date, and "
                    "execution-conservative derived specs (same-quote maxima of the current "
                    "instruments), each flagged (PB2 follow-up; D-row pending)"
                ),
            },
            "delisted_with_archive_metadata_retained": [
                {
                    "decision_day": ledger.decision_day.isoformat(),
                    "count": len(
                        ledger.eligible_by_metadata_source.get(
                            str(MetadataSource.ARCHIVE_DERIVED), ()
                        )
                    ),
                }
                for ledger in ledgers
            ],
            "survivor_basis": run.survivor_basis,
        },
        "per_decision": decisions,
        "contract_family_counts": {
            "rule": (
                "the venue contractType of each screened instrument (v2; spec "
                "eligibility.contract_family_classification): PERPETUAL -> crypto_perpetual; "
                "TRADIFI_PERPETUAL -> tradifi_perpetual (excluded, non_crypto_contract_type); "
                "CURRENT_QUARTER/NEXT_QUARTER -> quarterly "
                "(excluded, not_perpetual_dated_delivery); "
                "any unlisted type -> unknown (excluded, invalid_or_missing_metadata with the "
                "observed type recorded)"
            ),
            "instruments": dict(sorted(family_counts.items())),
            "excluded_by_reason": {
                code: sum(
                    1
                    for instrument in instrument_rows
                    if instrument["contract_family_reason"] == code
                )
                for code in ("non_crypto_contract_type", "not_perpetual_dated_delivery")
            },
        },
        "instruments": instrument_rows,
        "coverage": coverage_rows,
        "limitations": list(LIMITATIONS),
    }


def _attribution_order() -> tuple[str, ...]:
    from aiquant.crypto.eligibility import ATTRIBUTION_STAGES

    return ATTRIBUTION_STAGES


def runtime_estimate(
    seconds_per_decision: Sequence[float], *, campaigns: int = CERTIFICATION_CAMPAIGNS
) -> dict[str, Any]:
    """[G p.33] Days 9-10: one decision timed, extrapolated to the certification scale.

    The extrapolation covers the PB2 eligibility ledger only (one universe build per campaign),
    not the strategy evaluation; it is a planning number, never a threshold.
    """
    if not seconds_per_decision:
        raise InstrumentError("the runtime estimate needs at least one timed decision")
    values = sorted(float(s) for s in seconds_per_decision)
    if any(v < 0 for v in values):
        raise InstrumentError("a measured duration is never negative")
    total = sum(values)
    mean = total / len(values)
    median = (
        values[len(values) // 2]
        if len(values) % 2
        else (values[len(values) // 2 - 1] + values[len(values) // 2]) / 2
    )
    return {
        "decisions_timed": len(values),
        "seconds_per_decision": {
            "mean": round(mean, 6),
            "median": round(median, 6),
            "min": round(values[0], 6),
            "max": round(values[-1], 6),
        },
        "seconds_full_sample": round(total, 6),
        "campaigns": campaigns,
        "assumption": (
            "one universe build per campaign, reused across that campaign's evaluations"
        ),
        "extrapolated_seconds": round(total * campaigns, 3),
        "extrapolated_hours": round(total * campaigns / 3600, 4),
        "note": (
            "planning evidence for the [G p.33] Days 9-10 estimate; a published planning number, "
            "not a threshold and not a gate"
        ),
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    """The companion markdown summary (deterministic)."""
    header = report["header"]
    dataset = header["dataset"]
    lines: list[str] = []
    lines.append("# PB2 universe audit (Gate B1)")
    lines.append("")
    lines.append(
        "Frozen starter rule ([G p.14], plan PB2, PD3-PD26) applied at every 00:00 UTC decision "
        "over data strictly before it (PD6/D86). The headline universe is the reconstructed one."
    )
    lines.append("")
    lines.append("## Header")
    lines.append("")
    lines.extend(f"- spec.{key}: `{header['spec'][key]}`" for key in sorted(header["spec"]))
    lines.append(f"- decisions: {dataset['decisions']}")
    lines.append(
        f"- decision span: {dataset['first_decision_day']} .. {dataset['last_decision_day']}"
    )
    lines.append(f"- instruments: {dataset['instruments']}")
    families = report["contract_family_counts"]["instruments"]
    lines.append(
        "- contract families: "
        + ", ".join(f"{key} {value}" for key, value in sorted(families.items()))
    )
    membership_log = dataset.get("membership_log") or {}
    if membership_log.get("sha256"):
        lines.append(
            f"- membership log: `{membership_log.get('default_directory')}/"
            f"{membership_log.get('file')}` sha256 `{membership_log.get('sha256')}` "
            f"rows {membership_log.get('rows')}"
        )
    lines.extend(f"- input {key}: `{header['inputs'][key]}`" for key in sorted(header["inputs"]))
    lines.append("")
    lines.append("## Per decision")
    lines.append("")
    lines.append(
        "| decision | screened | eligible | eligible current | eligible archive-derived | "
        "excluded | pre-cut | cut | not computable | excluded notional (USD) | turnover | "
        "benchmark |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for decision in report["per_decision"]:
        counts = decision["counts"]
        turnover = decision["turnover"]
        by_source = counts["eligible_by_metadata_source"]
        lines.append(
            "| {day} | {screened} | {eligible} | {current} | {archive} | {excluded} | {pre} | "
            "{cut} | {nc} | {notional} | {turnover} | {benchmark} |".format(
                day=decision["decision_day"],
                screened=counts["instruments_screened"],
                eligible=counts["eligible"],
                current=by_source.get(str(MetadataSource.CURRENT_EXCHANGE_INFO), 0),
                archive=by_source.get(str(MetadataSource.ARCHIVE_DERIVED), 0),
                excluded=counts["excluded"],
                pre=counts["candidates_passing_every_condition_before_the_top_50_cut"],
                cut=counts["excluded_by_the_top_50_cut"],
                nc=counts["not_computable_median_count"],
                notional=decision["excluded_notional"]["value_usd"],
                turnover=(turnover["rank_turnover"] if turnover else "-"),
                benchmark=decision["benchmark"]["status"],
            )
        )
    lines.append("")
    lines.append("## Bias diagnostic (diagnostic only)")
    lines.append("")
    lines.append(report["bias_diagnostic"]["statement"])
    lines.append("")
    lines.append(
        "| decision | survivor eligible | reconstructed eligible | "
        "delisted-with-archive-metadata retained |"
    )
    lines.append("|---|---|---|---|")
    for decision in report["per_decision"]:
        diagnostic = decision["bias_diagnostic"]
        lines.append(
            f"| {decision['decision_day']} | {diagnostic['survivor_eligible_count']} | "
            f"{diagnostic['reconstructed_eligible_count']} | "
            f"{diagnostic['delisted_with_archive_metadata_retained']} |"
        )
    lines.append("")
    lines.append("## Coverage (source-by-instrument matrix)")
    lines.append("")
    lines.append(
        "| instrument | klines | mark | funding | first period | last period | rows | usable | "
        "unusable | absent reasons |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for row in report["coverage"]:
        absent = ", ".join(f"{k}:{v}" for k, v in sorted(row["absent_days_by_reason"].items()))
        lines.append(
            f"| {row['instrument_id']} | {row['klines_files']} | {row['mark_files']} | "
            f"{row['funding_files']} | {row['first_period'] or '-'} | "
            f"{row['last_period'] or '-'} | "
            f"{row['rows']} | {row['usable_days']} | {row['unusable_days']} | {absent or '-'} |"
        )
    lines.append("")
    lines.append("## Runtime estimate ([G p.33] Days 9-10)")
    lines.append("")
    lines.append(
        f"- campaigns: {header['runtime_estimate']['campaigns']} "
        f"({header['runtime_estimate']['assumption']})"
    )
    lines.append(f"- measured timings: `{header['runtime_estimate']['measured_timings']}`")
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.extend(f"- {limitation}" for limitation in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def write_report(
    report: Mapping[str, Any], out_dir: Path, *, report_markdown: str | None = None
) -> tuple[str, str]:
    """Write ``universe.json`` and ``universe.md``; return both SHA-256 values."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(report, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
    md_text = report_markdown if report_markdown is not None else render_markdown(report)
    json_path = out_dir / "universe.json"
    md_path = out_dir / "universe.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return sha256_file(json_path), sha256_file(md_path)


def write_runtime(out_dir: Path, estimate: Mapping[str, Any]) -> str:
    """Write the measured timing + extrapolation to ``universe_runtime.json``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "universe_runtime.json"
    path.write_text(
        json.dumps(estimate, sort_keys=True, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return sha256_file(path)


# --- the CLI ------------------------------------------------------------------------------------
def _decision_days(first_day: date, last_day: date) -> tuple[date, ...]:
    """Every UTC day in ``[first_day, last_day]`` (crypto trades seven days a week)."""
    if last_day < first_day:
        raise InstrumentError(f"the decision span is empty: {first_day}..{last_day}")
    days: list[date] = []
    day = first_day
    while day <= last_day:
        days.append(day)
        day += timedelta(days=1)
    return tuple(days)


def _snapshot_directory(raw_root: Path, provider: str, snapshot_id: str) -> Path:
    """The WP1 raw-zone directory ``raw_root/<provider>/<snapshot_id>``.

    The provider segment comes from the record (the registry row, or the PB1 manifest's
    ``provider``), never from a constant: the store writes ``raw/<source>/<snapshot_id>`` for every
    provider (``binance``, ``simfin``, ...). The snapshot id itself carries the provider prefix
    (``SnapshotStore.snapshot_dir`` derives the segment that way), so a disagreement is loud.
    """
    if not isinstance(provider, str) or not provider.strip():
        raise InstrumentError(
            f"{snapshot_id}: the provider segment is required (WP1 layout "
            "raw/<provider>/<snapshot_id>)"
        )
    prefix = snapshot_id.rsplit("-", 1)[0] if "-" in snapshot_id else ""
    if prefix != provider:
        raise InstrumentError(
            f"{snapshot_id}: the id prefix {prefix!r} is not the recorded provider {provider!r}"
        )
    return raw_root / provider / snapshot_id


def _raw_file_for_snapshot(raw_root: Path, snapshot_id: str, provider: str) -> Path:
    """The snapshot's single raw file below the provider-prefixed root."""
    directory = _snapshot_directory(raw_root, provider, snapshot_id)
    if not directory.is_dir():
        raise InstrumentError(
            f"{snapshot_id}: no raw directory {directory} (WP1 layout "
            "raw/<provider>/<snapshot_id>; is --raw-root the raw-zone BASE rather than a "
            "provider directory?)"
        )
    files = [p for p in sorted(directory.iterdir()) if p.is_file() and p.name != "manifest.json"]
    if len(files) != 1:
        raise InstrumentError(
            f"{snapshot_id}: expected exactly one raw file, found {[p.name for p in files]}"
        )
    return files[0]


def daily_bars_for_rows(rows: Sequence[Any]) -> tuple[CryptoBar, ...]:
    """Derive UTC daily bars from PB1 hourly rows (PD2/PD23, D86).

    A complete 24/24 day (the 24 hourly slots of the UTC day, exactly once each) is a usable bar;
    a day that did not finalize is returned as an UNUSABLE bar (``hours < 24``), never
    zero-filled and never dropped silently. Values are converted exactly once from the vendor's
    decimal literals via :func:`exact_from_float` (D53).
    """
    by_day: dict[date, list[Any]] = {}
    for row in rows:
        day = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC).date()
        by_day.setdefault(day, []).append(row)
    bars: list[CryptoBar] = []
    for day in sorted(by_day):
        day_rows = sorted(by_day[day], key=lambda r: r.open_time_ms)
        midnight = datetime.combine(day, dtime(0, 0), tzinfo=UTC)
        day_open_ms = int(midnight.timestamp() * 1000)
        slots = {row.open_time_ms - day_open_ms for row in day_rows}
        complete = len(day_rows) == 24 and slots == set(range(0, 86_400_000, 3_600_000))
        close = exact_from_float(day_rows[-1].close)
        quote_volume = sum((exact_from_float(row.quote_volume) for row in day_rows), Fraction(0))
        hours = 24 if complete else min(23, len(day_rows))
        if complete and not day_is_available(day, day_open_ms + 86_400_000):
            raise InstrumentError(f"{day}: the derived close_time is not before the day's end")
        bars.append(CryptoBar(day=day, close=close, quote_volume=quote_volume, hours=hours))
    return tuple(bars)


def _iterate_symbol_bars(
    raw_root: Path, symbol: str, entries: Sequence[Mapping[str, Any]], provider: str
) -> Any:
    """A day-ascending generator of :class:`CryptoBar` for one symbol (period-sorted files)."""
    import zipfile

    from aiquant.adapters.binance_archive import Feed, parse_kline_csv

    ordered = sorted(entries, key=lambda e: str(e.get("period") or ""))
    for entry in ordered:
        snapshot_id = entry.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise InstrumentError(f"{symbol}: a klines entry has no snapshot_id")
        path = _raw_file_for_snapshot(raw_root, snapshot_id, provider)
        if path.suffix != ".zip":
            raise InstrumentError(f"{path}: expected the archive zip member")
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != 1:
                raise InstrumentError(f"{path}: expected exactly one zip member, found {names}")
            text = archive.read(names[0]).decode("utf-8")
        parsed = parse_kline_csv(Feed.UM_KLINES, text, path.name)
        yield from daily_bars_for_rows(parsed.rows)


def month_bounds(period: str) -> tuple[date, date]:
    """The first and last UTC day of an archive period ``YYYY-MM``."""
    year_text, month_text = period.split("-")
    year, month = int(year_text), int(month_text)
    first = date(year, month, 1)
    next_month = date(year + (month == 12), (month % 12) + 1, 1)
    return first, next_month - timedelta(days=1)


def _symbol_stream(
    raw_root: Path,
    symbol: str,
    entries: Sequence[Mapping[str, Any]],
    end_day: date,
    provider: str,
) -> Any:
    """One symbol's day-ascending ``(day, symbol, bar, absent_reason)`` stream.

    The reason codes are the [G p.14] gap classification from source evidence: a day between the
    first and the last archived bar whose UTC month has NO archive file is a broken archive
    (``outage``); a row-less day of a month that does have files is ``no_trade`` (the venue omits
    hours without trades); a day after the last archived bar is ``terminated`` (the observed end,
    unverified - PD17/E-PB2-2). Days before the first bar are ``pre_listing`` and are simply not
    emitted. The symbol is bound here, not by the caller (a late-binding closure would mislabel
    every bar of the merge).
    """
    periods = sorted({str(entry.get("period")) for entry in entries})
    if not periods:
        raise InstrumentError(f"{symbol}: no archive periods")
    bounds = [month_bounds(period) for period in periods]
    month_keys = {(first.year, first.month) for first, _ in bounds}
    first_day = min(first for first, _ in bounds)
    bar_iterator = iter(_iterate_symbol_bars(raw_root, symbol, entries, provider))
    current: CryptoBar | None = next(bar_iterator, None)
    if current is None:
        raise InstrumentError(f"{symbol}: the archive files carry no hourly rows")
    day = first_day
    while day <= end_day:
        if current is not None and current.day < day:
            raise InstrumentError(f"{symbol}: the archive files are not in day order at {day}")
        if current is not None and current.day == day:
            yield day, symbol, current, None
            current = next(bar_iterator, None)
        elif current is not None and day < current.day:
            if (day.year, day.month) in month_keys:
                yield day, symbol, None, MissingReason.NO_TRADE.value
            else:
                yield day, symbol, None, MissingReason.OUTAGE.value
        else:  # after the last archived bar
            yield day, symbol, None, MissingReason.TERMINATED.value
        day += timedelta(days=1)


def _merged_symbol_bars(
    raw_root: Path,
    symbols: Sequence[str],
    entries_by_symbol: Mapping[str, list[Mapping[str, Any]]],
    end_day: date,
    provider: str,
) -> Any:
    """Day-ascending merge over the per-symbol generators (bounded memory)."""
    import heapq

    generators = [
        _symbol_stream(raw_root, symbol, entries_by_symbol[symbol], end_day, provider)
        for symbol in symbols
    ]
    return heapq.merge(*generators, key=lambda item: item[0])


def manifest_provider(payload: Mapping[str, Any]) -> str:
    """The PB1 manifest's recorded provider (the WP1 raw-zone segment).

    The ``provider`` field wins; without it the snapshot ids' provider prefix is used, and only
    when every id agrees (``SnapshotStore.snapshot_dir`` derives the segment that way). Neither a
    constant nor a guess: an ambiguous manifest raises.
    """
    provider = payload.get("provider")
    if isinstance(provider, str) and provider.strip():
        return provider
    entries = payload.get("entries")
    prefixes = {
        str(entry.get("snapshot_id", "")).rsplit("-", 1)[0]
        for entry in entries or []
        if isinstance(entry, Mapping) and entry.get("snapshot_id")
    }
    if len(prefixes) == 1:
        return prefixes.pop()
    raise InstrumentError(
        f"the manifest records no provider and its snapshot ids do not agree: {sorted(prefixes)}"
    )


def _first_archived_day(facts: ArchiveFeedFacts) -> date | None:
    """The first archived bar day of a symbol (the archive tier's onboard evidence)."""
    if facts.first_open_time_utc is None:
        return None
    return datetime.fromisoformat(str(facts.first_open_time_utc).replace("Z", "+00:00")).date()


def _null_metadata(symbol: str) -> SymbolMetadata:
    """A metadata-less record: the metadata stage excludes it with named missing fields."""
    return SymbolMetadata(
        symbol=symbol,
        base_asset=None,
        quote_asset=None,
        settlement_currency=None,
        contract_type=None,
        tick_size=None,
        lot_step=None,
        onboard_date_utc=None,
        status=None,
    )


def _archive_derived_or_null(
    symbol: str,
    facts: ArchiveFeedFacts,
    current: Sequence[SymbolMetadata],
    exchange_note: str,
) -> SymbolMetadata:
    """Archive-derived metadata for a symbol absent from the snapshot, else a null record.

    The archive tier applies only when (a) the symbol passes the PD25 family classification, (b)
    its derived quote is known, and (c) the first archived bar is known. Everything else stays
    null and fails closed at the metadata stage.
    """
    family = classify_archive_family(symbol)
    first_day = _first_archived_day(facts)
    if family.family is not ArchiveFamily.PERPETUAL or first_day is None:
        return _null_metadata(symbol)
    _base, quote = split_base_quote(symbol)
    if quote is None:
        return _null_metadata(symbol)
    return archive_derived_metadata(
        symbol,
        first_bar_day=first_day,
        defaults=same_quote_defaults(current, quote),
        settlement_currency=settlement_currency_for_quote(current, quote),
        evidence_pointer=(
            f"archive-derived identity (not in the exchangeInfo snapshot {exchange_note}); first "
            f"archived bar {first_day.isoformat()} is observed history, not the listing time "
            "([G p.14]); conservative derived specs from the current same-quote instruments"
        ),
    )


def build_instrument_specs(
    symbols: Sequence[str],
    manifests: Mapping[str, Mapping[str, ArchiveFeedFacts]],
    metadata_map: Mapping[str, SymbolMetadata],
    params: EligibilityParameters,
    *,
    exchange_note: str,
) -> tuple[InstrumentSpec, ...]:
    """One :class:`InstrumentSpec` per measured symbol, with the TWO-TIER metadata model.

    A symbol with an ``exchangeInfo`` row is the current tier (PD8). A symbol ABSENT from the
    snapshot that passes the PD25 family classification (a plain perpetual), whose derived quote
    is a stablecoin and whose first archived bar is known, gets archive-derived metadata:
    identity from the archive, the first archived bar as the onboard date (observed history, not
    the listing time) and the execution-conservative derived defaults of its quote (the
    same-quote maxima of the current instruments). Such an instrument is a delisted contract and
    is RETAINED - [G p.14] forbids excluding it retrospectively. A symbol that cannot be
    classified, whose quote cannot be derived, or with no first archived bar keeps null metadata
    and is excluded with ``invalid_or_missing_metadata``.
    """
    current = list(metadata_map.values())
    specs: list[InstrumentSpec] = []
    for symbol in symbols:
        facts = manifests["klines"][symbol]
        mark = manifests["mark"].get(symbol)
        funding = manifests["funding"].get(symbol)
        metadata = metadata_map.get(symbol)
        if metadata is None:
            metadata = _archive_derived_or_null(symbol, facts, current, exchange_note)
        elif not metadata.base_asset:
            derived_base, derived_quote = split_base_quote(symbol)
            metadata = SymbolMetadata(
                symbol=metadata.symbol,
                base_asset=derived_base,
                quote_asset=metadata.quote_asset or derived_quote,
                settlement_currency=metadata.settlement_currency,
                contract_type=metadata.contract_type,
                tick_size=metadata.tick_size,
                lot_step=metadata.lot_step,
                onboard_date_utc=metadata.onboard_date_utc,
                status=metadata.status,
                margin_type=metadata.margin_type,
                min_notional=metadata.min_notional,
                multiplier=metadata.multiplier,
                evidence_pointer=metadata.evidence_pointer,
                metadata_source=metadata.metadata_source,
                derived_defaults=metadata.derived_defaults,
            )
        record = build_instrument(
            symbol,
            metadata,
            stablecoin_list=params.stablecoin_list,
            leveraged_pattern_list=params.leveraged_pattern_list,
            evidence_pointer=(
                f"klines manifest {facts.first_period}..{facts.last_period}; exchangeInfo "
                f"{exchange_note} (current_only, PD8)"
            ),
        )
        coverage_metadata = metadata
        specs.append(
            InstrumentSpec(
                record=record,
                metadata=coverage_metadata,
                coverage=CoverageFlags(
                    klines=bool(facts.files >= 1),
                    marks=bool(mark and mark.files),
                    funding=bool(funding and funding.files),
                ),
            )
        )
    return tuple(specs)


def membership_log_rows(ledger: DecisionLedger) -> list[dict[str, Any]]:
    """The per-instrument detail rows of one decision (the gitignored membership log).

    One row per screened instrument with eligibility, lagged rank, every failing reason, the
    not-computable flag/reason, the order-sensitive flag, the observed usable days and the 30-day
    median used by the PD14 excluded-notional series - i.e. everything the committed summary
    drops, including the eligible set itself (``eligible`` + ``lagged_liquidity_rank``).
    """
    records = {record.instrument_id: record for record in ledger.records}
    rows: list[dict[str, Any]] = []
    for row in ledger.membership_rows():
        record = records[str(row["instrument_id"])]
        median = record.window.median
        enriched = dict(row)
        enriched["order_sensitive"] = len(record.failing_reasons) > 1
        enriched["median_daily_quote_volume_usd"] = (
            _fraction_text(median) if median is not None else None
        )
        enriched["observed_usable_daily_bars"] = record.observed_usable_daily_bars
        rows.append(enriched)
    return rows


def _write_membership_log(path: Path, ledgers: Sequence[DecisionLedger]) -> tuple[str, int]:
    """Write the gzipped JSONL membership log deterministically (mtime 0, no filename).

    Returns the SHA-256 of the file and its row count (both go into the committed header).
    """
    import gzip

    path.parent.mkdir(parents=True, exist_ok=True)
    rows_written = 0
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle,
    ):
        for ledger in ledgers:
            for row in membership_log_rows(ledger):
                line = json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n"
                handle.write(line.encode("utf-8"))
                rows_written += 1
    return sha256_file(path), rows_written


def main(argv: Sequence[str] | None = None) -> int:
    """``make crypto-audit``: the instrument master and the frozen starter eligibility ledger."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=Path("specs/crypto_spec.yaml"))
    parser.add_argument("--archive-root", type=Path, default=DEFAULT_ARCHIVE_ROOT)
    parser.add_argument("--klines-manifest", type=Path, default=None)
    parser.add_argument("--mark-manifest", type=Path, default=None)
    parser.add_argument("--funding-manifest", type=Path, default=None)
    parser.add_argument("--raw-root", type=Path, default=DEFAULT_RAW_ROOT)
    parser.add_argument("--exchange-info", type=Path, default=None)
    parser.add_argument("--exchange-info-snapshot", default=None)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--start-day", type=date.fromisoformat, default=None)
    parser.add_argument("--end-day", type=date.fromisoformat, default=None)
    parser.add_argument("--max-symbols", type=int, default=None)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--detail-dir", type=Path, default=DEFAULT_DETAIL_DIR)
    args = parser.parse_args(argv)

    spec = load_frozen_crypto_spec(args.spec)
    parameters = EligibilityParameters.from_spec(spec)
    manifest_paths = {
        feed: path
        for feed, path in (
            ("klines", args.klines_manifest),
            ("mark", args.mark_manifest),
            ("funding", args.funding_manifest),
        )
        if path is not None
    }
    manifests = load_feed_manifests(args.archive_root, paths=manifest_paths)
    raw_klines_manifest = manifest_paths.get(
        "klines", args.archive_root / "klines" / "archive_manifest.json"
    )

    if args.exchange_info is not None:
        exchange_path = args.exchange_info
        exchange_note = str(args.exchange_info)
    elif args.exchange_info_snapshot is not None:
        exchange_path, snapshot = resolve_exchange_info_snapshot(
            args.registry, args.exchange_info_snapshot, args.raw_root
        )
        exchange_note = f"snapshot {snapshot.snapshot_id} ({snapshot.schema_version})"
    else:
        raise SystemExit(
            "no exchangeInfo payload: pass --exchange-info <json> or "
            "--exchange-info-snapshot <snapshot-id>; metadata cannot be proven without it and the "
            "run never produces a metadata-empty universe"
        )
    payload = read_json_file(exchange_path)
    if not isinstance(payload, Mapping):
        raise InstrumentError(f"{exchange_path}: the payload must be a mapping")
    metadata_map = metadata_map_from_exchange_info(payload)

    klines_payload = read_json_file(raw_klines_manifest)
    if not isinstance(klines_payload, Mapping):
        raise InstrumentError(f"{raw_klines_manifest}: the manifest must be a mapping")
    klines_provider = manifest_provider(klines_payload)
    symbols = sorted(manifests["klines"])
    if args.max_symbols is not None:
        symbols = symbols[: args.max_symbols]
    if not symbols:
        raise InstrumentError("no measured kline symbols to screen")
    entries_by_symbol: dict[str, list[Mapping[str, Any]]] = {symbol: [] for symbol in symbols}
    entries = klines_payload.get("entries")
    if not isinstance(entries, list):
        raise InstrumentError(f"{raw_klines_manifest}: no entries list")
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise InstrumentError(f"{raw_klines_manifest}: an entry must be a mapping")
        symbol = entry.get("symbol")
        if (
            isinstance(symbol, str)
            and symbol in entries_by_symbol
            and entry.get("feed") == "um_klines"
        ):
            entries_by_symbol[symbol].append(entry)
    # A symbol listed in the manifest aggregation without any kline file is SCREENED, not skipped:
    # it stays in the ledger with klines coverage false and an empty window (the PD26/stage codes
    # decide its outcome). Only symbols with files are streamed.
    streamed_symbols = [symbol for symbol in symbols if entries_by_symbol[symbol]]
    if not streamed_symbols:
        raise InstrumentError("no kline files to read for the measured symbols")

    specs = build_instrument_specs(
        symbols, manifests, metadata_map, parameters, exchange_note=exchange_note
    )
    first_bar_days = [
        datetime.fromisoformat(str(facts.first_open_time_utc).replace("Z", "+00:00")).date()
        for facts in manifests["klines"].values()
        if facts.first_open_time_utc
    ]
    last_bar_days = [
        datetime.fromisoformat(str(facts.last_close_time_utc).replace("Z", "+00:00")).date()
        for facts in manifests["klines"].values()
        if facts.last_close_time_utc
    ]
    if not first_bar_days or not last_bar_days:
        raise InstrumentError("the klines manifest records no usable first/last bar timestamps")
    start_day = args.start_day or (
        min(first_bar_days) + timedelta(days=parameters.min_observed_days)
    )
    end_day = args.end_day or (max(last_bar_days) + timedelta(days=1))
    decision_days = _decision_days(start_day, end_day)

    engine = EligibilityEngine(parameters, specs, in_scope_quote_assets=parameters.stablecoin_list)
    per_decision_seconds: list[float] = []
    ledgers: list[DecisionLedger] = []
    pending = list(decision_days)

    def _flush(until_day: date) -> None:
        while pending and pending[0] - timedelta(days=1) < until_day:
            started = time.perf_counter()
            ledgers.append(engine.decide(pending.pop(0)))
            per_decision_seconds.append(time.perf_counter() - started)

    for day, streamed_symbol, bar, absent_reason in _merged_symbol_bars(
        args.raw_root,
        streamed_symbols,
        entries_by_symbol,
        decision_days[-1] - timedelta(days=1),
        klines_provider,
    ):
        _flush(day)
        streamed_id = instrument_id(streamed_symbol)
        if bar is not None:
            engine.observe(day, streamed_id, bar)
        else:
            engine.observe_absent(day, streamed_id, absent_reason or MissingReason.UNKNOWN.value)
    _flush(date.max)

    detail_file = args.detail_dir / "membership_log.jsonl.gz"
    detail_sha, detail_rows = _write_membership_log(detail_file, ledgers)
    # the committed header names the FILE (not the --detail-dir path): the summary stays
    # byte-identical for any detail directory
    survivor_status = {
        symbol: (metadata.status or "UNKNOWN") for symbol, metadata in metadata_map.items()
    }
    run = UniverseRun(
        ledgers=tuple(ledgers),
        instruments=specs,
        coverage=coverage_summaries(tuple(specs), manifests, engine=engine),
        parameters=parameters,
        spec_text={
            "path": str(args.spec),
            "status": str(spec.value("metadata.status")),
            "sha256": spec.sha256,
        },
        inputs={
            "klines_archive_manifest": sha256_file(raw_klines_manifest),
            "mark_archive_manifest": sha256_file(
                manifest_paths.get("mark", args.archive_root / "mark" / "archive_manifest.json")
            ),
            "funding_archive_manifest": sha256_file(
                manifest_paths.get(
                    "funding", args.archive_root / "funding" / "archive_manifest.json"
                )
            ),
            "exchange_info": sha256_file(exchange_path),
            "exchange_info_note": exchange_note,
        },
        survivor_status=survivor_status,
        survivor_basis=(
            "instruments whose exchangeInfo status is TRADING at the snapshot's fetch time "
            "(current-value evidence; [G p.14])"
        ),
        detail_path=detail_file.name,
        detail_sha256=detail_sha,
        detail_rows=detail_rows,
    )
    report = build_report(run)
    json_hash, md_hash = write_report(report, args.out_dir)
    estimate = runtime_estimate(per_decision_seconds)
    runtime_hash = write_runtime(args.out_dir, estimate)
    sys.stdout.write(
        f"decisions={len(ledgers)} instruments={len(specs)}\n"
        f"universe.json sha256={json_hash}\nuniverse.md sha256={md_hash}\n"
        f"universe_runtime.json sha256={runtime_hash}\n"
        f"eligible at the last decision={ledgers[-1].eligible_count}\n"
        f"seconds_per_decision mean={estimate['seconds_per_decision']['mean']} "
        f"median={estimate['seconds_per_decision']['median']}\n"
        f"extrapolated {estimate['campaigns']} campaigns: "
        f"{estimate['extrapolated_hours']} h (planning number, [G p.33])\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
