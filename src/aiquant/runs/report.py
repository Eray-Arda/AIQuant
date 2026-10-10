"""Reports of a phase-1 run: canonical JSON, markdown, detail rows, atomic writes.

The committed report (``reports/runner/counts_and_distributions.json`` and ``.md``) holds counts
and exact-number objects only: no security-level text, no wall-clock time, no float, no return,
spread or performance number. Every key is sorted and every list is in a defined order, so two runs
on the same inputs give byte-identical files (the two SHA-256 are printed by the CLI). The
per-security detail (``data/reports/runner/security_months.parquet``, gitignored) is built by
:func:`detail_rows`.

Exact numbers follow ``runs.numbers`` (``{fraction, decimal, decimal_is_exact}``); with
``max_fraction_chars`` set, a fraction longer than that is replaced by its length and SHA-256 (the
real-data low-volatility exact variances are thousands of digits long). The runs on the fixtures use
no limit, so every exact value can be compared.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

import polars as pl

from aiquant.factors.discontinuity import EXCLUSION_CODE, HOLDING_FLAG_CODE, RATIO_FACTOR
from aiquant.factors.lowvol import LowVolFormation, LowVolResult, lowvol_window
from aiquant.factors.momentum import MomentumFormation, SignalResult
from aiquant.factors.months import month_end_session, month_label
from aiquant.factors.portfolios import RebalanceOutcome
from aiquant.runs.holding import HoldingMonthEvents, HoldingPairRecord
from aiquant.runs.numbers import (
    ExactSummary,
    decimal_text,
    exact_number_json,
    fraction_text,
    sha256_text,
    sqrt_decimal_text,
    sqrt_json,
    sqrt_mean_decimal_text,
)
from aiquant.runs.open_cases import FlatPeriodPrecount
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
    DiscontinuityPairRecord,
    FactorMonth,
    MonthResult,
    Phase1Result,
)

__all__ = [
    "DETAIL_SCHEMA",
    "LIMITATIONS",
    "REPORT_SCHEMA",
    "SCOPE",
    "build_report",
    "canonical_json",
    "detail_frame",
    "detail_rows",
    "flagged_cases",
    "month_json",
    "no_performance_keys",
    "open_case_totals",
    "render_markdown",
    "sha256_bytes",
    "write_atomic",
]

REPORT_SCHEMA: Final = "runner_phase1_counts_v2"
SCOPE: Final = (
    "counts and signal distributions only: no return, spread or performance number is computed or "
    "published (phase 1, [G p.10])"
)
LIMITATIONS: Final = (
    "Phase 1 only: holding-month returns, leg returns, spreads, funded returns, terminal recovery "
    "scenario values and every performance number belong to phase 2 and are not computed here.",
    "Eligibility, ranking, legs and the low-volatility variance are exact (D53); the 25-digit "
    "decimals are display values derived from the exact numbers; a fraction longer than 200 "
    "characters is published as its length and SHA-256.",
    "Stale-mark and terminal counts (D68, D55, D78 U-R5) classify the leg names of the following "
    "holding month: a missing month-end close is a stale mark if a usable quote exists later in "
    "the data and a terminal event otherwise; a holding month not complete in the data gives no "
    "count (status holding_month_beyond_data), and an unavailable rebalance has no legs.",
    "D74/U26 and U23 counts are DATA-LEVEL PRECOUNTS of the situations the phase-2 account path "
    "would meet in a flat month (rebalance unavailable, D63); they are the builder's readings "
    "(specs/runner_design.md section 7) and not engine outcomes.",
    "U-R12 (a ranked name without a usable positive formation close) is checked independently on "
    "the bars; B3 and the $5 screen make it 0 by construction.",
    "WP8 limitations carry over (reports/wp8/universe_counts.md): SEC SIC and state are current "
    "values, the identifier map was built over the whole export, the first months have an "
    "incomplete 60-session window (left-censored export start), fractional forward splits are not "
    "detected and reverse splits are unsupported (D41, D45, D47).",
    "The export starts on 2020-11-05: low-volatility windows (253 closes) and momentum windows "
    "(12 month-ends) that start before it are incomplete for a data reason and exclude every name "
    "(reason unknown), so early months have N = 0 and an unavailable rebalance.",
    "D79 (a) price discontinuities (D81): a security whose signal window contains a pair of "
    "consecutive usable split-adjusted closes with an exact ratio of at least 10 or at most 1/10 "
    "that no accepted split explains is EXCLUDED at the signal stage (reason unknown, detail "
    "PRICE_DISCONTINUITY_UNVERIFIED) reading only data up to the decision session. D79 (b): the "
    "same test flags a holding month in which a LEG name has such a pair; the computed return is "
    "KEPT (the return itself is phase 2 and the WP12 comparison is WP12's). Every flagged case is "
    "listed under flagged_cases (D79 (c)); the fixed reading is momentum window B, pairs = "
    "consecutive usable closes, both closes inside the window, D42 uncertainty window and D45 "
    "cent band for the split explanation.",
)
#: The momentum validity detail code (P6, D31) names a missing monthly return in the signal window
#: as the REASON of an exclusion; as a key it counts exclusions, it holds no return.
_FILE_MODE: Final = 0o644
_ALLOWED_KEYS: Final = frozenset({"MISSING_RETURN_IN_WINDOW"})
_FORBIDDEN_KEY_PARTS: Final = (
    "return",
    "spread",
    "performance",
    "sharpe",
    "r_high",
    "r_low",
    "funded",
    "pnl",
    "alpha",
)


def _num(value: Fraction | None, limit: int | None) -> dict[str, Any] | None:
    return None if value is None else exact_number_json(value, max_fraction_chars=limit)


def _rebalance_json(rebalance: RebalanceOutcome) -> dict[str, Any]:
    return {
        "status": rebalance.status.value,
        "reason_code": None if rebalance.reason_code is None else rebalance.reason_code.value,
        "details": [d.value for d in rebalance.details],
    }


def _holding_json(holding: HoldingMonthEvents) -> dict[str, Any]:
    """The stale-mark and terminal-event counts of the holding month (D68, D55).

    The D79 (b) holding flag reads the holding month too and is published in the top-level
    ``flagged_cases`` block instead: every holding-month field is excluded from the
    prefix-versus-full comparison (runner design invariant I3), which filters this block and the
    ``*_holding_event`` detail columns.
    """
    return {
        "status": holding.status,
        "stale_mark_count": holding.stale_mark_count,
        "terminal_event_count": holding.terminal_event_count,
    }


def _pair_json(pair: DiscontinuityPairRecord) -> dict[str, Any]:
    """One D79 pair: sessions, exact ratio and verdicts (no price level)."""
    return {
        "prev_session": pair.prev_session.isoformat(),
        "session": pair.session.isoformat(),
        "ratio": exact_number_json(pair.ratio),
        "adjacent_sessions": pair.adjacent_sessions,
        "explained": pair.explained,
        "decisive": pair.decisive,
    }


def _holding_pair_json(pair: HoldingPairRecord) -> dict[str, Any]:
    """One D79 (b) holding pair: sessions and the exact ratio (no price level)."""
    return {
        "prev_session": pair.prev_session.isoformat(),
        "session": pair.session.isoformat(),
        "ratio": exact_number_json(pair.ratio),
        "adjacent_sessions": pair.adjacent_sessions,
    }


def _discontinuity_json(month: FactorMonth) -> dict[str, Any]:
    """The D79 (a) block of one factor-month (formation-time only; all pairs in detail rows)."""
    block = month.discontinuity
    exclusions = block.exclusions
    return {
        "window_first_session": block.window_first_session.isoformat(),
        "window_last_session": block.window_last_session.isoformat(),
        "exclusion_count": len(exclusions),
        "exclusion_ids": [record.security_id for record in exclusions],
        "exclusion_failed_tests": {
            record.security_id: list(record.failed_tests) for record in exclusions
        },
    }


def flagged_cases(result: Phase1Result) -> dict[str, Any]:
    """D79 (c): every flagged case of the run, listed for review (formation exclusions, holding).

    Sorted by (decision date, factor in the fixed momentum/lowvol order, id); the holding flags
    keep the ranking order of the flagged names. One entry per flagged name: a formation exclusion
    carries its first pair and pair count, a holding flag its first pair. ``holding_status``
    records the D79 (b) outcome of every factor-month (counted / unavailable_rebalance /
    holding_month_beyond_data), so an uncomputable holding month is never a silent absence.
    """
    formation: list[dict[str, Any]] = []
    holding: list[dict[str, Any]] = []
    holding_status: list[dict[str, Any]] = []
    for month in result.months:
        date_text = month.decision_date.isoformat()
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
            fm = month.factor_month(factor)
            for record in fm.discontinuity.names:
                first = record.first_unexplained
                if first is None:
                    continue
                formation.append(
                    {
                        "kind": "formation_exclusion",
                        "decision_date": date_text,
                        "factor": factor,
                        "id": record.security_id,
                        "code": EXCLUSION_CODE,
                        "first_pair": {
                            "prev_session": first.prev_session.isoformat(),
                            "session": first.session.isoformat(),
                            "ratio": exact_number_json(first.ratio),
                        },
                        "pair_count": len(record.unexplained_pairs),
                    }
                )
            holding_status.append(
                {
                    "decision_date": date_text,
                    "factor": factor,
                    "status": fm.holding_discontinuity.status,
                    "month_flag": fm.holding_discontinuity.month_flag,
                }
            )
            for flag in fm.holding_discontinuity.flags or ():
                pair = flag.pairs[0]
                holding.append(
                    {
                        "kind": "holding_flag",
                        "decision_date": date_text,
                        "factor": factor,
                        "id": flag.security_id,
                        "leg": flag.leg,
                        "code": HOLDING_FLAG_CODE,
                        "prev_session": pair.prev_session.isoformat(),
                        "session": pair.session.isoformat(),
                        "ratio": exact_number_json(pair.ratio),
                    }
                )
    return {
        "holding_flags": holding,
        "holding_status": holding_status,
        "formation_exclusions": formation,
        "counts": {
            "holding_flags": len(holding),
            "formation_exclusions": len(formation),
        },
    }


def _summary_json(summary: ExactSummary, limit: int | None) -> dict[str, Any]:
    return {
        "count": summary.count,
        "min": _num(summary.minimum, limit),
        "max": _num(summary.maximum, limit),
        "median": _num(summary.median, limit),
        "median_rule": summary.median_rule,
        "middle_values": [
            exact_number_json(v, max_fraction_chars=limit) for v in summary.middle_values
        ],
    }


def _lowvol_distribution_json(summary: ExactSummary, limit: int | None) -> dict[str, Any]:
    """The low-vol signal ``-vol`` distribution from the exact annualised variances (U-R7)."""
    out: dict[str, Any] = {
        "count": summary.count,
        "statistic": "signal = -vol = -sqrt(252 x variance); order statistics of the signal are "
        "the negated order statistics of the exact annualised variance",
        "annualised_variance_distribution": _summary_json(summary, limit),
    }
    if summary.count == 0 or summary.minimum is None or summary.maximum is None:
        out.update(signal_min=None, signal_max=None, signal_median=None)
        return out
    out["signal_min"] = _sqrt_number(summary.maximum, limit)
    out["signal_max"] = _sqrt_number(summary.minimum, limit)
    if summary.median_rule == "odd" and summary.median is not None:
        out["signal_median"] = _sqrt_number(summary.median, limit)
        out["median_rule"] = "odd count: the middle value (exact square given)"
    else:
        low, high = summary.middle_values
        out["signal_median_middle_values"] = [_sqrt_number(low, limit), _sqrt_number(high, limit)]
        mean = sqrt_mean_decimal_text(low, high)
        out["signal_median_decimal"] = mean if mean == "0" else f"-{mean}"
        out["median_rule"] = (
            "even count: the mean of the two middle ordered signals (the two exact squares are "
            "given; the mean of two square roots is irrational in general, so the median is a "
            "25-significant-digit decimal)"
        )
    return out


def _sqrt_number(square: Fraction, limit: int | None) -> dict[str, Any]:
    """``-sqrt(square)`` for the signal; long exact squares are published as length + SHA-256."""
    out = sqrt_json(square, negative=True)
    text = out.get("exact_square")
    if limit is not None and isinstance(text, str) and len(text) > limit:
        del out["exact_square"]
        out["exact_square_chars"] = len(text)
        out["exact_square_sha256"] = sha256_text(text)
    return out


def _precount_json(precount: FlatPeriodPrecount | None) -> dict[str, Any] | None:
    if precount is None:
        return None
    return {
        "status": precount.status,
        "execution_session": None
        if precount.execution_session is None
        else precount.execution_session.isoformat(),
        "period_end_session": None
        if precount.period_end_session is None
        else precount.period_end_session.isoformat(),
        "next_available_decision": None
        if precount.next_available_decision is None
        else precount.next_available_decision.isoformat(),
        "held_names": len(precount.held_names),
        "d74_u26_flat_exit_blocked": len(precount.flat_exit_blocked),
        "d74_u26_b_blocked_at_retry": len(precount.blocked_at_retry),
        "d74_u26_a_pending_at_next_decision": len(precount.pending_at_next_decision),
        "d74_u26_c_unfilled_override_retries": precount.unfilled_override_retries,
        "d74_u26_d_stale_until_end_of_sample": len(precount.stale_until_end_of_sample),
        "u23_dividend_events": precount.u23_dividends,
        "u23_split_events": precount.u23_splits,
        "u23_terminal_events": precount.u23_terminal_events,
    }


def _factor_json(month: FactorMonth, limit: int | None) -> dict[str, Any]:
    distribution = (
        _summary_json(month.distribution, limit)
        if month.factor == FACTOR_MOMENTUM
        else _lowvol_distribution_json(month.distribution, limit)
    )
    return {
        "eligible_count": month.eligible_count,
        "leg_size_floor_0_2_N": month.leg_size,
        "rebalance": _rebalance_json(month.formation.rebalance),
        "fraction_excluded": _num(month.fraction_excluded, limit),
        "signal_exclusions": {
            "count": month.signal_exclusions.count,
            "by_reason_code": dict(sorted(month.signal_exclusions.by_reason_code.items())),
            "by_detail": dict(sorted(month.signal_exclusions.by_detail.items())),
        },
        "holding_month_events": _holding_json(month.holding),
        "discontinuity": _discontinuity_json(month),
        "open_cases": {
            "u_r12_no_valid_formation_close": len(month.no_valid_formation_close),
            "flat_month_precounts": _precount_json(month.flat_period),
        },
        "signal_distribution": distribution,
    }


def _left_censored(month: MonthResult, export_first_date: date) -> dict[str, bool]:
    """Whether each window of this decision date starts before the export (left-censored data)."""
    return {
        "wp8_window_starts_before_export": month.universe.window_first_session < export_first_date,
        "momentum_window_starts_before_export": month_end_session(month.formation_month - 12)
        < export_first_date,
        "lowvol_window_starts_before_export": lowvol_window(month.decision_date).anchor_session
        < export_first_date,
    }


def month_json(
    month: MonthResult, *, export_first_date: date, max_fraction_chars: int | None = None
) -> dict[str, Any]:
    """The published aggregates of one decision date (counts, fractions, distributions)."""
    universe = month.universe
    outside: dict[str, int] = {}
    for _name, reason in universe.outside_universe:
        outside[reason.reason_code] = outside.get(reason.reason_code, 0) + 1
    limit = max_fraction_chars
    return {
        "decision_date": month.decision_date.isoformat(),
        "formation_month": month_label(month.formation_month),
        "holding_month": month_label(month.holding_month),
        "window_first_session": universe.window_first_session.isoformat(),
        "left_censored": _left_censored(month, export_first_date),
        "U": universe.universe_count,
        "base_exclusions": {
            "count": sum(universe.base_exclusions_by_reason.values()),
            "by_reason": dict(sorted(universe.base_exclusions_by_reason.items())),
            "no_quote_data_reasons": dict(sorted(outside.items())),
            "note": "outside U and NOT counted in fraction_excluded (D59 U9)",
        },
        "wp8_screens": {
            "post_screen_count": universe.eligible_count,
            "screen_failures": universe.excluded_count,
            "fraction_excluded_post_screen": _num(universe.fraction_excluded, limit),
            "primary_reason_breakdown": dict(sorted(universe.primary_reason_breakdown.items())),
            "incidence_by_reason": dict(sorted(universe.incidence_by_reason.items())),
        },
        "financial_flags": {
            "in_U": {k: len(v) for k, v in sorted(universe.financial_flags_in_universe.items())},
            "in_post_screen_N": {
                k: len(v) for k, v in sorted(universe.financial_flags_in_eligible.items())
            },
        },
        "security_type_basis_in_U": dict(sorted(universe.type_basis_in_universe.items())),
        "gate": {
            "universe_count": month.gate.universe_count,
            "pre_exclusions": len(month.gate.pre_exclusions),
            "calibration_spec_sha256": month.gate.calibration_spec_sha256,
        },
        FACTOR_MOMENTUM: _factor_json(month.momentum, limit),
        FACTOR_LOWVOL: _factor_json(month.lowvol, limit),
    }


def open_case_totals(result: Phase1Result) -> dict[str, Any]:
    """Totals over all months of every open case, per factor (design section 7)."""
    out: dict[str, Any] = {}
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        u_r12 = flat = held = blocked = retry = pending = until_end = 0
        dividends = splits = terminals = 0
        flat_with_held = flat_beyond = 0
        for month in result.months:
            fm = month.factor_month(factor)
            u_r12 += len(fm.no_valid_formation_close)
            pre = fm.flat_period
            if pre is None:
                continue
            flat += 1
            if pre.status != "counted":
                flat_beyond += 1
            if pre.held_names:
                flat_with_held += 1
            held += len(pre.held_names)
            blocked += len(pre.flat_exit_blocked)
            retry += len(pre.blocked_at_retry)
            pending += len(pre.pending_at_next_decision)
            until_end += len(pre.stale_until_end_of_sample)
            dividends += pre.u23_dividends
            splits += pre.u23_splits
            terminals += pre.u23_terminal_events
        out[factor] = {
            "u_r12_no_valid_formation_close": u_r12,
            "d74_u26": {
                "flat_months": flat,
                "flat_months_execution_beyond_data": flat_beyond,
                "flat_months_with_held_names": flat_with_held,
                "held_name_exposures": held,
                "flat_exit_blocked": blocked,
                "b_blocked_at_retry": retry,
                "a_pending_at_next_decision": pending,
                "c_unfilled_override_retries": 0,
                "d_stale_until_end_of_sample": until_end,
            },
            "u23": {
                "dividend_events_in_flat_periods": dividends,
                "split_events_in_flat_periods": splits,
                "terminal_events_in_flat_periods": terminals,
            },
        }
    return out


def _factor_summary(result: Phase1Result, factor: str) -> dict[str, Any]:
    months = [m.factor_month(factor) for m in result.months]
    dates = [m.decision_date.isoformat() for m in result.months]
    available = [d for d, fm in zip(dates, months, strict=True) if fm.rebalance_available]
    unavailable = [d for d, fm in zip(dates, months, strict=True) if not fm.rebalance_available]
    counts = [fm.eligible_count for fm in months]
    counts_available = [fm.eligible_count for fm in months if fm.rebalance_available]
    stale = [
        fm.holding.stale_mark_count for fm in months if fm.holding.stale_mark_count is not None
    ]
    terminal = [
        fm.holding.terminal_event_count
        for fm in months
        if fm.holding.terminal_event_count is not None
    ]
    beyond = [
        d
        for d, fm in zip(dates, months, strict=True)
        if fm.holding.status == "holding_month_beyond_data"
    ]
    return {
        "first_available_month": available[0] if available else None,
        "last_available_month": available[-1] if available else None,
        "n_available_months": len(available),
        "n_unavailable_months": len(unavailable),
        "unavailable_months": unavailable,
        "eligible_count_min": min(counts),
        "eligible_count_max": max(counts),
        "eligible_count_min_available": min(counts_available) if counts_available else None,
        "eligible_count_max_available": max(counts_available) if counts_available else None,
        "stale_mark_total": sum(stale),
        "terminal_event_total": sum(terminal),
        "months_with_holding_month_beyond_data": beyond,
    }


def build_report(
    result: Phase1Result,
    header: Mapping[str, Any],
    *,
    max_fraction_chars: int | None = None,
) -> dict[str, Any]:
    """The full report document: header, months, summary (deterministic, sorted at dump time)."""
    months = [
        month_json(
            m, export_first_date=result.export_first_date, max_fraction_chars=max_fraction_chars
        )
        for m in result.months
    ]
    first, last = result.months[0], result.months[-1]
    totals = open_case_totals(result)
    full_header = {
        **header,
        "calibration_spec_sha256": result.spec_sha256,
        "max_gap_sessions": result.max_gap_sessions,
        "export_first_date": result.export_first_date.isoformat(),
        "export_last_date": result.export_last_date.isoformat(),
        "decision_dates": {
            "first": first.decision_date.isoformat(),
            "last": last.decision_date.isoformat(),
            "count": len(result.months),
        },
        "stages": list(result.stages),
        "discontinuity_readings": {
            "momentum_window": result.readings.momentum_window.value,
            "pairs": result.readings.pairs.value,
            "pair_window_membership": result.readings.edge.value,
            "split_date": result.readings.split_date.value,
            "split_band": result.readings.split_band.value,
            "ratio": exact_number_json(RATIO_FACTOR),
        },
        "open_cases": totals,
    }
    cases = flagged_cases(result)
    return {
        "schema": REPORT_SCHEMA,
        "scope": SCOPE,
        "header": full_header,
        "limitations": list(LIMITATIONS),
        "flagged_cases": cases,
        "months": months,
        "summary": {
            "n_months": len(months),
            "first_month": {
                "decision_date": first.decision_date.isoformat(),
                "U": first.universe.universe_count,
                "post_screen_N": first.universe.eligible_count,
            },
            "last_month": {
                "decision_date": last.decision_date.isoformat(),
                "U": last.universe.universe_count,
                "post_screen_N": last.universe.eligible_count,
            },
            "post_screen_N_min": min(m.universe.eligible_count for m in result.months),
            "post_screen_N_max": max(m.universe.eligible_count for m in result.months),
            FACTOR_MOMENTUM: _factor_summary(result, FACTOR_MOMENTUM),
            FACTOR_LOWVOL: _factor_summary(result, FACTOR_LOWVOL),
            "open_cases": totals,
        },
    }


def canonical_json(report: Mapping[str, Any]) -> str:
    """The exact text that is written and hashed (sorted keys, indent 1, trailing newline)."""
    return json.dumps(report, sort_keys=True, indent=1, ensure_ascii=True) + "\n"


def sha256_bytes(data: bytes) -> str:
    """SHA-256 (hex) of ``data``."""
    return hashlib.sha256(data).hexdigest()


def no_performance_keys(document: Any, path: str = "") -> list[str]:
    """Paths of every mapping key that looks like a return, spread or performance field.

    The scan is on KEYS only (never on prose). It returns an empty list for a clean report; the
    tests assert exactly that for every run (phase 1 produces no return output).
    """
    found: list[str] = []
    if isinstance(document, Mapping):
        for key, value in document.items():
            here = f"{path}.{key}" if path else str(key)
            lowered = str(key).lower()
            if str(key) not in _ALLOWED_KEYS and any(
                part in lowered for part in _FORBIDDEN_KEY_PARTS
            ):
                found.append(here)
            found.extend(no_performance_keys(value, here))
    elif isinstance(document, list):
        for position, value in enumerate(document):
            found.extend(no_performance_keys(value, f"{path}[{position}]"))
    return found


def _md_number(value: dict[str, Any] | None) -> str:
    if value is None:
        return "n/a"
    return str(value["decimal"])


def render_markdown(report: Mapping[str, Any]) -> str:
    """Human-readable form of the report (same content, no extra numbers)."""
    header = report["header"]
    lines = [
        "# Runner phase 1: counts and signal distributions",
        "",
        str(report["scope"]),
        "",
        "## Header",
        "",
    ]
    for key in sorted(header):
        value = header[key]
        text = json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value)
        lines.append(f"- {key}: `{text}`")
    lines += ["", "## Limitations", ""]
    lines += [f"- {text}" for text in report["limitations"]]
    lines += [
        "",
        "## Months",
        "",
        "`U` base universe, `N` per-factor eligible count, `frac` = `fraction_excluded` = "
        "(U - N)/U (decimal), `k` = floor(0.2 N), `avail` = rebalance available, `stale`/`term` = "
        "stale-mark and terminal counts of the following holding month (`n/a` = holding month not "
        "complete in the data), `post-screen` = U minus the WP8 screen failures.",
        "",
        "| decision date | U | post-screen | wp8 frac | mom N | mom frac | mom k | mom avail | "
        "mom stale/term | lowvol N | lowvol frac | lowvol k | lowvol avail | lowvol stale/term |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for m in report["months"]:
        cells = [
            m["decision_date"],
            str(m["U"]),
            str(m["wp8_screens"]["post_screen_count"]),
            _md_number(m["wp8_screens"]["fraction_excluded_post_screen"]),
        ]
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
            f = m[factor]
            events = f["holding_month_events"]
            stale = "n/a" if events["stale_mark_count"] is None else str(events["stale_mark_count"])
            term = (
                "n/a"
                if events["terminal_event_count"] is None
                else str(events["terminal_event_count"])
            )
            cells += [
                str(f["eligible_count"]),
                _md_number(f["fraction_excluded"]),
                str(f["leg_size_floor_0_2_N"]),
                f["rebalance"]["status"],
                f"{stale}/{term}",
            ]
        lines.append("| " + " | ".join(cells) + " |")
    summary = report["summary"]
    lines += ["", "## Summary", ""]
    for key in (FACTOR_MOMENTUM, FACTOR_LOWVOL, "open_cases"):
        lines.append(f"- {key}: `{json.dumps(summary[key], sort_keys=True)}`")
    cases = report["flagged_cases"]
    lines += [
        "",
        "## Flagged cases (D79 (c), D81)",
        "",
        f"- holding flags: {cases['counts']['holding_flags']}",
        f"- formation exclusions (`{EXCLUSION_CODE}`): {cases['counts']['formation_exclusions']}",
        "",
        "| kind | decision date | factor | id | leg | code | first pair | pairs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for case in cases["formation_exclusions"]:
        pair = case["first_pair"]
        lines.append(
            f"| formation_exclusion | {case['decision_date']} | {case['factor']} | {case['id']} | "
            f"| {case['code']} | {pair['prev_session']} -> {pair['session']} ratio "
            f"{pair['ratio']['decimal']} | {case['pair_count']} |"
        )
    for case in cases["holding_flags"]:
        lines.append(
            f"| holding_flag | {case['decision_date']} | {case['factor']} | {case['id']} | "
            f"{case['leg']} | {case['code']} | {case['prev_session']} -> {case['session']} ratio "
            f"{case['ratio']['decimal']} | 1 |"
        )
    return "\n".join(lines) + "\n"


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temporary file in the same directory and a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(handle, _FILE_MODE)  # mkstemp creates 0600; a published report is world-readable
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


# --- detail rows (gitignored parquet) -------------------------------------------------------------
def _position_maps(
    rebalance: RebalanceOutcome,
) -> dict[str, tuple[int, str]]:
    return {r.id: (r.position, r.leg.value) for r in rebalance.ranking}


def _momentum_columns(
    formation: MomentumFormation, holding: HoldingMonthEvents
) -> dict[str, dict[str, Any]]:
    positions = _position_maps(formation.rebalance)
    events = _event_map(holding)
    out: dict[str, dict[str, Any]] = {}
    for result in formation.signals:
        out[result.security_id] = _momentum_row(result, positions, events)
    return out


def _event_map(holding: HoldingMonthEvents) -> dict[str, str]:
    events = dict.fromkeys(holding.stale_mark_ids or (), "stale_mark")
    events.update(dict.fromkeys(holding.terminal_event_ids or (), "terminal_event"))
    return events


def _momentum_row(
    result: SignalResult[Fraction],
    positions: Mapping[str, tuple[int, str]],
    events: Mapping[str, str],
) -> dict[str, Any]:
    name = result.security_id
    position = positions.get(name)
    return {
        "momentum_status": result.status.value,
        "momentum_reason_code": None if result.reason is None else result.reason.value,
        "momentum_detail": None if result.detail is None else result.detail.value,
        "momentum_signal": None if result.signal is None else fraction_text(result.signal),
        "momentum_position": None if position is None else position[0],
        "momentum_leg": None if position is None else position[1],
        "momentum_holding_event": events.get(name),
    }


def _lowvol_row(
    result: LowVolResult,
    positions: Mapping[str, tuple[int, str]],
    events: Mapping[str, str],
) -> dict[str, Any]:
    name = result.security_id
    position = positions.get(name)
    variance = result.variance_annualised
    return {
        "lowvol_status": result.status.value,
        "lowvol_reason_code": None if result.reason_code is None else result.reason_code.value,
        "lowvol_details": ",".join(d.value for d in result.details),
        "lowvol_n_valid": result.valid_observation_count,
        "lowvol_longest_gap": result.longest_gap_sessions,
        "lowvol_annualised_variance_decimal": None
        if variance is None
        else decimal_text(variance)[0],
        "lowvol_vol_decimal": None if variance is None else sqrt_decimal_text(variance),
        "lowvol_variance_sha256": None
        if variance is None
        else sha256_text(fraction_text(variance)),
        "lowvol_position": None if position is None else position[0],
        "lowvol_leg": None if position is None else position[1],
        "lowvol_holding_event": events.get(name),
    }


def detail_rows(result: Phase1Result) -> list[dict[str, Any]]:
    """One row per (decision date, member of U), sorted by (date, id); deterministic content."""
    rows: list[dict[str, Any]] = []
    for month in result.months:
        momentum_formation = month.momentum.formation
        lowvol_formation = month.lowvol.formation
        if not isinstance(momentum_formation, MomentumFormation) or not isinstance(
            lowvol_formation, LowVolFormation
        ):
            raise TypeError("a month holds a momentum and a low-volatility formation")
        momentum = _momentum_columns(momentum_formation, month.momentum.holding)
        lv_positions = _position_maps(lowvol_formation.rebalance)
        lv_events = _event_map(month.lowvol.holding)
        lowvol = {
            r.security_id: _lowvol_row(r, lv_positions, lv_events) for r in lowvol_formation.results
        }
        discontinuity: dict[str, dict[str, Any]] = {}
        for factor, column in (
            (FACTOR_MOMENTUM, "momentum"),
            (FACTOR_LOWVOL, "lowvol"),
        ):
            fm = month.factor_month(factor)
            flagged = {flag.security_id for flag in fm.holding_discontinuity.flags or ()}
            for item in fm.discontinuity.names:
                columns = discontinuity.setdefault(item.security_id, {})
                columns[f"{column}_discontinuity_failed_tests"] = ",".join(item.failed_tests)
                columns[f"{column}_discontinuity_excluded"] = item.flagged
                columns[f"{column}_price_discontinuity_holding_event"] = (
                    HOLDING_FLAG_CODE if item.security_id in flagged else None
                )
        records = {r.security_id: r for r in month.universe.records if r.in_universe}
        for name in sorted(records):
            record = records[name]
            row: dict[str, Any] = {
                "decision_date": month.decision_date,
                "security_id": name,
                "wp8_eligible": record.eligible,
                "wp8_primary_reason": record.primary_reason,
                "wp8_failing_reasons": ",".join(record.failing_reasons),
                "financial_class": record.financial_class,
            }
            row.update(momentum.get(name, _empty_momentum()))
            row.update(lowvol.get(name, _empty_lowvol()))
            row.update(discontinuity.get(name, _empty_discontinuity()))
            rows.append(row)
    return rows


#: Explicit schema of the detail table: a column that is null in the first rows must still be typed
#: (polars infers a schema from the first rows only).
DETAIL_SCHEMA: Final[dict[str, pl.DataType | type[pl.DataType]]] = {
    "decision_date": pl.Date,
    "security_id": pl.Utf8,
    "wp8_eligible": pl.Boolean,
    "wp8_primary_reason": pl.Utf8,
    "wp8_failing_reasons": pl.Utf8,
    "financial_class": pl.Utf8,
    "momentum_status": pl.Utf8,
    "momentum_reason_code": pl.Utf8,
    "momentum_detail": pl.Utf8,
    "momentum_signal": pl.Utf8,
    "momentum_position": pl.Int64,
    "momentum_leg": pl.Utf8,
    "momentum_holding_event": pl.Utf8,
    "lowvol_status": pl.Utf8,
    "lowvol_reason_code": pl.Utf8,
    "lowvol_details": pl.Utf8,
    "lowvol_n_valid": pl.Int64,
    "lowvol_longest_gap": pl.Int64,
    "lowvol_annualised_variance_decimal": pl.Utf8,
    "lowvol_vol_decimal": pl.Utf8,
    "lowvol_variance_sha256": pl.Utf8,
    "lowvol_position": pl.Int64,
    "lowvol_leg": pl.Utf8,
    "lowvol_holding_event": pl.Utf8,
    "momentum_discontinuity_failed_tests": pl.Utf8,
    "momentum_discontinuity_excluded": pl.Boolean,
    "momentum_holding_discontinuity": pl.Utf8,
    "lowvol_discontinuity_failed_tests": pl.Utf8,
    "lowvol_discontinuity_excluded": pl.Boolean,
    "lowvol_holding_discontinuity": pl.Utf8,
}


def detail_frame(result: Phase1Result) -> pl.DataFrame:
    """The detail rows as a typed frame (explicit schema), sorted by ``(decision_date, id)``."""
    return pl.DataFrame(detail_rows(result), schema=DETAIL_SCHEMA).sort(
        ["decision_date", "security_id"]
    )


def _empty_momentum() -> dict[str, Any]:
    return {
        "momentum_status": "screened",
        "momentum_reason_code": None,
        "momentum_detail": None,
        "momentum_signal": None,
        "momentum_position": None,
        "momentum_leg": None,
        "momentum_holding_event": None,
    }


def _empty_discontinuity() -> dict[str, Any]:
    return {
        "momentum_discontinuity_failed_tests": "",
        "momentum_discontinuity_excluded": False,
        "momentum_price_discontinuity_holding_event": None,
        "lowvol_discontinuity_failed_tests": "",
        "lowvol_discontinuity_excluded": False,
        "lowvol_price_discontinuity_holding_event": None,
    }


def _empty_lowvol() -> dict[str, Any]:
    return {
        "lowvol_status": "screened",
        "lowvol_reason_code": None,
        "lowvol_details": "",
        "lowvol_n_valid": None,
        "lowvol_longest_gap": None,
        "lowvol_annualised_variance_decimal": None,
        "lowvol_vol_decimal": None,
        "lowvol_variance_sha256": None,
        "lowvol_position": None,
        "lowvol_leg": None,
        "lowvol_holding_event": None,
    }


def result_digest(report: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a report (the identity of a run's published content)."""
    return sha256_bytes(canonical_json(report).encode("utf-8"))
