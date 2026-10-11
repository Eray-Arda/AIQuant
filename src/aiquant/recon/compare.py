"""Pure metric functions of the WP12 reconciliation packet ([G p.12]; D117/D118).

Every function here is pure (no I/O, no clock, no global state) and every randomness takes an
explicit seed. All arithmetic is exact: means, sums, OLS coefficients and cumulative spreads are
``Fraction``; a square root of a non-square rational is carried as its exact square plus a sign and
published through :func:`aiquant.runs.numbers.sqrt_json`. No float is constructed.

The functions are built to ``tests/fixtures/hand/wp12/`` — the hand values are authoritative (D118)
— so the readings below are transcribed from the fixture, not chosen here:

* FR1 decimal monthly returns, comparisons on the OVERLAPPING months only;
* FR2 labelled months only; a month where either side is undefined is SKIPPED and recorded, never
  filled; flat and unlabelled months are reported separately and never enter a metric
  (U21, D117 (a));
* FR3 rolling correlation over the last 36 overlapping-pair observations, all 36 required,
  obs-indexed, not calendar-locked; a shorter tail yields ``no_point``;
* FR4 plain OLS of the candidate on the benchmark, no Newey-West;
* FR5 moving-block bootstrap, block 6, B = 10,000, seeded;
* FR6 sample (n-1) volatility; the mean ratio refuses at a zero benchmark mean;
* FR7 ARITHMETIC cumulative spread of the monthly differences;
* FR8 top-10 disagreements by ``|difference|`` descending, ties to the earlier month;
* FR9 per-month Jaccard of held-name sets, not computable (never 0) when a side is missing;
* FR10 triage triggers ``corr < 0.7`` and vol ratio outside ``[0.5, 2.0]``, read literally;
* FR11 percent to decimal exactly once;
* FR12 both portfolio conventions, always labelled.

Missing is never zero: an undefined metric is a :class:`Refusal` carrying a code and the derivation
text, and no function ever returns a sentinel number.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from random import Random
from typing import Final, TypeAlias

__all__ = [
    "BOOTSTRAP_BLOCK_LENGTH",
    "BOOTSTRAP_RESAMPLES",
    "BOOTSTRAP_SEED",
    "CENTRAL_ADJUSTMENT_STEPS",
    "CI_LEVEL",
    "CI_LOWER_Q",
    "CI_UPPER_Q",
    "CONVENTION_DEFINITIONS",
    "CONVENTION_ECONOMIC_FACTOR_SPREAD",
    "CONVENTION_FUNDED_RESEARCH_PORTFOLIO",
    "CONVENTION_GROSS_EXPOSURE",
    "CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS",
    "CORRELATION_UNDEFINED_ZERO_VARIANCE",
    "CORR_THRESHOLD",
    "MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO",
    "NO_OVERLAPPING_MONTHS",
    "OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO",
    "OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS",
    "ROLLING_WINDOW_OBS",
    "SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS",
    "TOP_DISAGREEMENT_COUNT",
    "VOL_RATIO_BOUNDS",
    "VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO",
    "VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS",
    "Alignment",
    "BootstrapResult",
    "BootstrapSample",
    "Observation",
    "Ols",
    "Refusal",
    "RollingPoint",
    "SignedSquare",
    "align",
    "block_bootstrap_ci",
    "convention_returns",
    "correlation",
    "cumulative_spread",
    "jaccard",
    "mean",
    "mean_ratio",
    "ols",
    "percent_to_decimal",
    "quantile_index",
    "rolling_correlations",
    "running_sum",
    "sample_variance",
    "top_disagreements",
    "triage_flags",
    "vol_ratio",
]

# --- frozen readings (D117/D118; the fixture records them as inputs) -----------------------
#: FR3: the trailing window of overlapping-pair monthly observations, all of them required.
ROLLING_WINDOW_OBS: Final = 36
#: FR5: the moving-block bootstrap geometry and the recorded seed.
BOOTSTRAP_BLOCK_LENGTH: Final = 6
BOOTSTRAP_RESAMPLES: Final = 10_000
BOOTSTRAP_SEED: Final = 20261012
#: D118 (1): the 0.95 percentile interval, index rule ``floor(q * n_valid)`` on the valid list.
CI_LEVEL: Final = Fraction(95, 100)
CI_LOWER_Q: Final = Fraction(25, 1000)
CI_UPPER_Q: Final = Fraction(975, 1000)
#: FR10: the preregistered triage triggers (investigation triggers, never acceptance gates).
CORR_THRESHOLD: Final = Fraction(7, 10)
VOL_RATIO_BOUNDS: Final = (Fraction(1, 2), Fraction(2, 1))
#: FR8: the number of published disagreement months ([G p.12] "the ten largest").
TOP_DISAGREEMENT_COUNT: Final = 10

#: FR12 / [G p.9]: the two portfolio conventions, always labelled, never merged.
CONVENTION_ECONOMIC_FACTOR_SPREAD: Final = "ECONOMIC_FACTOR_SPREAD"
CONVENTION_FUNDED_RESEARCH_PORTFOLIO: Final = "FUNDED_RESEARCH_PORTFOLIO"
#: [G p.9]: unit long minus unit short (gross 2) and ``+0.5``/``-0.5`` (gross 1).
CONVENTION_GROSS_EXPOSURE: Final[Mapping[str, int]] = {
    CONVENTION_ECONOMIC_FACTOR_SPREAD: 2,
    CONVENTION_FUNDED_RESEARCH_PORTFOLIO: 1,
}
#: The [G p.9] definition text of each convention, published verbatim beside its numbers.
CONVENTION_DEFINITIONS: Final[Mapping[str, str]] = {
    CONVENTION_ECONOMIC_FACTOR_SPREAD: (
        "unit long minus unit short; return R_high - R_low [G p.9]; a published-factor comparison "
        "series, not a deployable account return"
    ),
    CONVENTION_FUNDED_RESEARCH_PORTFOLIO: (
        "allocate +0.5 and -0.5 of starting equity; return 0.5*(R_high - R_low) [G p.9]; the "
        "denominator stays consistent across Sharpe, drawdown and turnover reports"
    ),
}

# --- refusal codes (the fixture's local labels, aligned in specs/wp12_design.md section 6) --
NO_OVERLAPPING_MONTHS: Final = "NO_OVERLAPPING_MONTHS"
MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO: Final = "MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO"
SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS: Final = (
    "SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"
)
VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO: Final = "VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO"
VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS: Final = (
    "VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"
)
CORRELATION_UNDEFINED_ZERO_VARIANCE: Final = "CORRELATION_UNDEFINED_ZERO_VARIANCE"
CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS: Final = (
    "CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"
)
OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO: Final = "OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO"
OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS: Final = "OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"
CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE: Final = (
    "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE"
)
CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES: Final = (
    "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES"
)
INSUFFICIENT_OVERLAP_WINDOW_36: Final = "INSUFFICIENT_OVERLAP_WINDOW_36"

#: Steps of the central-moment build-up (documented, so the derivations can name them).
CENTRAL_ADJUSTMENT_STEPS: Final = ("mean_x", "mean_y", "Sxx", "Syy", "Sxy")


@dataclass(frozen=True)
class Refusal:
    """An undefined metric: a code and the derivation that says why (never a sentinel number)."""

    code: str
    derivation: str


#: A metric is either its exact value or a refusal; nothing else.
Metric: TypeAlias = Fraction | Refusal


@dataclass(frozen=True)
class SignedSquare:
    """The exact square of a signed value that may be irrational (a correlation, a ratio).

    The value is ``-sqrt(square)`` when :attr:`negative`, ``+sqrt(square)`` otherwise. Comparisons
    that FR10 requires are made on the square with :func:`corr_below_threshold` and
    :func:`vol_ratio_outside_bounds`, so no square root is ever approximated here.
    """

    square: Fraction
    negative: bool

    def __post_init__(self) -> None:
        if self.square < 0:
            raise ValueError("a signed square needs a non-negative square")


@dataclass(frozen=True)
class Observation:
    """One month of one series: a value, or a reason why there is none.

    ``state`` is the fixture's vocabulary: ``labelled_defined``, ``flat``, ``unlabelled`` or
    ``missing``. ``label`` is the segment label (``None`` for an unlabelled month, D69/U19).
    """

    month: str
    value: Fraction | None
    reason: str | None = None
    label: str | None = None
    state: str = "labelled_defined"


@dataclass(frozen=True)
class MissingMonth:
    """A month skipped from a comparison, with the side and the reason code (FR2)."""

    month: str
    series: str
    reason: str | None


@dataclass(frozen=True)
class FlatOrUnlabelledMonth:
    """A flat or unlabelled month: reported separately, never entering a metric (FR2)."""

    month: str
    series: str
    label: str | None
    state: str
    value: Fraction | None


@dataclass(frozen=True)
class Alignment:
    """The three disjoint month sets of a comparison (FR1, FR2)."""

    calendar_months: tuple[str, ...]
    overlapping_months: tuple[str, ...]
    candidate_values: tuple[Fraction, ...]
    benchmark_values: tuple[Fraction, ...]
    missing_months: tuple[MissingMonth, ...]
    flat_or_unlabelled_months: tuple[FlatOrUnlabelledMonth, ...]

    @property
    def n_overlap(self) -> int:
        """The number of comparable months."""
        return len(self.overlapping_months)

    def differences(self) -> tuple[Fraction, ...]:
        """Candidate minus benchmark, one per overlapping month (FR7)."""
        return tuple(
            c - b for c, b in zip(self.candidate_values, self.benchmark_values, strict=True)
        )


@dataclass(frozen=True)
class Ols:
    """The plain-OLS point estimate of the candidate on the benchmark (FR4)."""

    beta: Fraction
    alpha: Fraction


@dataclass(frozen=True)
class RollingPoint:
    """One rolling-correlation point: a full trailing window of overlapping observations (FR3)."""

    point_index: int
    overlap_start: int
    overlap_end: int
    first_month: str
    last_month: str
    window_obs: int
    mean_benchmark: Fraction
    mean_candidate: Fraction
    sxx: Fraction
    syy: Fraction
    sxy: Fraction
    correlation: SignedSquare


@dataclass(frozen=True)
class BootstrapSample:
    """One OLS draw of the moving-block bootstrap (or the reason it was excluded)."""

    resample: int
    blocks_zero_based: tuple[int, ...]
    beta: Fraction | None
    alpha: Fraction | None
    refusal: str | None

    @property
    def degenerate(self) -> bool:
        """Whether the draw was excluded because its OLS is undefined (D118 (3))."""
        return self.refusal is not None


@dataclass(frozen=True)
class BootstrapResult:
    """The moving-block bootstrap of the OLS coefficients, with the percentile CI (FR5)."""

    samples: tuple[BootstrapSample, ...]
    sorted_beta: tuple[Fraction, ...]
    sorted_alpha: tuple[Fraction, ...]
    index_low: int
    index_median: int
    index_high: int

    @property
    def n_resamples(self) -> int:
        """The number of resamples drawn."""
        return len(self.samples)

    @property
    def n_degenerate(self) -> int:
        """The number of resamples excluded and counted (never zero-filled)."""
        return sum(1 for sample in self.samples if sample.degenerate)

    @property
    def n_valid(self) -> int:
        """The number of resamples whose OLS is defined; the quantiles use this count."""
        return len(self.sorted_beta)

    def ci_beta(self) -> tuple[Fraction, Fraction]:
        """The 0.95 percentile interval of beta on the VALID statistics."""
        return self.sorted_beta[self.index_low], self.sorted_beta[self.index_high]

    def ci_alpha(self) -> tuple[Fraction, Fraction]:
        """The 0.95 percentile interval of alpha on the VALID statistics."""
        return self.sorted_alpha[self.index_low], self.sorted_alpha[self.index_high]

    def median_beta(self) -> Fraction:
        """The percentile-interval median of beta (index ``floor(0.5 * n_valid)``)."""
        return self.sorted_beta[self.index_median]

    def median_alpha(self) -> Fraction:
        """The percentile-interval median of alpha (index ``floor(0.5 * n_valid)``)."""
        return self.sorted_alpha[self.index_median]


# --- alignment -----------------------------------------------------------------------------
def align(
    candidate: Mapping[str, Observation],
    benchmark: Mapping[str, Observation],
    *,
    candidate_name: str = "candidate",
    benchmark_name: str = "benchmark",
) -> Alignment:
    """The comparable months of two series, with everything skipped recorded (FR1, FR2).

    A month is comparable only when BOTH sides are labelled and defined. A month where either side
    is undefined is SKIPPED and recorded in the missing-months table with that side and its reason
    code; a flat or unlabelled month is reported separately. Neither enters a metric, and nothing is
    ever filled. The calendar is the sorted union of both series' months.
    """
    calendar = sorted(set(candidate) | set(benchmark))
    overlap: list[str] = []
    cand_values: list[Fraction] = []
    bench_values: list[Fraction] = []
    missing: list[MissingMonth] = []
    separate: list[FlatOrUnlabelledMonth] = []
    sides: tuple[tuple[Mapping[str, Observation], str], ...] = (
        (candidate, candidate_name),
        (benchmark, benchmark_name),
    )
    for month in calendar:
        for series, name in sides:
            observation = series.get(month)
            if observation is None:
                # A month the series never lists is a missing month of that series (never filled).
                missing.append(MissingMonth(month, name, None))
            elif observation.value is None:
                missing.append(MissingMonth(month, name, observation.reason))
            elif observation.state != "labelled_defined":
                separate.append(
                    FlatOrUnlabelledMonth(
                        month, name, observation.label, observation.state, observation.value
                    )
                )
        pair = _comparable_pair(candidate.get(month), benchmark.get(month))
        if pair is not None:
            overlap.append(month)
            cand_values.append(pair[0])
            bench_values.append(pair[1])
    return Alignment(
        calendar_months=tuple(calendar),
        overlapping_months=tuple(overlap),
        candidate_values=tuple(cand_values),
        benchmark_values=tuple(bench_values),
        missing_months=tuple(missing),
        flat_or_unlabelled_months=tuple(separate),
    )


def _comparable_pair(
    left: Observation | None, right: Observation | None
) -> tuple[Fraction, Fraction] | None:
    """``(candidate value, benchmark value)`` when both are labelled and defined, else None."""
    if left is None or right is None:
        return None
    if left.value is None or right.value is None:
        return None
    if left.state != "labelled_defined" or right.state != "labelled_defined":
        return None
    return left.value, right.value


# --- moments -------------------------------------------------------------------------------
def mean(values: Sequence[Fraction]) -> Metric:
    """The plain arithmetic mean; refused ``NO_OVERLAPPING_MONTHS`` on an empty sample."""
    if not values:
        return Refusal(NO_OVERLAPPING_MONTHS, _empty_derivation("mean"))
    return sum(values, Fraction(0)) / len(values)


def sample_variance(values: Sequence[Fraction]) -> Metric:
    """The sample (n-1) variance as an exact rational (FR6 house convention, D79).

    Refused ``NO_OVERLAPPING_MONTHS`` on an empty sample (no overlap dominates every other refusal:
    the fixture's no-overlap case refuses every metric with this one code) and
    ``SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS`` for a single observation: a sample variance
    needs at least one degree of freedom, and missing is never zero.
    """
    if not values:
        return Refusal(NO_OVERLAPPING_MONTHS, _empty_derivation("sample variance"))
    if len(values) < 2:
        return Refusal(
            SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS,
            f"refused: {SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS}; n = {len(values)}",
        )
    centre = sum(values, Fraction(0)) / len(values)
    return sum(((value - centre) ** 2 for value in values), Fraction(0)) / (len(values) - 1)


def mean_ratio(candidate: Sequence[Fraction], benchmark: Sequence[Fraction]) -> Metric:
    """``mean(candidate)/mean(benchmark)``; refused at a zero benchmark mean (FR6)."""
    candidate_mean = mean(candidate)
    benchmark_mean = mean(benchmark)
    if isinstance(candidate_mean, Refusal):
        return candidate_mean
    if isinstance(benchmark_mean, Refusal):
        return benchmark_mean
    if benchmark_mean == 0:
        return Refusal(
            MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO,
            f"refused: {MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO}; "
            f"mean(benchmark) = {benchmark_mean}, the ratio is undefined (never 0, never infinite)",
        )
    return candidate_mean / benchmark_mean


def vol_ratio(
    candidate: Sequence[Fraction], benchmark: Sequence[Fraction]
) -> SignedSquare | Refusal:
    """``sd(candidate)/sd(benchmark)`` on the sample (n-1) sd, as an exact square (FR6).

    Refused ``NO_OVERLAPPING_MONTHS`` on an empty sample,
    ``VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS`` when either side has fewer than two
    observations and ``VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO`` when the benchmark sd is 0.
    """
    if not candidate or not benchmark:
        return Refusal(NO_OVERLAPPING_MONTHS, _empty_derivation("volatility ratio"))
    candidate_variance = sample_variance(candidate)
    benchmark_variance = sample_variance(benchmark)
    if isinstance(candidate_variance, Refusal) or isinstance(benchmark_variance, Refusal):
        return Refusal(
            VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS,
            f"refused: {VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS}; "
            f"n = ({len(candidate)}, {len(benchmark)})",
        )
    if benchmark_variance == 0:
        return Refusal(
            VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO,
            f"refused: {VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO}; the benchmark sd is 0, "
            "the ratio is undefined (never 0, never infinite)",
        )
    return SignedSquare(candidate_variance / benchmark_variance, negative=False)


def _central_sums(
    candidate: Sequence[Fraction], benchmark: Sequence[Fraction]
) -> tuple[Fraction, Fraction, Fraction, Fraction, Fraction]:
    """``(mean_y, mean_x, Sxx, Syy, Sxy)`` of the aligned pairs; y = candidate, x = benchmark."""
    n = len(candidate)
    mean_y = sum(candidate, Fraction(0)) / n
    mean_x = sum(benchmark, Fraction(0)) / n
    sxx = sum(((x - mean_x) ** 2 for x in benchmark), Fraction(0))
    syy = sum(((y - mean_y) ** 2 for y in candidate), Fraction(0))
    sxy = sum(
        ((x - mean_x) * (y - mean_y) for x, y in zip(benchmark, candidate, strict=True)),
        Fraction(0),
    )
    return mean_y, mean_x, sxx, syy, sxy


def correlation(
    candidate: Sequence[Fraction], benchmark: Sequence[Fraction]
) -> SignedSquare | Refusal:
    """``r = Sxy/sqrt(Sxx*Syy)`` as a signed exact square (FR4 vocabulary, SCHEMA section 1).

    Refused ``NO_OVERLAPPING_MONTHS`` on an empty sample,
    ``CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS`` for a single observation and
    ``CORRELATION_UNDEFINED_ZERO_VARIANCE`` when either side has no variance at all.
    """
    if not candidate or not benchmark:
        return Refusal(NO_OVERLAPPING_MONTHS, _empty_derivation("correlation"))
    if len(candidate) < 2 or len(benchmark) < 2:
        return Refusal(
            CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS,
            f"refused: {CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS}; "
            f"n = ({len(candidate)}, {len(benchmark)})",
        )
    _mean_y, _mean_x, sxx, syy, sxy = _central_sums(candidate, benchmark)
    if sxx == 0 or syy == 0:
        return Refusal(
            CORRELATION_UNDEFINED_ZERO_VARIANCE,
            f"refused: {CORRELATION_UNDEFINED_ZERO_VARIANCE}; Sxx = {sxx}, Syy = {syy}",
        )
    return SignedSquare(sxy * sxy / (sxx * syy), negative=sxy < 0)


def ols(candidate: Sequence[Fraction], benchmark: Sequence[Fraction]) -> Ols | Refusal:
    """Plain OLS of the candidate on the benchmark.

    ``beta = Sxy/Sxx`` and ``alpha = ybar - beta*xbar``.
    No Newey-West in the point estimate (FR4). Refused ``NO_OVERLAPPING_MONTHS`` on an empty sample,
    ``OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS`` for a single observation and
    ``OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO`` when the benchmark has no variance.
    """
    if not candidate or not benchmark:
        return Refusal(NO_OVERLAPPING_MONTHS, _empty_derivation("OLS"))
    if len(candidate) < 2 or len(benchmark) < 2:
        return Refusal(
            OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS,
            f"refused: {OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS}; "
            f"n = ({len(candidate)}, {len(benchmark)})",
        )
    mean_y, mean_x, sxx, _syy, sxy = _central_sums(candidate, benchmark)
    if sxx == 0:
        return Refusal(
            OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO,
            f"refused: {OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO}; Sxx = 0",
        )
    beta = sxy / sxx
    return Ols(beta=beta, alpha=mean_y - beta * mean_x)


def running_sum(values: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """The ARITHMETIC running sum of a series, one entry per input value (FR7).

    A compounded variant is a diagnostic only and is never asserted (FR7); it is not computed here.
    """
    total = Fraction(0)
    running: list[Fraction] = []
    for value in values:
        total += value
        running.append(total)
    return tuple(running)


def cumulative_spread(alignment: Alignment) -> tuple[Fraction, ...]:
    """The ARITHMETIC running sum of the monthly candidate-minus-benchmark differences (FR7)."""
    return running_sum(alignment.differences())


def top_disagreements(
    alignment: Alignment, *, count: int = TOP_DISAGREEMENT_COUNT
) -> tuple[tuple[str, Fraction], ...]:
    """The ``count`` largest disagreement months: ``|difference|`` descending, earlier month first.

    FR8. The tie-break is the month text, which sorts chronologically for ``YYYY-MM``; it is total,
    so the order is deterministic. The months outside the selection are the complement (see
    :func:`months_outside_selection`).
    """
    pairs = [
        (month, difference)
        for month, difference in zip(
            alignment.overlapping_months, alignment.differences(), strict=True
        )
    ]
    pairs.sort(key=lambda item: (-abs(item[1]), item[0]))
    return tuple(pairs[:count])


def months_outside_selection(
    alignment: Alignment, *, count: int = TOP_DISAGREEMENT_COUNT
) -> tuple[tuple[str, Fraction], ...]:
    """The months the top-``count`` selection leaves out, in the same deterministic order.

    A month never disappears silently: the fixture records 2023-12 (difference 0) as the 11th.
    """
    selected = {month for month, _ in top_disagreements(alignment, count=count)}
    pairs = [
        (month, difference)
        for month, difference in zip(
            alignment.overlapping_months, alignment.differences(), strict=True
        )
        if month not in selected
    ]
    pairs.sort(key=lambda item: (-abs(item[1]), item[0]))
    return tuple(pairs)


# --- the rolling window (FR3) --------------------------------------------------------------
def rolling_correlations(
    months: Sequence[str],
    candidate: Sequence[Fraction],
    benchmark: Sequence[Fraction],
    *,
    window_obs: int = ROLLING_WINDOW_OBS,
) -> tuple[tuple[RollingPoint, ...], tuple[tuple[int, int, str], ...]]:
    """The obs-indexed trailing-window correlations and the records of the short tail (FR3).

    The series are the OVERLAPPING-pair observations in order. A point exists only when a full
    trailing window of ``window_obs`` observations ends at that observation index, so the first
    point can only appear at observation ``window_obs``. Every earlier index produces a record
    ``(overlap_index, window_obs_available, last_month)`` instead of a value; no partial or filled
    correlation is ever returned. The window is obs-indexed and not calendar-locked (D118 (7)).
    """
    if not (len(months) == len(candidate) == len(benchmark)):
        raise ValueError("the rolling series must be aligned (months, candidate, benchmark)")
    points: list[RollingPoint] = []
    short: list[tuple[int, int, str]] = []
    for end in range(1, len(months) + 1):
        if end < window_obs:
            short.append((end, end, months[end - 1]))
            continue
        start = end - window_obs
        window_x = benchmark[start:end]
        window_y = candidate[start:end]
        mean_y, mean_x, sxx, syy, sxy = _central_sums(window_y, window_x)
        points.append(
            RollingPoint(
                point_index=end - window_obs + 1,
                overlap_start=start + 1,
                overlap_end=end,
                first_month=months[start],
                last_month=months[end - 1],
                window_obs=window_obs,
                mean_benchmark=mean_x,
                mean_candidate=mean_y,
                sxx=sxx,
                syy=syy,
                sxy=sxy,
                correlation=SignedSquare(sxy * sxy / (sxx * syy), negative=sxy < 0),
            )
        )
    return tuple(points), tuple(short)


# --- the moving-block bootstrap (FR5, D118 (1)-(3)) ----------------------------------------
def quantile_index(q: Fraction, n_valid: int) -> int:
    """``floor(q * n_valid)`` on the 0-based ascending list of VALID statistics (D118 (1))."""
    if n_valid <= 0:
        raise ValueError("a quantile index needs a positive number of valid statistics")
    return math.floor(q * n_valid)


def block_bootstrap_ci(
    candidate: Sequence[Fraction],
    benchmark: Sequence[Fraction],
    *,
    block_length: int = BOOTSTRAP_BLOCK_LENGTH,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    lower_q: Fraction = CI_LOWER_Q,
    upper_q: Fraction = CI_UPPER_Q,
) -> BootstrapResult:
    """The seeded moving-block bootstrap of the OLS beta and alpha (FR5).

    The algorithm IS the fixture (D118 (2)) and is reproduced exactly: PRNG
    ``random.Random(seed)``; ``ceil(n / block_length)`` blocks per resample; one
    ``rng.randrange(K)`` call per block draw with ``K = n - block_length + 1``, drawn in **resample
    order then block order**; each block is the ``block_length`` consecutive observations from its
    start, and the concatenation is truncated to ``n``; a resample whose OLS is undefined (a
    constant benchmark block pair) is **excluded and counted**, never zero-filled; the interval is
    the percentile interval ``[sorted[floor(lower_q * n_valid)], sorted[floor(upper_q * n_valid)]]``
    on the 0-based ascending list of valid statistics (D118 (1), (3)).

    Raises:
        ValueError: for a non-positive ``block_length``, ``n_resamples``, or an unaligned pair.
    """
    if block_length <= 0 or n_resamples <= 0:
        raise ValueError("the bootstrap needs a positive block length and resample count")
    n = len(candidate)
    if n != len(benchmark):
        raise ValueError("the bootstrap needs an aligned candidate/benchmark pair")
    if n == 0:
        raise ValueError("the bootstrap needs at least one observation")
    n_blocks = math.ceil(n / block_length)
    span = n - block_length + 1 if n >= block_length else 0
    if span <= 0:
        raise ValueError(f"n = {n} is shorter than the block length {block_length}")
    # The Mersenne Twister is the fixture's pinned PRNG (D118 (2)): this is a reproducibility
    # device, not a cryptographic one, and the seed is a recorded input of the packet.
    rng = Random(seed)  # noqa: S311
    samples: list[BootstrapSample] = []
    for resample in range(1, n_resamples + 1):
        starts = tuple(rng.randrange(span) for _ in range(n_blocks))
        indices: list[int] = []
        for start in starts:
            indices.extend(range(start, min(start + block_length, n)))
        indices = indices[:n]
        draw_y = [candidate[i] for i in indices]
        draw_x = [benchmark[i] for i in indices]
        estimate = ols(draw_y, draw_x)
        if isinstance(estimate, Refusal):
            samples.append(BootstrapSample(resample, starts, None, None, estimate.code))
            continue
        samples.append(BootstrapSample(resample, starts, estimate.beta, estimate.alpha, None))
    sorted_beta = tuple(sorted(s.beta for s in samples if s.beta is not None))
    sorted_alpha = tuple(sorted(s.alpha for s in samples if s.alpha is not None))
    n_valid = len(sorted_beta)
    if n_valid == 0:
        raise ValueError("every resample is degenerate: the bootstrap has no valid statistic")
    return BootstrapResult(
        samples=tuple(samples),
        sorted_beta=sorted_beta,
        sorted_alpha=sorted_alpha,
        index_low=quantile_index(lower_q, n_valid),
        index_median=quantile_index(Fraction(1, 2), n_valid),
        index_high=quantile_index(upper_q, n_valid),
    )


# --- triage (FR10) -------------------------------------------------------------------------
def corr_below_threshold(value: SignedSquare, threshold: Fraction = CORR_THRESHOLD) -> bool:
    """Whether the correlation is below ``threshold``, exactly (FR10: equality is NOT flagged)."""
    if value.negative:
        return True
    return value.square < threshold * threshold


def vol_ratio_outside_bounds(
    value: SignedSquare, bounds: tuple[Fraction, Fraction] = VOL_RATIO_BOUNDS
) -> bool:
    """Whether the volatility ratio is strictly outside ``[low, high]`` (FR10, exact)."""
    low, high = bounds
    return value.square < low * low or value.square > high * high


@dataclass(frozen=True)
class Triage:
    """The preregistered triage triggers: investigation triggers, never acceptance gates (FR10)."""

    corr_below_0_7: bool | None
    vol_ratio_outside_0_5_2_0: bool | None
    flag_status: str

    @property
    def is_acceptance_gate(self) -> bool:
        """Always false: [G p.12] states these are triage rules, not acceptance thresholds."""
        return False


def triage_flags(
    correlation_value: SignedSquare | Refusal | None,
    vol_ratio_value: SignedSquare | Refusal | None,
) -> Triage:
    """The triage flags of a comparison; a refused metric yields a ``null`` flag (SCHEMA 1)."""
    corr_flag = (
        None
        if isinstance(correlation_value, Refusal) or correlation_value is None
        else corr_below_threshold(correlation_value)
    )
    vol_flag = (
        None
        if isinstance(vol_ratio_value, Refusal) or vol_ratio_value is None
        else vol_ratio_outside_bounds(vol_ratio_value)
    )
    if corr_flag is None and vol_flag is None:
        return Triage(None, None, "not_computable")
    return Triage(corr_flag, vol_flag, "computed")


# --- constituent overlap (FR9) -------------------------------------------------------------
def jaccard(candidate: Iterable[str], benchmark: Iterable[str] | None) -> Metric:
    """The Jaccard overlap of two held-name sets; never 0 for a missing or empty pair (FR9).

    Disjoint non-empty sets are a DEFINED 0; a missing side is
    ``CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE`` and two empty sets are
    ``CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES``.
    """
    if benchmark is None:
        return Refusal(
            CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE,
            f"refused: {CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE}; one side publishes no "
            "constituents (missing is never zero)",
        )
    left = set(candidate)
    right = set(benchmark)
    if not left and not right:
        return Refusal(
            CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES,
            f"refused: {CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES}; "
            "both sides are empty, "
            "the ratio is undefined",
        )
    union = left | right
    return Fraction(len(left & right), len(union))


# --- unit discipline (FR11) ----------------------------------------------------------------
def percent_to_decimal(values: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """Percent to decimal, exactly once: ``value/100`` (FR11).

    The caller receives decimals, so calling this twice is a detectable error and never intended:
    a percent series converted twice differs from its decimal twin (the fixture's mutation).
    """
    return tuple(value / 100 for value in values)


# --- the two portfolio conventions (FR12, [G p.9]) ----------------------------------------
@dataclass(frozen=True)
class ConventionSeries:
    """One labelled portfolio convention built from the same legs (FR12)."""

    label: str
    gross_exposure: int
    definition: str
    returns: tuple[Fraction, ...]


def convention_returns(
    r_high: Sequence[Fraction], r_low: Sequence[Fraction]
) -> Mapping[str, ConventionSeries]:
    """Both conventions from the same legs, always labelled separately (FR12, [G p.9]).

    ``ECONOMIC_FACTOR_SPREAD`` is unit long minus unit short, ``R_high - R_low``, gross exposure 2 —
    a published-factor comparison series, not a deployable account return. ``FUNDED_RESEARCH_
    PORTFOLIO`` allocates ``+0.5``/``-0.5`` of starting equity, ``0.5 * (R_high - R_low)``, gross
    exposure 1, and its denominator must stay consistent across Sharpe, drawdown and turnover
    reports: the same series' sd is used for both, which is why the mean/sd ratio is invariant under
    funding (funding is leverage). The two are never merged into one ambiguous label.
    """
    if len(r_high) != len(r_low):
        raise ValueError("the two legs must have the same number of months")
    spread = tuple(high - low for high, low in zip(r_high, r_low, strict=True))
    funded = tuple(Fraction(1, 2) * value for value in spread)
    return {
        CONVENTION_ECONOMIC_FACTOR_SPREAD: ConventionSeries(
            label=CONVENTION_ECONOMIC_FACTOR_SPREAD,
            gross_exposure=CONVENTION_GROSS_EXPOSURE[CONVENTION_ECONOMIC_FACTOR_SPREAD],
            definition=CONVENTION_DEFINITIONS[CONVENTION_ECONOMIC_FACTOR_SPREAD],
            returns=spread,
        ),
        CONVENTION_FUNDED_RESEARCH_PORTFOLIO: ConventionSeries(
            label=CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            gross_exposure=CONVENTION_GROSS_EXPOSURE[CONVENTION_FUNDED_RESEARCH_PORTFOLIO],
            definition=CONVENTION_DEFINITIONS[CONVENTION_FUNDED_RESEARCH_PORTFOLIO],
            returns=funded,
        ),
    }


def _empty_derivation(what: str) -> str:
    return f"refused: {NO_OVERLAPPING_MONTHS}; no overlapping month, {what} is undefined"
