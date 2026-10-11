"""The moving-block bootstrap against its pinned fixture (plan WP12; FR5, D118 (1)-(3)).

The algorithm IS the fixture: the 49-resample enumeration is reproduced in full (blocks, validity,
beta, alpha, the degenerate exclusions and the CI bounds), and the fixed-seed run reproduces the
recorded counts, the first ten block-start draws and every recorded quantile. No tolerance is used.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import product

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

BOOTSTRAP = fx.load("04_bootstrap.yaml")
CANDIDATE = fx.series(BOOTSTRAP["data"]["candidate"])
BENCHMARK = fx.series(BOOTSTRAP["data"]["benchmark"])
N = len(CANDIDATE)


def _enumerate_resamples() -> tuple[list[Fraction], list[Fraction], int]:
    """Re-derive every block-start pair by hand, in the fixture's enumeration order."""
    block = compare.BOOTSTRAP_BLOCK_LENGTH
    betas: list[Fraction] = []
    alphas: list[Fraction] = []
    degenerate = 0
    for starts in product(range(N - block + 1), repeat=2):
        indices = [index for start in starts for index in range(start, min(start + block, N))][:N]
        estimate = compare.ols(
            [CANDIDATE[index] for index in indices], [BENCHMARK[index] for index in indices]
        )
        if isinstance(estimate, compare.Refusal):
            degenerate += 1
            continue
        betas.append(estimate.beta)
        alphas.append(estimate.alpha)
    return betas, alphas, degenerate


def test_frozen_inputs_are_the_recorded_reading() -> None:
    """Block length 6, 10,000 resamples, the recorded seed and the 0.95 percentile interval."""
    frozen = BOOTSTRAP["frozen_inputs"]
    assert frozen["block_length"] == compare.BOOTSTRAP_BLOCK_LENGTH == 6
    assert frozen["n_resamples"] == compare.BOOTSTRAP_RESAMPLES == 10_000
    assert frozen["seed"] == compare.BOOTSTRAP_SEED == 20261012
    assert frozen["ci"]["level"] == 0.95
    assert frozen["ci"]["lower_q"] == 0.025
    assert frozen["ci"]["upper_q"] == 0.975


def test_point_estimates_match_before_any_resampling() -> None:
    """The bootstrap bootstraps an OLS that itself matches the fixture (FR4)."""
    estimate = compare.ols(CANDIDATE, BENCHMARK)
    assert isinstance(estimate, compare.Ols)
    assert estimate.beta == fx.fraction(BOOTSTRAP["point_estimates"]["beta"])
    assert estimate.alpha == fx.fraction(BOOTSTRAP["point_estimates"]["alpha"])


def test_the_enumerated_case_reproduces_every_resample() -> None:
    """All 49 resamples: block starts, validity, the 4 degenerate exclusions, beta and alpha."""
    expected = BOOTSTRAP["enumerated_case"]["resamples"]
    assert len(expected) == BOOTSTRAP["enumerated_case"]["n_resamples"] == 49
    block = compare.BOOTSTRAP_BLOCK_LENGTH
    degenerate = 0
    for node in expected:
        starts = tuple(node["blocks_zero_based"])
        indices = [index for start in starts for index in range(start, min(start + block, N))][:N]
        estimate = compare.ols(
            [CANDIDATE[index] for index in indices], [BENCHMARK[index] for index in indices]
        )
        if node["status"] == "degenerate":
            degenerate += 1
            assert isinstance(estimate, compare.Refusal)
            assert estimate.code == node["refusal"]
            continue
        assert isinstance(estimate, compare.Ols), node["resample"]
        assert estimate.beta == fx.fraction(node["beta"])
        assert estimate.alpha == fx.fraction(node["alpha"])
    assert degenerate == BOOTSTRAP["enumerated_case"]["n_degenerate"] == 4
    assert 49 - degenerate == BOOTSTRAP["enumerated_case"]["n_valid"] == 45


def test_the_enumerated_case_reproduces_the_sorted_statistics_and_the_ci() -> None:
    """The 45 valid statistics ascending, the index rule and both CI bounds."""
    betas, alphas, degenerate = _enumerate_resamples()
    assert degenerate == 4
    assert len(betas) == 45
    expected = BOOTSTRAP["enumerated_case"]
    assert [str(value) for value in sorted(betas)] == [
        node["fraction"] for node in expected["sorted_beta"]
    ]
    assert [str(value) for value in sorted(alphas)] == [
        node["fraction"] for node in expected["sorted_alpha"]
    ]
    quantiles = (compare.CI_LOWER_Q, Fraction(1, 2), compare.CI_UPPER_Q)
    indices = tuple(compare.quantile_index(q, 45) for q in quantiles)
    assert indices == (expected["index_low"], expected["index_median"], expected["index_high"])
    ordered_beta = sorted(betas)
    ordered_alpha = sorted(alphas)
    assert ordered_beta[indices[0]] == fx.fraction(expected["ci_beta"]["low"])
    assert ordered_beta[indices[2]] == fx.fraction(expected["ci_beta"]["high"])
    assert ordered_alpha[indices[0]] == fx.fraction(expected["ci_alpha"]["low"])
    assert ordered_alpha[indices[2]] == fx.fraction(expected["ci_alpha"]["high"])
    assert ordered_beta[indices[1]] == fx.fraction(expected["median_beta"])
    assert ordered_alpha[indices[1]] == fx.fraction(expected["median_alpha"])


def test_the_fixed_seed_run_reproduces_counts_draws_and_quantiles() -> None:
    """Seed 20261012, B = 10,000: 781 degenerate, 9,219 valid, the first ten draws, quantiles."""
    result = compare.block_bootstrap_ci(CANDIDATE, BENCHMARK)
    expected = BOOTSTRAP["fixed_seed_case"]
    assert result.n_resamples == expected["n_resamples"] == 10_000
    assert result.n_degenerate == expected["n_degenerate"] == 781
    assert result.n_valid == expected["n_valid"] == 9_219
    draws = [start for sample in result.samples[:5] for start in sample.blocks_zero_based]
    assert draws == expected["first_10_block_start_draws"]
    assert result.index_low == 230
    assert result.index_median == 4_609
    assert result.index_high == 8_988
    low, high = result.ci_beta()
    assert low == fx.fraction(expected["ci_beta"]["low"])
    assert high == fx.fraction(expected["ci_beta"]["high"])
    alpha_low, alpha_high = result.ci_alpha()
    assert alpha_low == fx.fraction(expected["ci_alpha"]["low"])
    assert alpha_high == fx.fraction(expected["ci_alpha"]["high"])
    assert result.sorted_beta[0] == fx.fraction(expected["min_beta"])
    assert result.sorted_beta[-1] == fx.fraction(expected["max_beta"])
    assert result.sorted_alpha[0] == fx.fraction(expected["min_alpha"])
    assert result.sorted_alpha[-1] == fx.fraction(expected["max_alpha"])


@pytest.mark.parametrize(
    "node", BOOTSTRAP["fixed_seed_case"]["quantiles"], ids=lambda q: str(q["q"])
)
def test_every_recorded_quantile(node: dict[str, object]) -> None:
    """The seven recorded quantiles, each at its own ``floor(q * n_valid)`` index."""
    result = compare.block_bootstrap_ci(CANDIDATE, BENCHMARK)
    index = compare.quantile_index(Fraction(str(node["q"])), result.n_valid)
    assert index == node["index"]
    assert result.sorted_beta[index] == fx.fraction(node["beta"])
    assert result.sorted_alpha[index] == fx.fraction(node["alpha"])


def test_the_block_layout_geometry() -> None:
    """``ceil(n / block)`` blocks, the last truncated to ``n`` (12 -> 6 shown, 11 -> 5 shown)."""
    for node in BOOTSTRAP["geometry"]:
        n = int(node["n_observations"])
        block = int(node["block_length"])
        n_blocks = -(-n // block)
        assert int(node["n_blocks"]) == n_blocks
        # The last block starts at `block * (n_blocks - 1)` and is truncated to n.
        assert int(node["last_block_obs"]) == n - block * (n_blocks - 1)


def test_the_two_cases_agree_because_the_statistic_has_finite_support() -> None:
    """The fixed-seed CI equals the enumerated CI: the statistic has finite support."""
    enumerated = BOOTSTRAP["enumerated_case"]
    fixed = BOOTSTRAP["fixed_seed_case"]
    assert fixed["ci_beta"] == enumerated["ci_beta"]
    assert fixed["ci_alpha"] == enumerated["ci_alpha"]


def test_the_seed_is_a_required_argument_of_the_algorithm() -> None:
    """Determinism: the same seed gives the same result, a different seed gives a different one."""
    first = compare.block_bootstrap_ci(CANDIDATE, BENCHMARK, n_resamples=64, seed=20261012)
    again = compare.block_bootstrap_ci(CANDIDATE, BENCHMARK, n_resamples=64, seed=20261012)
    assert first == again
    other = compare.block_bootstrap_ci(CANDIDATE, BENCHMARK, n_resamples=64, seed=20261013)
    assert other.samples != first.samples


def test_a_degenerate_only_case_is_refused() -> None:
    """A constant benchmark makes every resample degenerate: refuse, never return an empty CI."""
    with pytest.raises(ValueError, match="degenerate"):
        compare.block_bootstrap_ci([Fraction(1, 100)] * 12, [Fraction(1, 100)] * 12, n_resamples=16)


def test_a_short_series_is_refused() -> None:
    """A series shorter than the block length cannot be resampled."""
    with pytest.raises(ValueError, match="shorter than the block length"):
        compare.block_bootstrap_ci([Fraction(1, 100)] * 3, [Fraction(1, 50)] * 3, n_resamples=4)
