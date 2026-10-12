"""The C5 zero-edge generator: channels, tape, price path, moments, gates and the fit report.

Design: ``specs/c5_design.md`` sections 4, 5.2, 5.3 and 3.3. Authority: [G p.24] ("Zero
conditional-mean innovations with cross-asset factors, fat tails and clustered volatility", "a
martingale price can be generated with properly mean-adjusted log innovations", "preserve common
market shocks across instruments") and the C5 hand fixture
``tests/fixtures/hand/c5/01_zero_edge.yaml``,
whose declared channels and exact values this module reproduces cell for cell.

The construction is the fixture's, in **milli-units** of log return and exact rational arithmetic::

    r_{i,d} = lambda_i * u_d + w_{i,d},   w_{i,d} = a_i * b_d + c_i * e_d

with every channel summing to zero, so each instrument's tape sums to exactly 0 and the day sums
follow the declared factor path ``u_d * sum(lambda)``. Because the *log* innovations are
mean-adjusted, the price path ``p_{i,d} = 100 * exp(sum_{j<=d} r_{i,j} / 1000)`` is a martingale in
the price sense (``p_{i,8} = p_{i,0} = 100`` exactly); the implied simple returns have the positive
convexity mean, which is correct and is exactly the artefact [G p.24] warns about when the
adjustment is skipped.

All compared values are exact (:class:`fractions.Fraction`). Irrational renderings use
:class:`decimal.Decimal` at a declared precision with ``ROUND_HALF_EVEN`` (the D129 precision
reading): 80 digits of working precision, 25 significant digits for a fitted moment, 12 significant
digits for a CSV price.
"""

from __future__ import annotations

import functools
import itertools
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from fractions import Fraction
from math import gcd
from typing import Final, TypeVar

from aiquant.nulls.tables import render_25_significant

__all__ = [
    "C0B_MEASURED_NOT_AVAILABLE",
    "DAY_PERMUTATION_DRAW",
    "DECLARED_CONSTRUCTION_DRAW",
    "G3_BAND_HI",
    "G3_BAND_LO",
    "TOLERANCE_BOUND_TO_MEASURED_VALUE",
    "MomentFitRow",
    "ShuffleEnumeration",
    "TapeMoments",
    "TwoRowShuffleEnumeration",
    "WorldDraw",
    "ZeroEdgeParameters",
    "ZeroEdgeTape",
    "ar1_of_squared_returns",
    "coherence_gates",
    "coherent_day_orders",
    "counterfactual_centered_simple_returns_total",
    "day_order_of",
    "draw_day_order",
    "enumerate_single_row_shuffles",
    "enumerate_two_row_shuffles",
    "implied_simple_returns",
    "max_abs_simple_minus_log",
    "mean_pairwise_correlation",
    "moment_fit_report",
    "pairwise_structure",
    "permuted_parameters",
    "population_central_moment",
    "population_mean",
    "price_path",
    "render_fraction_cell",
    "zero_edge_parameters",
    "zero_edge_tape",
    "zero_factor_witness",
]

#: PD45's measured panel does not exist while 0C builds offline (fixture C5-A2).
C0B_MEASURED_NOT_AVAILABLE: Final = "C0B_MEASURED_not_available"
#: The tolerance is bound to the measured value at FROZEN_v1 (fixture C5-A2), never invented.
TOLERANCE_BOUND_TO_MEASURED_VALUE: Final = "tolerance_bound_to_measured_value"

#: The G3 clustering band declared by the fixture (``coherence_gates`` G3_band).
G3_BAND_LO: Final = Fraction(-1, 10)
G3_BAND_HI: Final = Fraction(2, 5)

#: 80-digit working precision; ``ROUND_HALF_EVEN`` (the fixture's own rendering rule).
_WORKING: Final = Context(prec=80, rounding=ROUND_HALF_EVEN)
_ROOT_PRECISION: Final = 40  # the correlation roots' precision (D129: a declared precision)


def _decimal_of(value: Fraction, *, sig: int = 80) -> Decimal:
    """A rational as a ``Decimal`` at ``sig`` significant digits (never through a float)."""
    with localcontext(_WORKING):
        exact = Decimal(value.numerator) / Decimal(value.denominator)
        return +Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(exact)


def _sqrt(value: Decimal, *, sig: int = _ROOT_PRECISION) -> Decimal:
    """A square root at a declared precision (D129's reading: precision, not bit-exact radicals)."""
    with localcontext(Context(prec=sig, rounding=ROUND_HALF_EVEN)):
        return value.sqrt()


# ------------------------------------------------------------------ parameters and the tape
@dataclass(frozen=True, slots=True)
class ZeroEdgeParameters:
    """The declared channel parameters (fixture ``generator.parameters``; every sum is zero)."""

    factor_channel_u: tuple[Fraction, ...]
    channel_b: tuple[Fraction, ...]
    channel_e: tuple[Fraction, ...]
    loading_a: tuple[Fraction, ...]
    loading_c: tuple[Fraction, ...]
    lambda_loadings: tuple[Fraction, ...]
    seed: int

    @property
    def days(self) -> int:
        """The number of innovation days (the tape window)."""
        return len(self.factor_channel_u)

    def declared_factor_path(self) -> tuple[Fraction, ...]:
        """``u_d * sum(lambda)`` — the exact day-sum path a coherent world must reproduce (G2)."""
        return tuple(u * sum(self.lambda_loadings) for u in self.factor_channel_u)

    def channels(self) -> tuple[tuple[Fraction, ...], ...]:
        """``w_{i,.} = a_i * b + c_i * e`` per instrument (the fixture's published channels)."""
        return tuple(
            tuple(
                a * b_d + c * e_d for b_d, e_d in zip(self.channel_b, self.channel_e, strict=True)
            )
            for a, c in zip(self.loading_a, self.loading_c, strict=True)
        )


def zero_edge_parameters() -> ZeroEdgeParameters:
    """The fixture's declared W-ZE parameters (``01_zero_edge.yaml`` ``generator.parameters``).

    Every value is transcribed from the fixture, which is the authority; the seed documents the
    published draw and is recorded in every campaign manifest ([G p.25], PD45).
    """

    def channels(values: tuple[int, ...]) -> tuple[Fraction, ...]:
        return tuple(Fraction(value) for value in values)

    return ZeroEdgeParameters(
        factor_channel_u=channels((-3, -3, -3, -3, -3, -3, 6, 12)),
        channel_b=channels((1, 2, -1, -2, 1, 1, -1, -1)),
        channel_e=channels((-1, 0, 1, 1, -1, 0, 1, -1)),
        loading_a=channels((1, -1, 1, -1)),
        loading_c=channels((1, 1, -1, -1)),
        lambda_loadings=(Fraction(1), Fraction(1), Fraction(1, 2), Fraction(1, 2)),
        seed=20261012,
    )


@dataclass(frozen=True, slots=True)
class ZeroEdgeTape:
    """The realized W-ZE innovation tape: one rational row per instrument, exact by construction."""

    instrument_symbols: tuple[str, ...]
    parameters: ZeroEdgeParameters
    tape: tuple[tuple[Fraction, ...], ...]

    @property
    def instruments(self) -> int:
        """The number of instruments."""
        return len(self.instrument_symbols)

    @property
    def days(self) -> int:
        """The number of innovation days."""
        return self.parameters.days

    def row(self, index: int) -> tuple[Fraction, ...]:
        """One instrument's innovation row."""
        return self.tape[index]

    def row_of(self, symbol: str) -> tuple[Fraction, ...]:
        """One instrument's innovation row, by symbol.

        Raises:
            KeyError: the symbol is not part of this tape.
        """
        return self.tape[self.instrument_symbols.index(symbol)]

    def row_sums(self) -> tuple[Fraction, ...]:
        """``sum_d r_{i,d}`` per instrument - exactly 0 (G1)."""
        return tuple(sum(row, Fraction(0)) for row in self.tape)

    def day_sums(self) -> tuple[Fraction, ...]:
        """``sum_i r_{i,d}`` per day — the declared factor path (G2)."""
        return tuple(
            sum((self.tape[i][d] for i in range(self.instruments)), Fraction(0))
            for d in range(self.days)
        )

    def cross_sectional_means(self) -> tuple[Fraction, ...]:
        """``day_sum_d / N`` per day (the fixture's published cross-sectional means)."""
        return tuple(value / self.instruments for value in self.day_sums())

    def cumulative_log_milli(self, index: int) -> tuple[Fraction, ...]:
        """``sum_{j<=d} r_{i,j}`` for ``d = 0..days`` (the log-innovation path, exact)."""
        running = Fraction(0)
        out = [Fraction(0)]
        for value in self.tape[index]:
            running += value
            out.append(running)
        return tuple(out)

    def world_verdict(self) -> CoherenceVerdict:
        """The four gates against the declared factor path (the fixture's world verdict)."""
        return coherence_gates(self, self.parameters.declared_factor_path())


def zero_edge_tape(parameters: ZeroEdgeParameters | None = None) -> ZeroEdgeTape:
    """Build the W-ZE tape from its declared parameters (the fixture's exact construction)."""
    declared = zero_edge_parameters() if parameters is None else parameters
    channels = declared.channels()
    tape = tuple(
        tuple(lam * u + w for u, w in zip(declared.factor_channel_u, row, strict=True))
        for lam, row in zip(declared.lambda_loadings, channels, strict=True)
    )
    return ZeroEdgeTape(
        instrument_symbols=("AAA", "BBB", "CCC", "DDD"), parameters=declared, tape=tape
    )


# -------------------------------------------------------------------------------- moments
def population_mean(values: Sequence[Fraction]) -> Fraction:
    """The arithmetic mean of an exact sequence."""
    return sum(values, Fraction(0)) / len(values)


def population_central_moment(values: Sequence[Fraction], order: int) -> Fraction:
    """The ``order``-th population central moment (divisor ``n``; the fixture's own rule)."""
    mean = population_mean(values)
    return sum(((value - mean) ** order for value in values), Fraction(0)) / len(values)


def ar1_of_squared_returns(values: Sequence[Fraction]) -> Fraction:
    """The lag-1 autocorrelation of the squared series (the fixture's exact construction).

    ``sum_{d=1..n-1} (y_d - ybar)(y_{d+1} - ybar) / sum (y_d - ybar)^2`` with ``y_d = value_d^2``;
    the divisor cancels, so the value is exact.
    """
    squares = [value * value for value in values]
    mean = population_mean(squares)
    numerator = sum(
        ((squares[d] - mean) * (squares[d + 1] - mean) for d in range(len(squares) - 1)),
        Fraction(0),
    )
    denominator = sum(((value - mean) ** 2 for value in squares), Fraction(0))
    if denominator == 0:
        raise ValueError("the squared series is constant: the AR(1) denominator is zero")
    return numerator / denominator


@dataclass(frozen=True, slots=True)
class TapeMoments:
    """Exact central moments of one tape or of the pooled tape (the fixture's table)."""

    n: int
    mean: Fraction
    variance: Fraction
    skewness: Fraction
    kurtosis_raw: Fraction
    excess_kurtosis: Fraction
    ar1_of_squared_returns: Fraction | None


def moments_of(values: Sequence[Fraction], *, with_ar1: bool) -> TapeMoments:
    """The exact moments of a series (population moments; AR(1) only where the series is a path)."""
    variance = population_central_moment(values, 2)
    fourth = population_central_moment(values, 4)
    kurtosis = fourth / (variance * variance) if variance != 0 else Fraction(0)
    return TapeMoments(
        n=len(values),
        mean=population_mean(values),
        variance=variance,
        skewness=population_central_moment(values, 3),
        kurtosis_raw=kurtosis,
        excess_kurtosis=kurtosis - 3,
        ar1_of_squared_returns=ar1_of_squared_returns(values) if with_ar1 else None,
    )


def pairwise_structure(
    tape: ZeroEdgeTape,
) -> Mapping[tuple[int, int], tuple[Fraction, Fraction, Decimal]]:
    """``{(i, j): (covariance, correlation_squared, correlation)}`` for every instrument pair.

    The covariance is exact; the correlation is the square root of the exact ``rho^2`` at the
    declared root precision (its sign is positive by the declared common factor, which the caller
    asserts).
    """
    out: dict[tuple[int, int], tuple[Fraction, Fraction, Decimal]] = {}
    variances = [population_central_moment(row, 2) for row in tape.tape]
    for i in range(tape.instruments):
        for j in range(i + 1, tape.instruments):
            covariance = population_mean(
                [a * b for a, b in zip(tape.tape[i], tape.tape[j], strict=True)]
            )
            squared = covariance * covariance / (variances[i] * variances[j])
            out[(i, j)] = (covariance, squared, _sqrt(_decimal_of(squared)))
    return out


def mean_pairwise_correlation(tape: ZeroEdgeTape) -> Decimal:
    """The arithmetic mean of the six pairwise correlations (25 significant digits)."""
    structure = pairwise_structure(tape)
    total = sum((value[2] for value in structure.values()), Decimal(0))
    with localcontext(_WORKING):
        return +Context(prec=25, rounding=ROUND_HALF_EVEN).create_decimal(total / Decimal(6))


# ------------------------------------------------------------------------ price path
def price_path(tape: ZeroEdgeTape, index: int) -> tuple[Decimal, ...]:
    """``p_d = 100 * exp(sum_{j<=d} r_j / 1000)`` for ``d = 0..days`` (the fixture's rendering)."""
    with localcontext(_WORKING):
        return (
            Decimal(100),
            *(
                Decimal(100) * _decimal_of(cumulative / 1000, sig=60).exp()
                for cumulative in tape.cumulative_log_milli(index)[1:]
            ),
        )


def implied_simple_returns(tape: ZeroEdgeTape, index: int) -> tuple[Decimal, ...]:
    """``m_d = 1000 * (exp(r_d/1000) - 1)`` in milli, at working precision."""
    with localcontext(_WORKING):
        return tuple(
            (_decimal_of(value / 1000, sig=60).exp() - 1) * 1000 for value in tape.tape[index]
        )


def implied_simple_returns_rendered(tape: ZeroEdgeTape, index: int) -> tuple[Decimal, ...]:
    """The implied simple returns as rendered to 25 significant digits (the fit-report input).

    The fixture's own ``fitted_source`` text names this convention ("AAA implied simple returns, 25
    significant digits"), and it is what reproduces its pinned figures bit-exactly (design section
    11 item 3).
    """
    return tuple(
        +Context(prec=25, rounding=ROUND_HALF_EVEN).create_decimal(value)
        for value in implied_simple_returns(tape, index)
    )


def max_abs_simple_minus_log(tape: ZeroEdgeTape) -> Decimal:
    """``max |1000*(exp(r/1000) - 1) - r|`` over every tape cell (published, not assumed away)."""
    largest = Decimal(0)
    for index in range(tape.instruments):
        simples = implied_simple_returns(tape, index)
        for value, simple in zip(tape.tape[index], simples, strict=True):
            gap = abs(simple - _decimal_of(value))
            if gap > largest:
                largest = gap
    return largest


def counterfactual_centered_simple_returns_total(tape: ZeroEdgeTape, index: int) -> Decimal:
    """The drift created by centering the **simple** returns (the [G p.24] counterfactual).

    ``prod_d (1 + (m_d - mean(m))/1000) - 1``: a negative unintended drift, computed and published
    rather than asserted away.
    """
    simples = implied_simple_returns(tape, index)
    mean = sum(simples, Decimal(0)) / Decimal(len(simples))
    with localcontext(_WORKING):
        product = Decimal(1)
        for value in simples:
            product *= Decimal(1) + (value - mean) / 1000
        return product - 1


def mean_adjustment_identity(tape: ZeroEdgeTape, index: int) -> Mapping[str, object]:
    """The fixture's mean-adjustment block for one instrument: prices, simple returns, drift."""
    prices = price_path(tape, index)
    simples = implied_simple_returns(tape, index)
    with localcontext(_WORKING):
        mean_simple = sum(simples, Decimal(0)) / Decimal(len(simples))
    return {
        "symbol": tape.instrument_symbols[index],
        "log_innovation_sum": sum(tape.tape[index]),
        "prices": prices,
        "implied_simple_returns": simples,
        "implied_simple_mean": mean_simple,
        "counterfactual_centered_total": counterfactual_centered_simple_returns_total(tape, index),
    }


# --------------------------------------------------------------------------- coherence gates
@dataclass(frozen=True, slots=True)
class CoherenceVerdict:
    """The four declared gates' outcome for one tape (the shuffle-detection statistic)."""

    g1_zero_mean: bool
    g2_factor_path: bool
    g3_clustering: bool
    g4_risk_structure: bool
    ar1_by_instrument: tuple[Fraction, ...]
    covariances: tuple[Fraction, ...]

    @property
    def gates_passed(self) -> int:
        """How many of the four gates passed."""
        return sum(
            (self.g1_zero_mean, self.g2_factor_path, self.g3_clustering, self.g4_risk_structure)
        )

    @property
    def coherent(self) -> bool:
        """Whether the tape is declared coherent with its generator record (all four gates)."""
        return self.gates_passed == 4

    def failed_gates(self) -> tuple[str, ...]:
        """The names of the gates that failed (published, so a verdict never rests on one check)."""
        names = []
        for passed, name in (
            (self.g1_zero_mean, "G1_zero_mean"),
            (self.g2_factor_path, "G2_factor_path"),
            (self.g3_clustering, "G3_clustering"),
            (self.g4_risk_structure, "G4_risk_structure"),
        ):
            if not passed:
                names.append(name)
        return tuple(names)


def coherence_gates(tape: ZeroEdgeTape, factor_path: Sequence[Fraction]) -> CoherenceVerdict:
    """Evaluate G1-G4 against the declared factor path (tolerance: exact equality / band)."""
    row_sums_ok = all(value == 0 for value in tape.row_sums())
    day_sums = tape.day_sums()
    if len(factor_path) != tape.days:
        raise ValueError(
            f"the declared factor path has {len(factor_path)} days but the tape has {tape.days}"
        )
    path_ok = all(value == declared for value, declared in zip(day_sums, factor_path, strict=True))
    ar1 = tuple(ar1_of_squared_returns(row) for row in tape.tape)
    clustering_ok = all(G3_BAND_LO <= value <= G3_BAND_HI for value in ar1)
    covariances = tuple(value for _, (value, _, _) in sorted(pairwise_structure(tape).items()))
    risk_ok = all(value > 0 for value in covariances)
    return CoherenceVerdict(
        g1_zero_mean=row_sums_ok,
        g2_factor_path=path_ok,
        g3_clustering=clustering_ok,
        g4_risk_structure=risk_ok,
        ar1_by_instrument=ar1,
        covariances=covariances,
    )


def zero_factor_witness(parameters: ZeroEdgeParameters | None = None) -> ZeroEdgeTape:
    """The same construction with the factor channel deleted (``u = 0``): G2, G3 and G4 fail."""
    declared = zero_edge_parameters() if parameters is None else parameters
    without = ZeroEdgeParameters(
        factor_channel_u=tuple(Fraction(0) for _ in declared.factor_channel_u),
        channel_b=declared.channel_b,
        channel_e=declared.channel_e,
        loading_a=declared.loading_a,
        loading_c=declared.loading_c,
        lambda_loadings=declared.lambda_loadings,
        seed=declared.seed,
    )
    return zero_edge_tape(without)


# ------------------------------------------------------------- the shuffle family enumeration
#
# Two families are enumerated (the declaration is in ``specs/c5_design.md`` section 5.3):
#
# * the **single-row** family (one row permuted, the others held): 4 x 6720 = 26,880 arrangements,
#   26,876 detected, 0 undetected non-identity alternatives. G2 forces ``r_sigma(d) = r_d`` for
#   every ``d`` (a permutation of one row shifts day ``d``'s cross-sectional sum by
#   ``r_sigma(d) - r_d`` unless the arrangement is the identity multiset), so this family's
#   tolerance is the exact 0 and the enumeration confirms the argument.
# * the **two-row** family (a pair of rows jointly rearranged, the others held):
#   6 x 6720^2 = 270,950,400 arrangements. G2 fixes only the *pairwise* day-sum vector, and
#   arrangements that move values between the two rows on different days keep it fixed, so the
#   family carries undetected alternatives (a value crossing between the rows on one day is
#   compensated on another). The counts are published; the family does NOT meet the exact-0
#   tolerance, and this module never claims it does.
#
# Families permuting three or more rows are NOT enumerated and are outside the published tolerance
# (``specs/c5_design.md`` section 5.3); the pre-campaign gate of :mod:`aiquant.nulls.gates` refuses
# a world that is not a declared, enumerated realization.


@dataclass(frozen=True, slots=True)
class ShuffleEnumeration:
    """The exhaustive single-row shuffle count (the detection statistic; tolerance 0)."""

    rows_enumerated: int
    arrangements_per_row: int
    gates_passing_per_row: int
    detected_per_row: int
    total_arrangements: int
    total_detected: int
    total_undetected_alternatives: int
    tolerance: Fraction

    @property
    def detection_failed(self) -> bool:
        """Whether any single-row alternative arrangement passed the gates (it must not).

        The published tolerance of this family is the exact 0. The two-row family is enumerated
        separately by :func:`enumerate_two_row_shuffles` and its undetected alternatives are
        published; the pre-campaign gate refuses a world whose verdict here fails.
        """
        return self.total_undetected_alternatives > 0


@dataclass(frozen=True, slots=True)
class TwoRowShuffleEnumeration:
    """The exhaustive two-row shuffle count (published beside the single-row one; C5 §5.3)."""

    pairs_enumerated: int
    arrangements_per_pair: int
    total_arrangements: int
    total_passing: int
    total_detected: int
    passing_identities: int
    total_undetected_alternatives: int
    tolerance: Fraction

    @property
    def detection_failed(self) -> bool:
        """Whether the two-row family carries undetected alternatives (it does; published)."""
        return self.total_undetected_alternatives > 0


_T = TypeVar("_T")


def distinct_arrangements(values: Sequence[_T]) -> Iterator[tuple[_T, ...]]:
    """Every distinct multiset arrangement of ``values`` (one row's 8!/3! = 6720 members)."""
    seen: set[tuple[_T, ...]] = set()
    for permutation in itertools.permutations(range(len(values))):
        candidate = tuple(values[index] for index in permutation)
        if candidate in seen:
            continue
        seen.add(candidate)
        yield candidate


def _integer_scaling(
    matrix: Sequence[Sequence[Fraction]], factor_path: Sequence[Fraction]
) -> tuple[list[list[int]], list[int]]:
    """A matrix and its factor path in integers (one common denominator; gates are exact).

    G1/G2 are equalities and G3/G4 are comparisons of ratios and products, so a common positive
    scale leaves every gate's outcome unchanged; integers make the enumeration fast without
    loosening anything.
    """
    denominator = 1
    for row in matrix:
        for value in row:
            denominator = denominator * value.denominator // gcd(denominator, value.denominator)
    for value in factor_path:
        denominator = denominator * value.denominator // gcd(denominator, value.denominator)
    scaled_matrix = [[int(value * denominator) for value in row] for row in matrix]
    scaled_path = [int(value * denominator) for value in factor_path]
    return (scaled_matrix, scaled_path)


def _ar1_of_squares_in_band(row: Sequence[int]) -> bool:
    """``G3_BAND_LO <= ar1_of_squared_returns(row) <= G3_BAND_HI``, exactly, over integers."""
    squares = [value * value for value in row]
    n = len(squares)
    total = sum(squares)
    numerator = sum((n * squares[d] - total) * (n * squares[d + 1] - total) for d in range(n - 1))
    denominator = sum((n * value - total) ** 2 for value in squares)
    if denominator == 0:
        return False
    # -1/10 <= numerator/denominator <= 2/5 with denominator > 0
    return 10 * numerator >= -denominator and 5 * numerator <= 2 * denominator


def _passes_all_gates_int(matrix: Sequence[Sequence[int]], factor_path: Sequence[int]) -> bool:
    """The four gates over a candidate integer matrix, with the cheap exact checks first."""
    for row in matrix:
        if sum(row) != 0:
            return False
    width = len(factor_path)
    for d in range(width):
        if sum(row[d] for row in matrix) != factor_path[d]:
            return False
    for row in matrix:
        if not _ar1_of_squares_in_band(row):
            return False
    for i in range(len(matrix)):
        for j in range(i + 1, len(matrix)):
            if sum(matrix[i][d] * matrix[j][d] for d in range(width)) <= 0:
                return False
    return True


def _passes_all_gates(
    matrix: Sequence[Sequence[Fraction]], factor_path: Sequence[Fraction]
) -> bool:
    """The four gates over a candidate matrix, with the cheap exact checks first."""
    scaled_matrix, scaled_path = _integer_scaling(matrix, factor_path)
    return _passes_all_gates_int(scaled_matrix, scaled_path)


def enumerate_single_row_shuffles(
    tape: ZeroEdgeTape, factor_path: Sequence[Fraction]
) -> ShuffleEnumeration:
    """Enumerate each row's distinct arrangements; count those passing all four gates.

    Only one row is permuted at a time (the other rows held at their W-ZE values), which is the
    exhaustive single-row family of the "shuffling cells independently" description. G1 always
    holds for a row permutation; G2 forces ``r_sigma(d) = r_d`` for every ``d``, so the identity is
    the only arrangement that can pass, and the enumeration confirms the argument rather than
    replacing it.
    """
    declared = tuple(factor_path)
    rows, scaled_path = _integer_scaling(tape.tape, declared)
    passing_total = 0
    total = 0
    per_row_arrangements = 0
    per_row_passing = 0
    for index in range(tape.instruments):
        arrangements = 0
        passing = 0
        for candidate in distinct_arrangements(rows[index]):
            arrangements += 1
            matrix = [list(row) for row in rows]
            matrix[index] = list(candidate)
            if _passes_all_gates_int(matrix, scaled_path):
                passing += 1
        per_row_arrangements = arrangements
        per_row_passing = passing
        total += arrangements
        passing_total += passing
    return ShuffleEnumeration(
        rows_enumerated=tape.instruments,
        arrangements_per_row=per_row_arrangements,
        gates_passing_per_row=per_row_passing,
        detected_per_row=per_row_arrangements - per_row_passing,
        total_arrangements=total,
        total_detected=total - passing_total,
        total_undetected_alternatives=passing_total - tape.instruments,
        tolerance=Fraction(0),
    )


def enumerate_two_row_shuffles(
    tape: ZeroEdgeTape, factor_path: Sequence[Fraction]
) -> TwoRowShuffleEnumeration:
    """Enumerate every pair of rows jointly; count the arrangements that pass all four gates.

    The family of a pair ``(i, j)`` is the set of matrices whose other rows are held and whose rows
    ``i``/``j`` are arbitrary arrangements of their multisets. G1 forces each row to sum to zero
    and G2 fixes the pair's day-sum vector, so for every arrangement of row ``i`` there is **at
    most one** row-``j`` arrangement that can pass (its day-``d`` complement); walking row ``i``'s
    6720 distinct arrangements per pair is therefore exhaustive over the 6720^2 members of the
    pair's family. The counts are published (the fixture's own single-row scope claim is corrected
    in ``specs/c5_design.md`` section 5.3): the identity is always among the passing arrangements
    and is not an alternative; the rest are undetected alternatives and the pair family does not
    meet the exact-0 tolerance.
    """
    declared = tuple(factor_path)
    rows, scaled_path = _integer_scaling(tape.tape, declared)
    passing_total = 0
    identity_total = 0
    total = 0
    arrangements_per_pair = 0
    for i in range(tape.instruments):
        for j in range(i + 1, tape.instruments):
            target = tuple(rows[i][d] + rows[j][d] for d in range(len(scaled_path)))
            multiset_j = sorted(rows[j])
            arrangements = 0
            passing = 0
            for candidate in distinct_arrangements(rows[i]):
                arrangements += 1
                complement = tuple(target[d] - candidate[d] for d in range(len(scaled_path)))
                if sorted(complement) != multiset_j:
                    continue
                matrix = [list(row) for row in rows]
                matrix[i] = list(candidate)
                matrix[j] = list(complement)
                if _passes_all_gates_int(matrix, scaled_path):
                    passing += 1
                    if tuple(candidate) == tuple(rows[i]) and complement == tuple(rows[j]):
                        identity_total += 1
            arrangements_per_pair = arrangements
            total += arrangements * arrangements
            passing_total += passing
    return TwoRowShuffleEnumeration(
        pairs_enumerated=tape.instruments * (tape.instruments - 1) // 2,
        arrangements_per_pair=arrangements_per_pair,
        total_arrangements=total,
        total_passing=passing_total,
        total_detected=total - passing_total,
        passing_identities=identity_total,
        total_undetected_alternatives=passing_total - identity_total,
        tolerance=Fraction(0),
    )


# ------------------------------------------------------------------- the moment-fit report
@dataclass(frozen=True, slots=True)
class MomentFitRow:
    """One PD45 moment-fit row (fixture shape: measured and tolerance null until FROZEN_v1)."""

    moment: str
    measured: str | None
    measured_null_reason: str | None
    fitted: str
    fitted_source: str
    tolerance: str | None
    tolerance_null_reason: str | None
    within: bool | None


def _measured_placeholder() -> tuple[str | None, str | None, str | None, str | None, bool | None]:
    """The C0b placeholder tuple: a missing measured value is never zero (fixture C5-A2)."""
    return (None, C0B_MEASURED_NOT_AVAILABLE, None, TOLERANCE_BOUND_TO_MEASURED_VALUE, None)


def moment_fit_report(
    tape: ZeroEdgeTape,
    *,
    instrument_symbol: str,
    eligible_count_path: Sequence[int],
    entry_exit_rate: Fraction,
    liquidity_dispersion: Sequence[Fraction],
) -> tuple[MomentFitRow, ...]:
    """The PD45 moment-fit report (the fixture's ten rows, in its order).

    The first four fitted values are computed on the **rendered** 25-significant-digit implied
    simple returns (design section 11 item 3); the zero-conditional-mean row carries the exact
    tolerance 0 of [G p.24]/PD45 rather than a placeholder.
    """
    index = tape.instrument_symbols.index(instrument_symbol)
    rendered = implied_simple_returns_rendered(tape, index)
    moments = moments_of([Fraction(value) for value in rendered], with_ar1=True)
    variances = [population_central_moment(row, 2) for row in tape.tape]
    scales = [_sqrt(_decimal_of(value, sig=60), sig=60) for value in variances]
    scale_mean = sum(scales, Decimal(0)) / Decimal(len(scales))
    with localcontext(_WORKING):
        dispersion_alternative = _sqrt(
            sum(((value - scale_mean) ** 2 for value in scales), Decimal(0)) / Decimal(len(scales)),
            sig=60,
        )
    rows: list[MomentFitRow] = []
    for moment, value, source in (
        (
            "daily_return_sd",
            _sqrt(_decimal_of(moments.variance, sig=60), sig=60),
            f"{instrument_symbol} implied simple returns, 25 significant digits",
        ),
        (
            "skew",
            _decimal_of(moments.skewness),
            f"{instrument_symbol} implied simple returns",
        ),
        (
            "kurtosis",
            _decimal_of(moments.kurtosis_raw),
            f"{instrument_symbol} implied simple returns (raw kurtosis; excess = "
            f"{_decimal_digits(_decimal_of(moments.excess_kurtosis), sig=6)})",
        ),
        (
            "ar1_of_squared_returns",
            _decimal_of(moments.ar1_of_squared_returns or Fraction(0)),
            f"{instrument_symbol} implied simple returns",
        ),
        (
            "average_pairwise_correlation",
            mean_pairwise_correlation(tape),
            "the six exact pairwise correlations of the tape, mean",
        ),
    ):
        measured, measured_reason, tolerance, tolerance_reason, within = _measured_placeholder()
        rows.append(
            MomentFitRow(
                moment=moment,
                measured=measured,
                measured_null_reason=measured_reason,
                fitted=render_25_significant(value),
                fitted_source=source,
                tolerance=tolerance,
                tolerance_null_reason=tolerance_reason,
                within=within,
            )
        )
    dispersion = population_mean(tape.cross_sectional_means())
    measured, measured_reason, tolerance, tolerance_reason, within = _measured_placeholder()
    rows.append(
        MomentFitRow(
            moment="cross_sectional_dispersion",
            measured=measured,
            measured_null_reason=measured_reason,
            fitted=render_25_significant(Decimal(0)) if dispersion == 0 else str(dispersion),
            fitted_source=(
                "sd across instruments of the per-instrument mean innovation (0, 0, 0, 0) = 0 "
                "exactly; the labelled alternative (the dispersion of the per-instrument scales) "
                f"is {_decimal_digits(dispersion_alternative)} milli"
            ),
            tolerance=tolerance,
            tolerance_null_reason=tolerance_reason,
            within=within,
        )
    )
    for moment, fitted, source in (
        (
            "eligible_count_path",
            "[" + ", ".join(str(value) for value in eligible_count_path) + "]",
            "the PB2 gate output in the world's universe_member ledger",
        ),
        (
            "entry_exit_rate",
            str(entry_exit_rate),
            "entries + exits over the eligible-set transitions of the PB2 ledger",
        ),
        (
            "liquidity_dispersion",
            "[" + ", ".join(render_fraction_cell(value) for value in liquidity_dispersion) + "]",
            "the lagged median daily quote volume of the eligible set in the PB2 ledger",
        ),
    ):
        measured, measured_reason, tolerance, tolerance_reason, within = _measured_placeholder()
        rows.append(
            MomentFitRow(
                moment=moment,
                measured=measured,
                measured_null_reason=measured_reason,
                fitted=fitted,
                fitted_source=source,
                tolerance=tolerance,
                tolerance_null_reason=tolerance_reason,
                within=within,
            )
        )
    rows.append(
        MomentFitRow(
            moment="zero_conditional_mean",
            measured=None,
            measured_null_reason=C0B_MEASURED_NOT_AVAILABLE,
            fitted="0",
            fitted_source="the tape (SUM r = 0 exactly per instrument)",
            tolerance="0",
            tolerance_null_reason=None,
            within=True,
        )
    )
    return tuple(rows)


# ------------------------------------------------------- the declared per-campaign world draw
@dataclass(frozen=True, slots=True)
class WorldDraw:
    """One world realization's declared draw (PD45: the per-campaign draw seed is recorded).

    ``kind`` is the declared draw construction, ``index`` the member of the enumerated family the
    seed selected and ``day_order`` the joint day permutation applied to the declared construction
    (the identity for the undeclared default).
    """

    seed: int
    kind: str
    index: int
    family_size: int
    day_order: tuple[int, ...]


#: The declared draw construction of a per-campaign W-ZE realization (the family of [G p.25]).
DAY_PERMUTATION_DRAW: Final = "joint_day_permutation_of_the_declared_construction"

#: The identity draw: the declared construction itself (the fixture's own realization).
DECLARED_CONSTRUCTION_DRAW: Final = "declared_construction"


def _squares_autocorrelation_numbers(row: Sequence[Fraction]) -> tuple[int, int]:
    """``(numerator, denominator)`` of the row's squared-series AR(1) at integer precision.

    The row is scaled to integers first; both quantities share the scale, so their ratio is the
    exact ``ar1_of_squared_returns`` of the row.
    """
    scaled, _ = _integer_scaling([row], (Fraction(0),))
    squares = [value * value for value in scaled[0]]
    n = len(squares)
    total = sum(squares)
    numerator = sum((n * squares[d] - total) * (n * squares[d + 1] - total) for d in range(n - 1))
    denominator = sum((n * value - total) ** 2 for value in squares)
    return (numerator, denominator)


def _in_band(numerator: int, denominator: int) -> bool:
    """``G3_BAND_LO <= numerator/denominator <= G3_BAND_HI`` with ``denominator > 0``."""
    if denominator == 0:
        return False
    return 10 * numerator >= -denominator and 5 * numerator <= 2 * denominator


@functools.cache
def _coherent_day_orders(parameters: ZeroEdgeParameters) -> tuple[tuple[int, ...], ...]:
    """The cached enumeration behind :func:`coherent_day_orders`.

    The members are the **canonical** orders of the distinct realizations: two orders that differ
    only by a swap of equal day columns produce the same tape and are one world (the greedy
    left-most matching of :func:`day_order_of` names it), so the family holds one member per
    distinct realization.
    """
    tape = zero_edge_tape(parameters)
    rows = tape.tape
    n = tape.days
    # z[i][d] = n * r^2 - sum(r^2): the permuted numerator is
    # sum_d z[i][sigma(d)] * z[i][sigma(d + 1)]
    table: list[tuple[tuple[int, ...], int]] = []
    for row in rows:
        scaled, _ = _integer_scaling([row], (Fraction(0),))
        squares = [value * value for value in scaled[0]]
        total = sum(squares)
        z = tuple(n * value - total for value in squares)
        denominator = sum(value * value for value in z)
        table.append((z, denominator))
    columns = [tuple(row[d] for row in rows) for d in range(n)]
    coherent: list[tuple[int, ...]] = []
    seen: set[tuple[int, ...]] = set()
    for order in itertools.permutations(range(n)):
        for z, denominator in table:
            numerator = 0
            for index in range(n - 1):
                numerator += z[order[index]] * z[order[index + 1]]
            if not _in_band(numerator, denominator):
                break
        else:
            canonical = _canonical_order(columns, [columns[order[d]] for d in range(n)])
            if canonical not in seen:
                seen.add(canonical)
                coherent.append(canonical)
    return tuple(coherent)


def _canonical_order(
    base_columns: Sequence[tuple[Fraction, ...]], columns: Sequence[tuple[Fraction, ...]]
) -> tuple[int, ...]:
    """The greedy left-most matching of a tape's columns onto the base's, or a refusal.

    Raises:
        ValueError: the columns are not a permutation of the base's (never a silent order).
    """
    used: set[int] = set()
    order: list[int] = []
    for column in columns:
        match = next(
            (
                index
                for index, base_column in enumerate(base_columns)
                if index not in used and base_column == column
            ),
            None,
        )
        if match is None:
            raise ValueError("the columns are not a permutation of the base construction's")
        used.add(match)
        order.append(match)
    return tuple(order)


def coherent_day_orders(
    parameters: ZeroEdgeParameters | None = None,
) -> tuple[tuple[int, ...], ...]:
    """The declared per-campaign draw family of a construction: every **coherent joint day
    permutation** of it, enumerated exhaustively in lexicographic order and cached.

    A joint permutation of the innovation days preserves G1 (each row's multiset is unchanged), G2
    (the world's own declared factor path is permuted with it) and G4 (a covariance sums over every
    day) **exactly**; only the clustering gate G3 can move. The family is therefore every
    permutation whose permuted tape passes all four gates — enumerated, never assumed. The W-ZE
    construction's family holds 1372 of the 40320 permutations (computed, not declared a priori).
    """
    return _coherent_day_orders(zero_edge_parameters() if parameters is None else parameters)


def permuted_parameters(
    parameters: ZeroEdgeParameters, order: Sequence[int], *, seed: int
) -> ZeroEdgeParameters:
    """The declared construction under a joint day permutation (loadings unchanged).

    Raises:
        ValueError: ``order`` is not a permutation of the construction's days.
    """
    if sorted(order) != list(range(parameters.days)):
        raise ValueError(
            f"{tuple(order)} is not a permutation of {parameters.days} innovation days"
        )
    return ZeroEdgeParameters(
        factor_channel_u=tuple(parameters.factor_channel_u[index] for index in order),
        channel_b=tuple(parameters.channel_b[index] for index in order),
        channel_e=tuple(parameters.channel_e[index] for index in order),
        loading_a=parameters.loading_a,
        loading_c=parameters.loading_c,
        lambda_loadings=parameters.lambda_loadings,
        seed=seed,
    )


def draw_day_order(
    seed: int, parameters: ZeroEdgeParameters | None = None
) -> tuple[ZeroEdgeParameters, WorldDraw]:
    """One campaign's world realization: the seed selects a member of the enumerated family.

    The mapping is the declared deterministic one —
    ``index = (declared_seed + campaign_seed) mod |family|`` — so the realization is reproducible
    from the two recorded seeds alone (the world's declared seed, which is the index row's, and the
    campaign's own), and the declared seed is load-bearing rather than a recorded-but-unread field.
    The campaign seeds of a frozen block are consecutive, so consecutive campaigns get distinct
    family members.
    """
    declared = zero_edge_parameters() if parameters is None else parameters
    family = coherent_day_orders(declared)
    index = (declared.seed + seed) % len(family)
    order = family[index]
    return (
        permuted_parameters(declared, order, seed=seed),
        WorldDraw(
            seed=seed,
            kind=DAY_PERMUTATION_DRAW,
            index=index,
            family_size=len(family),
            day_order=order,
        ),
    )


def day_order_of(base: ZeroEdgeTape, tape: ZeroEdgeTape) -> tuple[int, ...] | None:
    """The joint day permutation taking ``base``'s tape to ``tape``, or ``None`` when none exists.

    The declared family's membership test: a world is an enumerated realization when its tape is a
    joint day permutation of its declared construction. Two base days whose four-instrument
    columns are equal are interchangeable (the fixture's construction repeats one column), so the
    canonical greedy left-most matching names the realization; a tape that is not a joint day
    permutation of the base returns ``None``.
    """
    if base.instruments != tape.instruments or base.days != tape.days:
        return None
    base_columns = [tuple(row[d] for row in base.tape) for d in range(base.days)]
    columns = [tuple(row[d] for row in tape.tape) for d in range(tape.days)]
    try:
        return _canonical_order(base_columns, columns)
    except ValueError:
        return None


def render_fraction_cell(value: Fraction) -> str:
    """A fraction cell in the fixture's integral spelling (``"19200000"``)."""
    return (
        str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"
    )


def _decimal_digits(value: Decimal, *, sig: int = 25) -> str:
    """``value`` at ``sig`` significant digits (the fixture's display form)."""
    return str(+Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(value))
