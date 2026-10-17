"""The exact tower's statistics: the naive values, without the chain of enormous gcds.

Authority: `[G p.20]` (the lag-1 autocorrelation reported beside the metric; "Use 1,000 repetitions
for a cheap diagnostic and 10,000 for a finalist test") and `[G p.23]` (the family-wise primary
test's dependence-aware, null-centered block resampling), plus `specs/p2_design.md` section 20 (the
measured exact-rational wall of the primary test on the complete tape). The rules this module pins:

* the **values are the naive ones**: the exact lag-1 autocorrelation, the sample and population
  standard deviations, the skewness, the kurtosis and the Pearson correlation equal the centred
  formulations computed directly, and the exact bootstrap route yields the *identical* count and
  p-value the :class:`fractions.Fraction` route yields -- on the same seeds and the same draw order;
* the **cost is not**: on an adversarial series (denominators of distinct primes, so the mean's
  denominator is their LCM) the number of gcd calls with **two** enormous operands is constant in
  the series length and in the resample count, where the centred control's grows with both --
  asserted through a counting proxy, without any wall-clock threshold.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.stats import bootstrap, numeric
from aiquant.search.stats.bootstrap import (
    ExhaustivePlan,
    SeededPlan,
    _resample_statistics,
    hypothesis_test,
    synchronized_hypothesis_test,
)

#: The adversarial series' primes: distinct per term (and coprime to their neighbours), so the
#: series' denominators are pairwise coprime and their LCM is the product -- the worst case the
#: centred formulations pay a gcd per term for.
_PRIMES = (
    1000003,
    1000033,
    1000037,
    1000039,
    1000081,
    1000099,
    1000117,
    1000121,
    1000133,
    1000151,
    1000159,
    1000171,
    1000183,
    1000187,
    1000193,
    1000199,
    1000211,
    1000213,
    1000231,
    1000249,
    1000253,
    1000273,
    1000289,
    1000291,
    1000303,
    1000313,
    1000333,
    1000357,
    1000367,
    1000381,
    1000393,
    1000397,
    1000403,
    1000409,
    1000423,
    1000427,
    1000429,
    1000433,
    1000451,
    1000457,
    1000507,
    1000537,
    1000541,
    1000547,
    1000577,
    1000579,
    1000589,
    1000609,
    1000619,
    1000621,
    1000639,
    1000651,
    1000667,
    1000669,
    1000679,
    1000691,
    1000697,
    1000721,
    1000723,
    1000763,
)


def _adversarial_series(length: int, *, offset: int = 0) -> tuple[Fraction, ...]:
    """A series of pairwise-coprime denominators: the LCM accumulation's worst case."""
    return tuple(
        Fraction(
            (2 * index + 1) if index % 2 == 0 else -(2 * index + 3),
            _PRIMES[(index + offset) % len(_PRIMES)],
        )
        for index in range(length)
    )


def _mean(values: tuple[Fraction, ...]) -> Fraction:
    return sum(values, Fraction(0)) / len(values)


def _naive_centred_squares(values: tuple[Fraction, ...]) -> Fraction:
    """The centred formulation, verbatim: ``Σ(x - m)²`` with the computed mean."""
    centre = _mean(values)
    return sum(((value - centre) ** 2 for value in values), Fraction(0))


def _naive_centred_lag_sum(values: tuple[Fraction, ...]) -> Fraction:
    """The centred formulation, verbatim: ``Σ (x_t - m)(x_{t+1} - m)``."""
    centre = _mean(values)
    return sum(
        (
            (values[index] - centre) * (values[index + 1] - centre)
            for index in range(len(values) - 1)
        ),
        Fraction(0),
    )


def _digits(value: int) -> int:
    """The decimal digit count of an integer (no ``str`` conversion of a huge value)."""
    magnitude = abs(value)
    return 1 if magnitude == 0 else int(magnitude.bit_length() * 0.3010299956639812) + 1


class _GcdWatch:
    """A pass-through ``math`` proxy counting gcd calls whose **two** operands are enormous.

    A gcd with a short operand is cheap (one Euclid step reduces the long one modulo the short
    one); the wall is a gcd between two operands that both carry the accumulated digits. Counting
    those with digit thresholds, rather than seconds, is the timing-independent form of the cost
    this module's fix removes (the same technique as ``test_c3_moment_cost.py``'s proxy).
    """

    def __init__(self, real: Any, *, threshold: int) -> None:
        self._real = real
        self._threshold = threshold
        self.large_pairs = 0

    def gcd(self, left: int, right: int) -> int:
        """The real ``math.gcd``, counting the calls whose operands are both above the threshold."""
        if _digits(left) >= self._threshold and _digits(right) >= self._threshold:
            self.large_pairs += 1
        return self._real.gcd(left, right)  # type: ignore[no-any-return]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


@pytest.fixture
def watched_gcd(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Install the gcd watch where ``Fraction``'s own arithmetic reads ``math``."""

    def install(threshold: int) -> _GcdWatch:
        watch = _GcdWatch(math, threshold=threshold)
        monkeypatch.setattr("fractions.math", watch, raising=True)
        return watch

    return install


def _no_exact_route(*args: object, **kwargs: object) -> None:
    """The control: pretend the exact route does not apply, so the generic route runs."""
    return None


def test_the_exact_statistics_are_the_naive_centred_values() -> None:
    """The rewritten helpers are the centred formulations' own rationals, bit for bit.

    Every denominator is a distinct prime, so the series' mean carries ~400 digits and each
    centred term would carry ~800: the exact equalities below are what forbids trading the
    identities for a rounding shortcut. The float-returning statistics are compared as floats
    computed from the *same* rationals (the module converts only at the final step).
    """
    series = _adversarial_series(60)
    centred = _naive_centred_squares(series)
    lagged = _naive_centred_lag_sum(series)
    assert _digits(_mean(series).denominator) > 300, "the scenario must be the LCM-adversarial one"
    assert numeric._exact_centred_squares(series) == centred
    assert numeric._exact_centred_lag_sum(series) == lagged
    assert numeric.lag1_autocorrelation(series) == lagged / centred
    second, third = numeric._exact_centred_third_and_second(series)
    second_again, fourth = numeric._exact_centred_fourth_and_second(series)
    centre = _mean(series)
    assert second == second_again == centred
    assert third == sum(((value - centre) ** 3 for value in series), Fraction(0))
    assert fourth == sum(((value - centre) ** 4 for value in series), Fraction(0))
    assert numeric.sample_std(series) == math.sqrt(float(centred / (len(series) - 1)))
    assert numeric.population_std(series) == math.sqrt(float(centred / len(series)))
    assert numeric.skewness_g3(series) == float(third / len(series)) / (
        float(centred / len(series)) * math.sqrt(float(centred / len(series)))
    )
    assert numeric.kurtosis_g4(series) == float(fourth / len(series)) / (
        float(centred / len(series)) ** 2
    )
    left = _adversarial_series(24)
    right = _adversarial_series(24, offset=17)
    left_centred = _naive_centred_squares(left)
    right_centred = _naive_centred_squares(right)
    left_mean, right_mean = _mean(left), _mean(right)
    covariance = sum(
        ((left[index] - left_mean) * (right[index] - right_mean) for index in range(len(left))),
        Fraction(0),
    )
    assert numeric.pearson_correlation(left, right) == float(covariance) / (
        math.sqrt(float(left_centred)) * math.sqrt(float(right_centred))
    )
    # a constant exact series and a single value keep their documented special cases
    constant = tuple(Fraction(3, 7) for _ in range(5))
    assert numeric.lag1_autocorrelation(constant) == Fraction(0)
    assert numeric.sample_std(constant) == 0.0


def test_a_float_series_keeps_the_centred_formulation() -> None:
    """No float result moves: the float tower's own arithmetic is untouched by the exact branch."""
    fractions = _adversarial_series(30)
    floats = tuple(float(value) for value in fractions)
    centre = sum(floats) / len(floats)
    naive_numerator = sum(
        (
            (floats[index] - centre) * (floats[index + 1] - centre)
            for index in range(len(floats) - 1)
        ),
        0.0,
    )
    naive_denominator = sum(((value - centre) ** 2 for value in floats), 0.0)
    assert numeric.lag1_autocorrelation(floats) == naive_numerator / naive_denominator
    assert numeric.sample_std(floats) == math.sqrt(
        sum(((value - centre) ** 2 for value in floats), 0.0) / (len(floats) - 1)
    )
    assert (
        bootstrap._exact_mean_counts({"float": floats}, block_length=4, plan=SeededPlan(1, 2))
        is None
    )


@pytest.mark.parametrize("block_length", [1, 4, 7, 24])
def test_the_exact_bootstrap_route_counts_the_same_resamples(
    block_length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The integer route's count and p-value are the Fraction route's, per seed and per plan.

    The control is the pre-change route itself: ``_exact_mean_counts`` is forced to decline, so
    ``hypothesis_test`` runs the centred :class:`Fraction` resampling -- the estimator the fixture
    pins. Same seeds, same draws, same comparison: the results must be field-for-field equal.
    """
    family = {
        "a": _adversarial_series(24),
        "b": _adversarial_series(24, offset=11),
    }
    for seed in (0, 5, 20261017):
        plan = SeededPlan(seed=seed, repetitions=12)
        exact = synchronized_hypothesis_test(
            family, block_length=block_length, plan=plan, region=Region.DISCOVERY
        )
        monkeypatch.setattr(bootstrap, "_exact_mean_counts", _no_exact_route)
        generic = synchronized_hypothesis_test(
            family, block_length=block_length, plan=plan, region=Region.DISCOVERY
        )
        monkeypatch.undo()
        for candidate in family:
            assert exact[candidate].count_ge_observed == generic[candidate].count_ge_observed
            assert exact[candidate].p_value == generic[candidate].p_value
            assert exact[candidate].repetitions == generic[candidate].repetitions
            assert exact[candidate].n_degenerate == generic[candidate].n_degenerate == 0
            assert exact[candidate].observed_statistic == generic[candidate].observed_statistic
    # the exhaustive plan enumerates every start sequence in product order (K ** ceil(n/L) = 4 ** 3
    # on this tiny series): the draw order is exactly enumerable, so both routes must agree
    tiny = _adversarial_series(5)
    plan = ExhaustivePlan()
    assert plan.repetitions(len(tiny), 2) == 64
    exact_single = hypothesis_test(
        tiny, block_length=2, plan=plan, candidate="a", region=Region.DISCOVERY
    )
    monkeypatch.setattr(bootstrap, "_exact_mean_counts", _no_exact_route)
    generic_single = hypothesis_test(
        tiny, block_length=2, plan=plan, candidate="a", region=Region.DISCOVERY
    )
    monkeypatch.undo()
    assert exact_single == generic_single
    assert exact_single.count_ge_observed == generic_single.count_ge_observed
    assert exact_single.repetitions == 64


def test_the_autocorrelation_does_not_run_a_chain_of_enormous_gcds(watched_gcd: Any) -> None:
    """The cost structure: the enormous-enormous gcd count does not grow with the series.

    The centred control performs one such gcd per term (each centred term carries the mean's
    denominator and the running sum's denominator grows with it). The uncentred route performs only
    its final combination's few reductions, whatever the series' length.
    """
    short = _adversarial_series(20)
    long = _adversarial_series(60)

    def fixed_calls(values: tuple[Fraction, ...], watch: Any) -> int:
        numeric._exact_centred_squares(values)
        numeric._exact_centred_lag_sum(values)
        return int(watch.large_pairs)

    def naive_calls(values: tuple[Fraction, ...], watch: Any) -> int:
        _naive_centred_squares(values)
        _naive_centred_lag_sum(values)
        return int(watch.large_pairs)

    fixed_short = fixed_calls(short, watched_gcd(100))
    fixed_long = fixed_calls(long, watched_gcd(100))
    naive_short = naive_calls(short, watched_gcd(100))
    naive_long = naive_calls(long, watched_gcd(100))

    assert naive_short >= len(short), "the control must exhibit the per-term enormous gcds"
    assert naive_long - naive_short >= len(long) - len(short), (
        "the control must grow with the series: one enormous gcd per centred term"
    )
    assert fixed_long == fixed_short, (
        f"the uncentred route made {fixed_long} enormous-enormous gcds on {len(long)} terms "
        f"against {fixed_short} on {len(short)}: the identity's final reductions are a constant"
    )
    assert fixed_long * 4 < naive_long, "the fix must remove the chain, not shorten it"


def test_the_bootstrap_does_not_run_a_chain_of_enormous_gcds(watched_gcd: Any) -> None:
    """The resample arithmetic: the enormous-enormous gcd count does not grow with the draws.

    ``mean_statistic`` over a centered exact family sums ``n`` :class:`Fraction` objects whose
    denominators carry the mean's LCM, so the generic route pays one enormous gcd per added term
    per draw -- a cost linear in the repetitions, and the wall that stopped the 0009 campaign. The
    exact route sums the resamples' *blocks* of scaled integers and compares integers: the count
    must be constant in the number of draws (it is zero: no reduction runs inside the draw loop).
    """
    family = {
        "a": _adversarial_series(24),
        "b": _adversarial_series(24, offset=11),
    }
    block_length = 4

    def fast_calls(draws: int, watch: Any) -> int:
        rows = synchronized_hypothesis_test(
            family,
            block_length=block_length,
            plan=SeededPlan(seed=7, repetitions=draws),
            region=Region.DISCOVERY,
        )
        assert rows["a"].repetitions == draws
        return int(watch.large_pairs)

    def generic_calls(draws: int, watch: Any) -> int:
        _collected, _degenerate, drawn = _resample_statistics(
            family,
            block_length=block_length,
            plan=SeededPlan(seed=7, repetitions=draws),
            statistic=bootstrap.mean_statistic,
            center=True,
        )
        assert drawn == draws
        return int(watch.large_pairs)

    fast_short = fast_calls(6, watched_gcd(100))
    fast_long = fast_calls(24, watched_gcd(100))
    generic_short = generic_calls(6, watched_gcd(100))
    generic_long = generic_calls(24, watched_gcd(100))

    assert generic_short >= 6, "the Fraction control must exhibit the per-draw enormous gcds"
    assert generic_long - generic_short >= 18, (
        "the control must grow with the draws: one enormous gcd per added centred term"
    )
    assert fast_long == fast_short, (
        f"the exact route made {fast_long} enormous-enormous gcds on 24 draws against "
        f"{fast_short} on 6: the per-draw arithmetic must carry no reductions at all"
    )
    assert fast_long * 4 < generic_long, "the fix must remove the chain, not shorten it"
