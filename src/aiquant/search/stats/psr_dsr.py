"""PSR and DSR, transcribed from [G p.23] literally; the trial-count sensitivity and its curve.

The formula box on page 23 (footer "23 / 39") reads, verbatim:

```
PSR(s0) = Phi( (s - s0) * sqrt(T - 1)
              / sqrt(1 - g3*s + (g4 - 1)*s*s/4) )
DSR uses a selection-adjusted reference s0.
s0 = sd(trial Sharpes) * [ (1-gamma)*PhiInv(1-1/N)
              + gamma*PhiInv(1-1/(N*e)) ]
gamma = 0.5772156649; null mean assumed zero; N > 1.
```

with "Use per-period Sharpe s, observation count T, skewness g3 and ordinary kurtosis g4 (normal =
3)" above it and "Use the same frequency for all terms." below. The functions below carry that text
next to the code that implements it; ``specs/c4_design.md`` section 3 is the same list and a named
test pins the two together.

Safeguards from the same page: "With one fixed trial use the declared benchmark Sharpe directly
rather than the extreme-value approximation. Reject undefined cases: zero variance, too few
observations, unstable moments or invalid denominator. A missing result must not become a passing
probability." -- an undefined case returns a :class:`Refused` value with a reason from the closed
list; it never becomes a number. "Preserve the DSR > 0.95 proposal as a diagnostic gate, but do not
describe 0.95 as a 95% posterior probability of live success." -- the report carries the diagnostic
statement and no posterior field. "Do not select the smallest cluster count because it makes DSR
exceed 0.95." -- the count report carries the whole clustering curve and no selected count."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from statistics import NormalDist, StatisticsError
from typing import Final, Protocol

# ruff: noqa: N802, N803, N806 -- the [G p.23] formula's own symbols (Phi, PhiInv, T, N) are kept
# literal so the code reads as the guide's box does; a named test pins that mapping.
from aiquant.holdout.seal import Region
from aiquant.search.stats.numeric import (
    Number,
    Series,
    SeriesMap,
    StatisticInputError,
    has_zero_variance,
    is_finite_series,
    kurtosis_g4,
    mean,
    pearson_correlation,
    population_std,
    skewness_g3,
)
from aiquant.search.stats.region import require_discovery_region

__all__ = [
    "CLOSED_REFUSAL_REASONS",
    "DSR_DIAGNOSTIC_GATE",
    "DSR_DIAGNOSTIC_STATEMENT",
    "GAMMA_DEFAULT",
    "ClusterPoint",
    "DsrReference",
    "DsrReport",
    "DsrSensitivity",
    "Phi",
    "PhiInv",
    "PsrResult",
    "PsrValue",
    "Refused",
    "SensitivityRow",
    "StatisticRefusalReason",
    "TrialCountOrigin",
    "TrialCountReport",
    "TrialCountsLike",
    "count_sensitivity",
    "denominator_radicand",
    "dsr",
    "dsr_reference_s0",
    "dsr_sensitivity",
    "psr",
    "psr_declared_benchmark",
    "psr_from_returns",
    "trial_count_report",
]

#: ``gamma = 0.5772156649`` -- the [G p.23] formula box's literal, as an exact rational.
GAMMA_DEFAULT: Final[Fraction] = Fraction(5772156649, 10**10)

#: "Preserve the DSR > 0.95 proposal as a diagnostic gate" -- the literal of [G p.23].
DSR_DIAGNOSTIC_GATE: Final[Fraction] = Fraction(95, 100)

#: The rest of that [G p.23] sentence, carried whenever the value crosses the gate.
DSR_DIAGNOSTIC_STATEMENT: Final[str] = (
    "DSR above 0.95 is a diagnostic, not a 95% posterior probability of live success ([G p.23])."
)

_NORMAL: Final[NormalDist] = NormalDist()

#: The frequency every term of a C4 statistic is measured at ([G p.23] "Use the same frequency for
#: all terms"): a per-period (daily) Sharpe with its own per-period moments.
FREQUENCY: Final[str] = "per_period"


def Phi(z: float) -> float:
    """The standard normal CDF -- [G p.23]'s ``Phi`` (``statistics.NormalDist``, ``erfc``-based)."""
    return _NORMAL.cdf(z)


def PhiInv(p: float) -> float:
    """The inverse standard normal CDF -- [G p.23]'s ``PhiInv``.

    Raises:
        statistics.StatisticsError: ``p`` is outside ``(0, 1)`` (an undefined inverse, never a
            value).
    """
    return _NORMAL.inv_cdf(p)


class StatisticRefusalReason(StrEnum):
    """The closed refusal list of the C4 fixture (``01_psr_dsr.yaml`` ``refusal_reasons``).

    The first four are the [G p.23] categories verbatim ("zero variance, too few observations,
    unstable moments or invalid denominator"); ``dsr_requires_n_gt_1`` is the same page's "N > 1";
    ``missing_input`` is the same page's "A missing result must not become a passing probability".
    """

    ZERO_VARIANCE = "zero_variance"
    TOO_FEW_OBSERVATIONS = "too_few_observations"
    UNSTABLE_MOMENTS = "unstable_moments"
    INVALID_DENOMINATOR = "invalid_denominator"
    DSR_REQUIRES_N_GT_1 = "dsr_requires_n_gt_1"
    MISSING_INPUT = "missing_input"


#: The closed list, in the fixture's order.
CLOSED_REFUSAL_REASONS: Final[tuple[StatisticRefusalReason, ...]] = tuple(StatisticRefusalReason)


@dataclass(frozen=True, slots=True)
class Refused:
    """A statistic that is undefined: a reason from the closed list, never a number."""

    reason: StatisticRefusalReason
    detail: str


@dataclass(frozen=True, slots=True)
class PsrValue:
    """A defined PSR/DSR value: the probability ``Phi(z)`` with the terms that produced it."""

    value: float
    z: float
    s: Number
    s0: Number
    T: int
    frequency: str


PsrResult = PsrValue | Refused


# --------------------------------------------------------------------------- the [G p.23] formula
def denominator_radicand(s: Number, g3: Number, g4: Number) -> Number:
    """``D = 1 - g3*s + (g4 - 1)*s*s/4`` -- the radicand under the PSR denominator ([G p.23]).

    Exact when every argument is exact (the fixtures assert ``D = 201/200`` and ``D =
    17515/16000``)."""
    return 1 - g3 * s + (g4 - 1) * s * s / 4


def _psr_from_terms(s: Number, T: int, g3: Number, g4: Number, s0: Number) -> PsrResult:
    """The [G p.23] expression, with the undefined cases checked in the documented order.

    Order (``specs/c4_design.md`` section 6.1): ``T < 4`` → ``g4 < 1`` → ``D <= 0``."""
    if T < 4:
        return Refused(
            StatisticRefusalReason.TOO_FEW_OBSERVATIONS,
            f"T = {T}: a kurtosis g4 is not estimable below four observations (fixture reading R1 "
            "of [G p.23] 'too few observations'; T = 1 also degenerates since sqrt(T-1) = 0)",
        )
    if g4 < 1:
        return Refused(
            StatisticRefusalReason.UNSTABLE_MOMENTS,
            f"g4 = {g4} < 1: ordinary kurtosis is m4/m2^2 >= 1 for every finite-variance "
            "distribution (fixture reading R2 of [G p.23] 'unstable moments')",
        )
    radicand = denominator_radicand(s, g3, g4)
    if float(radicand) <= 0:
        return Refused(
            StatisticRefusalReason.INVALID_DENOMINATOR,
            f"D = 1 - g3*s + (g4-1)*s*s/4 = {radicand} <= 0: the square root of a non-positive "
            "number is undefined ([G p.23] 'invalid denominator')",
        )
    # ([G p.23]) z = (s - s0) * sqrt(T - 1) / sqrt(D); Phi(z) is the probability.
    z = float(s - s0) * math.sqrt(T - 1) / math.sqrt(radicand)
    return PsrValue(value=Phi(z), z=z, s=s, s0=s0, T=T, frequency=FREQUENCY)


def psr(
    s: Number,
    T: int,
    g3: Number,
    g4: Number,
    s0: Number,
    *,
    region: Region,
) -> PsrResult:
    """``PSR(s0) = Phi( (s - s0) * sqrt(T - 1) / sqrt(1 - g3*s + (g4 - 1)*s*s/4) )`` ([G p.23]).

    Args:
        s: per-period Sharpe of the trial (the frozen frequency; [G p.23] same-frequency rule).
        T: observation count of the series ``s`` was measured on.
        g3: skewness of that series.
        g4: ordinary kurtosis of that series (normal = 3).
        s0: the reference Sharpe (0 for the plain PSR; the selection-adjusted reference for the DSR;
            the declared benchmark for the one-fixed-trial variant).
        region: the read region -- family statistics are discovery-only (PD51).

    Returns:
        The defined :class:`PsrValue`, or a :class:`Refused` with a closed-list reason.
    """
    require_discovery_region(region, what="PSR")
    if not _finite_numbers(s, g3, g4, s0):
        return Refused(
            StatisticRefusalReason.MISSING_INPUT,
            "a non-finite value among s/g3/g4/s0: a missing result must not become a passing "
            "probability ([G p.23])",
        )
    return _psr_from_terms(s, T, g3, g4, s0)


def psr_from_returns(
    per_period_returns: Series | None,
    *,
    s0: Number,
    missing_reason: str | None = None,
    region: Region,
) -> PsrResult:
    """PSR of a return series: the four terms are measured on the same series ([G p.23]).

    ``s`` is the per-period Sharpe ``mean / population_std`` (the house D102 estimator, so the
    Sharpe here is the Sharpe every other 0B/0C report publishes), ``g3`` and ``g4`` are the
    standardised third and ordinary fourth moments, and ``T`` is the row count -- one frequency for
    all terms.

    Args:
        per_period_returns: the trial's daily return series, or ``None`` when it does not exist.
        s0: the reference Sharpe.
        missing_reason: a reason string supplied by the caller when the series is known to be
            missing (for example a C1 ``results_unreadable`` marker); it refuses as
            ``missing_input``.
        region: the read region (PD51).

    Returns:
        The defined :class:`PsrValue`, or a :class:`Refused`.
    """
    require_discovery_region(region, what="the PSR of a return series")
    if per_period_returns is None or missing_reason is not None:
        return Refused(
            StatisticRefusalReason.MISSING_INPUT,
            "no return series"
            + (f" ({missing_reason})" if missing_reason else "")
            + ": a missing result must not become a passing probability ([G p.23])",
        )
    if not is_finite_series(per_period_returns):
        return Refused(
            StatisticRefusalReason.MISSING_INPUT,
            "the series carries a non-finite value: it is not an observation, and it is never "
            "propagated as a number",
        )
    T = len(per_period_returns)
    if T < 4:
        return Refused(
            StatisticRefusalReason.TOO_FEW_OBSERVATIONS,
            f"T = {T}: too few observations for a kurtosis ([G p.23]; fixture reading R1)",
        )
    if has_zero_variance(per_period_returns):
        return Refused(
            StatisticRefusalReason.ZERO_VARIANCE,
            "the series is constant (sample sd = 0): s = mean/sd is undefined, and [G p.23] "
            "rejects zero variance",
        )
    sharpe = mean(per_period_returns) / population_std(per_period_returns)
    return _psr_from_terms(
        sharpe, T, skewness_g3(per_period_returns), kurtosis_g4(per_period_returns), s0
    )


def psr_declared_benchmark(
    s: Number,
    T: int,
    g3: Number,
    g4: Number,
    s0_declared_benchmark: Number,
    *,
    region: Region,
) -> PsrResult:
    """The one-fixed-trial variant: the declared benchmark Sharpe *is* ``s0`` ([G p.23]).

    "With one fixed trial use the declared benchmark Sharpe directly rather than the extreme-value
    approximation." No ``N``, no ``PhiInv`` and no extreme-value term enters: the declared benchmark
    is PD33's 0B equal-weight venue benchmark with lagged membership, measured on the same calendar
    and at the same frequency. :func:`dsr` refuses ``N = 1``, so this entry point is the only route
    for a single fixed trial."""
    require_discovery_region(region, what="the declared-benchmark PSR of one fixed trial")
    if not _finite_numbers(s, g3, g4, s0_declared_benchmark):
        return Refused(
            StatisticRefusalReason.MISSING_INPUT,
            "a non-finite value among s/g3/g4/the declared benchmark: a missing result must not "
            "become a passing probability ([G p.23])",
        )
    return _psr_from_terms(s, T, g3, g4, s0_declared_benchmark)


@dataclass(frozen=True, slots=True)
class DsrReference:
    """``s0 = sd(trial Sharpes) * [ (1-gamma)*PhiInv(1-1/N) + gamma*PhiInv(1-1/(N*e)) ]``."""

    s0: float
    z1: float
    z2: float
    bracket: float
    sd_trial_sharpes: Number
    N: int
    gamma: Fraction


def dsr_reference_s0(
    sd_trial_sharpes: Number,
    N: int,
    *,
    gamma: Fraction = GAMMA_DEFAULT,
    region: Region,
) -> DsrReference | Refused:
    """The selection-adjusted reference ``s0`` of [G p.23], literally.

    ``gamma`` defaults to the formula box's literal ``0.5772156649`` (an exact rational, so ``1 -
    gamma`` is exact); ``e`` is the base of natural logarithms, so ``1/(N*e)`` is evaluated in
    double precision exactly as the page's own arithmetic reads. "null mean assumed zero; N > 1".

    Args:
        sd_trial_sharpes: the standard deviation of the trial Sharpes of the family under analysis.
        N: the trial count of that family; ``N <= 1`` refuses (one fixed trial takes the declared
            benchmark variant instead).
        gamma: the [G p.23] constant.
        region: the read region (PD51).

    Returns:
        The :class:`DsrReference`, or a :class:`Refused`.

    Raises:
        StatisticInputError: ``gamma`` outside ``[0, 1]`` or a negative ``sd_trial_sharpes`` -- an
            impossible argument, not a statistical refusal.
    """
    require_discovery_region(region, what="the DSR selection-adjusted reference")
    if not 0 <= gamma <= 1:
        raise StatisticInputError(f"gamma = {gamma} lies outside [0, 1]: not a possible constant")
    if sd_trial_sharpes < 0:
        raise StatisticInputError("a standard deviation cannot be negative")
    if not _finite_numbers(sd_trial_sharpes):
        return Refused(
            StatisticRefusalReason.MISSING_INPUT,
            "sd(trial Sharpes) is not finite: a missing result must not become a passing "
            "probability ([G p.23])",
        )
    if N <= 1:
        return Refused(
            StatisticRefusalReason.DSR_REQUIRES_N_GT_1,
            f"N = {N}: [G p.23] states N > 1 (with one fixed trial use the declared benchmark "
            "Sharpe directly; PhiInv(1 - 1/N) is also undefined at N = 1)",
        )
    if sd_trial_sharpes == 0:
        return Refused(
            StatisticRefusalReason.ZERO_VARIANCE,
            "sd(trial Sharpes) = 0: the family has no trial-Sharpe dispersion to adjust for, "
            "so the selection-adjusted reference is undefined ([G p.23] zero variance)",
        )
    # ([G p.23]) s0 = sd * [ (1-gamma)*PhiInv(1-1/N) + gamma*PhiInv(1-1/(N*e)) ]
    try:
        z1 = PhiInv(float(1 - Fraction(1, N)))
        z2 = PhiInv(1.0 - 1.0 / (N * math.e))
    except StatisticsError:
        # 1 - 1/N (or 1 - 1/(N*e)) rounds to exactly 1.0 in double precision beyond N ~ 1e16: the
        # [G p.23] extreme-value quantile is then undefined, and a fabricated finite z would be an
        # invented number. The reference refuses with the closed list's denominator/undefined case.
        return Refused(
            StatisticRefusalReason.INVALID_DENOMINATOR,
            f"N = {N}: 1 - 1/N (and 1 - 1/(N*e)) is not strictly below 1 in double precision, so "
            "the [G p.23] PhiInv term of the selection-adjusted reference is undefined; the "
            "reference is refused, never evaluated at a fabricated quantile",
        )
    bracket = float(1 - gamma) * z1 + float(gamma) * z2
    return DsrReference(
        s0=float(sd_trial_sharpes) * bracket,
        z1=z1,
        z2=z2,
        bracket=bracket,
        sd_trial_sharpes=sd_trial_sharpes,
        N=N,
        gamma=gamma,
    )


@dataclass(frozen=True, slots=True)
class DsrReport:
    """The DSR value with the terms, the trial count and the [G p.23] diagnostic discipline."""

    value: float
    z: float
    s0: float
    s: Number
    T: int
    N: int
    sd_trial_sharpes: Number
    gamma: Fraction
    diagnostic_gate: Fraction
    above_diagnostic_gate: bool
    diagnostic_statement: str | None
    frequency: str


def dsr(
    s: Number,
    T: int,
    g3: Number,
    g4: Number,
    sd_trial_sharpes: Number,
    N: int,
    *,
    gamma: Fraction = GAMMA_DEFAULT,
    region: Region,
) -> DsrReport | Refused:
    """The deflated Sharpe ratio: :func:`psr` at the selection-adjusted reference ([G p.23]).

    The value is a **diagnostic**: when it exceeds 0.95 the report carries
    :data:`DSR_DIAGNOSTIC_STATEMENT` and there is no field that could be read as a posterior
    probability of live success.

    Returns:
        The :class:`DsrReport`, or a :class:`Refused` (the reference's refusal first, then the
            PSR's).

    Raises:
        StatisticInputError: an impossible argument (see :func:`dsr_reference_s0`).
    """
    require_discovery_region(region, what="DSR")
    reference = dsr_reference_s0(sd_trial_sharpes, N, gamma=gamma, region=region)
    if isinstance(reference, Refused):
        return reference
    plain = psr(s, T, g3, g4, reference.s0, region=region)
    if isinstance(plain, Refused):
        return plain
    above = plain.value > float(DSR_DIAGNOSTIC_GATE)
    return DsrReport(
        value=plain.value,
        z=plain.z,
        s0=reference.s0,
        s=s,
        T=T,
        N=N,
        sd_trial_sharpes=sd_trial_sharpes,
        gamma=gamma,
        diagnostic_gate=DSR_DIAGNOSTIC_GATE,
        above_diagnostic_gate=above,
        diagnostic_statement=DSR_DIAGNOSTIC_STATEMENT if above else None,
        frequency=FREQUENCY,
    )


# --------------------------------------------------------------------------- trial counts (PD36)
class TrialCountsLike(Protocol):
    """The `[G p.23]`/PD36 counts as C1's registry publishes them (``registry.Counts``)."""

    attempts: int
    unique_evaluated_specifications: int
    statistically_analyzable_trials: int


class TrialCountOrigin(StrEnum):
    """Where a sensitivity row's trial count comes from (never "the one that flatters DSR")."""

    LISTED = "listed"
    RAW_UNIQUE = "raw_unique_evaluated_specifications"
    FAMILY_COUNT = "economic_family_count"
    CLUSTERED = "correlation_clustered"


@dataclass(frozen=True, slots=True)
class ClusterPoint:
    """One point of the clustering curve: a correlation threshold and its cluster count."""

    threshold: Fraction
    clusters: int


@dataclass(frozen=True, slots=True)
class TrialCountReport:
    """PD36: the separately published counts, the family count and the whole clustering curve."""

    attempts: int
    unique_evaluated_specifications: int
    statistically_analyzable_trials: int
    family_count: int
    headline_n: int
    cluster_curve: tuple[ClusterPoint, ...]
    clustering_method: str
    smallest_cluster_never_selected: bool

    @property
    def smallest_trial_count(self) -> int:
        """The smallest count anywhere in the curve -- reported, never picked as the headline."""
        counts = [self.family_count, *(point.clusters for point in self.cluster_curve)]
        return min(counts)


#: The ES-2 reading: [G p.23] asks for "a documented correlation-clustering estimate" without naming
#: the method; single linkage (the connected components of the ``corr >= threshold`` graph) is the
#: proposed default, and every report carries this string so the choice is never implicit.
CLUSTERING_METHOD: Final[str] = "single_linkage_connected_components_of_the_correlation_graph"


def _clusters_at(
    ids: Sequence[str], correlations: dict[tuple[str, str], float | None], threshold: Fraction
) -> int:
    """The number of single-linkage components of the ``corr >= threshold`` graph."""
    parent = {identifier: identifier for identifier in ids}

    def find(identifier: str) -> str:
        root = identifier
        while parent[root] != root:
            root = parent[root]
        while parent[identifier] != root:
            parent[identifier], identifier = root, parent[identifier]
        return root

    for (left, right), value in correlations.items():
        if value is not None and value >= float(threshold) and find(left) != find(right):
            parent[find(left)] = find(right)
    return len({find(identifier) for identifier in ids})


def trial_count_report(
    counts: TrialCountsLike,
    *,
    family_count: int,
    series: SeriesMap | None,
    thresholds: Sequence[Fraction],
    region: Region,
) -> TrialCountReport | Refused:
    """PD36's counts plus the clustering curve, computed from the analyzable trials' returns.

    ``headline_n`` is ``counts.unique_evaluated_specifications`` -- the headline trial count is the
    unique-evaluation count, always; the family count is recorded beside it as the lower end of the
    justified effective-trial range. The curve reports every frozen threshold: the code has no field
    that names a selected effective count, so the smallest cluster cannot be silently chosen.

    Args:
        counts: the separately published counts (C1's ``registry.Counts`` satisfies this protocol).
        family_count: the economic-family (hypothesis-family) count of the campaign.
        series: the analyzable trials' daily series over one common calendar; each column is a
            trial.
        thresholds: the frozen correlation thresholds (``dsr.clustering_thresholds``).
        region: the read region (PD51).

    Returns:
        The :class:`TrialCountReport`, or a :class:`Refused` (a column with zero variance has no
            correlation to cluster -- the clustering estimate refuses rather than guessing).

    Raises:
        StatisticInputError: ``family_count < 1``, or a series whose columns are not aligned.
    """
    require_discovery_region(region, what="the PD36 trial-count report")
    if family_count < 1:
        raise StatisticInputError("a family has at least one candidate")
    headline = counts.unique_evaluated_specifications
    columns = {} if series is None else dict(series)
    for identifier, values in columns.items():
        if not is_finite_series(values):
            return Refused(
                StatisticRefusalReason.MISSING_INPUT,
                f"{identifier}: the series carries a non-finite value; the clustering estimate "
                "refuses rather than clustering a non-observation",
            )
    lengths = {len(values) for values in columns.values()}
    if len(lengths) > 1:
        raise StatisticInputError("the family's columns must share one common calendar")
    ids = list(columns)
    correlations: dict[tuple[str, str], float | None] = {}
    for left_index, left in enumerate(ids):
        for right in ids[left_index + 1 :]:
            correlations[(left, right)] = pearson_correlation(columns[left], columns[right])
    curve = tuple(
        ClusterPoint(threshold=threshold, clusters=_clusters_at(ids, correlations, threshold))
        for threshold in thresholds
    )
    return TrialCountReport(
        attempts=counts.attempts,
        unique_evaluated_specifications=headline,
        statistically_analyzable_trials=counts.statistically_analyzable_trials,
        family_count=family_count,
        headline_n=headline,
        cluster_curve=curve,
        clustering_method=CLUSTERING_METHOD,
        smallest_cluster_never_selected=True,
    )


@dataclass(frozen=True, slots=True)
class SensitivityRow:
    """One trial count of the DSR sensitivity, the reference Sharpe it produces and any refusal.

    The row is kept for **every** count of the grid — including a count the reference cannot be
    evaluated at (``N <= 1``, [G p.23]) — so the curve is never silently shortened: ``s0`` is
    ``None`` with a ``reason`` from the closed list rather than the row disappearing or a number
    being invented.
    """

    trial_count: int
    origin: TrialCountOrigin
    thresholds: tuple[Fraction, ...]
    s0: float | None
    reason: StatisticRefusalReason | None = None


@dataclass(frozen=True, slots=True)
class DsrSensitivity:
    """DSR sensitivity over a trial-count grid: the diagnostic moves with N or it is decorative."""

    headline_n: int
    family_count: int
    rows: tuple[SensitivityRow, ...]
    smallest_cluster_never_selected: bool
    diagnostic_gate: Fraction

    def s0_for(self, trial_count: int) -> float:
        """The reference Sharpe at one trial count of the grid.

        Raises:
            KeyError: the count is not in the grid.
            StatisticInputError: the count's row carries a refusal ([G p.23] ``N > 1``).
        """
        for row in self.rows:
            if row.trial_count == trial_count:
                if row.s0 is None:
                    raise StatisticInputError(
                        f"the row for N = {trial_count} refused ({row.reason}); the smallest "
                        "cluster is never selected to make DSR exceed its gate ([G p.23])"
                    )
                return row.s0
        raise KeyError(trial_count)


def _sensitivity_rows(
    sd_trial_sharpes: Number,
    tagged: Sequence[tuple[int, TrialCountOrigin, tuple[Fraction, ...]]],
    gamma: Fraction,
    region: Region,
) -> tuple[SensitivityRow, ...]:
    rows: list[SensitivityRow] = []
    for trial_count, origin, thresholds in sorted(tagged, key=lambda item: item[0]):
        reference = dsr_reference_s0(sd_trial_sharpes, trial_count, gamma=gamma, region=region)
        if isinstance(reference, Refused):
            rows.append(
                SensitivityRow(
                    trial_count=trial_count,
                    origin=origin,
                    thresholds=thresholds,
                    s0=None,
                    reason=reference.reason,
                )
            )
            continue
        rows.append(
            SensitivityRow(
                trial_count=trial_count,
                origin=origin,
                thresholds=thresholds,
                s0=reference.s0,
            )
        )
    return tuple(rows)


def dsr_sensitivity(
    *,
    sd_trial_sharpes: Number,
    trial_counts: Sequence[int],
    gamma: Fraction = GAMMA_DEFAULT,
    region: Region,
) -> DsrSensitivity:
    """The reference Sharpe at each given trial count ([G p.23] "Report DSR sensitivity…").

    The grid is the caller's (usually the headline count, the family count and every clustering
    point). Each row records its origin, so no count can be presented as "the" effective count.

    Raises:
        StatisticInputError: an empty grid or a count below 1.
    """
    require_discovery_region(region, what="the DSR sensitivity report")
    unique = sorted(set(trial_counts))
    if not unique or unique[0] < 2:
        raise StatisticInputError(
            "the sensitivity grid needs trial counts of at least 2 (N > 1, [G p.23])"
        )
    tagged = [(count, TrialCountOrigin.LISTED, ()) for count in unique]
    rows = _sensitivity_rows(sd_trial_sharpes, tagged, gamma, region)
    return DsrSensitivity(
        headline_n=unique[-1],
        family_count=unique[0],
        rows=rows,
        smallest_cluster_never_selected=True,
        diagnostic_gate=DSR_DIAGNOSTIC_GATE,
    )


def count_sensitivity(
    report: TrialCountReport,
    *,
    sd_trial_sharpes: Number,
    gamma: Fraction = GAMMA_DEFAULT,
    region: Region,
) -> DsrSensitivity:
    """The DSR sensitivity over PD36's counts: the headline, the family count and **every** curve
    point.

    Raises:
        StatisticInputError: the report carries no clustering point (the grid would be incomplete).
    """
    require_discovery_region(region, what="the DSR sensitivity over the PD36 counts")
    if not report.cluster_curve:
        raise StatisticInputError("the sensitivity grid needs every clustering point of the report")
    tagged: dict[int, tuple[TrialCountOrigin, tuple[Fraction, ...]]] = {
        report.headline_n: (TrialCountOrigin.RAW_UNIQUE, ()),
        report.family_count: (TrialCountOrigin.FAMILY_COUNT, ()),
    }
    thresholds: dict[int, list[Fraction]] = {}
    for point in report.cluster_curve:
        thresholds.setdefault(point.clusters, []).append(point.threshold)
    for clusters, points in thresholds.items():
        origin, _ = tagged.get(clusters, (TrialCountOrigin.CLUSTERED, ()))
        tagged[clusters] = (origin, tuple(points))
    rows = _sensitivity_rows(
        sd_trial_sharpes,
        [(count, origin, points) for count, (origin, points) in tagged.items()],
        gamma,
        region,
    )
    return DsrSensitivity(
        headline_n=report.headline_n,
        family_count=report.family_count,
        rows=rows,
        smallest_cluster_never_selected=True,
        diagnostic_gate=DSR_DIAGNOSTIC_GATE,
    )


def _finite_numbers(*values: Number) -> bool:
    """Whether every argument is a finite number (a NaN is never an observation)."""
    return all(not (isinstance(value, float) and not math.isfinite(value)) for value in values)
