"""Percent to decimal exactly once (WP12 plan: single percent->decimal conversion; FR11).

``07_units.yaml`` pins the proof: a percent input converted once and the decimal twin give identical
metrics, while a double conversion differs — so the conversion is detectable and cannot silently
happen twice.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

UNITS = fx.load("07_units.yaml")
INPUTS = fx.load("00_inputs.yaml")


def test_conversion_matches_the_fixture_values() -> None:
    """``2.5 -> 0.025``, ``-1 -> -0.01``, ``0.5 -> 0.005``, ``1 -> 0.01``, ``0.125 -> 0.00125``."""
    converted = compare.percent_to_decimal(fx.series(UNITS["percent_input"]["values"]))
    assert list(converted) == [fx.fraction(node) for node in UNITS["converted_decimal"]["values"]]
    assert list(converted) == [fx.fraction(node) for node in UNITS["decimal_twin"]["values"]]
    assert UNITS["converted_decimal"]["conversions_applied"] == 1


@pytest.mark.parametrize("side", ["percent_input", "decimal_twin"])
def test_metrics_are_identical_from_both_inputs(side: str) -> None:
    """The single-conversion proof: identical metrics from the percent input and the twin (FR11)."""
    values = (
        list(compare.percent_to_decimal(fx.series(UNITS["percent_input"]["values"])))
        if side == "percent_input"
        else fx.series(UNITS["decimal_twin"]["values"])
    )
    benchmark = fx.series(INPUTS["unit_case"]["benchmark"]["values"])
    expected = (
        UNITS["metrics_from_percent_input"]
        if side == "percent_input"
        else UNITS["metrics_from_decimal_twin"]
    )
    fx.assert_metric("mean_candidate", compare.mean(values), expected["mean_candidate"])
    fx.assert_metric("mean_benchmark", compare.mean(benchmark), expected["mean_benchmark"])
    fx.assert_metric("mean_ratio", compare.mean_ratio(values, benchmark), expected["mean_ratio"])
    fx.assert_sd("sd_candidate", compare.sample_variance(values), expected["sd_candidate"])
    fx.assert_sd("sd_benchmark", compare.sample_variance(benchmark), expected["sd_benchmark"])
    fx.assert_metric("vol_ratio", compare.vol_ratio(values, benchmark), expected["vol_ratio"])
    fx.assert_metric("correlation", compare.correlation(values, benchmark), expected["correlation"])
    estimate = compare.ols(values, benchmark)
    assert isinstance(estimate, compare.Ols)
    assert estimate.beta == fx.fraction(expected["beta"])
    assert estimate.alpha == fx.fraction(expected["alpha"])


def test_the_percent_and_twin_metrics_are_equal_to_each_other() -> None:
    """``single_conversion_proof.metrics_equal``: the two inputs agree metric by metric."""
    assert UNITS["single_conversion_proof"]["metrics_equal"] is True
    percent = list(compare.percent_to_decimal(fx.series(UNITS["percent_input"]["values"])))
    twin = fx.series(UNITS["decimal_twin"]["values"])
    assert percent == twin
    benchmark = fx.series(INPUTS["unit_case"]["benchmark"]["values"])
    assert compare.ols(percent, benchmark) == compare.ols(twin, benchmark)
    assert compare.correlation(percent, benchmark) == compare.correlation(twin, benchmark)


def test_the_double_conversion_is_detectable() -> None:
    """Dividing twice gives the fixture's mutation: beta ``1/416``, not ``25/104`` (FR11)."""
    once = compare.percent_to_decimal(fx.series(UNITS["percent_input"]["values"]))
    twice = compare.percent_to_decimal(once)
    benchmark = fx.series(INPUTS["unit_case"]["benchmark"]["values"])
    mutation = UNITS["double_conversion_mutation"]
    assert list(twice) == fx.series(mutation["values"])
    assert compare.mean(twice) == fx.fraction(mutation["metrics"]["mean_candidate"])
    assert compare.mean_ratio(twice, benchmark) == fx.fraction(mutation["metrics"]["mean_ratio"])
    estimate = compare.ols(twice, benchmark)
    assert isinstance(estimate, compare.Ols)
    assert estimate.beta == fx.fraction(mutation["metrics"]["beta"])
    once_estimate = compare.ols(once, benchmark)
    assert isinstance(once_estimate, compare.Ols)
    assert once_estimate.beta != estimate.beta
    assert mutation["differs_from_single_conversion"] is True
    assert Fraction(1, 416) != Fraction(25, 104)
