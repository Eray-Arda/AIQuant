"""C4 unit: the one-sided 95 % binomial (Clopper-Pearson) upper bound ([G p.25, 35]).

The fixture module reproduces the stored bounds; this module checks what the fixture cannot state:
the bound is **computed** from the polynomial rather than counted from the observed failure rate (a
count-based rule would call 2 failures in 100 a 2 % rate and pass), the closed form and the general
solve agree, the gate is decided per design, the pooled row never decides, and the arithmetic is
deterministic and refuses impossible counts.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest

from aiquant.search.stats import (
    CampaignBound,
    StatisticInputError,
    campaign_error_bound,
    closed_form_bound_zero_failures,
    load_c4_parameters,
    pooled_bound,
)


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


def test_the_bound_is_computed_not_counted(parameters) -> None:  # type: ignore[no-untyped-def]
    """[G p.25] "calculate the bound": the count-based shortcut would pass where the bound fails."""
    two_failures = campaign_error_bound(2, 100, parameters=parameters)
    count_based = Fraction(2, 100)
    assert two_failures.bound_float > float(count_based)
    assert two_failures.verdict == "fail"
    assert not two_failures.passed
    one_failure = campaign_error_bound(1, 100, parameters=parameters)
    assert one_failure.verdict == "pass"
    assert one_failure.passed
    assert float(one_failure.bound) > 0.04
    assert Decimal(one_failure.percent_text) == Decimal("4.6560")
    assert Decimal(two_failures.percent_text) == Decimal("6.1619")
    zero = campaign_error_bound(0, 100, parameters=parameters)
    assert Decimal(zero.percent_text) == Decimal("2.9513")
    assert zero.bound > 0, "[G p.25] zero observed failures does not mean zero risk"


def test_the_closed_form_and_the_polynomial_solve_agree(parameters) -> None:  # type: ignore[no-untyped-def]
    """The 0-failure closed form ``1 - 0.05^(1/n)`` is an independent cross-check of the solve."""
    alpha = parameters.campaign_error_upper_95_max
    for campaigns in (10, 100, 400):
        solved = campaign_error_bound(0, campaigns, parameters=parameters)
        closed = closed_form_bound_zero_failures(campaigns, alpha=alpha)
        assert abs(float(solved.bound) - float(closed)) < Decimal("1e-40")
    assert closed_form_bound_zero_failures(100, alpha=alpha) > closed_form_bound_zero_failures(
        400, alpha=alpha
    ), "more campaigns tighten the bound"
    with pytest.raises(StatisticInputError):
        closed_form_bound_zero_failures(0, alpha=alpha)
    with pytest.raises(StatisticInputError):
        closed_form_bound_zero_failures(100, alpha=Fraction(0))


def test_the_gate_is_decided_per_design_and_a_pooled_pass_decides_nothing(parameters) -> None:  # type: ignore[no-untyped-def]
    """PD38: the per-design row decides; the pooled row is reported for information only."""
    per_design = campaign_error_bound(1, 100, parameters=parameters)
    assert per_design.decided_per_design is True
    assert per_design.role == "per_design"
    pooled = pooled_bound(0, 400, parameters=parameters)
    assert pooled.decided_per_design is False
    assert pooled.role == parameters.pooled_bound_role
    assert pooled.role.startswith("reported_for_information_only")
    assert pooled.verdict == "pass"
    # a failing design is not rescued by the pooled row, even when the pooled bound passes
    failing = campaign_error_bound(2, 100, parameters=parameters)
    assert failing.verdict == "fail"
    assert pooled.bound_float < failing.bound_float
    assert parameters.campaign_error_upper_95_max == Fraction(1, 20)
    assert parameters.fresh_null_campaigns_per_design == 100


def test_the_bound_is_deterministic_and_refuses_impossible_counts(parameters) -> None:  # type: ignore[no-untyped-def]
    """Two runs are bit-identical; an impossible count is a caller error, never a value."""
    first = campaign_error_bound(1, 100, parameters=parameters)
    second = campaign_error_bound(1, 100, parameters=parameters)
    assert first == second
    assert str(first.bound) == str(second.bound)
    assert isinstance(first, CampaignBound)
    with pytest.raises(StatisticInputError):
        campaign_error_bound(3, 2, parameters=parameters)
    with pytest.raises(StatisticInputError):
        campaign_error_bound(-1, 100, parameters=parameters)
    with pytest.raises(StatisticInputError):
        campaign_error_bound(0, 0, parameters=parameters)


def test_the_bound_is_monotone_in_the_failure_count(parameters) -> None:  # type: ignore[no-untyped-def]
    """More observed failures can only widen the bound."""
    bounds = [campaign_error_bound(k, 100, parameters=parameters).bound for k in range(5)]
    assert bounds == sorted(bounds)
    assert len(set(bounds)) == len(bounds)
    assert all(bound > 0 for bound in bounds)
