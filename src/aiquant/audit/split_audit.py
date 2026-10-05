"""Split detection, raw-close reconstruction and SEC verification section of the audit (D41).

Builds, from the normalized bars, everything the acquisition audit reports about corporate
actions: the split-event table (:func:`aiquant.equity.corporate_actions.detect_splits`), the raw
close rebuilt as ``Close x cumulative factor`` with its cent band, the measured false-positive
profile of the divisibility test, the split-invariance of the trailing dollar volume, and the SEC
verification verdicts read from the JSON files written by
:mod:`aiquant.audit.split_sec_verification`. The committed report receives aggregates and
identifiers only (no price, volume or share count); the per-row outputs go to the gitignored
detail directory.

Reconstructed raw prices are for the price screen only; returns use the adjusted series.
Design: ``specs/wp4_design.md`` section 4.8.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

import polars as pl

from aiquant.calendar import nyse
from aiquant.equity.corporate_actions import (
    CENT_HALF_WIDTH_USD,
    DATE_UNCERTAINTY_ALPHA,
    MIN_DIVISIBLE_RUN,
    POST_WINDOW_ALPHA,
    PRICE_SCREEN_MINIMUM_USD,
    ROUND_LOT_SHARES,
    SplitDetection,
    detect_splits,
    divisibility_false_positive_profile,
    price_screen_expr,
    reconstruct_raw_close,
)
from aiquant.equity.liquidity import TRAILING_SESSIONS, trailing_median_dollar_volume

__all__ = [
    "FALSE_POSITIVE_RUN_LENGTHS",
    "SplitAudit",
    "VerificationKey",
    "build_split_audit",
    "load_verifications",
]

#: run lengths at which the chance floor of the divisibility test is reported
FALSE_POSITIVE_RUN_LENGTHS: Final = (5, 10, 20, 30, 40, 50, MIN_DIVISIBLE_RUN)

VerificationKey = tuple[int, str, int, str | None]

_LIMITS: Final = (
    "integer forward splits only: a fractional ratio (3-for-2, 5-for-4) leaves no divisibility "
    "signature and is NOT detected (its raw close would be wrong by the ratio and unflagged)",
    "a reverse split is flagged (price parity of the adjusted Close, a signature that also "
    "occurs for penny stocks and nickel-quoted names), never reconstructed: raw closes before "
    "the break are missing with reason unknown and detail unsupported_split_pattern",
    "the detected date is the first row at which divisibility fails: an upper bound of the true "
    "effective date (each earlier post-split row is divisible by chance with probability "
    "1/factor); rows in the uncertainty window carry split_date_uncertain",
    "a post-export split (every volume of the whole file divisible) is undated: it happened "
    "after the last file row and before the download date; its factor is applied to every row "
    "because the vendor series is anchored at the download date",
    "a split inside the last 60 usable rows of a series cannot be read (too few rows after the "
    "break) and is flagged insufficient_post_window",
)


@dataclass(frozen=True)
class SplitAudit:
    """Everything the split section of the audit needs."""

    detection: SplitDetection
    raw_close: pl.DataFrame
    events: pl.DataFrame
    features: pl.DataFrame
    section: dict[str, object]
    invariance_detail: pl.DataFrame


def load_verifications(
    paths: Sequence[Path],
) -> tuple[dict[VerificationKey, dict[str, object]], dict[str, str]]:
    """Read the SEC verification JSON files (later files do not override earlier ones).

    The FIRST file is the audit-name verification (``source_rank`` 0); later files are wider
    checks of other detected events. Returns the verdicts keyed by
    ``(simfin_id, event_kind, detected_factor, detected_date)`` and the sha256 of every file that
    was read, by file name. Missing files are skipped.
    """
    verdicts: dict[VerificationKey, dict[str, object]] = {}
    hashes: dict[str, str] = {}
    for rank, path in enumerate(paths):
        if not path.is_file():
            continue
        data = path.read_bytes()
        hashes[path.name] = hashlib.sha256(data).hexdigest()
        doc = json.loads(data)
        for result in doc.get("results", []):
            key: VerificationKey = (
                int(result["simfin_id"]),
                str(result["event_kind"]),
                int(result["detected_factor"]),
                result.get("detected_effective_date"),
            )
            verdicts.setdefault(key, {**result, "source_file": path.name, "source_rank": rank})
    return verdicts, hashes


def _attach_verification(
    events: pl.DataFrame, verdicts: Mapping[VerificationKey, Mapping[str, object]]
) -> pl.DataFrame:
    status: list[str | None] = []
    method: list[str | None] = []
    for rec in events.iter_rows(named=True):
        eff = rec["effective_date"]
        key: VerificationKey = (
            int(rec["simfin_id"]),
            str(rec["event_kind"]),
            int(rec["factor"]) if rec["factor"] is not None else -1,
            None if eff is None else eff.isoformat(),
        )
        verdict = verdicts.get(key) if rec["status"] == "accepted" else None
        status.append(None if verdict is None else str(verdict["status"]))
        method.append(None if verdict is None else str(verdict["method"]))
    return events.with_columns(
        sec_verification_status=pl.Series(status, dtype=pl.Utf8),
        sec_verification_method=pl.Series(method, dtype=pl.Utf8),
    )


def _event_summary(events: pl.DataFrame, assessment: pl.DataFrame) -> dict[str, object]:
    volume = events.filter(pl.col("detection_basis") == "volume_divisibility")
    accepted_fwd = volume.filter(
        (pl.col("status") == "accepted") & (pl.col("event_kind") == "forward_split")
    )
    per_security = accepted_fwd.group_by("simfin_id").agg(n=pl.len())
    by_kind = (
        events.group_by("detection_basis", "event_kind", "status", "unsupported_reason")
        .agg(events=pl.len(), securities=pl.col("simfin_id").n_unique())
        .sort("detection_basis", "event_kind", "status", "unsupported_reason", nulls_last=True)
    )
    factors = Counter(int(f) for f in accepted_fwd["factor"].to_list())
    uncertainty = accepted_fwd["date_uncertainty_rows"].to_list()
    return {
        "securities_with_usable_quotes": assessment.height,
        "assessable": int(assessment["assessable"].sum()),
        "not_assessable_fewer_than_min_run_rows": int((~assessment["assessable"]).sum()),
        "events_by_basis_kind_status_reason": by_kind.to_dicts(),
        "accepted_dated_forward_split_events": accepted_fwd.height,
        "securities_with_accepted_forward_split": per_security.height,
        "securities_with_two_or_more_accepted_forward_splits": int((per_security["n"] >= 2).sum()),
        "accepted_post_export_split_events": volume.filter(
            (pl.col("status") == "accepted") & (pl.col("event_kind") == "post_export_split")
        ).height,
        "accepted_forward_factor_distribution": {str(k): factors[k] for k in sorted(factors)},
        "date_uncertainty_rows_median": statistics.median(uncertainty) if uncertainty else None,
        "securities_with_unsupported_split_pattern": events.filter(
            pl.col("status") == "unsupported_split_pattern"
        )["simfin_id"].n_unique(),
        "securities_with_reverse_split_price_parity_flag": events.filter(
            pl.col("detection_basis") == "close_price_parity"
        )["simfin_id"].n_unique(),
    }


def _raw_close_summary(
    raw: pl.DataFrame, bars: pl.DataFrame, export_last: date, export_first: date
) -> dict[str, object]:
    statuses = {
        str(k): int(v)
        for k, v in raw.group_by("raw_close_status")
        .agg(n=pl.len())
        .sort("raw_close_status")
        .iter_rows()
    }
    ok = raw.filter(pl.col("raw_close_status") == "ok")
    month_ends = nyse.month_end_sessions(export_first, export_last)
    at_month_end = raw.filter(pl.col("Date").is_in(list(month_ends)))
    screened = at_month_end.with_columns(
        screen=pl.when(pl.col("raw_close_status") == "ok")
        .then(price_screen_expr(pl.col("raw_close"), pl.col("raw_close_band")))
        .otherwise(pl.lit("no_raw_close"))
    )
    screen_counts: dict[str, int] = {
        str(k): int(v)
        for k, v in screened.group_by("screen").agg(n=pl.len()).sort("screen").iter_rows()
    }
    unavailable = {
        str(k): int(v)
        for k, v in at_month_end.filter(pl.col("raw_close_status") != "ok")
        .group_by("raw_close_status")
        .agg(n=pl.len())
        .sort("raw_close_status")
        .iter_rows()
    }
    flagged_high = (
        at_month_end.filter(pl.col("raw_close_status") == "unsupported_split_pattern")
        .join(
            bars.select(pl.col("SimFinId").alias("simfin_id"), "Date", "Close"),
            on=["simfin_id", "Date"],
            how="left",
        )
        .filter(pl.col("Close") >= PRICE_SCREEN_MINIMUM_USD)
    )
    return {
        "formula": "raw_close = Close x cumulative factor of the accepted splits dated after the "
        "row (and the post-export factor); raw_close_band = 0.005 x factor (cent rounding of the "
        "adjusted price); Close is the split-adjusted, NOT dividend-adjusted, close; Adj. Close "
        "is never used",
        "use": "the prior-raw-close screen ONLY; returns use the adjusted series ([G p.8])",
        "band_half_width_per_unit_factor_usd": CENT_HALF_WIDTH_USD,
        "rows_total": raw.height,
        "rows_by_status": statuses,
        "rows_ok_with_factor_above_1": ok.filter(pl.col("cumulative_split_factor") > 1).height,
        "rows_ok_split_date_uncertain": ok.filter(pl.col("split_date_uncertain")).height,
        "rows_ok_with_post_export_factor": ok.filter(pl.col("includes_post_export_factor")).height,
        "price_screen_at_month_end_sessions": {
            "minimum_usd": PRICE_SCREEN_MINIMUM_USD,
            "source": "[G p.9] prior raw close >= $5, applied here to the rebuilt raw close at "
            "each month-end session of the file (security-months): pass = the whole band is at "
            "or above the minimum, fail = the whole band is below it, straddles = the band "
            "contains it (flagged, not decided)",
            "month_end_sessions": len(month_ends),
            "ok_rows_by_screen_status": {
                k: v for k, v in screen_counts.items() if k != "no_raw_close"
            },
            "rows_without_a_raw_close_by_status": unavailable,
            "unsupported_pattern_rows_whose_adjusted_close_is_at_least_the_minimum": {
                "rows": flagged_high.height,
                "securities": flagged_high["simfin_id"].n_unique(),
                "reading": "month-end rows with no supportable raw close that an adjusted-price "
                "screen would have let through: the cost of flagging reverse or ambiguous splits "
                "instead of guessing them (E2)",
            },
        },
    }


def _dollar_volume_invariance(
    bars: pl.DataFrame,
    events: pl.DataFrame,
    sessions: Sequence[date],
) -> tuple[dict[str, object], pl.DataFrame]:
    """Trailing-60-session median dollar volume just before and 60 sessions after each accepted
    dated forward split: split-adjusted Close x Volume should show no step of the factor."""
    position = {d: i for i, d in enumerate(sessions)}
    window = TRAILING_SESSIONS
    pairs: list[tuple[int, int, date, date, date]] = []
    skipped = 0
    for rec in events.filter(
        (pl.col("status") == "accepted") & (pl.col("event_kind") == "forward_split")
    ).iter_rows(named=True):
        start = position.get(rec["uncertain_from_date"])
        eff = position.get(rec["effective_date"])
        if start is None or eff is None or start < window or eff + window - 1 >= len(sessions):
            skipped += 1
            continue
        pairs.append(
            (
                int(rec["simfin_id"]),
                int(rec["factor"]),
                sessions[start - 1],
                sessions[eff + window - 1],
                rec["effective_date"],
            )
        )
    ids = sorted({p[0] for p in pairs})
    decisions = sorted({d for p in pairs for d in (p[2], p[3])})
    rows: list[dict[str, object]] = []
    ratios: list[float] = []
    large: list[tuple[float, int]] = []
    if pairs:
        medians = trailing_median_dollar_volume(
            bars.filter(pl.col("SimFinId").is_in(ids)), sessions, decisions
        )
        lookup = {
            (int(r["simfin_id"]), r["decision_date"]): r["median_dollar_volume"]
            for r in medians.iter_rows(named=True)
        }
        for sid, factor, pre_day, post_day, eff_day in pairs:
            pre = lookup.get((sid, pre_day))
            post = lookup.get((sid, post_day))
            ratio = None if pre is None or post is None or pre <= 0 else post / pre
            if ratio is not None:
                ratios.append(ratio)
                if factor >= 3:
                    large.append((ratio, factor))
            rows.append(
                {
                    "simfin_id": sid,
                    "factor": factor,
                    "effective_date": eff_day,
                    "pre_decision": pre_day,
                    "post_decision": post_day,
                    "pre_median_dollar_volume": pre,
                    "post_median_dollar_volume": post,
                    "post_over_pre": ratio,
                }
            )
    detail = pl.DataFrame(
        rows,
        schema={
            "simfin_id": pl.Int64,
            "factor": pl.Int64,
            "effective_date": pl.Date,
            "pre_decision": pl.Date,
            "post_decision": pl.Date,
            "pre_median_dollar_volume": pl.Float64,
            "post_median_dollar_volume": pl.Float64,
            "post_over_pre": pl.Float64,
        },
    )
    closer_to_one = sum(
        1 for ratio, factor in large if abs(math.log(ratio)) < 0.5 * math.log(factor)
    )
    summary: dict[str, object] = {
        "method": "median of Close x Volume over the trailing 60 sessions (usable quotes only; a "
        "zero-OHLC row is missing even with a volume) taken at the session before each accepted "
        "dated forward split's uncertainty window and 60 sessions after the detected date",
        "events_evaluated": len(ratios),
        "events_skipped_window_outside_the_file": skipped,
        "post_over_pre_min": round(min(ratios), 4) if ratios else None,
        "post_over_pre_median": round(statistics.median(ratios), 4) if ratios else None,
        "post_over_pre_max": round(max(ratios), 4) if ratios else None,
        "events_with_factor_at_least_3": len(large),
        "of_which_closer_to_1_than_to_the_factor_in_log_terms": closer_to_one,
        "reading": "an unadjusted series would show a ratio near 1/factor or factor; organic "
        "changes of the median over 120 sessions are not split steps",
        "zero_ohlc_rows_with_positive_volume_excluded": bars.filter(
            (pl.col("quote_status") != "ok") & (pl.col("Volume") > 0)
        ).height,
    }
    return summary, detail


def _verification_summary(
    events: pl.DataFrame,
    verdicts: Mapping[VerificationKey, Mapping[str, object]],
    hashes: Mapping[str, str],
) -> dict[str, object]:
    primary = [v for v in verdicts.values() if v["source_rank"] == 0]
    everything = list(verdicts.values())

    def row(v: Mapping[str, object]) -> dict[str, object]:
        evidence = v.get("evidence")
        matches = evidence.get("reported_ratio_matches", []) if isinstance(evidence, dict) else []
        share = evidence.get("share_count_across_split") if isinstance(evidence, dict) else None
        accessions: list[str] = [str(m["accession"]) for m in matches[:2]]
        if isinstance(share, dict):
            accessions += [str(share["pre_accession"]), str(share["post_accession"])]
        return {
            "ticker": v["ticker"],
            "simfin_id": v["simfin_id"],
            "cik": v["cik"],
            "event_kind": v["event_kind"],
            "detected_factor": v["detected_factor"],
            "detected_effective_date": v["detected_effective_date"],
            "status": v["status"],
            "method": v["method"],
            "accessions": accessions,
        }

    counts: dict[str, int] = dict(Counter(str(v["status"]) for v in everything))
    accepted = events.filter(pl.col("status") == "accepted").height
    return {
        "files": dict(sorted(hashes.items())),
        "method": "SEC XBRL company facts through the existing SEC adapter: reported split ratio "
        "(us-gaap:StockholdersEquityNoteStockSplitConversionRatio1) and cover share counts "
        "(dei:EntityCommonStockSharesOutstanding) across the split; see "
        "audit/split_sec_verification.py",
        "audit_names": [
            row(v)
            for v in sorted(
                primary, key=lambda v: (str(v["ticker"]), str(v["detected_effective_date"]))
            )
        ],
        "events_checked_in_any_file": len(everything),
        "accepted_events_total": accepted,
        "status_counts_over_all_checked_events": dict(sorted(counts.items())),
        "not_verifiable_events": [
            f"{v['ticker']} {v['event_kind']} {v['detected_factor']} {v['detected_effective_date']}"
            for v in sorted(
                everything, key=lambda v: (str(v["ticker"]), str(v["detected_effective_date"]))
            )
            if v["status"] == "not_verifiable"
        ],
        "contradicted_events": [
            f"{v['ticker']} {v['event_kind']} {v['detected_factor']} {v['detected_effective_date']}"
            for v in sorted(
                everything, key=lambda v: (str(v["ticker"]), str(v["detected_effective_date"]))
            )
            if v["status"] == "contradicted"
        ],
    }


def build_split_audit(
    bars: pl.DataFrame,
    *,
    export_first: date,
    export_last: date,
    verification_paths: Sequence[Path],
    min_run: int = MIN_DIVISIBLE_RUN,
) -> SplitAudit:
    """Detect splits, rebuild raw closes and assemble the aggregate section and the features.

    ``bars`` are the normalized bars (``quote_status`` and the vendor columns). The returned
    ``events`` table carries the SEC verdicts (``sec_verification_status`` / ``_method``, null if
    the event was not checked or is not accepted); ``features`` has one row per security with the
    split counts the audit-company selection needs (``n_split_events_accepted`` over every
    accepted event including a post-export factor, ``n_split_events_verified`` of those that the
    SEC check verified, ``n_split_events_unsupported``).
    """
    detection = detect_splits(bars, min_run=min_run)
    raw = reconstruct_raw_close(bars, detection)
    verdicts, hashes = load_verifications(verification_paths)
    events = _attach_verification(detection.events, verdicts)
    sessions = nyse.sessions(export_first, export_last)
    invariance, invariance_detail = _dollar_volume_invariance(bars, events, sessions)
    profile = divisibility_false_positive_profile(
        bars, detection, tuple(sorted({*FALSE_POSITIVE_RUN_LENGTHS, min_run}))
    )
    rejected_chance_runs = {
        str(r): int(n)
        for r, n in events.filter(
            (pl.col("detection_basis") == "volume_divisibility")
            & (pl.col("status") == "unsupported_split_pattern")
        )
        .group_by("unsupported_reason")
        .agg(n=pl.len())
        .sort("unsupported_reason")
        .iter_rows()
    }
    accepted_dated = events.filter(
        (pl.col("status") == "accepted") & (pl.col("event_kind") == "forward_split")
    )
    features = (
        events.group_by("simfin_id")
        .agg(
            n_split_events_accepted=(pl.col("status") == "accepted").sum(),
            n_split_events_unsupported=(pl.col("status") == "unsupported_split_pattern").sum(),
            n_split_events_verified=(
                (pl.col("status") == "accepted") & (pl.col("sec_verification_status") == "verified")
            ).sum(),
        )
        .with_columns(
            pl.col("n_split_events_accepted").cast(pl.Int64),
            pl.col("n_split_events_unsupported").cast(pl.Int64),
            pl.col("n_split_events_verified").cast(pl.Int64),
        )
        .sort("simfin_id")
    )
    section: dict[str, object] = {
        "method": "a forward split of factor N makes every PRE-split split-adjusted Volume an "
        "integer multiple of the cumulative factor (raw volume x factor); the first post-split "
        "row breaks the divisibility. Per security the gcd level of consecutive positive-volume "
        "usable rows is tracked; a drop from level L to L/N is a split of factor N (D41).",
        "engineering_defaults": {
            "min_divisible_run_rows": min_run,
            "post_window_alpha": POST_WINDOW_ALPHA,
            "date_uncertainty_alpha": DATE_UNCERTAINTY_ALPHA,
            "round_lot_shares": ROUND_LOT_SHARES,
            "note": "engineering defaults, not research thresholds (decision log D42)",
        },
        "accepted_only_if": "a divisible run of at least the minimum run length before the break; "
        "at least that many rows after it with a gcd that divides the pre-level; a post window "
        "whose non-divisible count is consistent with probability 1 - 1/factor; no N-fold step of "
        "the adjusted Close in the date-uncertainty window; a factor that is not a multiple of "
        "the round lot",
        "detection": _event_summary(events, detection.assessment),
        "false_positive_profile": {
            "definition": "per-window share of runs of k consecutive positive-volume usable rows "
            "whose gcd is at least 2, over split-free windows (securities with no volume pattern, "
            "and the clean final segment after a detected split)",
            "windows": profile,
            "volume_patterns_passing_the_run_test_but_rejected_by_the_other_checks": (
                rejected_chance_runs
            ),
            "securities_assessable": int(detection.assessment["assessable"].sum()),
        },
        "limits": list(_LIMITS),
        "raw_close_reconstruction": _raw_close_summary(raw, bars, export_last, export_first),
        "dollar_volume_split_invariance": invariance,
        "sec_verification": _verification_summary(events, verdicts, hashes),
        "accepted_dated_forward_events_checked_by_sec": int(
            accepted_dated.filter(pl.col("sec_verification_status").is_not_null()).height
        ),
    }
    return SplitAudit(
        detection=detection,
        raw_close=raw,
        events=events,
        features=features,
        section=section,
        invariance_detail=invariance_detail,
    )
