"""Both portfolio conventions, always labelled separately (plan WP12; FR12, [G p.9]).

``ECONOMIC_FACTOR_SPREAD`` is unit long minus unit short at gross exposure 2; the
``FUNDED_RESEARCH_PORTFOLIO`` allocates ``+0.5``/``-0.5`` at gross exposure 1 with the SAME series'
denominator. Funding is pure leverage, so the levels differ by exactly 2 while the return-to-
volatility ratio is invariant — and mixing the funded mean with the economic sd (the fixture's
mutation) would inflate it.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

CONVENTIONS = fx.load("05_portfolio_conventions.yaml")
LEGS = CONVENTIONS["legs"]


def _series() -> dict[str, compare.ConventionSeries]:
    return dict(
        compare.convention_returns(
            fx.series(LEGS["R_high"]),
            fx.series(LEGS["R_low"]),
        )
    )


def test_each_convention_matches_its_own_hand_values() -> None:
    """Both labelled series, and every statistic of each, come from the SAME legs (FR12)."""
    built = _series()
    assert set(built) == {"ECONOMIC_FACTOR_SPREAD", "FUNDED_RESEARCH_PORTFOLIO"}
    for label, series in built.items():
        expected = CONVENTIONS["conventions"][label]
        assert series.label == label == expected["label"]
        assert series.gross_exposure == expected["gross_exposure"]
        assert list(series.returns) == fx.series(expected["returns"])
        assert compare.mean(series.returns) == fx.fraction(expected["mean"])
        fx.assert_sd(
            f"{label}.sd", compare.sample_variance(series.returns), expected["sd_sample_n_minus_1"]
        )
        assert sum(series.returns, Fraction(0)) == fx.fraction(
            expected["cumulative_arithmetic_sum"]
        )


def test_the_levels_differ_but_the_ratio_is_invariant() -> None:
    """Funding halves every level; the mean/sd ratio of each series is identical (FR12)."""
    built = _series()
    economic = built["ECONOMIC_FACTOR_SPREAD"].returns
    funded = built["FUNDED_RESEARCH_PORTFOLIO"].returns
    assert all(f * 2 == e for e, f in zip(economic, funded, strict=True))
    economic_variance = compare.sample_variance(economic)
    funded_variance = compare.sample_variance(funded)
    assert not isinstance(economic_variance, compare.Refusal)
    assert not isinstance(funded_variance, compare.Refusal)
    economic_ratio = compare.mean(economic) ** 2 / economic_variance
    funded_ratio = compare.mean(funded) ** 2 / funded_variance
    assert economic_ratio == funded_ratio
    assert economic_ratio == fx.fraction(
        CONVENTIONS["conventions"]["ECONOMIC_FACTOR_SPREAD"]["return_to_volatility_ratio"]["value"]
    )
    assert CONVENTIONS["denominator_consistency"]["ratio_equal_under_leverage"] is True


def test_the_mixed_denominator_mutation_differs() -> None:
    """Funding the numerator while keeping the economic sd inflates the ratio by 2 (FR12)."""
    built = _series()
    economic = built["ECONOMIC_FACTOR_SPREAD"].returns
    funded = built["FUNDED_RESEARCH_PORTFOLIO"].returns
    economic_variance = compare.sample_variance(economic)
    assert not isinstance(economic_variance, compare.Refusal)
    mutation = compare.mean(funded) ** 2 / economic_variance
    assert mutation == fx.fraction(
        CONVENTIONS["denominator_consistency"]["funded_mean_over_economic_sd_mutation"]
    )
    funded_variance = compare.sample_variance(funded)
    assert not isinstance(funded_variance, compare.Refusal)
    consistent = compare.mean(funded) ** 2 / funded_variance
    # The funded mean over the ECONOMIC sd inflates the ratio fourfold (the sd being halved too).
    assert mutation == consistent / 4
    assert mutation != consistent


def test_the_monthly_levels_differ_on_the_example_month() -> None:
    """The fixture's difference case: ``3/50`` economic against ``3/100`` funded."""
    case = CONVENTIONS["convention_difference_case"]
    assert case["monthly_levels_differ"] is True
    built = _series()
    index = LEGS["months"].index(case["example_month"])
    assert built["ECONOMIC_FACTOR_SPREAD"].returns[index] == fx.fraction(case["economic_return"])
    assert built["FUNDED_RESEARCH_PORTFOLIO"].returns[index] == fx.fraction(case["funded_return"])


def test_the_two_conventions_are_never_merged_into_one_label() -> None:
    """A single ambiguous label is forbidden: labels, exposure and numbers all differ."""
    built = _series()
    labels = {series.label for series in built.values()}
    exposures = {series.gross_exposure for series in built.values()}
    assert labels == {"ECONOMIC_FACTOR_SPREAD", "FUNDED_RESEARCH_PORTFOLIO"}
    assert exposures == {2, 1}
    assert len({series.returns for series in built.values()}) == 2
    assert len({series.definition for series in built.values()}) == 2


def test_a_mismatched_leg_length_is_refused() -> None:
    """The two legs must cover the same months; an unaligned pair is an error, not a silent 0."""
    with pytest.raises(ValueError, match="same number of months"):
        compare.convention_returns([Fraction(1, 100)], [Fraction(1, 100), Fraction(1, 50)])
