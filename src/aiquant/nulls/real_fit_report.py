"""The C5 fit report artifact and the FROZEN_v4 spec flip.

Design: ``specs/c5_fit_design.md`` §9 (the artifact) and §10 (the flip).

Two duties, both on top of :mod:`aiquant.nulls.real_fit`:

* **the artifact** — ``reports/gate_c/c5_fit/fit_report.json`` (``c5_moment_fit_report_v1``) and
  its markdown twin, built from the measured panel, the fitted vector and the fitted
  construction's realized moments. Every cell is a class-7 number object or a vector reference; no
  float appears anywhere; the file carries a declared **self-digest** (the SHA-256 of the report's
  canonical JSON with ``fit_report_sha256`` blanked), so the artifact is checkable without being
  self-referential.
* **the flip** — ``specs/search_spec.yaml``, from the version the fit consumed to ``FROZEN_v4``:
  the enumerated leaf fills (``generator.fitted_vector`` among them) written through C0b's
  byte-preserving ``aiquant.search.spec_fill`` machinery, plus the **enumerated header-comment
  refresh** (D141 ruling (1), C0b's escalation 1). The result is staged to ``<spec>.c5-pending``,
  re-loaded through the real loader, hash-checked against the plan and only then committed with
  ``os.replace`` (C0b-19's stage/validate/commit). A spec already at ``FROZEN_v4`` refuses.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.nulls.real_fit import (
    FIT_AMPLITUDES,
    FIT_OCCUPANCIES,
    FIT_PHASES,
    FIT_RUN_DAYS,
    FIT_SIGN_MIXES,
    MIN_PAIR_OVERLAP_DAYS,
    MOMENT_ORDER,
    ZERO_CONDITIONAL_MEAN_REASON,
    CrisisAnalysis,
    FitError,
    FitRefusal,
    FittedVector,
    GridMember,
    PanelMeasurement,
    PanelMoments,
    ShapeBands,
    ShapeStatistics,
    canonical_json,
    render_significant,
    sqrt_decimal,
    tolerance_of,
    vector_sha256,
    within_tolerance,
)
from aiquant.runs.numbers import exact_number_json
from aiquant.search.spec import SearchSpec, parse_search_spec
from aiquant.search.spec_fill import LeafFill, apply_fills

__all__ = [
    "ARTIFACT_DIR",
    "ARTIFACT_JSON_NAME",
    "ARTIFACT_MD_NAME",
    "FIT_VECTOR_KEYS",
    "REPORT_SCHEMA",
    "FlipResult",
    "apply_spec_flip",
    "build_report",
    "fitted_vector_items",
    "fitted_vector_mapping",
    "plan_spec_flip",
    "refresh_header_comment",
    "render_markdown",
    "report_self_digest",
    "spec_fills",
    "write_artifacts",
]

REPORT_SCHEMA: Final = "c5_moment_fit_report_v2"
ARTIFACT_JSON_NAME: Final = "fit_report.json"
ARTIFACT_MD_NAME: Final = "fit_report.md"
ARTIFACT_DIR: Final = "reports/gate_c/c5_fit"

#: The fitted-vector keys, in the declared order the spec leaf publishes.
FIT_VECTOR_KEYS: Final = (
    "instrument_count_fitted",
    "window_days_fitted",
    "return_variance_milli2",
    "return_scale_milli",
    "factor_load_scale",
    "idio_load_scale",
    "factor_channel_sign",
    "shape_period_days",
    "scale_amplitude",
    "scale_occupancy",
    "scale_run_days",
    "scale_phase",
    "scale_sign_mix",
    "per_instrument_scale_sha256",
    "eligible_count_path_sha256",
    "liquidity_dispersion_sha256",
    "entry_exit_rate",
    "zero_conditional_mean",
    "fit_report_sha256",
)

#: The report's own "what this fit does not claim" block (design §8.2).
LIMITS: Final = (
    {
        "limit": "the_declared_construction_carries_the_fixtures_shape",
        "statement": (
            "the fitted generator is the declared W-ZE construction (specs/c5_design.md §4) on its "
            "fixture-scale 8-day channels tiled to the fitted window, re-scaled by the fitted "
            "volatility-scale process and sign-mix (design §19/§21). The fit solves the overall "
            "return scale (the measured pooled variance, exactly), the factor-load scale "
            "(bisection on the measured average pairwise correlation, re-solved per (member, "
            "mix)), the declared factor-channel sign (the measured skew's sign) and the scale "
            "process's four parameters plus the sign-mix (the declared enumerated grid); the "
            "per-instrument scales are the measured ones. It fits no shape beyond the grid's set."
        ),
    },
    {
        "limit": "shape_moment_gaps_are_published_not_bent",
        "statement": (
            "a row whose realized value does not reach the measured one inside the estimator band "
            "is published `within: false` with its gap and its escalation; the rule held while the "
            "shape rows were open (v1/v2/E5) and it is what the closing mechanisms had to satisfy: "
            "at v4 no row is published `within: false`, and no tolerance was ever widened."
        ),
    },
    {
        "limit": "the_shape_work_stops_at_this_mechanism",
        "statement": (
            "the sign-mix is the last shape mechanism commissioned before Gate C (design §21.3). "
            "The v3 grid proved the skew unreachable beside the kurtosis inside the declared "
            "mechanism set; the sign flips move the skew through its band while leaving the second "
            "and fourth moments and the squared-return autocorrelation broadly in place, so the "
            "v4 vector lands every row inside its band. The achievable set and its head are "
            "published in diagnostics.fit_grid.best (each member with its sign-mix), so the "
            "reading is visible in the artifact itself; the controller rules on acceptance before "
            "the certification proceeds."
        ),
    },
    {
        "limit": "the_ledger_rows_are_identities",
        "statement": (
            "eligible_count_path, entry_exit_rate and liquidity_dispersion are the PB2 gate's own "
            "ledger statistics (design R3): the world consumes the gate's ledger verbatim, so "
            "their tolerance is the exact 0."
        ),
    },
    {
        "limit": "no_campaign_and_no_campaign_result_was_read",
        "statement": (
            "the fit measures the frozen releases only; it never runs a campaign, never reads a "
            "campaign result and never touches the sealed holdout (docs/plan_phase0c.md §1 rule 3)."
        ),
    },
)

#: The (title, status) marker prefixes of each header generation the refresh knows how to
#: replace; the sentinel is the first line after the refreshed span in every generation.
_HEADER_MARKERS: Final = (
    ("# AI Quant Phase 0C search_spec v1", "# STATUS: DRAFT_v1 (C0a)."),
    ("# AI Quant Phase 0C search_spec v2", "# STATUS: FROZEN_v2 (C0b -> C5)."),
    (
        "# AI Quant Phase 0C search_spec v3 — FROZEN (C0b's measured freeze, re-issued by C5: the "
        "shape/clustering completion).",
        "# STATUS: FROZEN_v2 (C0b -> C5). The [G p.35] `search` and `certification` blocks are",
    ),
)
_HEADER_SENTINEL_PREFIX: Final = "# Value provenance, classes only:"

_HEADER_TITLE: Final = (
    "# AI Quant Phase 0C search_spec v4 — FROZEN (C0b's measured freeze, re-issued by C5: the "
    "shape/clustering and sign-mix completion)."
)

_HEADER_STATUS_BLOCK: Final = (
    "# STATUS: FROZEN_v4 (C0b -> C5). The [G p.35] `search` and `certification` blocks are",
    "# transcribed verbatim; the PD30-PD52 defaults from plan section 5 are carried with their",
    "# label. The ONLY status on which a campaign may run is FROZEN_v4",
    "# (aiquant.search.spec.FROZEN_STATUS); FROZEN_v1, FROZEN_v2 and FROZEN_v3 are superseded and",
    "# refused. Nothing in this file may change after a campaign result is viewed [G p.3, 25].",
    "#",
    "# THE v4 WRITTEN REASON ([G p.9]: a change receives a new version and an explanation). Two",
    "# items, and nothing else moves:",
    "#",
    "# (1) THE SIGN-MIX COMPLETION of the fitted production construction (the controller's ruling",
    "#     of 2026-10-15: the last shape mechanism commissioned before Gate C). The fitted",
    "#     volatility-scale process gains `scale_sign_mix`, the share of its active days whose",
    "#     whole-row contribution is sign-flipped deterministically in day order. The v3 re-issue",
    "#     left the standardized skew outside its band (the kurtosis/skew trade-off recorded in",
    "#     `diagnostics.fit_grid`); a sign flip leaves the second and fourth moments and the",
    "#     squared-return autocorrelation broadly where they were while it walks the skew through",
    "#     its band, so every PD45 row now sits inside its estimator band and no row is published",
    "#     `within: false`. The mechanism, the declared grid, the measured decoupling and the",
    "#     rho-bar re-solve it required are in specs/c5_fit_design.md §21; the realized rho-bar is",
    "#     matched to the published digits again.",
    "#",
    "# (2) the v3 record is unchanged: the fitted volatility-scale process, the standardized shape",
    "#     reading with its block-resampled bands and the raw pooled kurtosis with its crisis",
    "#     ladder; the C0b measured blocks, the partition lock, MERNE and the pinned certification",
    "#     seed manifest are the records they were.",
    "#",
)


def _decimal_cell(value: Decimal, *, digits: int, source: str) -> dict[str, Any]:
    return {
        "kind": "decimal",
        "decimal": render_significant(value, digits),
        "decimal_is_exact": False,
        "decimal_significant_digits": digits,
        "precision_source": source,
    }


def _root_cell(square: Decimal, *, source: str) -> dict[str, Any]:
    return {
        "kind": "root",
        "root_of": render_significant(square, 25),
        "decimal": render_significant(sqrt_decimal(square), 25),
        "decimal_is_exact": False,
        "decimal_significant_digits": 25,
        "precision_source": source,
    }


def _exact_cell(value: Fraction) -> dict[str, Any]:
    cell: dict[str, Any] = {"kind": "exact"}
    cell.update(exact_number_json(value, max_fraction_chars=200))
    return cell


def _exact_zero() -> dict[str, Any]:
    return {"kind": "exact", "fraction": "0", "decimal": "0", "decimal_is_exact": True}


def _units_of(moment: str) -> str:
    if moment in ("daily_return_sd", "cross_sectional_dispersion"):
        return "milli (1e-3 of a simple return)"
    if moment == "liquidity_dispersion":
        return "USD"
    if moment == "eligible_count_path":
        return "instruments"
    return "dimensionless"


def _moment_pair(
    moment: str, moments: PanelMoments, fitted: PanelMoments
) -> tuple[Decimal, Decimal]:
    """``(measured, fitted)`` decimals of one fitted moment (design §5)."""
    table = {
        "daily_return_sd": ("daily_return_sd_milli", "daily_return_sd_milli"),
        "skew": ("skew", "skew"),
        "kurtosis": ("kurtosis", "kurtosis"),
        "ar1_of_squared_returns": ("ar1_of_squared_returns", "ar1_of_squared_returns"),
        "average_pairwise_correlation": (
            "average_pairwise_correlation",
            "average_pairwise_correlation",
        ),
        "cross_sectional_dispersion": (
            "cross_sectional_dispersion_milli",
            "cross_sectional_dispersion_milli",
        ),
    }
    measured_attr, fitted_attr = table[moment]
    return getattr(moments, measured_attr), getattr(fitted, fitted_attr)


def _ledger_row(moment: str, measurement: PanelMeasurement) -> dict[str, Any]:
    """One PB2-ledger row's cells (an identity: the world consumes the gate's ledger verbatim)."""
    source = (
        "the PB2 gate's ledger, consumed verbatim: eligibility is routed through the gate in every "
        "world and never re-decided (PD45); the fitted world publishes this ledger unchanged"
    )
    if moment == "eligible_count_path":
        cell: dict[str, Any] = {
            "kind": "vector",
            "count": len(measurement.eligible_count_path),
            "sha256": vector_sha256(list(measurement.eligible_count_path)),
            "minimum": min(measurement.eligible_count_path),
            "maximum": max(measurement.eligible_count_path),
        }
    elif moment == "entry_exit_rate":
        cell = _exact_cell(
            Fraction(measurement.entries + measurement.exits, measurement.transitions)
        )
        cell["identity"] = {
            "entries": measurement.entries,
            "exits": measurement.exits,
            "transitions": measurement.transitions,
        }
    else:
        cell = {
            "kind": "vector",
            "count": len(measurement.liquidity_per_instrument),
            "sha256": vector_sha256(
                [render_significant(value, 25) for _, value in measurement.liquidity_per_instrument]
            ),
        }
    return {
        "measured": cell,
        "measured_null_reason": None,
        "fitted": cell,
        "fitted_source": source,
        "tolerance": _exact_zero(),
        "tolerance_null_reason": None,
        "within": True,
    }


def _zero_mean_row() -> dict[str, Any]:
    return {
        "measured": {"kind": "none", "reason": ZERO_CONDITIONAL_MEAN_REASON},
        "measured_null_reason": ZERO_CONDITIONAL_MEAN_REASON,
        "fitted": _exact_zero(),
        "fitted_source": (
            "the fitted construction recentres every row in the declared 50-digit working "
            "precision, so the zero conditional mean holds to that precision; the largest realized "
            "|row sum| is published as diagnostics.zero_mean_residual_max (far below the published "
            "25-digit rendering)"
        ),
        "tolerance": _exact_zero(),
        "tolerance_null_reason": None,
        "within": True,
    }


def _scored_values(
    moment: str,
    moments: PanelMoments,
    fitted: PanelMoments,
    measured_shape: ShapeStatistics,
    fitted_shape: ShapeStatistics,
    bands: ShapeBands,
) -> tuple[Decimal, Decimal, Decimal]:
    """``(measured, fitted, tolerance)`` of one scored row (design §19.1).

    The shape/clustering rows are scored on the refined statistics with their **block-resampled**
    bands; the scale and dependence rows keep the estimator-SE tolerance of design §7 (their
    estimators are not crisis-driven).
    """
    if moment == "kurtosis":
        return (
            measured_shape.standardized_kurtosis,
            fitted_shape.standardized_kurtosis,
            bands.standardized_kurtosis,
        )
    if moment == "skew":
        return (
            measured_shape.standardized_skew,
            fitted_shape.standardized_skew,
            bands.standardized_skew,
        )
    if moment == "ar1_of_squared_returns":
        return (
            measured_shape.pooled_ar1_raw,
            fitted_shape.pooled_ar1_raw,
            bands.pooled_ar1_raw,
        )
    measured, fitted_value = _moment_pair(moment, moments, fitted)
    return measured, fitted_value, tolerance_of(moment, moments)


def _measured_row(
    moment: str,
    moments: PanelMoments,
    fitted: PanelMoments,
    measured: Decimal,
    fitted_value: Decimal,
    tolerance: Decimal,
    within: bool,
) -> dict[str, Any]:
    count = moments.observation_count
    if moment == "daily_return_sd":
        measured_cell = _root_cell(
            moments.variance_decimal * 1000 * 1000,
            source=f"pooled population variance at n = {count} eligible instrument-day returns",
        )
        fitted_cell = _root_cell(
            fitted.variance_decimal * 1000 * 1000,
            source="realized on the declared W-ZE construction at the fitted parameters",
        )
        band = _decimal_cell(tolerance, digits=30, source=f"sd SE: sd/sqrt(2n), n = {count}")
    elif moment == "skew":
        measured_cell = _decimal_cell(
            measured,
            digits=25,
            source=(
                "STANDARDIZED pooled population skewness (each instrument's returns divided by "
                f"its own population sd; design §19.1) at n = {count}; the raw pooled skewness "
                f"{render_significant(moments.skew, 25)} is published in the diagnostics"
            ),
        )
        fitted_cell = _decimal_cell(
            fitted_value,
            digits=25,
            source="realized on the fitted construction (the same standardized convention)",
        )
        band = _decimal_cell(
            tolerance,
            digits=30,
            source="block-resampled SD (7-day synchronized blocks; design §19.1)",
        )
    elif moment == "kurtosis":
        measured_cell = _decimal_cell(
            measured,
            digits=25,
            source=(
                "STANDARDIZED pooled population raw kurtosis (each instrument's returns divided "
                "by its own population sd; design §19.1) at n = "
                f"{moments.observation_count}; the raw pooled kurtosis "
                f"{render_significant(moments.kurtosis, 25)} is published in the diagnostics with "
                "its crisis ladder"
            ),
        )
        fitted_cell = _decimal_cell(
            fitted_value,
            digits=25,
            source="realized on the fitted construction (the same standardized convention)",
        )
        band = _decimal_cell(
            tolerance,
            digits=30,
            source="block-resampled SD (7-day synchronized blocks; design §19.1)",
        )
    elif moment == "ar1_of_squared_returns":
        measured_cell = _decimal_cell(
            measured,
            digits=25,
            source=(
                "observation-weighted pooled AR(1) of centred squared returns over "
                f"{moments.consecutive_pairs} calendar-consecutive pairs (the v2 convention, "
                "unchanged; the per-instrument median is published in the diagnostics)"
            ),
        )
        fitted_cell = _decimal_cell(
            fitted_value, digits=25, source="realized on the fitted construction"
        )
        band = _decimal_cell(
            tolerance,
            digits=30,
            source="block-resampled SD (7-day synchronized blocks; design §19.1)",
        )
    elif moment == "average_pairwise_correlation":
        measured_cell = _decimal_cell(
            measured,
            digits=25,
            source=(
                f"mean over {moments.pair_count} instrument pairs with at least "
                f"{MIN_PAIR_OVERLAP_DAYS} common eligible days "
                f"({moments.pairs_dropped} pairs dropped for too little overlap)"
            ),
        )
        fitted_cell = _decimal_cell(
            fitted_value, digits=25, source="realized on the fitted construction"
        )
        band = _decimal_cell(
            tolerance, digits=30, source=f"mean of per-pair SEs over {moments.pair_count} pairs"
        )
    elif moment == "cross_sectional_dispersion":
        measured_cell = _decimal_cell(
            measured,
            digits=25,
            source=(
                f"population sd across {moments.instrument_count} instruments of their own "
                "daily-return sd (milli); the labelled alternative (sd of the per-instrument "
                "MEANS) is " + render_significant(moments.mean_dispersion_milli, 25)
            ),
        )
        fitted_cell = _decimal_cell(
            fitted_value, digits=25, source="realized on the fitted construction"
        )
        band = _decimal_cell(
            tolerance,
            digits=30,
            source=f"sd-of-an-sd SE: dispersion/sqrt(2N), N = {moments.instrument_count}",
        )
    else:
        raise FitError(FitRefusal.UNKNOWN_MOMENT, moment)
    return {
        "measured": measured_cell,
        "measured_null_reason": None,
        "fitted": fitted_cell,
        "fitted_source": "the declared W-ZE construction at the fitted parameters (design §8.1)",
        "tolerance": band,
        "tolerance_null_reason": None,
        "within": within,
    }


def fitted_vector_mapping(vector: FittedVector, *, fit_report_sha256: str) -> dict[str, str]:
    """The fitted vector as the declared key/value block (design §8)."""
    return {
        "instrument_count_fitted": str(vector.instrument_count),
        "window_days_fitted": str(vector.window_days),
        "return_variance_milli2": render_significant(vector.return_variance_milli2, 25),
        "return_scale_milli": render_significant(vector.return_scale_milli, 25),
        "factor_load_scale": render_significant(vector.factor_load_scale, 25),
        "idio_load_scale": render_significant(vector.idio_load_scale, 25),
        "factor_channel_sign": vector.factor_channel_sign,
        "shape_period_days": str(vector.shape_period_days),
        "scale_amplitude": render_significant(vector.scale_amplitude, 25),
        "scale_occupancy": render_significant(vector.scale_occupancy, 25),
        "scale_run_days": str(vector.scale_run_days),
        "scale_phase": str(vector.scale_phase),
        "scale_sign_mix": render_significant(vector.scale_sign_mix, 25),
        "per_instrument_scale_sha256": vector.per_instrument_scale_sha256,
        "eligible_count_path_sha256": vector.eligible_count_path_sha256,
        "liquidity_dispersion_sha256": vector.liquidity_dispersion_sha256,
        "entry_exit_rate": str(vector.entry_exit_rate),
        "zero_conditional_mean": "enforced_exactly",
        "fit_report_sha256": fit_report_sha256,
    }


def fitted_vector_items(mapping: Mapping[str, str]) -> tuple[str, ...]:
    """The spec leaf's list value: ``key=value`` items in the declared order.

    Raises:
        FitRefusal: a declared key is absent (the leaf is never written incomplete).
    """
    missing = [key for key in FIT_VECTOR_KEYS if key not in mapping]
    if missing:
        raise FitError(FitRefusal.FITTED_VECTOR_INCOMPLETE, f"missing keys {missing}")
    return tuple(f"{key}={mapping[key]}" for key in FIT_VECTOR_KEYS)


def report_self_digest(report: Mapping[str, Any]) -> str:
    """The declared self-digest: the canonical JSON with ``fit_report_sha256`` blanked."""
    clone: dict[str, Any] = json.loads(json.dumps(report))
    clone["generator_fitted_vector"]["fit_report_sha256"] = ""
    return hashlib.sha256(canonical_json(clone).encode("ascii")).hexdigest()


def build_report(
    *,
    measurement: PanelMeasurement,
    moments: PanelMoments,
    vector: FittedVector,
    fitted_moments: PanelMoments,
    measured_shape: ShapeStatistics,
    fitted_shape: ShapeStatistics,
    grid: Sequence[GridMember],
    zero_mean_residual_max: Decimal,
    bands: ShapeBands,
    crisis: CrisisAnalysis,
    spec_path: str,
    spec_status: str,
    spec_sha256: str,
    region: Mapping[str, Any],
    inputs: Sequence[Mapping[str, Any]],
    counts: Mapping[str, Any],
    precision: Mapping[str, Any],
    run_record: Mapping[str, Any],
    escalations: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Assemble the ``c5_moment_fit_report_v2`` mapping, self-digest filled (design §9/§19)."""
    rows: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for moment in MOMENT_ORDER:
        if moment == "zero_conditional_mean":
            rows.append({"moment": moment, "units": "dimensionless", **_zero_mean_row()})
            continue
        if moment in ("eligible_count_path", "entry_exit_rate", "liquidity_dispersion"):
            rows.append(
                {"moment": moment, "units": _units_of(moment), **_ledger_row(moment, measurement)}
            )
            continue
        measured, fitted_value, tolerance = _scored_values(
            moment, moments, fitted_moments, measured_shape, fitted_shape, bands
        )
        within = within_tolerance(fitted_value, measured, tolerance)
        rows.append(
            {
                "moment": moment,
                "units": _units_of(moment),
                **_measured_row(
                    moment, moments, fitted_moments, measured, fitted_value, tolerance, within
                ),
            }
        )
        if not within:
            gaps.append(
                {
                    "moment": moment,
                    "fitted_minus_measured": render_significant(fitted_value - measured, 25),
                    "tolerance": render_significant(tolerance, 25),
                    "escalation": "E5",
                }
            )
    mapping = fitted_vector_mapping(vector, fit_report_sha256="")
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "provenance": {
            "spec_path": spec_path,
            "spec_status": spec_status,
            "spec_sha256": spec_sha256,
            "region": dict(region),
            "inputs": [dict(pin) for pin in inputs],
            "counts": dict(counts),
            "precision": dict(precision),
            "run": dict(run_record),
        },
        "generator_fitted_vector": mapping,
        "rows": rows,
        "gaps": gaps,
        "vectors": {
            "eligible_count_path": list(measurement.eligible_count_path),
            "liquidity_per_instrument": [
                [instrument, render_significant(value, 25)]
                for instrument, value in measurement.liquidity_per_instrument
            ],
            "liquidity_per_day": [
                render_significant(value, 25) for value in measurement.liquidity_per_day
            ],
            "per_instrument_scale_milli": [
                [instrument, render_significant(value, 25)]
                for instrument, value in vector.per_instrument_scale_milli
            ],
        },
        "diagnostics": {
            "revision": "v2: the shape rows are scored on the standardized pool with block-"
            "resampled bands (design §19.1)",
            "standardized_quantiles": [
                {
                    "level": level,
                    "measured": render_significant(measured_value, 25),
                    "fitted": render_significant(fitted_value, 25),
                    "band": render_significant(band, 25),
                    "within": within_tolerance(fitted_value, measured_value, band),
                }
                for (level, measured_value), (_, fitted_value), (_, band) in zip(
                    measured_shape.quantiles,
                    fitted_shape.quantiles,
                    bands.quantiles,
                    strict=True,
                )
            ],
            "per_instrument_ar1_median": {
                "measured": render_significant(measured_shape.per_instrument_ar1_median, 25),
                "fitted": render_significant(fitted_shape.per_instrument_ar1_median, 25),
                "instruments": measured_shape.instrument_ar1_count,
            },
            "raw_pooled_kurtosis": {
                "measured": render_significant(measured_shape.raw_kurtosis, 25),
                "fitted": render_significant(fitted_shape.raw_kurtosis, 25),
                "band": render_significant(bands.raw_kurtosis, 25),
                "crisis": {
                    "top_day": crisis.top_day,
                    "top_day_share": render_significant(crisis.top_day_share, 25),
                    "top_shares": [
                        {"days": days, "share": render_significant(share, 25)}
                        for days, share in crisis.top_shares
                    ],
                    "excluded_ladder": [
                        {"excluded": excluded, "kurtosis": render_significant(value, 25)}
                        for excluded, value in crisis.excluded_ladder
                    ],
                },
            },
            "fit_grid": {
                "declared": {
                    "amplitudes": list(FIT_AMPLITUDES),
                    "occupancies": list(FIT_OCCUPANCIES),
                    "run_days": list(FIT_RUN_DAYS),
                    "phases": list(FIT_PHASES),
                    "sign_mixes": list(FIT_SIGN_MIXES),
                },
                "members": len(grid),
                "best": [
                    {
                        "amplitude": render_significant(member.amplitude, 25),
                        "occupancy": render_significant(member.occupancy, 25),
                        "run_days": member.run_days,
                        "phase": member.phase,
                        "sign_mix": render_significant(member.sign_mix, 25),
                        "standardized_kurtosis": render_significant(
                            member.standardized_kurtosis, 25
                        ),
                        "standardized_skew": render_significant(member.standardized_skew, 25),
                        "pooled_ar1_raw": render_significant(member.pooled_ar1_raw, 25),
                        "score": render_significant(member.score, 25),
                    }
                    for member in grid[:5]
                ],
                "note": (
                    "the declared grid is the achievable-range evidence: a scored target no "
                    "member reaches is visible here, never hidden by a widened tolerance; every "
                    "member carries its sign-mix and the factor-load scale solving the measured "
                    "average pairwise correlation for that (member, mix) pair"
                ),
            },
            "zero_mean_residual_max": render_significant(zero_mean_residual_max, 25),
            "per_instrument_scale_milli_count": len(vector.per_instrument_scale_milli),
            "bootstrap": {
                "repetitions": bands.repetitions,
                "block_days": bands.block_days,
                "seed": bands.seed,
            },
        },
        "limits": [dict(item) for item in LIMITS],
        "escalations": [dict(item) for item in escalations],
    }
    report["generator_fitted_vector"]["fit_report_sha256"] = report_self_digest(report)
    return report


def _cell_text(cell: Mapping[str, Any]) -> str:
    kind = cell.get("kind")
    if kind == "none":
        return f"null ({cell['reason']})"
    if kind == "vector":
        return f"vector[{cell['count']}] sha256 `{cell['sha256']}`"
    if kind == "exact":
        return f"`{cell['fraction']}`"
    if kind == "root":
        return f"`{cell['decimal']}` (root)"
    return f"`{cell['decimal']}`"


def render_markdown(report: Mapping[str, Any]) -> str:
    """The human twin of the report (design §9)."""
    lines: list[str] = []
    provenance = report["provenance"]
    lines.append("# C5 REAL FIT — the PD45 measured panel and the fitted generator vector")
    lines.append("")
    lines.append(f"- schema: `{report['schema']}`")
    lines.append(
        f"- spec: `{provenance['spec_path']}` ({provenance['spec_status']}, canonical sha256 "
        f"`{provenance['spec_sha256']}`)"
    )
    region = provenance["region"]
    lines.append(
        f"- region: {region['first_discovery_date']} .. {region['discovery_end']} "
        f"({region['panel_days']} decision days, {region['transitions']} transitions)"
    )
    lines.append(f"- self-digest: `{report['generator_fitted_vector']['fit_report_sha256']}`")
    lines.append("")
    lines.append("## Inputs (re-hashed before use)")
    lines.append("")
    lines.append("| role | path | sha256 | bytes |")
    lines.append("|---|---|---|---|")
    lines.extend(
        f"| `{pin['role']}` | `{pin['path']}` | `{pin['sha256']}` | {pin['byte_size']} |"
        for pin in provenance["inputs"]
    )
    lines.append("")
    lines.append("## The ten rows (measured / fitted / tolerance / within)")
    lines.append("")
    lines.append("| moment | units | measured | fitted | tolerance | within |")
    lines.append("|---|---|---|---|---|---|")
    lines.extend(
        f"| `{row['moment']}` | {row['units']} | {_cell_text(row['measured'])} | "
        f"{_cell_text(row['fitted'])} | {_cell_text(row['tolerance'])} | {row['within']} |"
        for row in report["rows"]
    )
    lines.append("")
    lines.append("## The fitted vector")
    lines.append("")
    for key, value in report["generator_fitted_vector"].items():
        lines.append(f"- `{key}` = `{value}`")
    lines.append("")
    if report["gaps"]:
        lines.append("## Gaps (published, not bent)")
        lines.append("")
        lines.extend(
            f"- `{gap['moment']}`: fitted - measured = {gap['fitted_minus_measured']} vs "
            f"tolerance {gap['tolerance']} (escalation {gap['escalation']})"
            for gap in report["gaps"]
        )
        lines.append("")
    lines.append("## Limits and escalations")
    lines.append("")
    lines.extend(f"- **{limit['limit']}** — {limit['statement']}" for limit in report["limits"])
    lines.extend(
        f"- **{escalation['id']}** — {escalation['statement']}"
        for escalation in report["escalations"]
    )
    lines.append("")
    lines.append(
        "No float appears in this report; every number is an exact fraction, a declared-precision "
        "decimal or a count (design §6)."
    )
    lines.append("")
    return "\n".join(lines)


def write_artifacts(
    *, out_dir: Path, report: Mapping[str, Any], markdown: str
) -> tuple[Path, Path]:
    """Write both artifacts atomically and return their paths (design §9)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / ARTIFACT_JSON_NAME
    md_path = out_dir / ARTIFACT_MD_NAME
    json_text = json.dumps(report, indent=1, sort_keys=True, ensure_ascii=True) + "\n"
    _atomic_write(json_path, json_text)
    _atomic_write(md_path, markdown)
    return json_path, md_path


def _atomic_write(path: Path, text: str) -> None:
    pending = path.with_suffix(path.suffix + ".pending")
    pending.write_text(text, encoding="utf-8")
    os.replace(pending, path)


# ------------------------------------------------------------------- the FROZEN_v4 flip
def refresh_header_comment(text: str) -> str:
    """The enumerated header refresh (D141 ruling (1)); nothing else in the file is touched.

    Raises:
        FitRefusal: a marker is missing or ambiguous (the flip refuses a text it cannot attribute).
    """
    lines = text.split("\n")
    matches = [
        (_unique_prefix(lines, title), _unique_prefix(lines, status))
        for title, status in _HEADER_MARKERS
    ]
    # exactly one generation's markers are present (a marker present twice is refused above)
    present = [
        (title_index, status_index)
        for title_index, status_index in matches
        if title_index != -1 and status_index != -1
    ]
    if len(present) != 1:
        raise FitError(
            FitRefusal.HEADER_MARKER_NOT_UNIQUE,
            f"{len(present)} header generations matched; the refresh needs exactly one",
        )
    title_index, status_index = present[0]
    sentinel_index = _unique_prefix(lines, _HEADER_SENTINEL_PREFIX)
    if not (title_index < status_index < sentinel_index):
        raise FitError(
            FitRefusal.HEADER_SHAPE_UNSUPPORTED,
            "the header markers are not in the expected order (title < STATUS < provenance)",
        )
    return "\n".join(
        [
            *lines[:title_index],
            _HEADER_TITLE,
            *lines[title_index + 1 : status_index],
            *_HEADER_STATUS_BLOCK,
            *lines[sentinel_index:],
        ]
    )


def _unique_prefix(lines: Sequence[str], prefix: str) -> int:
    """The unique line index starting with ``prefix``, or -1 when the prefix is absent.

    Raises:
        FitError: the prefix matches more than one line (the refresh refuses an ambiguous text).
    """
    matches = [index for index, line in enumerate(lines) if line.startswith(prefix)]
    if len(matches) > 1:
        raise FitError(
            FitRefusal.HEADER_MARKER_NOT_UNIQUE,
            f"{prefix!r} matches {len(matches)} lines; the refresh needs at most one",
        )
    return matches[0] if matches else -1


def spec_fills(report: Mapping[str, Any]) -> tuple[LeafFill, ...]:
    """The enumerated leaf fills of the v4 flip (design §21), in a deterministic order."""
    mapping = {key: str(value) for key, value in report["generator_fitted_vector"].items()}
    digest = mapping["fit_report_sha256"]
    return (
        LeafFill(
            path="metadata.spec_version",
            value="4",
            source="[G p.9]; PD45; D141",
            note=(
                "v4 (C5's sign-mix completion, design §21): the fitted volatility-scale process "
                "gains its sign-mix parameter, which closes the skew row the v3 re-issue left "
                "outside its band; v3 was the shape/clustering completion, v2 the fitted-generator "
                "re-issue, v1 the C0b measured freeze."
            ),
        ),
        LeafFill(
            path="metadata.status",
            value="FROZEN_v4",
            source="[G p.9]; PD45; [G p.3, 35]",
            note=(
                "FROZEN_v4 (C5): the written reason [G p.9] is (1) generator.fitted_vector "
                "re-filled from the C5 fit on the locked discovery region (PD45; "
                f"reports/gate_c/c5_fit/{ARTIFACT_JSON_NAME}, sha256 {digest}) with the sign-mix "
                "parameter added and every row inside its estimator band, and (2) the header "
                "comment refreshed (D141 ruling (1)). The C0b measured blocks are unchanged; "
                "FROZEN_v1, FROZEN_v2 and FROZEN_v3 are superseded and the only status a campaign "
                "may run on is FROZEN_v4."
            ),
        ),
        LeafFill(
            path="metadata.c0a_draft_scope",
            value=(
                "c0b_complete_partition_locked_merne_measured_certification_manifest_pinned_"
                "c5_generator_vector_filled"
            ),
            source="[G p.21, 35]; PD45; docs/plan_phase0c.md C0",
            note=(
                "C0b's measured blocks are filled (partition lock, MERNE, the certification seed "
                "manifest) and C5's fit fills generator.fitted_vector; the fit report "
                f"(reports/gate_c/c5_fit/{ARTIFACT_JSON_NAME}, sha256 {digest}) publishes every "
                "measured value, fitted value and per-moment tolerance."
            ),
        ),
        LeafFill(
            path="generator.fitted_vector",
            value_items=fitted_vector_items(mapping),
            source=(
                "PD45 (frozen by the controller 2026-10-11, user review pending; "
                "docs/plan_phase0c.md section 5); [G p.24]"
            ),
            note=(
                "Fitted by C5 on the locked discovery-region panel (the PB2 gate's ledger and the "
                "PB5 klines release); every measured value, fitted value and per-moment tolerance "
                f"is published in reports/gate_c/c5_fit/{ARTIFACT_JSON_NAME} (sha256 {digest}). "
                "The construction is the declared W-ZE shape (specs/c5_design.md §4/§5.2) with "
                "C5's fitted volatility-scale process and sign-mix (design §19/§21); "
                "every row reaches the measured value inside its estimator band, so no row is "
                "published within=false and no escalation remains open on this vector."
            ),
        ),
        LeafFill(
            path="unresolved.c0b_measured_blocks",
            value="c0b_complete_and_c5_generator_vector_filled_no_unresolved_leaf_remains",
            source="docs/plan_phase0c.md C0; PD45; D141",
            note=(
                "C0b completed the partition lock, MERNE and the certification seed manifest; C5 "
                "filled generator.fitted_vector (the row's earlier text described the pre-C5 state "
                "and is superseded here). No leaf of this spec is unresolved."
            ),
        ),
    )


def plan_spec_flip(spec_text: str, report: Mapping[str, Any]) -> str:
    """The full planned v4 text: header refresh first, then the leaf fills (byte-preserving)."""
    return apply_fills(refresh_header_comment(spec_text), spec_fills(report))


@dataclass(frozen=True, slots=True)
class FlipResult:
    """The flip's outcome: the canonical hashes before/after and the filled paths."""

    before_sha256: str
    after_sha256: str
    filled_paths: tuple[str, ...]


def apply_spec_flip(
    spec_path: Path, report: Mapping[str, Any], *, spec: SearchSpec | None = None
) -> FlipResult:
    """Stage, validate and commit the flip (C0b-19's stage/validate/commit).

    Raises:
        FitRefusal: the spec is missing, already ``FROZEN_v4``, or the staged text does not reload
            with the planned canonical hash.
    """
    from aiquant.search.spec import load_search_spec

    if not spec_path.is_file():
        raise FitError(FitRefusal.SPEC_MISSING, str(spec_path))
    current = spec if spec is not None else load_search_spec(spec_path)
    if current.value("metadata.status") == "FROZEN_v4":
        raise FitError(
            FitRefusal.FROZEN_SPEC_ALREADY_V4,
            f"{spec_path}: already FROZEN_v4 (canonical {current.sha256}); a spec change needs a "
            "new version, never a second run of this flip",
        )
    planned = plan_spec_flip(spec_path.read_text(encoding="utf-8"), report)
    staged_spec = parse_search_spec(planned)
    if staged_spec.value("metadata.status") != "FROZEN_v4":
        raise FitError(FitRefusal.STAGED_SPEC_INVALID, "the staged text is not FROZEN_v4")
    pending = spec_path.with_suffix(spec_path.suffix + ".c5-pending")
    pending.write_text(planned, encoding="utf-8")
    try:
        reloaded = load_search_spec(pending)
        if reloaded.sha256 != staged_spec.sha256:
            raise FitError(
                FitRefusal.STAGED_SPEC_INVALID,
                f"the staged file hashes {reloaded.sha256}, not the planned {staged_spec.sha256}",
            )
        os.replace(pending, spec_path)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    written = load_search_spec(spec_path)
    if written.sha256 != staged_spec.sha256:
        raise FitError(
            FitRefusal.STAGED_SPEC_INVALID,
            "the committed text does not hash to the planned canonical value",
        )
    return FlipResult(
        before_sha256=current.sha256,
        after_sha256=written.sha256,
        filled_paths=tuple(fill.path for fill in spec_fills(report)),
    )
