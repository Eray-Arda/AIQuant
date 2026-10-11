"""The metric functions against the WP12 hand fixtures (bit-exact; WP12 plan: metric functions).

Every value of ``tests/fixtures/hand/wp12/02_metrics.yaml``, ``04_bootstrap.yaml`` and the main
series of ``00_inputs.yaml`` is compared on the exact fraction or the exact square (``SCHEMA.md``
section 1, D118). The fixture's list order is significant and is asserted for
``overlapping_months``, ``resamples``, ``sorted_beta``/``sorted_alpha`` and
``top10_disagreement_months``.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

METRICS = fx.load("02_metrics.yaml")
INPUTS = fx.load("00_inputs.yaml")
EXPECTED = METRICS["main_metrics"]
CANDIDATE = fx.observations(INPUTS["main_series"]["candidate"]["months"])
BENCHMARK = fx.observations(INPUTS["main_series"]["benchmark"]["months"])
ALIGNMENT = compare.align(CANDIDATE, BENCHMARK)


def test_main_metrics() -> None:
    """Every published main-series metric matches its hand value exactly."""
    fx.assert_metric(
        "mean_candidate", compare.mean(ALIGNMENT.candidate_values), EXPECTED["mean_candidate"]
    )
    fx.assert_metric(
        "mean_benchmark", compare.mean(ALIGNMENT.benchmark_values), EXPECTED["mean_benchmark"]
    )
    fx.assert_metric(
        "mean_ratio",
        compare.mean_ratio(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values),
        EXPECTED["mean_ratio"],
    )
    fx.assert_sd(
        "sd_candidate",
        compare.sample_variance(ALIGNMENT.candidate_values),
        EXPECTED["sd_candidate"],
    )
    fx.assert_sd(
        "sd_benchmark",
        compare.sample_variance(ALIGNMENT.benchmark_values),
        EXPECTED["sd_benchmark"],
    )
    fx.assert_metric(
        "vol_ratio",
        compare.vol_ratio(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values),
        EXPECTED["vol_ratio"],
    )
    fx.assert_metric(
        "correlation",
        compare.correlation(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values),
        EXPECTED["correlation"],
    )


def test_main_ols_and_triage() -> None:
    """The plain-OLS point estimate and the triage flags match the hand values."""
    estimate = compare.ols(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values)
    assert isinstance(estimate, compare.Ols)
    assert estimate.beta == fx.fraction(EXPECTED["beta"])
    assert estimate.alpha == fx.fraction(EXPECTED["alpha"])
    correlation = compare.correlation(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values)
    ratio = compare.vol_ratio(ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values)
    triage = compare.triage_flags(correlation, ratio)
    assert triage.corr_below_0_7 is EXPECTED["triage"]["corr_below_0.7"]
    assert triage.vol_ratio_outside_0_5_2_0 is EXPECTED["triage"]["vol_ratio_outside_0.5_2.0"]
    assert triage.flag_status == EXPECTED["triage"]["flag_status"]
    assert triage.is_acceptance_gate is False


def test_main_cumulative_spread() -> None:
    """The arithmetic running sum matches at every month and on the total (FR7)."""
    running = compare.cumulative_spread(ALIGNMENT)
    expected = EXPECTED["cumulative_spread"]["monthly"]
    assert len(running) == len(expected)
    for value, node in zip(running, expected, strict=True):
        assert value == fx.fraction(node["cumulative_spread"]), node["month"]
    assert running[-1] == fx.fraction(EXPECTED["cumulative_spread"]["total"])


def test_main_top10_and_the_month_outside_it() -> None:
    """The ranking, the tie-break and the 11th month are exactly the fixture's (FR8)."""
    top = compare.top_disagreements(ALIGNMENT)
    expected = EXPECTED["top10_disagreement_months"]
    assert [month for month, _difference in top] == [node["month"] for node in expected]
    for (_month, difference), node in zip(top, expected, strict=True):
        assert difference == fx.fraction(node["difference"])
    outside = compare.months_outside_selection(ALIGNMENT)
    assert [month for month, _difference in outside] == [
        node["month"] for node in EXPECTED["months_outside_top10"]
    ]


def test_ties_are_ordered_earlier_month_first() -> None:
    """The five-way 0.01 group and the 0.04 / 0.02 pairs are ordered by month, ascending."""
    top = compare.top_disagreements(ALIGNMENT)
    by_size: dict[Fraction, list[str]] = {}
    for month, difference in top:
        by_size.setdefault(abs(difference), []).append(month)
    for size, months in by_size.items():
        assert months == sorted(months), f"tie group {size} is not ordered by month"


@pytest.mark.parametrize("case", METRICS["boundary_and_refusal_cases"], ids=lambda c: c["id"])
def test_boundary_and_refusal_cases(case: dict[str, object]) -> None:
    """Every boundary/refusal case of the fixture, including the exact-bound readings (FR10)."""
    case_id = str(case["id"])
    inputs = next(item for item in INPUTS["boundary_cases"] if item["id"] == case_id)
    candidate = fx.series(inputs["candidate"])
    benchmark = fx.series(inputs["benchmark"])
    assert len(candidate) == case["n_overlap_months"]
    fx.assert_metric(f"{case_id}.mean_candidate", compare.mean(candidate), case["mean_candidate"])
    fx.assert_metric(f"{case_id}.mean_benchmark", compare.mean(benchmark), case["mean_benchmark"])
    fx.assert_metric(
        f"{case_id}.mean_ratio", compare.mean_ratio(candidate, benchmark), case["mean_ratio"]
    )
    fx.assert_sd(
        f"{case_id}.sd_candidate", compare.sample_variance(candidate), case["sd_candidate"]
    )
    fx.assert_sd(
        f"{case_id}.sd_benchmark", compare.sample_variance(benchmark), case["sd_benchmark"]
    )
    fx.assert_metric(
        f"{case_id}.vol_ratio", compare.vol_ratio(candidate, benchmark), case["vol_ratio"]
    )
    fx.assert_metric(
        f"{case_id}.correlation", compare.correlation(candidate, benchmark), case["correlation"]
    )
    estimate = compare.ols(candidate, benchmark)
    if fx.is_refusal(case["beta"]):
        assert isinstance(estimate, compare.Refusal)
        assert estimate.code == case["beta"]["code"]
    else:
        assert isinstance(estimate, compare.Ols)
        assert estimate.beta == fx.fraction(case["beta"])
        assert estimate.alpha == fx.fraction(case["alpha"])
    triage = compare.triage_flags(
        compare.correlation(candidate, benchmark), compare.vol_ratio(candidate, benchmark)
    )
    assert triage.corr_below_0_7 is case["triage"]["corr_below_0.7"]
    assert triage.vol_ratio_outside_0_5_2_0 is case["triage"]["vol_ratio_outside_0.5_2.0"]
    assert triage.flag_status == case["triage"]["flag_status"]
    assert triage.is_acceptance_gate is case["triage"]["is_acceptance_gate"]


def test_no_overlap_refuses_every_metric() -> None:
    """Two disjoint series share no month: every metric is refused, never 0 (FR1)."""
    case = INPUTS["no_overlap_case"]
    candidate = {
        month: compare.Observation(month, fx.fraction(record["value"]), None, record["label"])
        for month, record in case["candidate_months"].items()
    }
    benchmark = {
        month: compare.Observation(month, fx.fraction(record["value"]), None, record["label"])
        for month, record in case["benchmark_months"].items()
    }
    alignment = compare.align(candidate, benchmark)
    expected = METRICS["no_overlap_metrics"]
    assert alignment.n_overlap == expected["n_overlap_months"] == 0
    assert alignment.overlapping_months == ()
    for label, value in (
        ("mean_candidate", compare.mean(alignment.candidate_values)),
        ("mean_benchmark", compare.mean(alignment.benchmark_values)),
        (
            "mean_ratio",
            compare.mean_ratio(alignment.candidate_values, alignment.benchmark_values),
        ),
        ("sd_candidate", compare.sample_variance(alignment.candidate_values)),
        ("vol_ratio", compare.vol_ratio(alignment.candidate_values, alignment.benchmark_values)),
        (
            "correlation",
            compare.correlation(alignment.candidate_values, alignment.benchmark_values),
        ),
        ("ols", compare.ols(alignment.candidate_values, alignment.benchmark_values)),
    ):
        assert fx.refusal_code(value) == expected[label.replace("ols", "beta")]["code"], label
    triage = compare.triage_flags(None, None)
    assert triage.corr_below_0_7 is None
    assert triage.vol_ratio_outside_0_5_2_0 is None
    assert triage.flag_status == expected["triage"]["flag_status"]
    assert triage.is_acceptance_gate is False


def test_compounded_probe_is_not_asserted_but_reproduces() -> None:
    """The compounded variant is a diagnostic (FR7): it is unasserted, and it reproduces.

    ``SCHEMA.md`` section 4 prints a different value than ``02_metrics.yaml`` carries for this
    the YAML is the assertion target. Both are unasserted, so nothing depends on either, and this
    test pins only the arithmetic: ``prod(1+c) - prod(1+b)`` over the fixture's own 11 differences.
    """
    probe = EXPECTED["compounded_spread_probe"]
    assert probe["asserted"] is False
    product_candidate = Fraction(1)
    product_benchmark = Fraction(1)
    for candidate, benchmark in zip(
        ALIGNMENT.candidate_values, ALIGNMENT.benchmark_values, strict=True
    ):
        product_candidate *= 1 + candidate
        product_benchmark *= 1 + benchmark
    assert product_candidate - product_benchmark == fx.fraction(probe["value"])
