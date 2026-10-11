"""C4 unit: the declared family-wise primary test — Holm, all outcomes, no switching, dependence.

The fixture module reproduces the two-candidate case; this module checks the properties the fixture
cannot state: the Holm step-down on a larger family, the adjusted p-values for every member (whether
or not the step-down reached it), the absence of any test selector, the alignment rule of the daily
net excess, the dependence report and the outcome under a complete null (all outcomes reported, none
promoted on the primary test).
"""

from __future__ import annotations

import inspect
from fractions import Fraction

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.stats import (
    ExhaustivePlan,
    PrimaryTestReport,
    SeededPlan,
    StatisticInputError,
    daily_net_excess,
    holm_correction,
    load_c4_parameters,
    primary_test,
)

DISCOVERY = Region.DISCOVERY


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


def test_holm_step_down_on_a_larger_family() -> None:
    """The standard procedure: ``alpha/(m - i + 1)``, the first failure stops the rejections."""
    p_values = {
        "a": Fraction(1, 100),
        "b": Fraction(1, 50),
        "c": Fraction(3, 100),
        "d": Fraction(9, 10),
    }
    outcomes = holm_correction(p_values, alpha=Fraction(5, 100))
    assert [outcome.candidate for outcome in outcomes] == ["a", "b", "c", "d"]
    assert [outcome.threshold for outcome in outcomes] == [
        Fraction(5, 100) / 4,
        Fraction(5, 100) / 3,
        Fraction(5, 100) / 2,
        Fraction(5, 100),
    ]
    # 1/100 <= 5/400 rejects; 1/50 > 5/300 then stops the step-down (every later p is kept)
    assert [outcome.decision for outcome in outcomes] == [
        "rejected",
        "not_rejected",
        "not_rejected",
        "not_rejected",
    ]
    assert [outcome.adjusted for outcome in outcomes] == [
        Fraction(4, 100),  # min(1, 4 x 1/100)
        Fraction(6, 100),  # max(4/100, 3 x 1/50)
        Fraction(6, 100),  # max(6/100, 2 x 3/100)
        Fraction(9, 10),  # max(6/100, 1 x 9/10)
    ]
    stopped = holm_correction(
        {"a": Fraction(9, 10), "b": Fraction(1, 1000)}, alpha=Fraction(5, 100)
    )
    assert [outcome.candidate for outcome in stopped] == ["b", "a"]
    assert [outcome.decision for outcome in stopped] == ["rejected", "not_rejected"]
    capped = holm_correction({"a": Fraction(1)}, alpha=Fraction(1, 2))
    assert capped[0].adjusted == 1
    with pytest.raises(StatisticInputError):
        holm_correction({}, alpha=Fraction(1, 2))
    with pytest.raises(StatisticInputError):
        holm_correction({"a": Fraction(1, 2)}, alpha=Fraction(0))
    with pytest.raises(StatisticInputError):
        holm_correction({"a": Fraction(1, 2)}, alpha=Fraction(3, 2))


def test_all_outcomes_are_reported_and_no_test_is_switched(parameters) -> None:  # type: ignore[no-untyped-def]
    """[G p.23]: "report all gate outcomes instead of switching among tests until one passes"."""
    signature = inspect.signature(primary_test)
    assert list(signature.parameters) == [
        "differential_series",
        "block_length",
        "plan",
        "parameters",
        "region",
    ]
    family = {
        "a": tuple(Fraction(3) for _ in range(7)) + tuple(Fraction(0) for _ in range(6)),
        "b": tuple(Fraction(1, 100) for _ in range(13)),
        "c": tuple(Fraction(-1, 100) for _ in range(13)),
    }
    report = primary_test(
        family, block_length=7, plan=ExhaustivePlan(), parameters=parameters, region=DISCOVERY
    )
    assert isinstance(report, PrimaryTestReport)
    assert report.family_size == 3
    assert len(report.outcomes) == 3
    assert {outcome.candidate for outcome in report.outcomes} == {"a", "b", "c"}
    assert report.all_outcomes_reported is True
    assert report.rule_frozen_before_search is True
    assert report.t2_context_only is True
    assert report.alpha == parameters.alpha_one_sided == Fraction(1, 20)
    assert len(report.t_statistics) == 3
    assert len(report.dependence) == 3
    for outcome in report.outcomes:
        assert outcome.decision in {"rejected", "not_rejected"}
        assert 0 <= float(outcome.adjusted) <= 1


def test_daily_net_excess_is_the_aligned_difference() -> None:
    """[G p.23]: daily net excess relative to the prespecified baseline, on one calendar."""
    candidate = (Fraction(1, 100), Fraction(2, 100), Fraction(3, 100))
    baseline = (Fraction(1, 200), Fraction(1, 100), Fraction(0))
    assert daily_net_excess(candidate, baseline) == (
        Fraction(1, 200),
        Fraction(1, 100),
        Fraction(3, 100),
    )
    with pytest.raises(StatisticInputError):
        daily_net_excess(candidate, baseline[:-1])
    with pytest.raises(StatisticInputError):
        daily_net_excess((), ())


def test_the_dependence_report_carries_the_reported_estimator(parameters) -> None:  # type: ignore[no-untyped-def]
    """[G p.20]: the autocorrelation of each daily series is reported beside the metric."""
    autocorrelated = tuple(Fraction(3) for _ in range(7)) + tuple(Fraction(0) for _ in range(6))
    alternating = tuple(Fraction(1) if index % 2 == 0 else Fraction(-1) for index in range(13))
    report = primary_test(
        {"a": autocorrelated, "b": alternating},
        block_length=7,
        plan=ExhaustivePlan(),
        parameters=parameters,
        region=DISCOVERY,
    )
    dependence = {row.candidate: row for row in report.dependence}
    assert dependence["a"].lag1_autocorrelation == Fraction(419, 546)
    assert dependence["a"].mean == Fraction(21, 13)
    # +1/-1 alternating over 13 rows: (x - 1/13) makes the numerator -12 and the denominator 13
    assert dependence["b"].lag1_autocorrelation == Fraction(-12, 13)
    assert dependence["b"].rows == 13
    correlations = report.cross_strategy_correlations
    assert len(correlations) == 1
    left, right, value = correlations[0]
    assert {left, right} == {"a", "b"}
    assert -1 <= value <= 1
    assert len(report.bootstrap_notes) == 2
    assert any("Monte Carlo standard error" in note for note in report.bootstrap_notes)
    assert any("new years of economic history" in note for note in report.bootstrap_notes)


def test_a_complete_null_reports_every_outcome_and_rejects_none(parameters) -> None:  # type: ignore[no-untyped-def]
    """Under a null family the primary test reports the outcomes; nothing promotes by accident."""
    generator = _Lcg(seed=123456789)
    family = {
        f"c{index}": tuple(Fraction(round(generator.normal() * 1000), 100000) for _ in range(40))
        for index in range(4)
    }
    report = primary_test(
        family,
        block_length=7,
        plan=SeededPlan(seed=987654321, repetitions=500),
        parameters=parameters,
        region=DISCOVERY,
    )
    assert report.family_size == 4
    assert len(report.outcomes) == 4
    assert report.seed == 987654321
    assert report.repetitions == 500
    rejected = [outcome for outcome in report.outcomes if outcome.decision == "rejected"]
    assert not rejected, [outcome.candidate for outcome in rejected]
    for outcome in report.outcomes:
        assert float(outcome.adjusted) >= float(outcome.p_value)


def test_unaligned_or_empty_families_refuse(parameters) -> None:  # type: ignore[no-untyped-def]
    """A family whose columns are not on one calendar refuses, as does an empty family."""
    with pytest.raises(StatisticInputError):
        primary_test(
            {}, block_length=7, plan=ExhaustivePlan(), parameters=parameters, region=DISCOVERY
        )
    with pytest.raises(StatisticInputError):
        primary_test(
            {
                "a": tuple(Fraction(1) for _ in range(13)),
                "b": tuple(Fraction(1) for _ in range(12)),
            },
            block_length=7,
            plan=ExhaustivePlan(),
            parameters=parameters,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        primary_test(
            {"a": tuple(Fraction(2) for _ in range(13))},
            block_length=14,
            plan=ExhaustivePlan(),
            parameters=parameters,
            region=DISCOVERY,
        )


class _Lcg:
    """A tiny deterministic generator with an explicit seed (no hidden global state)."""

    def __init__(self, *, seed: int) -> None:
        self._state = seed

    def _next(self) -> float:
        self._state = (1103515245 * self._state + 12345) % (2**31)
        return self._state / float(2**31)

    def normal(self) -> float:
        """A standard normal draw by the Box-Muller transform (deterministic)."""
        import math

        left = max(self._next(), 1e-12)
        right = self._next()
        return math.sqrt(-2 * math.log(left)) * math.cos(2 * math.pi * right)


def test_a_constant_series_has_no_t_statistic() -> None:
    """[G p.23] t > 2 is context: where no t exists the row records the absence, not an infinity."""
    from aiquant.search.stats import load_c4_parameters

    parameters = load_c4_parameters()
    constant = tuple(Fraction(1, 100) for _ in range(13))
    report = primary_test(
        {
            "a": constant,
            "b": tuple(Fraction(3) for _ in range(7)) + tuple(Fraction(0) for _ in range(6)),
        },
        block_length=7,
        plan=ExhaustivePlan(),
        parameters=parameters,
        region=DISCOVERY,
    )
    t_by_candidate = {row.candidate: row.t for row in report.t_statistics}
    assert t_by_candidate["a"] is None
    assert t_by_candidate["b"] is not None
    assert report.outcomes[0].p_value > 0


def test_the_single_observation_case_has_no_t_statistic() -> None:
    """A one-row family cannot have a sample deviation; the guard returns ``None``."""
    from aiquant.search.stats.primary import _t_statistic

    assert _t_statistic((Fraction(1),)) is None
    assert _t_statistic((Fraction(1), Fraction(2))) is not None
