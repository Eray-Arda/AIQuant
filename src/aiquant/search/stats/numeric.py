"""Exact-or-float arithmetic shared by the 0C statistics.

Design rule (``specs/c4_design.md`` section 5): where the fixture claims exactness -- matrix sums,
resample multiplicities, p-value counts, ranks, quantile order statistics, the Holm arithmetic --
the statistics compute in :class:`fractions.Fraction` and return a ``Fraction``; a float enters only
through a transcendental step (``Phi``/``PhiInv``, a square root) and never feeds a later exact
step.

The helpers below therefore **preserve the input tower**: a sequence of ``Fraction``/``int`` values
is summed, averaged, differenced and ratioed exactly; the first float in the sequence selects the
float path for the whole sequence (never a mixed one). No helper returns NaN for a defined input: a
degenerate input raises or returns ``None``, and the callers turn that into a reason-carrying
refusal.

The centred moments of an **exact** sequence are computed from the sequence's own uncentred sums
(``specs/p2_design.md`` sections 19 and 20): the centred formulation ``Σ(x - m)²`` carries the
mean's denominator -- the LCM of the series' denominators, tens of thousands of digits on a real
return series -- into every term, and each addition of two such terms then costs a gcd between two
enormous, increasingly coprime integers (measured on the complete tape: 76 s for the lag-1
autocorrelation of 1,371 daily returns). The identities used here are exact in the rationals, so the
returned value is the *identical* rational the centred formulation produced; a float sequence keeps
the centred formulation verbatim, so no float result moves."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import TypeAlias

__all__ = [
    "Number",
    "Series",
    "SeriesMap",
    "StatisticInputError",
    "has_zero_variance",
    "is_finite_series",
    "kurtosis_g4",
    "lag1_autocorrelation",
    "mean",
    "pearson_correlation",
    "percentile_index",
    "population_std",
    "quantile",
    "sample_std",
    "skewness_g3",
    "total",
]

#: An exact rational (the fixtures) or a float (a measured series).
Number: TypeAlias = int | Fraction | float

#: One column of a daily-return matrix over a common calendar.
Series: TypeAlias = Sequence[Number]

#: The family's columns: candidate/trial id -> its daily series (all on the same calendar).
SeriesMap: TypeAlias = Mapping[str, Series]


class StatisticInputError(ValueError):
    """An impossible argument to a statistic: a programming error, never a statistical refusal.

    A *statistically* undefined case is a value with a reason code ([G p.23]); this exception is for
    arguments no data could produce (a negative standard deviation, a negative ``gamma``, series of
    different lengths, a level outside ``(0, 1)``)."""


def _exact(values: Sequence[Number]) -> bool:
    """Whether every value is exact (no float), i.e. the exact tower applies."""
    return not any(isinstance(value, float) for value in values)


def is_finite_series(values: Sequence[Number]) -> bool:
    """Whether every value is finite; a NaN or an infinity is not an observation."""
    return all(not isinstance(value, float) or math.isfinite(value) for value in values)


def total(values: Sequence[Number]) -> Number:
    """The sum, exact when every value is exact (an ``int``/``Fraction`` sequence stays exact)."""
    if _exact(values):
        return sum((Fraction(value) for value in values), Fraction(0))
    return sum((float(value) for value in values), 0.0)


def mean(values: Sequence[Number]) -> Number:
    """The arithmetic mean, exact when every value is exact.

    Raises:
        StatisticInputError: the sequence is empty (an undefined mean is an error, never 0).
    """
    if not values:
        raise StatisticInputError("a mean needs at least one observation")
    return total(values) / len(values)


def has_zero_variance(values: Sequence[Number]) -> bool:
    """Whether the series has zero variance -- checked exactly, so a constant float series counts.

    ``all values equal`` is the definition (a float mean of a constant series is not always the
    constant exactly, so the computed variance of a constant float series can be a rounding artefact
    above zero); the computed variance is checked as well for completeness."""
    if len(values) < 2:
        return True
    first = values[0]
    if all(value == first for value in values):
        return True
    if _exact(values):
        return total([(value - first) ** 2 for value in values]) == 0
    return float(mean(_squared_deviations(values))) == 0.0


def _squared_deviations(values: Sequence[Number]) -> list[Number]:
    """``(x - mean) ** 2`` for every value, in the values' own tower (the float path's own form)."""
    centre = mean(values)
    return [(value - centre) ** 2 for value in values]


def _exact_sum(values: Sequence[Number]) -> Fraction:
    """``Σx`` over an exact sequence (the caller has established the tower is exact)."""
    return sum((Fraction(value) for value in values), Fraction(0))


def _exact_power_sum(values: Sequence[Number], power: int) -> Fraction:
    """``Σx^k`` over an exact sequence (``k >= 1``): a sum of the series' own powers."""
    return sum((Fraction(value) ** power for value in values), Fraction(0))


def _exact_uncentred_sums(values: Sequence[Number]) -> tuple[Fraction, Fraction]:
    """``(Σx, Σx²)`` over an exact sequence -- the sums every centred moment is built from."""
    return _exact_sum(values), _exact_power_sum(values, 2)


def _exact_centred_squares(values: Sequence[Number]) -> Fraction:
    """``Σ(x - m)²`` over an exact sequence, by ``Σx² - (Σx)²/n`` with ``m = (Σx)/n``.

    The identity holds exactly in the rationals (see the module docstring): the summands are the
    series' own squares, whose denominators do not carry the mean's, and the identity is applied
    once at the end -- a constant number of large-integer operations instead of one huge gcd per
    term. The value is the identical rational the centred formulation produced.
    """
    count = len(values)
    total_value, squares = _exact_uncentred_sums(values)
    return squares - total_value * total_value / count


def _exact_centred_lag_sum(values: Sequence[Number]) -> Fraction:
    """``Σ_t (x_t - m)(x_{t+1} - m)`` over an exact sequence, by the uncentred identity.

    ``Σ_t x_t x_{t+1} - m·(Σ_t x_t + Σ_t x_{t+1}) + (n - 1)·m²`` with ``m = (Σx)/n``: every summand
    is a product or a partial sum of the series' own terms, so no term carries the mean's
    denominator (see :func:`_exact_centred_squares`). ``Σ_t x_t`` over the ``n - 1`` pairs is
    ``Σx - x_{n-1}`` and ``Σ_t x_{t+1}`` is ``Σx - x_0``.

    Raises:
        StatisticInputError: fewer than two observations (there is no lagged pair to sum).
    """
    count = len(values)
    if count < 2:
        raise StatisticInputError("a lagged sum needs at least two observations")
    total_value = _exact_sum(values)
    mean_value = total_value / count
    lagged = sum(
        (Fraction(values[index]) * Fraction(values[index + 1]) for index in range(count - 1)),
        Fraction(0),
    )
    between = 2 * total_value - Fraction(values[0]) - Fraction(values[-1])
    return lagged - mean_value * between + (count - 1) * mean_value * mean_value


def _exact_centred_third_and_second(values: Sequence[Number]) -> tuple[Fraction, Fraction]:
    """``(Σ(x - m)², Σ(x - m)³)`` over an exact sequence, by the uncentred identities.

    Expanding the product gives ``Σx³ - 3m·Σx² + 2n·m³`` (using ``Σx = n·m``), so again no summand
    carries the mean's denominator (see :func:`_exact_centred_squares`).
    """
    count = len(values)
    total_value, squares = _exact_uncentred_sums(values)
    cubes = _exact_power_sum(values, 3)
    mean_value = total_value / count
    second = squares - total_value * total_value / count
    return second, cubes - 3 * mean_value * squares + 2 * count * mean_value**3


def _exact_centred_fourth_and_second(values: Sequence[Number]) -> tuple[Fraction, Fraction]:
    """``(Σ(x - m)², Σ(x - m)⁴)`` over an exact sequence, by the uncentred identities.

    ``Σx⁴ - 4m·Σx³ + 6m²·Σx² - 3n·m⁴`` with ``m = (Σx)/n`` (see :func:`_exact_centred_squares`).
    """
    count = len(values)
    total_value, squares = _exact_uncentred_sums(values)
    cubes = _exact_power_sum(values, 3)
    fourths = _exact_power_sum(values, 4)
    mean_value = total_value / count
    return (
        squares - total_value * total_value / count,
        fourths
        - 4 * mean_value * cubes
        + 6 * mean_value * mean_value * squares
        - 3 * count * mean_value**4,
    )


def population_std(values: Sequence[Number]) -> float:
    """The population standard deviation (divisor ``n``; the house D102 estimator, reused from PB5).

    An exact sequence takes the uncentred identity (:func:`_exact_centred_squares`): the same
    rational, without a gcd between two enormous integers per term.

    Raises:
        StatisticInputError: the sequence is empty.
    """
    if not values:
        raise StatisticInputError("a standard deviation needs at least one observation")
    if _exact(values):
        return math.sqrt(float(_exact_centred_squares(values) / len(values)))
    return math.sqrt(float(mean(_squared_deviations(values))))


def sample_std(values: Sequence[Number]) -> float:
    """The ``n - 1`` divisor standard deviation (used for the t-statistic context only).

    An exact sequence takes the uncentred identity (:func:`_exact_centred_squares`).

    Raises:
        StatisticInputError: fewer than two observations.
    """
    if len(values) < 2:
        raise StatisticInputError("a sample standard deviation needs at least two observations")
    deviation: Number
    if _exact(values):
        deviation = _exact_centred_squares(values) / (len(values) - 1)
    else:
        deviation = total(_squared_deviations(values)) / (len(values) - 1)
    return math.sqrt(float(deviation))


def skewness_g3(values: Sequence[Number]) -> float:
    """The sample skewness ``g3 = m3 / m2**(3/2)`` ([G p.23]'s ``g3``).

    Raises:
        StatisticInputError: an empty series or a zero second moment (no skewness exists).
    """
    if not values:
        raise StatisticInputError("a skewness needs at least one observation")
    second: Number
    third: float
    if _exact(values):
        squared, cubed = _exact_centred_third_and_second(values)
        second = squared / len(values)
        if float(second) == 0.0:
            raise StatisticInputError("a zero second moment has no skewness")
        third = float(cubed / len(values))
    else:
        centre = mean(values)
        second = total([(value - centre) ** 2 for value in values]) / len(values)
        if float(second) == 0.0:
            raise StatisticInputError("a zero second moment has no skewness")
        third = float(total([(value - centre) ** 3 for value in values]) / len(values))
    deviation = float(second)
    return third / (deviation * math.sqrt(deviation))  # m2 ** 1.5, without a float power


def kurtosis_g4(values: Sequence[Number]) -> float:
    """The ordinary kurtosis ``g4 = m4 / m2**2`` ([G p.23]; normal = 3).

    Raises:
        StatisticInputError: an empty series or a zero second moment.
    """
    if not values:
        raise StatisticInputError("a kurtosis needs at least one observation")
    second: Number
    fourth: float
    if _exact(values):
        squared, fourth_power = _exact_centred_fourth_and_second(values)
        second = squared / len(values)
        if float(second) == 0.0:
            raise StatisticInputError("a zero second moment has no kurtosis")
        fourth = float(fourth_power / len(values))
    else:
        centre = mean(values)
        second = total([(value - centre) ** 2 for value in values]) / len(values)
        if float(second) == 0.0:
            raise StatisticInputError("a zero second moment has no kurtosis")
        fourth = float(total([(value - centre) ** 4 for value in values]) / len(values))
    deviation = float(second)
    return fourth / (deviation * deviation)  # m2 ** 2, without a float power


def lag1_autocorrelation(values: Sequence[Number]) -> Number:
    """The first-order autocorrelation, exact when the values are exact ([G p.20]).

    ``sum (x_t - m)(x_{t+1} - m) / sum (x_t - m)^2`` over ``t = 0 .. n - 2`` -- the estimator PB5
    reports beside every metric. A series shorter than three rows or with zero variance returns 0
    (there is no first-order dependence to report, and it is never a refusal: [G p.20] asks for the
    number beside the metric, not for a test).

    An exact series is computed through the uncentred identities (:func:`_exact_centred_squares`,
    :func:`_exact_centred_lag_sum`): the identical rationals without the mean's denominator in every
    term. A float series keeps the centred formulation verbatim."""
    if len(values) < 3:
        return Fraction(0) if _exact(values) else 0.0
    if _exact(values):
        exact_denominator = _exact_centred_squares(values)
        if float(exact_denominator) == 0.0:
            return Fraction(0)
        return _exact_centred_lag_sum(values) / exact_denominator
    centre = mean(values)
    numerator = total(
        [
            (values[index] - centre) * (values[index + 1] - centre)
            for index in range(len(values) - 1)
        ]
    )
    denominator = total([(value - centre) ** 2 for value in values])
    if float(denominator) == 0.0:
        return Fraction(0) if _exact(values) else 0.0
    return numerator / denominator


def pearson_correlation(left: Sequence[Number], right: Sequence[Number]) -> float | None:
    """The Pearson correlation of two aligned series, or ``None`` when it is undefined.

    ``None`` means one of the two series has zero variance (no correlation exists); the caller
    decides whether that refuses the statistic or drops the edge (ES-2 records the clustering rule).

    Two **exact** series are computed through the uncentred sums: ``Σ(x - mx)² = Σx² - (Σx)²/n``
    and ``Σ(x - mx)(y - my) = Σxy - (Σx)(Σy)/n`` -- the identical rationals, without the means'
    denominators in every term. Any float in either series keeps the centred formulation verbatim,
    so no float result moves.

    Raises:
        StatisticInputError: the two series have different lengths.
    """
    if len(left) != len(right):
        raise StatisticInputError(
            f"a correlation needs aligned series (got {len(left)} and {len(right)} rows)"
        )
    if not left:
        raise StatisticInputError("a correlation needs at least one observation")
    if _exact(left) and _exact(right):
        count = len(left)
        left_total, left_squares = _exact_uncentred_sums(left)
        right_total, right_squares = _exact_uncentred_sums(right)
        exact_left_second = left_squares - left_total * left_total / count
        exact_right_second = right_squares - right_total * right_total / count
        if float(exact_left_second) == 0.0 or float(exact_right_second) == 0.0:
            return None
        cross = _exact_sum(
            [Fraction(left[index]) * Fraction(right[index]) for index in range(count)]
        )
        exact_covariance = cross - left_total * right_total / count
        return float(exact_covariance) / (
            math.sqrt(float(exact_left_second)) * math.sqrt(float(exact_right_second))
        )
    left_mean = mean(left)
    right_mean = mean(right)
    left_second = total([(value - left_mean) ** 2 for value in left])
    right_second = total([(value - right_mean) ** 2 for value in right])
    if float(left_second) == 0.0 or float(right_second) == 0.0:
        return None
    covariance = total(
        [(left[index] - left_mean) * (right[index] - right_mean) for index in range(len(left))]
    )
    return float(covariance) / (math.sqrt(float(left_second)) * math.sqrt(float(right_second)))


def percentile_index(q: Fraction, n: int) -> int:
    """The 0-based nearest-rank index ``floor(q * n)`` on an ascending list of ``n`` values.

    The convention is fixed by the fixtures (R13 for the bootstrap interval, and the same rule for
    PD35's path quartiles): ``floor(q * n)``, clamped to ``n - 1`` at ``q = 1`` so the index always
    addresses a stored value.

    Raises:
        StatisticInputError: ``n < 1`` or ``q`` outside ``[0, 1]``.
    """
    if n < 1:
        raise StatisticInputError("a quantile needs at least one value")
    if not 0 <= q <= 1:
        raise StatisticInputError(f"a quantile level must lie in [0, 1], got {q}")
    return min(int(q * n), n - 1)


def quantile(ascending: Sequence[Number], q: Fraction) -> Number:
    """The ``q``-quantile of an ascending list by :func:`percentile_index` (nearest rank).

    Raises:
        StatisticInputError: an empty list or a level outside ``[0, 1]``.
    """
    return ascending[percentile_index(q, len(ascending))]
