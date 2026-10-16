"""The centred moments: exactly the naive values, without the mean's denominator in every term.

Authority: `[G p.20]` (the daily moments and the lag-1 autocorrelation are reported beside the
metric and the series' sample length) and `specs/p2_design.md` §19 (the measured exact-rational
performance wall). The rules this module pins:

* the **values are the naive ones**: ``summarise``'s mean, standard deviation text and the lag-1
  autocorrelation equal the centred formulation ``Σ(x - m)²`` / ``Σ(x_t - m)(x_{t-1} - m)`` computed
  directly, exactly, on the same series;
* the **cost is not**: an adversarial series (denominators of distinct primes, so the mean's
  denominator is the LCM of them all) is computed with no long chain of gcds between two
  enormous integers — the property that made the variance and the autocorrelation numerator take
  minutes each on the complete tape, asserted **without any wall-clock threshold**.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

import eval_support
import pytest
import yaml

from aiquant.runs.numbers import sqrt_decimal_text
from aiquant.search.dsl import compile_source, load_limits
from aiquant.search.eval import packet
from aiquant.search.eval.account import AccountRun
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.packet import autocorrelation_lag1, summarise

#: The adversarial series' length: enough terms for the LCM accumulation to be unmistakable.
_SERIES_LENGTH = 60
#: The smallest prime factor used to build the adversarial denominators (distinct per term, so the
#: series' denominators are pairwise coprime and their LCM is the product).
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


def _adversarial_series() -> tuple[Fraction, ...]:
    """A series of pairwise-coprime denominators: the LCM accumulation's worst case."""
    return tuple(
        Fraction(2 * index + 1 if index % 2 == 0 else -(2 * index + 3), prime)
        for index, prime in enumerate(_PRIMES[:_SERIES_LENGTH])
    )


def _digits(value: int) -> int:
    """The decimal digit count of an integer (no ``str`` conversion of a huge value)."""
    magnitude = abs(value)
    return 1 if magnitude == 0 else int(magnitude.bit_length() * 0.3010299956639812) + 1


def _naive_centred_squares(returns: tuple[Fraction, ...]) -> Fraction:
    """The pre-optimisation formulation, verbatim: ``Σ(x - m)²`` with the computed mean."""
    mean = sum(returns, Fraction(0)) / len(returns)
    return sum(((value - mean) ** 2 for value in returns), Fraction(0))


def _naive_lag_sum(returns: tuple[Fraction, ...]) -> Fraction:
    """The pre-optimisation formulation, verbatim: ``Σ(x_t - m)(x_{t-1} - m)``."""
    mean = sum(returns, Fraction(0)) / len(returns)
    return sum(
        ((returns[index] - mean) * (returns[index - 1] - mean) for index in range(1, len(returns))),
        Fraction(0),
    )


class _GcdWatch:
    """A pass-through ``math`` proxy counting gcd calls whose **two** operands are enormous.

    A gcd with a short operand is cheap (Euclid reduces the long one modulo the short one in one
    step); the quadratic blow-up the wall showed is a gcd between two operands that both carry the
    accumulated digits. Counting those, with digit thresholds rather than seconds, is the
    timing-independent form of the cost this module's fix removes.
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


def test_the_published_moments_are_the_naive_centred_values() -> None:
    """The fixture walk's published mean, dispersion and autocorrelation are the centered values.

    The full public path (the C3 fixture world, one walk, ``summarise``) is compared against the
    centred formulation computed directly on the walk's own net returns: same mean exactly, same
    standard-deviation text (the exact variance's 40-significant-digit square root) and the same
    exact lag-1 autocorrelation. The program is the fixture's **own declared source text** (read
    from the fixture, never restated here).
    """
    declared = yaml.safe_load(
        (eval_support.C3_FIXTURE_DIR / "00_inputs.yaml").read_text(encoding="utf-8")
    )
    program = compile_source(
        declared["compiled_program"]["source_text"]["values"]["text"],
        limits=load_limits(eval_support.REPO / "specs" / "search_spec.yaml"),
    )
    outcome = eval_support.walk(program, eval_support.fixture_world())
    returns = outcome.result.series.net_returns
    assert len(returns) == len(eval_support.DAYS)
    naive_mean = sum(returns, Fraction(0)) / len(returns)
    naive_centred = _naive_centred_squares(returns)
    assert outcome.summary.daily_mean == naive_mean
    assert outcome.summary.daily_sd_decimal == sqrt_decimal_text(naive_centred / (len(returns) - 1))
    assert outcome.summary.autocorrelation_lag1_decimal is not None
    assert outcome.summary.autocorrelation_lag1_decimal == packet.significant_decimal(
        packet._decimal_of(_naive_lag_sum(returns) / naive_centred)
    )
    assert autocorrelation_lag1(returns) == _naive_lag_sum(returns) / naive_centred


def test_the_moment_sums_are_exactly_the_centred_forms_on_an_adversarial_series() -> None:
    """The uncentred route is the **same rational** where the mean's denominator is the LCM.

    Every denominator is a distinct prime, so the series' mean carries ~390 digits and each centred
    term would carry ~780: the exact equalities below are what forbids trading the identity for a
    rounding shortcut.
    """
    returns = _adversarial_series()
    total, squares = packet._uncentred_sums(returns)
    assert total == sum(returns, Fraction(0))
    assert squares == sum((value * value for value in returns), Fraction(0))
    mean = total / len(returns)
    assert _digits(mean.denominator) > 300, "the scenario must be the LCM-adversarial one"
    assert packet._centred_sum_of_squares(total, squares, len(returns)) == _naive_centred_squares(
        returns
    )
    assert packet._centred_lag_sum(returns, total=total, count=len(returns)) == _naive_lag_sum(
        returns
    )
    # and through the public entry point: the autocorrelation is the naive ratio, bit for bit
    naive = _naive_lag_sum(returns) / _naive_centred_squares(returns)
    assert autocorrelation_lag1(returns) == naive
    # the published decimal rendering agrees too, so the rewrite is invisible to the packet
    assert packet.significant_decimal(packet._decimal_of(naive)) == packet.significant_decimal(
        packet._decimal_of(autocorrelation_lag1(returns))
    )


def test_a_summarised_run_keeps_the_moments_and_the_variance_identity() -> None:
    """``summarise`` publishes exactly the centred moments for a run it did not walk.

    The run is coherent by construction (``net_returns[i] = equity[i]/equity[i-1] - 1`` from a
    starting equity of 1), which is the relation the account walk itself produces; the variance is
    not a published field, so it is read through the standard-deviation text it renders.
    """
    returns = _adversarial_series()
    equity_path: list[Fraction] = []
    equity = Fraction(1)
    for value in returns:
        equity = equity * (1 + value)
        equity_path.append(equity)
    run = AccountRun(
        days=(),
        starting_equity=Fraction(1),
        net_returns=returns,
        gross_returns=returns,
        no_cost_returns=returns,
        equity_path=tuple(equity_path),
        gross_equity_path=tuple(equity_path),
        no_cost_equity_path=tuple(equity_path),
    )
    summary = summarise(run)
    naive_mean = sum(returns, Fraction(0)) / len(returns)
    assert summary.daily_mean == naive_mean
    assert summary.daily_sd_decimal == sqrt_decimal_text(
        _naive_centred_squares(returns) / (len(returns) - 1)
    )
    # the run's returns are the equity path's own ratios (the walk's own relation)
    previous = [Fraction(1), *equity_path[:-1]]
    assert all(
        returns[index] == equity_path[index] / previous[index] - 1 for index in range(len(returns))
    )


def test_the_moments_do_not_run_a_chain_of_enormous_gcds(watched_gcd: Any) -> None:
    """The cost structure: the number of enormous-enormous gcds does **not** grow with the series.

    On an adversarial series the centred formulation performs one such gcd per term (each centred
    term carries the mean's denominator, and the running sum's denominator grows with it), which is
    exactly the quadratic wall `specs/p2_design.md` §19 measured: the count is linear in the number
    of terms and each call's operands grow with the accumulated digits. The uncentred route performs
    only its final combination's few reductions, whatever the series length. Both counts are
    threshold counts of *digit lengths*, so the assertion is timing-independent: it cannot pass by
    being fast on a quiet host, and it cannot fail by being slow on a busy one.
    """
    short = _adversarial_series()[:20]
    long = _adversarial_series()

    def fixed_calls(returns: tuple[Fraction, ...], watch: Any) -> int:
        total, squares = packet._uncentred_sums(returns)
        _ = watch
        packet._centred_sum_of_squares(total, squares, len(returns))
        packet._centred_lag_sum(returns, total=total, count=len(returns))
        return int(watch.large_pairs)

    def naive_calls(returns: tuple[Fraction, ...], watch: Any) -> int:
        _naive_centred_squares(returns)
        _naive_lag_sum(returns)
        return int(watch.large_pairs)

    fixed_short = fixed_calls(short, watched_gcd(100))
    fixed_long = fixed_calls(long, watched_gcd(100))
    naive_short = naive_calls(short, watched_gcd(100))
    naive_long = naive_calls(long, watched_gcd(100))

    assert naive_short >= len(short), (
        "the centred reference must exhibit the per-term enormous gcds it is the control for"
    )
    assert naive_long - naive_short >= len(long) - len(short), (
        "the control must grow with the series: one enormous gcd per centred term"
    )
    assert fixed_long == fixed_short, (
        f"the uncentred route made {fixed_long} enormous-enormous gcds on {len(long)} terms "
        f"against {fixed_short} on {len(short)}: the identity's final reductions are a constant, "
        "not a chain"
    )
    assert fixed_long * 4 < naive_long, "the fix must remove the chain, not shorten it"


def test_the_autocorrelation_is_unchanged_on_a_constant_and_a_tiny_series() -> None:
    """The refusals and the special values are where the identity must not invent a denominator."""
    constants = tuple(Fraction(3, 7) for _ in range(5))
    assert packet._lag1_autocorrelation_or_none(constants) is None
    with pytest.raises(EvaluationInputError):
        autocorrelation_lag1(constants)
    with pytest.raises(EvaluationInputError):
        autocorrelation_lag1([Fraction(1)])
    alternating = (Fraction(1), Fraction(-1), Fraction(1), Fraction(-1))
    assert autocorrelation_lag1(alternating) == _naive_lag_sum(
        alternating
    ) / _naive_centred_squares(alternating)
