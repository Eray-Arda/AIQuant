"""The WP12 reconciliation packet: the real-data driver, the report and its CLI ([G p.12]).

``python -m aiquant.recon.packet`` (``make recon-packet``) reads the COMMITTED runner reports

* ``reports/runner/performance.json`` (phase 2a, the ACADEMIC gross close-to-close path) and
* ``reports/runner/account_performance.json`` (phase 2b, the ACCOUNT path),

plus the FROZEN calibration spec (D66: refused otherwise) and the WP11 accounting-factor report
for the definition table's diagnostic rows, and writes ``reports/wp12/packet.json`` and ``.md``
(committed aggregates). No new return is computed: every number is a plain statistic (mean, sample
(n-1) standard deviation, correlation, plain-OLS beta/alpha, an arithmetic cumulative sum, a
Jaccard overlap) of numbers the reports already published, or a frozen bootstrap output.

The packet is organised as labelled panels so that no number is ambiguous:

* ``panels[factor][convention]`` — both [G p.9] conventions, always labelled separately (FR12);
* ``net_panel`` — the [G p.12] NET side ("show net results in a separate panel"): the phase-2b
  equity ACCOUNT path mirrored row by row, per-segment [G p.20] facts and the arithmetic facts of
  the continuous ledger only. No account-level Sharpe, drawdown or turnover is combined (U21
  withheld, D73); every cost scenario and every D55 recovery variant is published side by side and
  no headline selects one (D55/D76); a report whose runs are all unavailable is refused, never
  filled (D74/D77);
* ``u_r8_terminal_exposure`` — the three D55 recovery scenarios side by side, no headline;
* ``comparison`` — the [G p.12] candidate-versus-benchmark block (scatter, rolling correlation,
  ratios, regression with its bootstrap CI, cumulative spread difference, constituent overlap, the
  ten largest disagreement months) and its refusals. The block is PRESENCE-CONDITIONAL: a factor
  whose frozen benchmark snapshot is loaded from the gitignored ``data/raw`` computes every member
  per D55 recovery track and labelled convention through :mod:`aiquant.recon.compare`; an absent
  snapshot refuses with ``BENCHMARK_SERIES_UNAVAILABLE`` and the searched path, a present-but-
  unreadable one refuses with ``BENCHMARK_READ_FAILED`` and the error (never misreported as
  absence), and nothing is ever fabricated;
* ``review_months`` — the result-driven outliers attributed in the fixed order of
  :mod:`aiquant.recon.attribution` (a DECLARED diagnostic decomposition, never presented as a
  benchmark disagreement).

Determinism: no wall-clock time, no float, no unseeded randomness; two runs on the same inputs give
byte-identical files and the CLI prints their SHA-256. Nothing here is an alpha claim.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.engine.scenario import FLAT_SEGMENT_TAG
from aiquant.equity.calibration import DEFAULT_SPEC_PATH, load_frozen_calibration_spec
from aiquant.recon import compare
from aiquant.recon.attribution import (
    ATTRIBUTION_ORDER,
    MonthEvidence,
    attribute_months,
    rank_review_months,
    small_universe_diagnostic,
)
from aiquant.recon.benchmarks import (
    BENCHMARK_INPUT_ABSENT,
    BENCHMARK_READ_FAILED,
    BENCHMARK_SPECS,
    BenchmarkLoad,
    BenchmarkSeries,
    load_benchmark,
)
from aiquant.runs.numbers import exact_number_json, fraction_text, sqrt_json
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic

__all__ = [
    "BENCHMARK_INPUT_ABSENT",
    "BENCHMARK_READ_FAILED",
    "BENCHMARK_SERIES_UNAVAILABLE",
    "MAX_FRACTION_CHARS",
    "SCHEMA",
    "build_packet",
    "canonical_json",
    "main",
    "render_markdown",
    "write_packet_outputs",
]

SCHEMA: Final = "wp12_reconciliation_packet_v1"

SCOPE: Final = (
    "the equity reconciliation packet (Gate A3, [G p.12]): the definition table, the two labelled "
    "[G p.9] portfolio conventions, the separate net panel of the phase-2b equity account path "
    "(per segment, no combination), the common-date alignment with every skipped month recorded, "
    "the U-R8 side-by-side D55 recovery scenarios, the fixed-order attribution of the largest "
    "result-driven outliers, and the preregistered triage alerts. This is a reconciliation report, "
    "not a claim of equity alpha [G p.12]."
)

#: Fractions longer than this are published as ``fraction_chars`` + ``fraction_sha256``.
MAX_FRACTION_CHARS: Final = 200

#: The refusal of the [G p.12] comparison when the published benchmark series is not available.
BENCHMARK_SERIES_UNAVAILABLE: Final = "BENCHMARK_SERIES_UNAVAILABLE"
ACCOUNT_PATH_UNAVAILABLE: Final = "ACCOUNT_PATH_UNAVAILABLE"
CONSTITUENT_SERIES_UNAVAILABLE: Final = "CONSTITUENT_SERIES_UNAVAILABLE"
#: The bootstrap refuses when the overlap is shorter than its block or every draw degenerates.
BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS: Final = (
    "BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS"
)

#: The paths WP5 writes the frozen public benchmarks to (gitignored; absent in a fresh worktree).
BENCHMARK_PATHS: Final[Mapping[str, str]] = {
    factor: spec.root for factor, spec in sorted(BENCHMARK_SPECS.items())
}

#: The members of the [G p.12] comparison, in the fixed order of the design document (section 6).
COMPARISON_MEMBERS: Final[tuple[str, ...]] = (
    "scatter",
    "rolling_correlation",
    "mean_and_volatility_ratios",
    "regression_beta_alpha_with_uncertainty",
    "cumulative_spread_difference",
    "top10_disagreement_months",
)

#: The static limitations; the net-panel entry between :data:`LIMITATIONS_HEAD` and
#: :data:`LIMITATIONS_TAIL` is built from the committed account report by
#: :func:`_net_panel_limitation`, so it describes the actual run statuses and can never go stale.
LIMITATIONS_HEAD: Final[tuple[str, ...]] = (
    "This is the reconciliation report [G p.12], not a claim of equity alpha ([G p.12]: the "
    "deliverable is a reconciliation report). No headline is selected among the three D55 recovery "
    "scenarios (D117 (b), D55, D76).",
    "A month where either series is undefined is SKIPPED and recorded, never filled; flat and "
    "unlabelled months are reported separately and enter no metric (D117 (a), U21, D69/U19). "
    "Missing is never zero and always carries a reason code ([G p.7]).",
    "Triage alerts (correlation below 0.7, volatility ratio outside 0.5-2.0) are preregistered "
    "INVESTIGATION TRIGGERS, never acceptance thresholds ([G p.12]); equality at a bound is not "
    "flagged (FR10 read literally, D118 (5)).",
    "The candidate side of every published panel is our own reconstruction. Its numbers are read "
    "from the committed phase-2a report, which publishes a 15-significant-digit decimal and a "
    "digest for every fraction longer than 200 characters: the derived statistics inherit exactly "
    "that rounding. The exact fractions live in the gitignored detail parquet "
    "(data/reports/runner/performance_detail.parquet), which is not available in this worktree.",
)
LIMITATIONS_TAIL: Final[tuple[str, ...]] = (
    "The accounting factors (value, profitability, investment) appear in the definition table as "
    "diagnostic rows only: they carry the label 'fundamental-panel evidence LIMITED' (E1), they "
    "are excluded from any PIT claim, and Value is UNRESOLVED (E3) with the WP11 refusal wording. "
    "No return is computed for them anywhere in this packet.",
    "The published benchmark series (the French momentum factor and the JKP low-risk theme; "
    "specs/wp12_design.md section 9.1) are acquired by WP5 into the gitignored data/raw/. When a "
    "snapshot is absent, every member of the [G p.12] comparison is refused with its reason and "
    "the searched path; when it is present but unreadable, the refusal is BENCHMARK_READ_FAILED "
    "carrying the error (never reported as absence); when it is loaded, every computable member "
    "is computed from the frozen snapshot recorded in comparison.benchmark_inputs. A fabricated "
    "benchmark series is forbidden and a missing month is never zero.",
)


# --------------------------------------------------------------------------------------------------
# input mapping
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FactorMonth:
    """One published factor-month of the phase-2a report, with the phase-2b account row joined."""

    factor: str
    decision_date: str
    month: str
    status: str
    reason_code: str | None
    details: tuple[str, ...]
    holding_month_status: str
    spread: Fraction | None
    funded: Fraction | None
    terminal_event_count: int
    terminal_event_ids: tuple[str, ...]
    stale_mark_count: int
    stale_mark_ids: tuple[str, ...]
    holding_flag: str | None
    recovery: Mapping[str, Fraction]


def _fraction_of(node: Any) -> Fraction | None:
    """The exact fraction of a published number.

    The committed reports publish ``{fraction, decimal, decimal_is_exact}`` when the fraction is at
    most 200 characters and ``{decimal, decimal_is_exact, fraction_chars, fraction_sha256}`` when it
    is longer. The second form is not invertible, so the published decimal text is the value — an
    exact rational read from its own text, never a float. A few fields (the D55 recovery fractions)
    are published as a plain text such as ``"1.0"``; ``Fraction`` reads that exactly too.
    """
    if node is None:
        return None
    if isinstance(node, Mapping):
        text = node.get("fraction")
        if text is None:
            text = node.get("decimal")
        if text is None:
            raise ValueError("a published number carries neither a fraction nor a decimal")
        return Fraction(str(text))
    if isinstance(node, (str, int)):
        return Fraction(str(node))
    raise TypeError(f"a published number must be a mapping or a literal, got {type(node).__name__}")


def _recovery_map(record: Mapping[str, Any]) -> Mapping[str, Fraction]:
    """The D55 recovery tracks of one month, keyed by the recovery fraction's exact text."""
    out: dict[str, Fraction] = {}
    for case in record.get("recovery_cases") or ():
        fraction = _fraction_of(case.get("recovery_fraction"))
        spread = _fraction_of(case.get("economic_factor_spread"))
        if fraction is not None and spread is not None:
            out[fraction_text(fraction)] = spread
    return out


def factor_months(performance: Mapping[str, Any]) -> tuple[FactorMonth, ...]:
    """Every factor-month of the phase-2a report, in report order (deterministic)."""
    out: list[FactorMonth] = []
    for record in performance["months"]:
        recovery = _recovery_map(record)
        holding_flag = record.get("holding_flag") or {}
        out.append(
            FactorMonth(
                factor=str(record["factor"]),
                decision_date=str(record["decision_date"]),
                month=str(record["holding_month"]),
                status=str(record["status"]),
                reason_code=record.get("reason_code"),
                details=tuple(record.get("details") or ()),
                holding_month_status=str(record["holding_month_status"]),
                spread=_fraction_of(record.get("economic_factor_spread")),
                funded=_fraction_of(record.get("funded_research_portfolio")),
                terminal_event_count=int(record.get("terminal_event_count") or 0),
                terminal_event_ids=tuple(record.get("terminal_event_ids") or ()),
                stale_mark_count=int(record.get("stale_mark_count") or 0),
                stale_mark_ids=tuple(record.get("stale_mark_ids") or ()),
                holding_flag=holding_flag.get("month_flag"),
                recovery=recovery,
            )
        )
    return tuple(out)


@dataclass(frozen=True)
class TrackPoint:
    """One month of one D55 recovery track of the candidate series (U-R8).

    The phase-2a report publishes the cumulative series PER recovery fraction (D78 U-R8). A month
    with an unresolved terminal exposure has NO headline value, so the candidate series is the
    three tracks side by side and never a single headline series (D117 (b), D55, D76).
    """

    factor: str
    track: str
    decision_date: str
    month: str
    status: str
    spread: Fraction | None
    funded: Fraction | None

    @property
    def defined(self) -> bool:
        """Whether this track publishes a monthly factor return for the month."""
        return self.spread is not None


def track_points(performance: Mapping[str, Any]) -> tuple[TrackPoint, ...]:
    """Every published recovery-track month, in report order (factor, track, decision date)."""
    holding = {
        (str(record["factor"]), str(record["decision_date"])): str(record["holding_month"])
        for record in performance["months"]
    }
    out: list[TrackPoint] = []
    for factor in sorted(performance["cumulative"]):
        for track in performance["cumulative"][factor]:
            rho = fraction_text(Fraction(str(track["recovery_fraction"])))
            for point in track["points"]:
                decision_date = str(point["decision_date"])
                out.append(
                    TrackPoint(
                        factor=factor,
                        track=rho,
                        decision_date=decision_date,
                        month=holding.get((factor, decision_date), decision_date),
                        status=str(point["status"]),
                        spread=_fraction_of(point.get("monthly_spread")),
                        funded=_fraction_of(point.get("monthly_funded")),
                    )
                )
    return tuple(out)


def _track_order(points: Sequence[TrackPoint]) -> tuple[str, ...]:
    """The recovery tracks of one factor, highest first (``1``, ``7/10``, ``0``)."""
    return tuple(sorted({point.track for point in points}, key=Fraction, reverse=True))


def _account_index(account: Mapping[str, Any]) -> Mapping[tuple[str, str, str], Mapping[str, Any]]:
    """The phase-2b month rows keyed by ``(factor, portfolio_label, decision_date)``."""
    index: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    for record in account["months"]:
        key = (str(record["factor"]), str(record["portfolio_label"]), str(record["decision_date"]))
        index[key] = record
    return index


def _account_raises(account: Mapping[str, Any]) -> Mapping[tuple[str, str], tuple[str, ...]]:
    """The recorded engine-raise codes per ``(factor, portfolio_label)`` (D74/D77)."""
    out: dict[tuple[str, str], list[str]] = {}
    for record in account["accounts"]:
        key = (str(record["factor"]), str(record["portfolio_label"]))
        codes = out.setdefault(key, [])
        for raised in record.get("engine_raises") or ():
            code = str(raised.get("code"))
            if code not in codes:
                codes.append(code)
    return {key: tuple(sorted(codes)) for key, codes in out.items()}


def _account_rows(
    account: Mapping[str, Any],
) -> Mapping[tuple[str, str], tuple[Mapping[str, Any], ...]]:
    """The phase-2b account rows per ``(factor, portfolio_label)``, in the report's own order.

    One row per factor, portfolio label, D49 cost scenario (1x/2x/3x) and D55 recovery variant
    (1, 7/10, 0); the rows carry the run's own ``status`` and the recorded raises (D74/D77).
    """
    out: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in account.get("accounts") or ():
        out.setdefault((str(row["factor"]), str(row["portfolio_label"])), []).append(row)
    return {key: tuple(rows) for key, rows in out.items()}


def _account_run_status(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """The account path's own run status for one ``(factor, portfolio_label)``.

    Read from the published account rows, never assumed: ``complete`` when every published row is
    complete, ``unavailable`` when every row is unavailable, ``mixed`` when the report publishes
    both, and ``None`` when the report carries no row for the pair (itself evidence).
    """
    if not rows:
        return None
    statuses = {str(row.get("status")) for row in rows}
    if statuses == {"complete"}:
        return "complete"
    if statuses == {"unavailable"}:
        return "unavailable"
    return "mixed"


def _account_status_index(account: Mapping[str, Any]) -> Mapping[tuple[str, str], str]:
    """The run status of the account path per ``(factor, portfolio_label)`` (D74/D77, D131).

    This is the availability the packet joins: a factor-month's account path is available only if
    the account rows that publish it are complete. The report's own month rows stay the source of
    the per-month plan facts (segment tag, execution session, details).
    """
    out: dict[tuple[str, str], str] = {}
    for key, rows in _account_rows(account).items():
        status = _account_run_status(rows)
        if status is not None:
            out[key] = status
    return out


def _account_label(convention: str) -> str:
    return convention


# --------------------------------------------------------------------------------------------------
# panels
# --------------------------------------------------------------------------------------------------
def _value_of(point: TrackPoint, convention: str) -> Fraction | None:
    return point.spread if convention == compare.CONVENTION_ECONOMIC_FACTOR_SPREAD else point.funded


def _ordered_months(
    points: Sequence[TrackPoint], convention: str
) -> tuple[tuple[str, Fraction | None], ...]:
    """The convention's series in calendar order: ``(month, value or None)``.

    A month with no value keeps its place with ``None``: missing is preserved and never filled
    (FR1, FR2). The report is already in decision-date order, which is calendar order.
    """
    return tuple((point.month, _value_of(point, convention)) for point in points)


def _num(value: Fraction | None) -> dict[str, Any] | None:
    return (
        None if value is None else exact_number_json(value, max_fraction_chars=MAX_FRACTION_CHARS)
    )


def _as_metric(value: compare.Metric) -> dict[str, Any]:
    if isinstance(value, compare.Refusal):
        return {"status": "not_computable", "code": value.code, "derivation": value.derivation}
    return exact_number_json(value, max_fraction_chars=MAX_FRACTION_CHARS)


def _as_root(value: compare.SignedSquare | compare.Refusal) -> dict[str, Any]:
    if isinstance(value, compare.Refusal):
        return {"status": "not_computable", "code": value.code, "derivation": value.derivation}
    return sqrt_json(value.square, negative=value.negative)


def _refusal(code: str, derivation: str) -> dict[str, Any]:
    return {"status": "not_computable", "code": code, "derivation": derivation}


def _track_panel(points: Sequence[TrackPoint], convention: str, track: str) -> dict[str, Any]:
    """One D55 recovery track of one labelled convention: its own audit statistics ([G p.12])."""
    series = _ordered_months(points, convention)
    defined = [(month, value) for month, value in series if value is not None]
    values = [value for _month, value in defined]
    variance = compare.sample_variance(values)
    cumulative = compare.running_sum(values)
    return {
        "track": track,
        "role": "candidate",
        "months_calendar": len(series),
        "months_defined": len(values),
        "months_undefined": len(series) - len(values),
        "defined_months": [month for month, _value in defined],
        "undefined_months": [month for month, value in series if value is None],
        "mean": _as_metric(compare.mean(values)),
        "sample_variance": _as_metric(variance),
        "sample_sd": _sd_of(variance),
        "cumulative_arithmetic_sum": _num(cumulative[-1] if cumulative else None),
        "cumulative_arithmetic_series": [
            {"month": month, "cumulative": _num(value)}
            for (month, _value), value in zip(defined, cumulative, strict=True)
        ],
        "return_to_volatility_ratio": _return_to_volatility(values, variance),
    }


def _panel(points: Sequence[TrackPoint], convention: str) -> dict[str, Any]:
    """One labelled convention panel: every D55 recovery track side by side ([G p.9], [G p.12]).

    The panel is one-sided by construction: the candidate is our reconstruction and the benchmark
    side of the [G p.12] comparison is refused in ``comparison``. Nothing here is presented as a
    candidate-versus-benchmark statistic.

    There is NO headline: a month with an unresolved terminal exposure has no single value (D117
    (b), D55, D76), so the panel publishes the three tracks of the same convention and the largest
    gap between them, and it never selects one. The tracks coincide exactly on every month without
    an unresolved terminal exposure, which is what ``months_with_track_gap`` counts.
    """
    order = _track_order(points)
    tracks: dict[str, Any] = {}
    per_month: dict[str, dict[str, Fraction | None]] = {}
    for track in order:
        selected = [point for point in points if point.track == track]
        tracks[track] = _track_panel(selected, convention, track)
        for point in selected:
            per_month.setdefault(point.month, {})[track] = _value_of(point, convention)
    spread_month = Fraction(0)
    n_gap_months = 0
    for values in per_month.values():
        present = [value for value in values.values() if value is not None]
        if len(present) < 2:
            continue
        gap = max(present) - min(present)
        if gap != 0:
            n_gap_months += 1
            spread_month = max(spread_month, abs(gap))
    return {
        "label": convention,
        "gross_exposure": compare.CONVENTION_GROSS_EXPOSURE[convention],
        "definition": compare.CONVENTION_DEFINITIONS[convention],
        "no_headline_selected": True,
        "headline_rule": "no single value exists for a month with an unresolved terminal exposure; "
        "the tracks are published side by side and none is selected (D117 (b), D55, D76)",
        "tracks": tracks,
        "months_with_track_gap": n_gap_months,
        "largest_absolute_track_gap": _num(spread_month),
        "track_gap_derivation": "the largest |max track value - min track value| over the months "
        "where more than one track is defined; zero on a month without an unresolved terminal "
        "exposure (the tracks coincide there)",
    }


def _sd_of(variance: compare.Metric) -> dict[str, Any]:
    if isinstance(variance, compare.Refusal):
        return _refusal(variance.code, variance.derivation)
    return sqrt_json(variance)


def _return_to_volatility(values: Sequence[Fraction], variance: compare.Metric) -> dict[str, Any]:
    """``mean/sd`` as an exact square, or the refusal of the sd it needs.

    [G p.9] requires the FUNDED_RESEARCH_PORTFOLIO denominator to stay consistent across Sharpe,
    drawdown and turnover reports; the packet publishes the ratio of each convention against its
    OWN sd, which is why funding (a pure leverage) leaves the ratio invariant.
    """
    if isinstance(variance, compare.Refusal):
        return _refusal(variance.code, variance.derivation)
    mean = compare.mean(values)
    if isinstance(mean, compare.Refusal):
        return _refusal(mean.code, mean.derivation)
    if variance == 0:
        return _refusal(
            "RETURN_TO_VOLATILITY_UNDEFINED_ZERO_SD",
            "refused: RETURN_TO_VOLATILITY_UNDEFINED_ZERO_SD; the series has no volatility",
        )
    return sqrt_json(mean * mean / variance)


# --------------------------------------------------------------------------------------------------
# the packet
# --------------------------------------------------------------------------------------------------
def _spec_definition_rows(spec_tree: Mapping[str, Any]) -> dict[str, Any]:
    """The [G p.12] definition-table facts, read from the frozen spec (never re-derived)."""

    def value(path: str) -> Any:
        node: Any = spec_tree
        for part in path.split("."):
            node = node[part]
        return node["value"]

    return {
        "sample_dates": {
            "calendar": value("dates.calendar"),
            "decision_date": value("dates.decision_date"),
            "execution_session": value("dates.execution_session"),
            "holding_period": value("holding_and_returns.holding_period"),
        },
        "universe": {
            "security_type_rule": value("universe.security_type_rule"),
            "min_total_names": value("ranking_and_legs.min_total_names"),
            "min_names_per_leg": value("ranking_and_legs.min_names_per_leg"),
            "minimum_applies_to": value("ranking_and_legs.minimum_applies_to"),
        },
        "exclusions": {
            "screen_order": value("screen.screen_order"),
            "price_minimum_usd": value("screen.price_minimum_usd"),
            "price_basis": value("screen.price_basis"),
            "dollar_volume_minimum_usd": value("screen.dollar_volume_minimum_usd"),
            "dollar_volume_window_sessions": value("screen.dollar_volume_window_sessions"),
            "completed_sessions_only": value("screen.completed_sessions_only"),
            "unsupported_raw_close_is_excluded": value("screen.unsupported_raw_close_is_excluded"),
        },
        "weighting": {
            "weights_within_leg": value("portfolios.weights_within_leg"),
            "clip_individual_weights_in_academic_reconstruction": value(
                "portfolios.clip_individual_weights_in_academic_reconstruction"
            ),
            "value_weights": value("portfolios.value_weights"),
        },
        "breakpoints": {
            "leg_fraction": value("ranking_and_legs.leg_fraction"),
            "leg_size_rule": value("ranking_and_legs.leg_size_rule"),
            "tie_break": value("ranking_and_legs.tie_break"),
            "ranking_arithmetic": value("ranking_and_legs.ranking_arithmetic"),
        },
        "formation_calendar": {
            "momentum_signal": value("signals.momentum_signal"),
            "momentum_valid_monthly_returns": value("history.momentum_valid_monthly_returns"),
            "lowvol_signal": value("signals.lowvol_signal"),
            "lowvol_required_closes": value("history.lowvol_required_closes"),
            "lowvol_annualization_factor": value("history.lowvol_annualization_factor"),
        },
        "currency": "USD (SimFin statements and prices are USD; [G p.9] USD statements)",
        "sign": {
            "momentum": value("signals.momentum_sign"),
            "lowvol": value("signals.lowvol_sign"),
        },
        "normalization": {
            "momentum": "none: the raw 11-month compounded return",
            "lowvol": "none: the negative of the annualized sample volatility",
            "rf_subtracted_from_published_long_short_factor": value(
                "holding_and_returns.rf_subtracted_from_published_long_short_factor"
            ),
            "percent_to_decimal_conversions": value(
                "holding_and_returns.percent_to_decimal_conversions"
            ),
        },
        "paths": {
            "academic": value("holding_and_returns.academic_path_label"),
            "account": value("holding_and_returns.execution_path_label"),
            "costs_execution_cost_bp_per_side": value("costs.execution_cost_bp_per_side"),
            "cost_scenario_multipliers": value("costs.cost_scenario_multipliers"),
            "borrow_rate_per_year": value("costs.borrow_rate_per_year"),
        },
        "missing_data": {
            "missing_is_zero": value("missing_data.missing_is_zero"),
            "unavailable_rebalance_academic_path": value(
                "missing_data.unavailable_rebalance_academic_path"
            ),
            "reason_codes": value("missing_data.reason_codes"),
        },
    }


def _accounting_rows(accounting: Mapping[str, Any] | None) -> tuple[dict[str, Any], ...]:
    """The diagnostic definition rows of the accounting factors (E1 LIMITED, Value E3)."""
    if accounting is None:
        return (
            {
                "row_kind": "diagnostic",
                "status": "not_available",
                "reason": "reports/wp11/accounting_factors.json is not present",
            },
        )
    labels = accounting["labels"]
    refusal = accounting["value_refusal"]
    return (
        {
            "row_kind": "diagnostic",
            "factor": "profitability",
            "evidence_label": labels["accounting_evidence_label"],
            "fundamental_data_status": labels["fundamental_data_status"],
            "exclude_from_PIT_claim": labels["exclude_from_PIT_claim"],
            "status": "LIMITED",
            "note": "exploratory accounting panel; no return and no performance number is computed "
            "for it in this packet ([G p.10, 11], E1)",
        },
        {
            "row_kind": "diagnostic",
            "factor": "investment",
            "evidence_label": labels["accounting_evidence_label"],
            "fundamental_data_status": labels["fundamental_data_status"],
            "exclude_from_PIT_claim": labels["exclude_from_PIT_claim"],
            "status": "LIMITED",
            "note": "exploratory accounting panel; no return and no performance number is computed "
            "for it in this packet ([G p.10, 11], E1)",
        },
        {
            "row_kind": "diagnostic",
            "factor": "value",
            "evidence_label": refusal["limited_label"],
            "status": refusal["status"],
            "reason_code": refusal["reason_code"],
            "refusal_ending": refusal["refusal_wording"],
            "ratio_emitted": refusal["ratio_emitted"],
            "unblocking": refusal["unblocking"],
            "note": "Value is UNRESOLVED (E3): market equity is unavailable, so no value number is "
            "published anywhere in this packet",
        },
    )


def _recovery_track_order(recovery: Mapping[str, Fraction]) -> tuple[str, ...]:
    """The D55 recovery fractions of a month, highest first (``1``, ``7/10``, ``0``)."""
    return tuple(sorted(recovery, key=Fraction, reverse=True))


def _u_r8_block(months: Sequence[FactorMonth]) -> dict[str, Any]:
    """The three D55 recovery scenarios side by side, no headline selection (D117 (b))."""
    tracks = (
        compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
        compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
    )
    out: dict[str, Any] = {
        "status": "computed",
        "no_headline_selected": True,
        "rule": "a month with an unresolved terminal exposure is reported as the three D55 "
        "recovery scenarios side by side; no scenario is selected and no headline value exists "
        "(D117 (b), D55, D76)",
        "conventions": list(tracks),
        "funding_note": "the funded track is exactly half of the economic track of the same legs "
        "[G p.9], so both are published rather than one ambiguous label",
        "months": [],
    }
    entries: list[dict[str, Any]] = []
    for record in months:
        if not record.recovery:
            continue
        rows: dict[str, Any] = {}
        for key in _recovery_track_order(record.recovery):
            spread = record.recovery[key]
            rows[key] = {
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD: _num(spread),
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO: _num(spread / 2),
            }
        entries.append(
            {
                "factor": record.factor,
                "month": record.month,
                "decision_date": record.decision_date,
                "terminal_event_count": record.terminal_event_count,
                "terminal_event_ids": list(record.terminal_event_ids),
                "tracks": rows,
            }
        )
    out["months"] = entries
    out["month_count"] = len(entries)
    return out


def _net_panel_block(account: Mapping[str, Any]) -> dict[str, Any]:
    """The [G p.12] net panel: the phase-2b ACCOUNT path mirrored row by row (U21, D55/D76).

    [G p.12]: "Use gross portfolios for methodology comparisons and show net results in a separate
    panel." This block IS that separate panel, and it is a faithful mirror of the committed
    phase-2b report: every account row as the report publishes it, carrying the per-segment
    [G p.20] statistics and the arithmetic facts of the continuous ledger, and nothing combined at
    the account level (U21 withheld, D73, D117 (a)). Every D49 cost scenario (1x/2x/3x) and every
    D55 recovery variant (1, 7/10, 0) is published side by side with its ``is_headline`` flag (all
    false) and no headline is selected (D55/D76, D117 (b)). A report whose runs are ALL unavailable
    is refused with :data:`ACCOUNT_PATH_UNAVAILABLE` and its recorded raises, never filled.
    """
    rows = tuple(account.get("accounts") or ())
    month_rows = tuple(account.get("months") or ())
    summary = copy.deepcopy(dict(account.get("summary") or {}))
    complete_rows = tuple(row for row in rows if str(row.get("status")) == "complete")
    if not rows:
        return _refusal(
            ACCOUNT_PATH_UNAVAILABLE,
            "the committed phase-2b account report carries no account row at all, so the [G p.12] "
            "net panel has nothing to mirror; a missing account path is refused, never filled",
        )
    if not complete_rows:
        raises = summary.get("engine_raises") or {}
        codes = sorted((raises.get("by_code") or {}).keys())
        unavailable = len(rows) - len(complete_rows)
        return _refusal(
            ACCOUNT_PATH_UNAVAILABLE,
            f"none of the {len(rows)} phase-2b account runs is complete ({unavailable} "
            f"unavailable; recorded raise code(s): "
            f"{', '.join(codes) if codes else 'none published'}), so no net number exists to "
            "publish; every recorded raise is reported with its affected names and never "
            "swallowed (D74, D77)",
        )
    available_months = sum(1 for row in month_rows if bool(row.get("available")))
    by_factor: dict[str, dict[str, int]] = {}
    for row in month_rows:
        counts = by_factor.setdefault(str(row.get("factor")), {"available": 0, "unavailable": 0})
        counts["available" if row.get("available") else "unavailable"] += 1
    paths = sorted({str(row.get("path")) for row in rows})
    precisions = sorted({str(row.get("precision")) for row in rows})
    return {
        "status": "computed",
        "panel": "net",
        "basis": "[G p.12]: 'Use gross portfolios for methodology comparisons and show net "
        "results in a separate panel.' This is that separate NET panel: the phase-2b equity "
        "ACCOUNT path of one continuous segmented account per factor and portfolio label "
        "(execution at the next session's open with costs; [G p.8], D69). The gross side of the "
        "packet is the labelled panels and the comparison block.",
        "source": {
            "report": "reports/runner/account_performance.json",
            "schema": account.get("schema"),
            "scope": account.get("scope"),
            "spec_status": account.get("spec_status"),
            "spec_sha256": account.get("spec_sha256"),
            "code_commit": (account.get("header") or {}).get("code_commit"),
            "path": paths[0] if len(paths) == 1 else paths,
            "precision": precisions[0] if len(precisions) == 1 else precisions,
            "window": {
                "first_session": account.get("export_first_date"),
                "last_session": account.get("export_last_date"),
                "decision_dates": len(account.get("decision_dates") or ()),
                "month_rows": len(month_rows),
            },
        },
        "summary": summary,
        "no_headline_selected": True,
        "headline_rule": "no headline value selects one of the recovery variants (D55/D76): every "
        "account row carries recovery_variant.is_headline false and all three variants "
        "(1, 7/10, 0) are published side by side, as elsewhere in this packet (D117 (b))",
        "selection_rule": "nothing is selected: the published rows are the full cross of the "
        "factor, the portfolio label, the three D49 cost scenarios (1x/2x/3x) and the three D55 "
        "recovery variants (1, 7/10, 0); every row is labelled and none is treated as a headline",
        "combination": copy.deepcopy(dict(account.get("segment_combination") or {})),
        "availability": {
            "basis": "a factor-month's ACCOUNT-PATH availability is read from the account rows' "
            "own status (an unavailable run carries its recorded raise, D74/D77; never a "
            "plan-level assumption), while the report's plan rows (factor, portfolio_label, "
            "decision_date) are scenario-independent, so the join never selects a cost scenario "
            "or a recovery variant",
            "account_runs": {
                "rows": len(rows),
                "complete": len(complete_rows),
                "unavailable": len(rows) - len(complete_rows),
            },
            "factor_months": {
                "rows": len(month_rows),
                "available": available_months,
                "unavailable": len(month_rows) - available_months,
                "plan_flag_note": "the plan rows' own 'available' flag: a withheld rebalance (a "
                "flat/unlabelled segment or a below-minimum universe, D69/U19), never an engine "
                "failure and never a missing value",
                "by_factor": by_factor,
            },
        },
        "accounts": [copy.deepcopy(dict(row)) for row in rows],
    }


def _net_panel_limitation(account: Mapping[str, Any]) -> str:
    """The net-panel limitation of the report actually read: condition-based, never hardcoded."""
    summary = account.get("summary") or {}
    runs = int(summary.get("runs") or 0)
    complete = int(summary.get("complete_runs") or 0)
    unavailable = int(summary.get("unavailable_runs") or 0)
    raises = summary.get("engine_raises") or {}
    if runs == 0:
        return (
            "The committed phase-2b account report publishes no run at all: the [G p.12] net panel "
            "is refused with ACCOUNT_PATH_UNAVAILABLE rather than filled."
        )
    text = (
        f"The [G p.12] net panel is the phase-2b ACCOUNT path: {complete} of {runs} account runs "
        "are complete"
    )
    if unavailable:
        codes = ", ".join(
            f"{code} x{count}" for code, count in sorted((raises.get("by_code") or {}).items())
        )
        text += (
            f" and {unavailable} are unavailable; the recorded raise(s) "
            f"({codes or 'none published'}) are reported with the affected names and never "
            "swallowed (D74, D77), and an affected month is unavailable rather than filled"
        )
    else:
        text += " and no run is unavailable"
    text += (
        f" ({int(raises.get('total') or 0)} recorded engine raise(s)); every account publishes its "
        "statistics per segment and only the arithmetic facts of the continuous ledger at the "
        "account level, so no account-level Sharpe, drawdown or turnover is combined (U21 "
        "withheld, D73, D117 (a)) and no headline selects one of the three D55 recovery variants "
        "(D55, D76)."
    )
    return text


def _alignment_block(
    points: Sequence[TrackPoint],
    months: Sequence[FactorMonth],
    account_index: Mapping[tuple[str, str, str], Mapping[str, Any]],
) -> dict[str, Any]:
    """The U21 alignment report of one factor: three disjoint month sets, nothing filled (FR2).

    A month is DEFINED when the academic path publishes a factor return for it; a month with no
    value whose phase-2b account row sits in a flat segment is a FLAT month (reported separately,
    D69/U19); every other month with no value is SKIPPED and recorded with its reason code. The
    three sets are disjoint and never enter a metric. Every track of one factor shares the same
    defined/skipped partition, which the block states so a reader does not have to infer it.
    """
    track = _track_order(points)[0]
    reason_of = {(record.factor, record.decision_date): record for record in months}
    defined: list[str] = []
    skipped: list[dict[str, Any]] = []
    flat: list[dict[str, Any]] = []
    for point in points:
        if point.track != track:
            continue
        if point.defined:
            defined.append(point.month)
            continue
        record = reason_of.get((point.factor, point.decision_date))
        account = account_index.get(
            (point.factor, compare.CONVENTION_ECONOMIC_FACTOR_SPREAD, point.decision_date)
        )
        segment_tag = None if account is None else account.get("segment_tag")
        entry: dict[str, Any] = {
            "month": point.month,
            "series": "candidate",
            "status": point.status,
            "reason": None if record is None else record.reason_code,
            "details": [] if record is None else list(record.details),
        }
        if segment_tag == FLAT_SEGMENT_TAG:
            flat.append({**entry, "label": segment_tag, "state": "flat"})
            continue
        skipped.append(entry)
    return {
        "calendar_months": sum(1 for point in points if point.track == track),
        "defined_months": defined,
        "n_defined_months": len(defined),
        "skipped_months": skipped,
        "n_skipped_months": len(skipped),
        "flat_or_unlabelled_months": flat,
        "n_flat_or_unlabelled_months": len(flat),
        "disjoint": len(defined) + len(skipped) + len(flat)
        == sum(1 for point in points if point.track == track),
        "partition_shared_by_tracks": sorted(_track_order(points)),
        "rule": "comparisons run on labelled, defined months only (U21 resolved, D117 (a)); a "
        "month with no value is SKIPPED and recorded here with its reason code; a flat month is "
        "reported separately. Neither enters any metric and neither is ever filled.",
    }


def _evidence(
    record: FactorMonth,
    account_index: Mapping[tuple[str, str, str], Mapping[str, Any]],
    raises_index: Mapping[tuple[str, str], tuple[str, ...]],
    status_index: Mapping[tuple[str, str], str],
) -> MonthEvidence:
    """Join the published phase-2a and phase-2b rows of one factor-month into the raw evidence.

    The account path's availability comes from the account rows' own ``status`` (D74/D77, D131),
    never from a plan-level assumption: a run that is not complete makes its factor-month's account
    side unavailable, with the recorded raise codes as evidence. The report's month row still
    supplies the per-month plan facts (segment tag, execution session, reason details).
    """
    account = account_index.get(
        (record.factor, compare.CONVENTION_ECONOMIC_FACTOR_SPREAD, record.decision_date)
    )
    account_key = (record.factor, compare.CONVENTION_ECONOMIC_FACTOR_SPREAD)
    account_status = status_index.get(account_key)
    account_codes = raises_index.get(account_key, ())
    spread = None
    tracks = _recovery_track_order(record.recovery)
    if len(tracks) >= 2:
        # The gap between the highest and the lowest D55 track: exactly what U-R8 leaves unresolved.
        values = [record.recovery[track] for track in tracks]
        spread = max(values) - min(values)
    return MonthEvidence(
        month=record.month,
        factor=record.factor,
        candidate_status=record.status,
        candidate_reason_code=record.reason_code,
        candidate_details=record.details,
        candidate_present=True,
        terminal_event_count=record.terminal_event_count,
        terminal_event_ids=record.terminal_event_ids,
        stale_mark_count=record.stale_mark_count,
        stale_mark_ids=record.stale_mark_ids,
        holding_flag=record.holding_flag,
        recovery_spread=spread,
        recovery_fractions=tuple(tracks),
        account_present=(account is not None or account_status is not None),
        account_available=(None if account_status is None else account_status == "complete"),
        account_run_status=account_status,
        account_reason_code=(None if account is None else account.get("reason_code")),
        account_details=(() if account is None else tuple(account.get("details") or ())),
        account_segment_tag=(None if account is None else account.get("segment_tag")),
        account_execution_session=(None if account is None else account.get("execution_session")),
        account_raise_codes=account_codes,
    )


def _default_benchmark_loads() -> dict[str, BenchmarkLoad]:
    """The loads of a build that supplies no benchmark inputs: every factor is absent.

    ``build_packet`` is a pure function and never touches the filesystem: the CLI reads the raw
    zone through :func:`aiquant.recon.benchmarks.load_benchmark` and passes the loads in. A caller
    that passes nothing gets the honest refusal, exactly as a checkout without ``data/`` does.
    """
    out: dict[str, BenchmarkLoad] = {}
    for factor, spec in sorted(BENCHMARK_SPECS.items()):
        out[factor] = BenchmarkLoad(
            factor=factor,
            status="absent",
            code=BENCHMARK_INPUT_ABSENT,
            reason=(
                f"no benchmark series was supplied to this build: the CLI searches {spec.root} "
                f"for {spec.archive_name} (that raw zone is gitignored; WP5 acquires it with "
                "`make acquire-benchmarks`)"
            ),
            searched_root=spec.root,
            candidate_archives=(),
            series=None,
        )
    return out


def _load_refusal(load: BenchmarkLoad) -> dict[str, Any]:
    """The member refusal of a factor whose benchmark series is not loaded.

    An absent snapshot refuses ``BENCHMARK_SERIES_UNAVAILABLE`` with the searched path; a present
    but unreadable one refuses ``BENCHMARK_READ_FAILED`` with the error. The two are never merged.
    """
    code = BENCHMARK_SERIES_UNAVAILABLE if load.status == "absent" else BENCHMARK_READ_FAILED
    return _refusal(code, load.reason)


def _aggregate_refusal_reason(loads: Mapping[str, BenchmarkLoad]) -> str:
    """The reason of a block where no benchmark series is loaded (never an empty join)."""
    if not loads:
        return (
            "no benchmark factor is configured for this build, so no member of the [G p.12] "
            "comparison is computable (a fabricated benchmark is forbidden)"
        )
    parts = [f"{factor}: {load.reason}" for factor, load in sorted(loads.items())]
    return (
        "no member of the [G p.12] comparison is computable: "
        + "; ".join(parts)
        + ". A fabricated benchmark series is forbidden and a missing month is never zero"
    )


def _bootstrap_json(candidate: Sequence[Fraction], benchmark: Sequence[Fraction]) -> dict[str, Any]:
    """The seeded moving-block bootstrap of one comparison series (FR5, D118 (1)-(3))."""
    try:
        result = compare.block_bootstrap_ci(candidate, benchmark)
    except ValueError as exc:
        return _refusal(
            BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS,
            f"refused: {BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS}; {exc}",
        )
    lower_beta, upper_beta = result.ci_beta()
    lower_alpha, upper_alpha = result.ci_alpha()
    return {
        "status": "computed",
        "method": "moving-block bootstrap, percentile interval",
        "level": "0.95",
        "block_length_months": compare.BOOTSTRAP_BLOCK_LENGTH,
        "n_resamples": result.n_resamples,
        "n_degenerate": result.n_degenerate,
        "n_valid": result.n_valid,
        "index_low": result.index_low,
        "index_median": result.index_median,
        "index_high": result.index_high,
        "seed": compare.BOOTSTRAP_SEED,
        "ci_beta": {"lower": _num(lower_beta), "upper": _num(upper_beta)},
        "ci_alpha": {"lower": _num(lower_alpha), "upper": _num(upper_alpha)},
        "median_beta": _num(result.median_beta()),
        "median_alpha": _num(result.median_alpha()),
        "index_rule": "floor(q * n_valid) on the 0-based ascending valid list (D118 (1))",
        "degenerate_rule": "a resample whose OLS is undefined is excluded and counted, never "
        "zero-filled (D118 (3))",
    }


def _regression_node(
    estimate: compare.Ols | compare.Refusal, uncertainty: Mapping[str, Any]
) -> dict[str, Any]:
    """The OLS point estimate with its bootstrap uncertainty, or the refusal (FR4, FR5)."""
    rule = (
        "plain OLS of the candidate on the benchmark, no Newey-West in the point estimate (FR4); "
        "the uncertainty is the seeded moving-block bootstrap (FR5, D118 (1)-(3))"
    )
    if isinstance(estimate, compare.Refusal):
        return {
            **_refusal(estimate.code, estimate.derivation),
            "point_estimate": _refusal(estimate.code, estimate.derivation),
            "uncertainty": dict(uncertainty),
            "rule": rule,
        }
    status = "computed" if uncertainty.get("status") == "computed" else "partially_computed"
    return {
        "status": status,
        "point_estimate": {"beta": _num(estimate.beta), "alpha": _num(estimate.alpha)},
        "uncertainty": dict(uncertainty),
        "rule": rule,
    }


def _series_comparison(
    points: Sequence[TrackPoint], convention: str, benchmark: BenchmarkSeries
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
    tuple[compare.SignedSquare | compare.Refusal, compare.SignedSquare | compare.Refusal],
]:
    """Every member of ONE comparison series, through the fixture-pinned compare functions.

    The series is one candidate track under one labelled convention against the loaded benchmark.
    The benchmark is sliced to the overlap with the candidate's defined months; a month missing on
    the benchmark side is recorded with its reason code and never filled (FR1, FR2, U21). Every
    member is computed by :mod:`aiquant.recon.compare` — the same functions the hand fixtures pin
    — so the packet adds no metric of its own.
    """
    candidate: dict[str, Fraction] = {}
    for point in points:
        value = _value_of(point, convention)
        if value is not None:
            candidate[point.month] = value
    candidate_observations = {
        month: compare.Observation(month=month, value=value, state="labelled_defined")
        for month, value in candidate.items()
    }
    benchmark_observations = {month: benchmark.observation(month) for month in candidate}
    alignment = compare.align(candidate_observations, benchmark_observations)
    months = alignment.overlapping_months
    candidate_values = alignment.candidate_values
    benchmark_values = alignment.benchmark_values
    alignment_json: dict[str, Any] = {
        "n_candidate_defined_months": len(candidate),
        "n_overlap": alignment.n_overlap,
        "overlapping_months": list(months),
        "n_skipped": len(alignment.missing_months),
        "skipped_months": [
            {"month": item.month, "series": item.series, "reason": item.reason}
            for item in alignment.missing_months
        ],
        "rule": "the benchmark is sliced to the OVERLAP with our defined factor-months only; a "
        "month missing on either side is SKIPPED and recorded with a reason code and never "
        "filled (FR1, FR2, U21, D117 (a)); the candidate side's own skipped and flat months are "
        "in the packet's alignment block",
    }
    if not months:
        no_overlap = compare.Refusal(
            compare.NO_OVERLAPPING_MONTHS,
            f"refused: {compare.NO_OVERLAPPING_MONTHS}; the candidate track and the benchmark "
            "series share no defined month, so no member of this comparison is computable",
        )
        refused_members: dict[str, dict[str, Any]] = {
            name: _refusal(no_overlap.code, no_overlap.derivation) for name in COMPARISON_MEMBERS
        }
        refused_members["top10_disagreement_months"]["months"] = []
        refused_members["top10_disagreement_months"]["n_months"] = 0
        return refused_members, alignment_json, (no_overlap, no_overlap)
    rolling_points, short_tail = compare.rolling_correlations(
        months, candidate_values, benchmark_values
    )
    correlation_value = compare.correlation(candidate_values, benchmark_values)
    variance_candidate = compare.sample_variance(candidate_values)
    variance_benchmark = compare.sample_variance(benchmark_values)
    differences = alignment.differences()
    cumulative = compare.running_sum(differences)
    top_selected = compare.top_disagreements(alignment, count=compare.TOP_DISAGREEMENT_COUNT)
    top_outside = compare.months_outside_selection(alignment, count=compare.TOP_DISAGREEMENT_COUNT)
    last_window_correlation = _as_root(rolling_points[-1].correlation) if rolling_points else None
    members: dict[str, dict[str, Any]] = {
        "scatter": {
            "status": "computed",
            "n_pairs": len(months),
            "pairs": [
                {"month": month, "candidate": _num(candidate_value), "benchmark": _num(bench_value)}
                for month, candidate_value, bench_value in zip(
                    months, candidate_values, benchmark_values, strict=True
                )
            ],
            "rule": "the aligned monthly pairs (candidate, benchmark) in decimal return space; "
            "every other member is computed from exactly these pairs (FR1)",
        },
        "rolling_correlation": {
            "status": "computed",
            "window_obs": compare.ROLLING_WINDOW_OBS,
            "n_points": len(rolling_points),
            "n_no_point_records": len(short_tail),
            "points": [
                {
                    "point_index": point.point_index,
                    "overlap_start": point.overlap_start,
                    "overlap_end": point.overlap_end,
                    "first_month": point.first_month,
                    "last_month": point.last_month,
                    "window_obs": point.window_obs,
                    "mean_candidate": _num(point.mean_candidate),
                    "mean_benchmark": _num(point.mean_benchmark),
                    "sxx": _num(point.sxx),
                    "syy": _num(point.syy),
                    "sxy": _num(point.sxy),
                    "correlation": _as_root(point.correlation),
                }
                for point in rolling_points
            ],
            "no_point_records": [
                {"overlap_index": index, "window_obs_available": available, "last_month": month}
                for index, available, month in short_tail
            ],
            "last_window_correlation": last_window_correlation,
            "full_sample_correlation": _as_root(correlation_value),
            "rule": "a point exists only when a full trailing window of 36 overlapping-pair "
            "observations ends at that observation; the shorter tail is recorded, never filled "
            "(FR3, D118 (7)); the full-sample correlation is the plain Sxy/sqrt(Sxx*Syy) over "
            "all overlapping pairs",
        },
        "mean_and_volatility_ratios": {
            "status": "computed",
            "mean_candidate": _as_metric(compare.mean(candidate_values)),
            "mean_benchmark": _as_metric(compare.mean(benchmark_values)),
            "mean_ratio": _as_metric(compare.mean_ratio(candidate_values, benchmark_values)),
            "sample_variance_candidate": _as_metric(variance_candidate),
            "sample_variance_benchmark": _as_metric(variance_benchmark),
            "sd_candidate": _sd_of(variance_candidate),
            "sd_benchmark": _sd_of(variance_benchmark),
            "vol_ratio": _as_root(compare.vol_ratio(candidate_values, benchmark_values)),
            "rule": "sample (n-1) standard deviation; the mean ratio refuses at a zero benchmark "
            "mean and the volatility ratio at a zero benchmark sd (FR6); never 0, never infinite",
        },
        "regression_beta_alpha_with_uncertainty": _regression_node(
            compare.ols(candidate_values, benchmark_values),
            _bootstrap_json(candidate_values, benchmark_values),
        ),
        "cumulative_spread_difference": {
            "status": "computed",
            "method": "ARITHMETIC running sum of the monthly differences (FR7)",
            "n_months": len(months),
            "total": _num(cumulative[-1] if cumulative else None),
            "series": [
                {
                    "month": month,
                    "difference": _num(difference),
                    "cumulative": _num(total),
                }
                for month, difference, total in zip(months, differences, cumulative, strict=True)
            ],
            "rule": "ARITHMETIC cumulative sum of the monthly differences (candidate - benchmark) "
            "in decimal return space; a compounded variant is a diagnostic only and is not "
            "computed here (FR7)",
        },
        "top10_disagreement_months": {
            "status": "computed",
            "count": compare.TOP_DISAGREEMENT_COUNT,
            "n_months": len(top_selected),
            "months": [
                {"rank": rank, "month": month, "difference": _num(difference)}
                for rank, (month, difference) in enumerate(top_selected, start=1)
            ],
            "n_months_outside": len(top_outside),
            "other_months": [
                {"month": month, "difference": _num(difference)}
                for month, difference in top_outside
            ],
            "rule": "|difference| descending, ties to the earlier month (FR8); the months outside "
            "the selection are listed so a month never disappears silently",
        },
    }
    return (
        members,
        alignment_json,
        (correlation_value, compare.vol_ratio(candidate_values, benchmark_values)),
    )


def _aggregate_status(statuses: Iterable[str | None]) -> str:
    """``computed`` when every status is, ``not_computable`` when none is, else partial."""
    unique = set(statuses)
    if unique == {"computed"}:
        return "computed"
    if unique - {"not_computable"}:
        return "partially_computed"
    return "not_computable"


def _member_status(nodes: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> str:
    """The status of a member over its per-track, per-convention nodes."""
    statuses = [
        node.get("status") for per_convention in nodes.values() for node in per_convention.values()
    ]
    return _aggregate_status(statuses)


def _triage_json(
    triage_inputs: Mapping[
        tuple[str, str, str],
        tuple[compare.SignedSquare | compare.Refusal, compare.SignedSquare | compare.Refusal],
    ],
) -> dict[str, Any]:
    """The FR10 flags of every comparison series; a single top-level flag would select one.

    There is no headline candidate series (D117 (b)), so there is no single correlation either:
    the flags are published per series (factor x track x convention) and the firing series are
    listed in ``alerts``. The triggers are investigation triggers, never acceptance gates
    ([G p.12], FR10); equality at a bound is not flagged.
    """
    per_series: dict[str, Any] = {}
    alerts: list[dict[str, Any]] = []
    for factor, track, convention in sorted(triage_inputs):
        correlation_value, vol_ratio_value = triage_inputs[(factor, track, convention)]
        flags = compare.triage_flags(correlation_value, vol_ratio_value)
        node = {
            "corr_below_0.7": flags.corr_below_0_7,
            "vol_ratio_outside_0.5_2.0": flags.vol_ratio_outside_0_5_2_0,
            "flag_status": flags.flag_status,
        }
        per_series.setdefault(factor, {}).setdefault(track, {})[convention] = node
        if flags.corr_below_0_7 or flags.vol_ratio_outside_0_5_2_0:
            alerts.append({"factor": factor, "track": track, "convention": convention, **node})
    computed = bool(triage_inputs)
    derivation = (
        "the triage triggers need a candidate-vs-benchmark correlation and volatility ratio; "
        "there is no single candidate series (no headline among the D55 tracks, D117 (b)), so no "
        "single flag exists: every flag is published per comparison series (factor x track x "
        "convention) and the firing series are in alerts. "
    )
    derivation += (
        "The triggers are investigation triggers, never acceptance gates ([G p.12], FR10, "
        "equality at a bound is not flagged)."
        if computed
        else "The benchmark series is unavailable, so both flags are null with flag_status "
        "recorded (never a fabricated flag). The triggers are investigation triggers, never "
        "acceptance gates ([G p.12], FR10)."
    )
    return {
        "corr_below_0.7": None,
        "vol_ratio_outside_0.5_2.0": None,
        "flag_status": "per_series" if computed else "not_computable",
        "is_acceptance_gate": False,
        "thresholds": {
            "correlation": "corr < 0.7",
            "volatility_ratio": "outside [0.5, 2.0]",
        },
        "derivation": derivation,
        "per_series": per_series,
        "alerts": alerts,
    }


def _comparison_block(
    loads: Mapping[str, BenchmarkLoad], points: Sequence[TrackPoint]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The [G p.12] comparison and its refusals, presence-conditional member by member.

    A factor whose frozen benchmark snapshot is loaded computes every member per D55 recovery
    track and labelled [G p.9] convention (no track and no convention is ever selected: D117 (b),
    FR12). An absent snapshot refuses ``BENCHMARK_SERIES_UNAVAILABLE`` with the searched path; a
    present-but-unreadable one refuses ``BENCHMARK_READ_FAILED`` with the error and is never
    reported as absence. ``constituent_overlap`` is always refused: a published factor series
    carries no held-name sets, and a missing side is never 0 (FR9).
    """
    ordered = {factor: loads[factor] for factor in sorted(loads)}
    loaded_series: dict[str, BenchmarkSeries] = {}
    for factor, load in ordered.items():
        if load.series is not None:
            loaded_series[factor] = load.series
    not_loaded = {factor: load for factor, load in ordered.items() if load.series is None}
    member_by_factor: dict[str, dict[str, Any]] = {name: {} for name in COMPARISON_MEMBERS}
    alignment_by_factor: dict[str, Any] = {}
    triage_inputs: dict[
        tuple[str, str, str],
        tuple[compare.SignedSquare | compare.Refusal, compare.SignedSquare | compare.Refusal],
    ] = {}
    for factor in sorted(loaded_series):
        benchmark = loaded_series[factor]
        factor_points = [point for point in points if point.factor == factor]
        factor_members: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
            name: {} for name in COMPARISON_MEMBERS
        }
        factor_alignment: dict[str, Any] = {}
        for track in _track_order(factor_points):
            selected = [point for point in factor_points if point.track == track]
            track_alignment: dict[str, Any] = {}
            for convention in (
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            ):
                series_members, alignment_node, triage_pair = _series_comparison(
                    selected, convention, benchmark
                )
                for name in COMPARISON_MEMBERS:
                    factor_members[name].setdefault(track, {})[convention] = series_members[name]
                track_alignment[convention] = alignment_node
                triage_inputs[(factor, track, convention)] = triage_pair
            factor_alignment[track] = track_alignment
        for name in COMPARISON_MEMBERS:
            tracks = factor_members[name]
            factor_node: dict[str, Any] = {
                "status": _member_status(tracks),
                "tracks": tracks,
            }
            if factor_node["status"] == "not_computable":
                first_refusal = next(
                    (
                        series_node
                        for per_convention in tracks.values()
                        for series_node in per_convention.values()
                        if series_node.get("code") is not None
                    ),
                    None,
                )
                if first_refusal is not None:
                    factor_node["code"] = first_refusal["code"]
                    factor_node["derivation"] = first_refusal["derivation"]
            member_by_factor[name][factor] = factor_node
        alignment_by_factor[factor] = factor_alignment
    for factor, load in not_loaded.items():
        for name in COMPARISON_MEMBERS:
            member_by_factor[name][factor] = {**_load_refusal(load), "tracks": {}}
    members: dict[str, Any] = {}
    if loaded_series:
        status = "computed" if not not_loaded else "partially_computed"
        reason = (
            f"{len(loaded_series)} of {len(ordered)} benchmark series loaded: the comparison is "
            "computed per D55 recovery track and labelled [G p.9] convention (no headline, "
            "D117 (b)); absent and unreadable factors keep their recorded refusals in "
            "benchmark_inputs"
        )
        code: str | None = None
        for name in COMPARISON_MEMBERS:
            factor_nodes = member_by_factor[name]
            node: dict[str, Any] = {
                "status": _aggregate_status(entry["status"] for entry in factor_nodes.values()),
                "by_factor": factor_nodes,
            }
            if node["status"] == "not_computable":
                first = next(
                    (entry for entry in factor_nodes.values() if entry.get("code") is not None),
                    None,
                )
                if first is not None:
                    node["code"] = first["code"]
                    node["derivation"] = first["derivation"]
            members[name] = node
    else:
        status = "not_computable"
        any_failed = any(load.status == "failed" for load in not_loaded.values())
        code = BENCHMARK_READ_FAILED if any_failed else BENCHMARK_SERIES_UNAVAILABLE
        reason = _aggregate_refusal_reason(not_loaded)
        for name in COMPARISON_MEMBERS:
            members[name] = {
                **_refusal(code, reason),
                "by_factor": {
                    factor: {**_load_refusal(load), "tracks": {}}
                    for factor, load in sorted(not_loaded.items())
                },
            }
        members["top10_disagreement_months"]["months"] = []
        members["top10_disagreement_months"]["n_months"] = 0
        members["top10_disagreement_months"]["n_months_outside"] = 0
    members["constituent_overlap"] = {
        **_refusal(
            CONSTITUENT_SERIES_UNAVAILABLE,
            "a published factor series carries no held-name sets: neither the French momentum "
            "factor nor the JKP low-risk theme publishes constituents, and the committed reports "
            "publish only counts and digests (the per-name detail is the gitignored "
            "data/reports/runner/performance_detail.parquet). A missing side is not computable, "
            "never 0 (FR9)",
        ),
        "by_factor": {
            factor: {
                **_refusal(
                    CONSTITUENT_SERIES_UNAVAILABLE,
                    "a published factor series carries no held-name sets (FR9): a missing side is "
                    "never 0",
                ),
                "tracks": {},
            }
            for factor in sorted(ordered)
        },
    }
    method = {
        "comparison_series": "per factor x D55 recovery track (no headline, D117 (b), D55) x "
        "the two labelled [G p.9] conventions (FR12): every series is compared separately and "
        "none is selected",
        "rolling_window_obs": compare.ROLLING_WINDOW_OBS,
        "regression": "plain OLS of the candidate on the benchmark, no Newey-West in the point "
        "estimate (FR4)",
        "uncertainty": {
            "method": "moving-block bootstrap, percentile interval",
            "level": "0.95",
            "block_length_months": compare.BOOTSTRAP_BLOCK_LENGTH,
            "n_resamples": compare.BOOTSTRAP_RESAMPLES,
            "seed": compare.BOOTSTRAP_SEED,
            "index_rule": "floor(q * n_valid) on the 0-based ascending valid list",
            "degenerate_resamples": "excluded and counted, never zero-filled (D118 (3))",
        },
        "ratios": "sample (n-1) standard deviation; the mean ratio refuses at a zero benchmark "
        "mean (FR6)",
        "cumulative_spread": "ARITHMETIC running sum of the monthly differences (FR7)",
        "top10": "|difference| descending, ties to the earlier month (FR8)",
        "units": "the French momentum file publishes percent and is converted to decimal exactly "
        "once at load (FR11, [G p.12]); the JKP ret column publishes decimal and is read as-is "
        "(zero conversions); the candidate numbers are the committed report's decimals. Each "
        "series records its conversion count in comparison.benchmark_inputs",
        "newey_west_in_point_estimate": False,
    }
    block: dict[str, Any] = {
        "status": status,
        "code": code,
        "reason": reason,
        "basis": {
            "candidate": "our reconstruction: reports/runner/performance.json, path "
            "ACADEMIC_CLOSE_TO_CLOSE_GROSS (phase 2a), read per D55 recovery track (no headline)",
            "benchmark": "the published reference factor of each factor: the French momentum "
            "factor for momentum and the JKP low-risk theme for lowvol ([G p.5, p.10, p.12]; "
            "specs/wp12_design.md section 9.1); the frozen snapshot of each is recorded in "
            "benchmark_inputs",
            "constituents": "none published on either side (FR9): constituent_overlap refuses",
        },
        "method": method,
        "benchmark_present": {factor: load.present for factor, load in ordered.items()},
        "benchmark_inputs": {factor: load.describe() for factor, load in ordered.items()},
        "alignment": alignment_by_factor,
        "members": members,
    }
    return block, _triage_json(triage_inputs)


def build_packet(
    performance: Mapping[str, Any],
    account: Mapping[str, Any],
    *,
    spec: Any,
    accounting: Mapping[str, Any] | None = None,
    header: Mapping[str, Any],
    benchmarks: Mapping[str, BenchmarkLoad] | None = None,
    review_count: int = compare.TOP_DISAGREEMENT_COUNT,
) -> dict[str, Any]:
    """Build the packet document (a pure function of its inputs; deterministic).

    ``benchmarks`` carries the benchmark loads the caller read from the raw zone (the CLI uses
    :func:`aiquant.recon.benchmarks.load_benchmark`). Passing nothing is the honest all-absent
    build of a checkout without ``data/``; this function itself never touches the filesystem.
    """
    months = factor_months(performance)
    account_index = _account_index(account)
    raises_index = _account_raises(account)
    status_index = _account_status_index(account)
    loads = dict(benchmarks) if benchmarks is not None else _default_benchmark_loads()
    spec_tree = spec.tree
    factors = sorted({record.factor for record in months})

    points = track_points(performance)
    panels: dict[str, Any] = {}
    alignments: dict[str, Any] = {}
    for factor in factors:
        factor_records = [record for record in months if record.factor == factor]
        factor_points = [point for point in points if point.factor == factor]
        panels[factor] = {
            convention: _panel(factor_points, convention)
            for convention in (
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            )
        }
        alignments[factor] = _alignment_block(factor_points, factor_records, account_index)

    evidences = [_evidence(record, account_index, raises_index, status_index) for record in months]
    review = rank_review_months(evidences, count=review_count)
    attributions = attribute_months(review)
    comparison, triage = _comparison_block(loads, points)

    return {
        "schema": SCHEMA,
        "scope": SCOPE,
        "header": {
            **dict(sorted(header.items())),
            "calibration_spec": {
                "path": DEFAULT_SPEC_PATH.as_posix(),
                "status": spec_tree["metadata"]["status"]["value"],
                "sha256": spec.sha256,
            },
            "readings": {
                "FR1": "monthly decimal returns; comparisons on the overlapping months only",
                "FR2": "labelled months only; an undefined month is skipped and recorded; flat and "
                "unlabelled months enter no metric (U21 resolved, D117 (a))",
                "FR3": "rolling correlation over the last 36 overlapping-pair observations, all 36 "
                "required, obs-indexed (D118 (7))",
                "FR4": "plain OLS of the candidate on the benchmark; no Newey-West",
                "FR5": "moving-block bootstrap, block 6, 10000 resamples, seeded",
                "FR6": "sample (n-1) volatility; the mean ratio refuses at a zero benchmark mean",
                "FR7": "ARITHMETIC cumulative spread of the monthly differences",
                "FR8": "top-10 disagreements by |difference| descending, ties to the earlier month",
                "FR9": "per-month Jaccard of held-name sets; a missing side is not computable",
                "FR10": "triage triggers corr < 0.7 and vol ratio outside [0.5, 2.0]; at a "
                "bound is not flagged",
                "FR11": "percent to decimal exactly once: the French momentum file publishes "
                "percent and is converted at load (conversion count recorded per series in "
                "comparison.benchmark_inputs, FR11); the JKP ret column publishes decimal and is "
                "converted 0 times; the candidate numbers are the committed report's decimals",
                "FR12": "both portfolio conventions labelled separately",
                "U_R8": "the three D55 recovery scenarios side by side, no headline (D117 (b))",
            },
            "bootstrap": {
                "method": "moving-block bootstrap",
                "percentile_interval": "0.95",
                "block_length_months": compare.BOOTSTRAP_BLOCK_LENGTH,
                "n_resamples": compare.BOOTSTRAP_RESAMPLES,
                "seed": compare.BOOTSTRAP_SEED,
                "rng": "stdlib random.Random(seed); one randrange(K) per block draw, resample "
                "then block order; K = n - block_length + 1",
            },
            "input_precision": "every published factor return is a 15-significant-digit decimal "
            "plus a fraction digest (the exact fraction lives in the gitignored detail parquet); "
            "the derived statistics are exact rationals of those decimals and inherit exactly that "
            "rounding",
        },
        "definition_table": {
            "reference_factors": [
                {"factor": factor, "row_kind": "reference", **_spec_definition_rows(spec_tree)}
                for factor in factors
            ],
            "diagnostic_rows": list(_accounting_rows(accounting)),
            "scope_note": "[G p.12]: one row per factor listing sample dates, security universe, "
            "exclusions, weighting, breakpoints, formation calendar, currency, sign and "
            "normalization; the accounting factors are diagnostic rows only (E1 LIMITED, E3 "
            "UNRESOLVED for Value)",
        },
        "alignment": alignments,
        "panels": panels,
        "net_panel": _net_panel_block(account),
        "u_r8_terminal_exposure": _u_r8_block(months),
        "comparison": comparison,
        "review_months": {
            "basis": "a DECLARED diagnostic decomposition ([G p.12]): the outliers of "
            "the reconstruction, ordered by the U-R8 unresolved-terminal-exposure spread "
            "|spread(rho=1.0) - spread(rho=0.0)| descending, ties by earlier month then factor. It "
            "is NOT the benchmark-disagreement ranking published in "
            "comparison.members.top10_disagreement_months; the two are separate members and are "
            "never conflated",
            "order": list(ATTRIBUTION_ORDER),
            "count": len(attributions),
            "months": [
                {
                    "month": item.month,
                    "factor": item.factor,
                    "dominant_cause": item.dominant_cause,
                    "dominant_reason": item.dominant_reason,
                    "steps_evaluated": item.steps_evaluated,
                    "steps": [
                        {
                            "step": outcome.step,
                            "status": outcome.status,
                            "reason": outcome.reason,
                            "evidence": dict(outcome.evidence),
                        }
                        for outcome in item.steps
                    ],
                }
                for item in attributions
            ],
        },
        "matched_input_diagnostic": _diagnostic_json(),
        "triage": triage,
        "limitations": [
            *LIMITATIONS_HEAD,
            _net_panel_limitation(account),
            *LIMITATIONS_TAIL,
        ],
    }


def _diagnostic_json() -> dict[str, Any]:
    """The matched-input slow-reference diagnostic; refused when its inputs are absent."""
    diagnostic = small_universe_diagnostic(None)
    return {
        "status": diagnostic.status,
        "code": diagnostic.code,
        "reason": diagnostic.reason,
        "engine": "aiquant.engine.ref_simulator.simulate (the WP3 slow reference implementation, "
        "precision 'exact')",
        "note": "[G p.12]: the re-run is a DIAGNOSTIC, never a tuning loop; it is not run when its "
        "matched inputs are absent, and no number from it ever flows back into the packet",
    }


# --------------------------------------------------------------------------------------------------
# markdown
# --------------------------------------------------------------------------------------------------
def _md_number(node: Mapping[str, Any] | None) -> str:
    if node is None:
        return "n/a"
    if node.get("status") == "not_computable":
        return f"not computable ({node['code']})"
    return str(node.get("decimal"))


def _md_cell(node: Mapping[str, Any] | None) -> str:
    """A comparison-table cell: ``-`` when the member is absent, else the refusal or decimal."""
    return "-" if node is None else _md_number(node)


def _md_member(
    members: Mapping[str, Any], member: str, factor: str, track: str, convention: str
) -> Mapping[str, Any]:
    """One series' node of one member, or ``{}`` when the series has no such node."""
    node: Mapping[str, Any] = (
        members.get(member, {})
        .get("by_factor", {})
        .get(factor, {})
        .get("tracks", {})
        .get(track, {})
        .get(convention, {})
    )
    return node


def _md_comparison_table(comparison: Mapping[str, Any]) -> list[str]:
    """One markdown row per comparison series: the headline of every member (FR1-FR8)."""
    members: Mapping[str, Any] = comparison["members"]
    scatter = members["scatter"]
    lines = [
        "| factor | track | convention | n | rho (36-obs, last window) | rho (full) | mean ratio | "
        "vol ratio | beta | alpha | cumulative total | largest disagreement |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for factor in sorted(scatter.get("by_factor", {})):
        factor_node = scatter["by_factor"][factor]
        if factor_node.get("status") != "computed":
            lines.append(
                f"| {factor} | - | - | not computable ({factor_node.get('code', 'n/a')}) |"
                " - | - | - | - | - | - | - | - |"
            )
            continue
        tracks = factor_node["tracks"]
        for track in sorted(tracks, key=Fraction, reverse=True):
            for convention in (
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            ):
                node = tracks[track].get(convention, {})
                rolling = _md_member(members, "rolling_correlation", factor, track, convention)
                ratios = _md_member(
                    members, "mean_and_volatility_ratios", factor, track, convention
                )
                regression = _md_member(
                    members, "regression_beta_alpha_with_uncertainty", factor, track, convention
                )
                spread = _md_member(
                    members, "cumulative_spread_difference", factor, track, convention
                )
                top = _md_member(members, "top10_disagreement_months", factor, track, convention)
                point = regression.get("point_estimate") or {}
                first = (top.get("months") or [None])[0]
                largest = (
                    "-"
                    if first is None
                    else f"{first['month']} ({_md_cell(first.get('difference'))})"
                )
                lines.append(
                    "| {factor} | {track} | {convention} | {n} | {rho36} | {rho} | {mean_ratio} "
                    "| {vol} | {beta} | {alpha} | {total} | {top} |".format(
                        factor=factor,
                        track=track,
                        convention=convention,
                        n=node.get("n_pairs", "-"),
                        rho36=_md_cell(rolling.get("last_window_correlation")),
                        rho=_md_cell(rolling.get("full_sample_correlation")),
                        mean_ratio=_md_cell(ratios.get("mean_ratio")),
                        vol=_md_cell(ratios.get("vol_ratio")),
                        beta=_md_cell(point.get("beta")),
                        alpha=_md_cell(point.get("alpha")),
                        total=_md_cell(spread.get("total")),
                        top=largest,
                    )
                )
    return lines


def _md_net_panel(net: Mapping[str, Any]) -> list[str]:
    """The net-panel section: every account row and every segment, nothing combined (U21)."""
    lines = [
        "",
        "## Net panel ([G p.12]) — the phase-2b equity account path (per segment; U21)",
        "",
        f"- status: `{net['status']}`",
    ]
    if net.get("status") != "computed":
        lines.append(f"- refusal: `{net.get('code')}` — {net.get('derivation')}")
        return lines
    summary = net["summary"]
    availability = net["availability"]
    raises = summary.get("engine_raises") or {}
    lines += [
        f"- runs: {summary.get('complete_runs')}/{summary.get('runs')} complete, "
        f"{summary.get('unavailable_runs')} unavailable, {raises.get('total')} recorded engine "
        "raise(s); no headline selects one of the three D55 recovery variants (D55/D76)",
        "- combination: withheld (U21) — every statistic is published per segment and the account "
        "level carries only the arithmetic facts of the continuous ledger",
        f"- account-path availability (the account rows' own status): "
        f"{availability['account_runs']['complete']}/{availability['account_runs']['rows']} runs "
        f"complete; report plan rows: {availability['factor_months']['available']} available / "
        f"{availability['factor_months']['unavailable']} withheld of "
        f"{availability['factor_months']['rows']} (a withheld rebalance is a flat/unlabelled or "
        "below-minimum month, never an engine failure)",
        "",
        "| factor | label | cost | recovery | headline | status | final equity | account return "
        "| segments |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in net["accounts"]:
        account = row.get("account") or {}
        continuity = account.get("continuity") or {}
        lines.append(
            f"| {row['factor']} | {row['portfolio_label']} | {row['cost_scenario']['key']} "
            f"| {row['recovery_variant']['fraction']} "
            f"| {'yes' if row['recovery_variant'].get('is_headline') else 'no'} | {row['status']} "
            f"| {_md_number(account.get('final_equity'))} "
            f"| {_md_number(continuity.get('account_return_from_equities'))} "
            f"| {len(row.get('segments') or ())} |"
        )
    lines += [
        "",
        "| factor | label | cost | recovery | segment | tag | return | max drawdown | Sharpe | "
        "worst day | close sessions |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in net["accounts"]:
        for segment in row.get("segments") or ():
            drawdown = segment.get("maximum_drawdown") or {}
            daily = segment.get("daily") or {}
            sharpe = segment.get("sharpe") or {}
            lines.append(
                f"| {row['factor']} | {row['portfolio_label']} | {row['cost_scenario']['key']} "
                f"| {row['recovery_variant']['fraction']} | {segment['segment_id']} "
                f"| {segment['tag']} | {_md_number(segment.get('return'))} "
                f"| {_md_number(drawdown.get('amount_usd'))} "
                f"| {_md_number(sharpe.get('annualised'))} "
                f"| {_md_number(daily.get('worst_day'))} "
                f"| {segment.get('close_sessions')} |"
            )
    return lines


def render_markdown(packet: Mapping[str, Any]) -> str:
    """Human-readable form of the packet (the same content, no extra numbers)."""
    lines = [
        "# WP12 reconciliation packet (Gate A3)",
        "",
        f"{packet['scope']}",
        "",
        "## Header",
        "",
    ]
    header = packet["header"]
    for key in sorted(header):
        value = header[key]
        text = json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value)
        lines.append(f"- {key}: `{text}`")
    lines += ["", "## Definition table ([G p.12])", ""]
    reference = packet["definition_table"]["reference_factors"]
    lines.append(
        "| factor | calendar | decision date | execution | universe | exclusions | weight |"
    )
    lines.append("|---|---|---|---|---|---|---|")
    for row in reference:
        lines.append(
            f"| {row['factor']} | {row['sample_dates']['calendar']} | "
            f"{row['sample_dates']['decision_date']} | "
            f"{row['sample_dates']['execution_session']} | "
            f"{row['universe']['security_type_rule']} | "
            f"{row['exclusions']['price_minimum_usd']} USD / "
            f"{row['exclusions']['dollar_volume_minimum_usd']} USD | "
            f"{row['weighting']['weights_within_leg']} |"
        )
    lines += ["", "| diagnostic row | factor | status | label |", "|---|---|---|---|"]
    for row in packet["definition_table"]["diagnostic_rows"]:
        lines.append(
            f"| {row.get('row_kind')} | {row.get('factor')} | {row.get('status')} | "
            f"{row.get('evidence_label', '')} |"
        )
    lines += [
        "",
        "## Panels (both conventions labelled separately — FR12, [G p.9]; no headline — U-R8)",
        "",
        "| factor | convention | gross | track rho | months | mean | sd | cumulative |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for factor in sorted(packet["panels"]):
        for convention in sorted(packet["panels"][factor]):
            panel = packet["panels"][factor][convention]
            for track in sorted(panel["tracks"], key=Fraction, reverse=True):
                block = panel["tracks"][track]
                lines.append(
                    f"| {factor} | {convention} | {panel['gross_exposure']} | {track} | "
                    f"{block['months_defined']}/{block['months_calendar']} | "
                    f"{_md_number(block['mean'])} | {_md_number(block['sample_sd'])} | "
                    f"{_md_number(block['cumulative_arithmetic_sum'])} |"
                )
    lines += _md_net_panel(packet["net_panel"])
    alignment = packet["alignment"]
    lines += ["", "## Alignment (overlapping months only; missing preserved, never filled)", ""]
    for factor in sorted(alignment):
        block = alignment[factor]
        skipped = ", ".join(
            f"{item['month']} ({item['reason']})" for item in block["skipped_months"]
        )
        lines.append(
            f"- {factor}: {block['n_defined_months']} defined months of "
            f"{block['calendar_months']} calendar months, "
            f"{block['n_skipped_months']} skipped, "
            f"{block['n_flat_or_unlabelled_months']} flat/unlabelled; "
            f"skipped: {skipped or 'none'}"
        )
    lines += [
        "",
        "## U-R8: the three D55 recovery scenarios side by side (no headline selection)",
        "",
        "- months with unresolved terminal exposure: "
        f"{packet['u_r8_terminal_exposure']['month_count']}",
        "",
    ]
    u_r8_months = packet["u_r8_terminal_exposure"]["months"]
    track_keys = (
        _recovery_track_order({key: Fraction(0) for key in u_r8_months[0]["tracks"]})
        if u_r8_months
        else ()
    )
    lines.append(
        "| factor | month | terminal names | "
        + " | ".join(f"economic rho={key}" for key in track_keys)
        + " |"
    )
    lines.append("|---|---|---|" + "---|" * len(track_keys))
    for entry in u_r8_months:
        tracks = entry["tracks"]
        cells = [
            _md_number(tracks[key][compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]) for key in track_keys
        ]
        lines.append(
            f"| {entry['factor']} | {entry['month']} | {entry['terminal_event_count']} | "
            + " | ".join(cells)
            + " |"
        )
    comparison = packet["comparison"]
    comparison_code = comparison.get("code")
    lines += [
        "",
        "## Comparison ([G p.12]) — the benchmark bridge",
        "",
        f"- status: `{comparison['status']}`"
        + (f" (`{comparison_code}`)" if comparison_code else ""),
        f"- reason: {comparison['reason']}",
        f"- basis: {comparison['basis']['benchmark']}",
    ]
    for factor in sorted(comparison["benchmark_inputs"]):
        item = comparison["benchmark_inputs"][factor]
        lines.append(f"- benchmark {factor}: `{item['status']}` — {item['reason']}")
        series = item.get("series")
        if series is not None:
            lines.append(
                f"  - {series['member']}: {series['months_published']} months "
                f"({series['first_month']}..{series['last_month']}), "
                f"{series['published_unit']}, percent->decimal conversions: "
                f"{series['percent_to_decimal_conversions']}"
            )
    lines += ["", "| member | status |", "|---|---|"]
    for member in sorted(comparison["members"]):
        node = comparison["members"][member]
        member_code = node.get("code")
        suffix = f" ({member_code})" if member_code else ""
        lines.append(f"| {member} | {node['status']}{suffix} |")
    lines += [""]
    lines += _md_comparison_table(comparison)
    for factor in sorted(comparison["members"]["scatter"].get("by_factor", {})):
        node = comparison["members"]["scatter"]["by_factor"][factor]
        if node.get("status") != "computed":
            lines.append(f"- {factor}: no comparison series — {node.get('derivation')}")
    triage = packet["triage"]
    lines += [
        "",
        "### Triage (investigation triggers, never gates — FR10)",
        "",
        f"- flag_status: `{triage['flag_status']}`; firing series: {len(triage['alerts'])}",
    ]
    for alert in triage["alerts"]:
        lines.append(
            f"- {alert['factor']} / {alert['track']} / {alert['convention']}: "
            f"corr<0.7 = {alert['corr_below_0.7']}, "
            f"vol ratio outside [0.5, 2.0] = {alert['vol_ratio_outside_0.5_2.0']}"
        )
    review = packet["review_months"]
    lines += [
        "",
        "## Review months: fixed-order attribution ([G p.12])",
        "",
        f"- basis: {review['basis']}",
        f"- order: {' -> '.join(review['order'])}",
        "",
        "| month | factor | dominant cause | reason |",
        "|---|---|---|---|",
    ]
    for item in review["months"]:
        lines.append(
            f"| {item['month']} | {item['factor']} | {item['dominant_cause']} | "
            f"{item['dominant_reason']} |"
        )
    lines += ["", "## Limitations", ""]
    lines += [f"- {text}" for text in packet["limitations"]]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------
# the CLI
# --------------------------------------------------------------------------------------------------
def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _load_json(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"the input report is absent: {path}")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise TypeError(f"{path} must hold a JSON object")
    return document


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _benchmark_header_inputs(loads: Mapping[str, BenchmarkLoad]) -> dict[str, Any]:
    """The header record of the benchmark inputs: path, digest and unit convention per factor."""
    out: dict[str, Any] = {}
    for factor, load in sorted(loads.items()):
        series = load.series
        out[factor] = {
            "status": load.status,
            "code": load.code,
            "archive": None if series is None else series.archive_path,
            "sha256": None if series is None else series.archive_sha256,
            "published_unit": None if series is None else series.spec.published_unit,
            "percent_to_decimal_conversions": (
                None if series is None else series.conversions_applied
            ),
            "first_month": None if series is None else series.first_month,
            "last_month": None if series is None else series.last_month,
        }
    return out


def write_packet_outputs(report: Mapping[str, Any], out_dir: Path) -> dict[str, str]:
    """Write ``packet.json`` and ``packet.md`` atomically; return their SHA-256 digests."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_text = canonical_json(report)
    markdown_text = render_markdown(report)
    json_bytes = json_text.encode("utf-8")
    markdown_bytes = markdown_text.encode("utf-8")
    write_atomic(out_dir / "packet.json", json_bytes)
    write_atomic(out_dir / "packet.md", markdown_bytes)
    return {"json": sha256_bytes(json_bytes), "md": sha256_bytes(markdown_bytes)}


def main(argv: Sequence[str] | None = None) -> int:
    """Build the reconciliation packet from the committed reports. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--performance", type=Path, default=Path("reports/runner/performance.json"))
    parser.add_argument(
        "--account", type=Path, default=Path("reports/runner/account_performance.json")
    )
    parser.add_argument(
        "--accounting", type=Path, default=Path("reports/wp11/accounting_factors.json")
    )
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--out-dir", type=Path, default=Path("reports/wp12"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--review-count", type=int, default=compare.TOP_DISAGREEMENT_COUNT)
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the runner code or the spec is not committed",
    )
    args = parser.parse_args(argv)

    spec = load_frozen_calibration_spec(args.spec)  # D66: refused unless FROZEN
    performance = _load_json(args.performance)
    account = _load_json(args.account)
    accounting = _load_json(args.accounting) if args.accounting.is_file() else None
    commit = code_commit(args.repo_root, allow_dirty=args.allow_dirty)
    loads = {factor: load_benchmark(args.repo_root, factor) for factor in sorted(BENCHMARK_PATHS)}
    header: dict[str, Any] = {
        "run_kind": "committed_reports",
        "generated_by": "aiquant.recon.packet",
        "code_commit": commit,
        "code_source_sha256": source_digest(Path(__file__).resolve().parents[1]),
        "inputs": {
            "performance": {
                "path": args.performance.as_posix(),
                "sha256": _digest(args.performance),
                "schema": performance.get("schema"),
                "code_commit": (performance.get("header") or {}).get("code_commit"),
            },
            "account_performance": {
                "path": args.account.as_posix(),
                "sha256": _digest(args.account),
                "schema": account.get("schema"),
                "code_commit": (account.get("header") or {}).get("code_commit"),
            },
            "benchmarks": _benchmark_header_inputs(loads),
            "repo_root": args.repo_root.as_posix(),
        },
    }
    _say(f"code commit {commit}; spec {spec.sha256}")
    for factor, load in sorted(loads.items()):
        _say(f"benchmark {factor}: {load.status} — {load.reason}")
    packet = build_packet(
        performance,
        account,
        spec=spec,
        accounting=accounting,
        header=header,
        benchmarks=loads,
        review_count=args.review_count,
    )
    hashes = write_packet_outputs(packet, args.out_dir)
    months = factor_months(performance)
    _say(
        f"factor-months={len(months)} "
        f"u_r8_months={packet['u_r8_terminal_exposure']['month_count']} "
        f"review_months={packet['review_months']['count']} "
        f"comparison={packet['comparison']['status']}\n"
        f"packet.json sha256={hashes['json']}\n"
        f"packet.md sha256={hashes['md']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
