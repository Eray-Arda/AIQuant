"""The one declared family-wise primary test ([G p.23]; PD33; fixture file 06).

[G p.23]: "For a frozen candidate family, define daily net excess performance relative to a
prespecified baseline. Estimate one-sided p-values with dependence-aware, null-centered block
resampling. Apply Holm correction to all tested hypotheses in that frozen family, provided those
p-values are valid for the selection design. Under adaptive proposal, this proviso is serious: use
fresh validation and the full-pipeline null campaign to calibrate the procedure." and "The
original's t > 2 reflects the factor-mining literature, not an all-purpose correction. … Choose the
rule before search, and report all gate outcomes instead of switching among tests until one passes."

Frozen values (``search_spec.yaml primary_test``, PD33): alpha = 0.05 one-sided; the comparison is
**daily net excess** over the prespecified baseline (the 0B equal-weight venue benchmark with
lagged membership, on the same calendar and frequency); the p-value method is dependence-aware,
null-centered block resampling; the correction is Holm within the frozen family, whose size ``m`` is
recorded **before** correction; the rule is frozen before search; all gate outcomes are reported;
and t > 2 is reported as context only.

There is no switching among tests or scenarios here: the family, the test and the correction are
arguments of one function, and every outcome of that function is reported."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from aiquant.holdout.seal import Region
from aiquant.search.stats.bootstrap import (
    MC_NOTE,
    RESAMPLED_PATHS_NOTE,
    ResamplePlan,
    synchronized_hypothesis_test,
)
from aiquant.search.stats.numeric import (
    Number,
    Series,
    SeriesMap,
    StatisticInputError,
    has_zero_variance,
    lag1_autocorrelation,
    mean,
    pearson_correlation,
    sample_std,
)
from aiquant.search.stats.region import require_discovery_region
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "DependenceRow",
    "HolmOutcome",
    "PrimaryTestReport",
    "TStatisticRow",
    "daily_net_excess",
    "holm_correction",
    "primary_test",
]

DECISION_REJECTED: str = "rejected"
DECISION_NOT_REJECTED: str = "not_rejected"


def daily_net_excess(candidate_net: Series, baseline_net: Series) -> tuple[Number, ...]:
    """Daily net excess = the candidate's daily net return minus the prespecified baseline's ([G
    p.23]).

    Raises:
        StatisticInputError: the two series are not aligned (different lengths or empty).
    """
    if len(candidate_net) != len(baseline_net):
        raise StatisticInputError(
            f"daily net excess needs aligned series (got {len(candidate_net)} and "
            f"{len(baseline_net)} rows)"
        )
    if not candidate_net:
        raise StatisticInputError("daily net excess needs at least one decision day")
    return tuple(candidate_net[index] - baseline_net[index] for index in range(len(candidate_net)))


@dataclass(frozen=True, slots=True)
class HolmOutcome:
    """One hypothesis's Holm step: its p-value, its threshold, its adjusted p and its decision."""

    candidate: str
    step: int
    p_value: Number
    threshold: Number
    adjusted: Number
    decision: str


def _t_statistic(values: Series) -> float | None:
    """``mean / (sample_sd / sqrt(n))`` — the [G p.23] t > 2 context, or ``None`` if undefined."""
    if len(values) < 2 or has_zero_variance(values):
        return None
    deviation = sample_std(values)
    if deviation == 0.0:
        return None
    return float(mean(values)) / (deviation / math.sqrt(len(values)))


def holm_correction(p_values: Mapping[str, Number], *, alpha: Number) -> tuple[HolmOutcome, ...]:
    """The standard Holm step-down within the frozen family ([G p.23]).

    Sorted ascending, step ``i`` (1-based) compares ``p_(i)`` with ``alpha / (m - i + 1)``; the
    first failure stops the rejections (every later hypothesis is not rejected), and the adjusted
    p-values are ``max(adjusted_(i-1), (m - i + 1) * p_(i))`` capped at 1 -- computed for every
    member, whether or not the step-down reached it, so the report carries all outcomes.

    Raises:
        StatisticInputError: an empty family or alpha outside ``(0, 1]``.
    """
    if not p_values:
        raise StatisticInputError("a correction needs at least one hypothesis")
    if not 0 < alpha <= 1:
        raise StatisticInputError(f"a significance level lies in (0, 1], got {alpha}")
    m = len(p_values)
    ordered = sorted(p_values.items(), key=lambda item: (item[1], item[0]))
    outcomes: list[HolmOutcome] = []
    previous_adjusted: Number = 0
    stopped = False
    for index, (candidate, p_value) in enumerate(ordered, start=1):
        threshold = alpha / (m - index + 1)
        adjusted = max(previous_adjusted, (m - index + 1) * p_value)
        if adjusted > 1:
            adjusted = 1
        previous_adjusted = adjusted
        if not stopped and p_value <= threshold:
            decision = DECISION_REJECTED
        else:
            decision = DECISION_NOT_REJECTED
            stopped = True
        outcomes.append(
            HolmOutcome(
                candidate=candidate,
                step=index,
                p_value=p_value,
                threshold=threshold,
                adjusted=adjusted,
                decision=decision,
            )
        )
    return tuple(outcomes)


@dataclass(frozen=True, slots=True)
class DependenceRow:
    """The dependence report of one candidate: its mean, its lag-1 autocorrelation, its length."""

    candidate: str
    mean: Number
    lag1_autocorrelation: Number
    rows: int


@dataclass(frozen=True, slots=True)
class TStatisticRow:
    """The original t > 2 convention as context only ([G p.23]).

    ``t`` is ``None`` for a series with no dispersion (a constant series has no t-statistic): the
    context row records the absence rather than inventing an infinity or a NaN.
    """

    candidate: str
    t: float | None


@dataclass(frozen=True, slots=True)
class PrimaryTestReport:
    """Every gate outcome of the declared primary test, with the rule and the dependence report."""

    alpha: Number
    family_size: int
    block_length_days: int
    seed: int | None
    repetitions: int
    outcomes: tuple[HolmOutcome, ...]
    dependence: tuple[DependenceRow, ...]
    t_statistics: tuple[TStatisticRow, ...]
    cross_strategy_correlations: tuple[tuple[str, str, float], ...]
    bootstrap_notes: tuple[str, ...]
    family_definition: str
    rule_frozen_before_search: bool
    all_outcomes_reported: bool
    t2_context_only: bool


def primary_test(
    differential_series: SeriesMap,
    *,
    block_length: int,
    plan: ResamplePlan,
    parameters: C4Parameters,
    region: Region,
) -> PrimaryTestReport:
    """The declared family-wise primary test on the family's daily net excess series ([G p.23]).

    One one-sided p-value per candidate by null-centered, dependence-aware block resampling
    (:func:`aiquant.search.stats.bootstrap.synchronized_hypothesis_test`: **one** start sequence
    per resample, applied to every candidate), then Holm within the frozen family. Every outcome
    is reported: the function has no "which test" argument, so no test can be switched.

    Args:
        differential_series: candidate id -> its daily net excess over the prespecified baseline,
            all on one common calendar.
        block_length: the moving-block length in rows for the null-centered resampling.
        plan: the seeded or exhaustive resample plan.
        parameters: the frozen C4 values (``primary_test`` block of the search spec).
        region: the read region -- family statistics are discovery-only (PD51).

    Returns:
        The :class:`PrimaryTestReport` (every p-value, threshold, adjusted p and decision).

    Raises:
        StatisticInputError: an empty family, unaligned columns, or a constant differential series
            (a constant series has no null distribution to resample).
    """
    require_discovery_region(region, what="the declared family-wise primary test")
    if not differential_series:
        raise StatisticInputError("the primary test needs at least one candidate")
    lengths = {len(values) for values in differential_series.values()}
    if len(lengths) > 1:
        raise StatisticInputError("the family's columns must share one common calendar")
    # one synchronized pass: ONE block-start sequence per resample, applied to every candidate's
    # series, so the family's contemporaneous dependence is inside the resampling ([G p.20]) and
    # the candidates cannot drift onto different draws
    family = synchronized_hypothesis_test(
        dict(differential_series), block_length=block_length, plan=plan, region=region
    )
    p_values: dict[str, Number] = {
        candidate: result.p_value for candidate, result in family.items()
    }
    first = next(iter(family.values()))
    repetitions = first.repetitions
    seed = first.seed
    outcomes = holm_correction(p_values, alpha=parameters.alpha_one_sided)
    dependence = tuple(
        DependenceRow(
            candidate=candidate,
            mean=mean(values),
            lag1_autocorrelation=lag1_autocorrelation(values),
            rows=len(values),
        )
        for candidate, values in differential_series.items()
    )
    candidates = list(differential_series)
    cross: list[tuple[str, str, float]] = []
    for index, left in enumerate(candidates):
        for right in candidates[index + 1 :]:
            value = pearson_correlation(differential_series[left], differential_series[right])
            if value is not None:
                cross.append((left, right, value))
    t_statistics = tuple(
        TStatisticRow(candidate=candidate, t=_t_statistic(values))
        for candidate, values in differential_series.items()
    )
    return PrimaryTestReport(
        alpha=parameters.alpha_one_sided,
        family_size=len(differential_series),
        block_length_days=block_length,
        seed=seed,
        repetitions=repetitions,
        outcomes=outcomes,
        dependence=dependence,
        t_statistics=t_statistics,
        cross_strategy_correlations=tuple(cross),
        bootstrap_notes=tuple(bootstrap_notes()),
        family_definition=parameters.primary_family_definition,
        rule_frozen_before_search=True,
        all_outcomes_reported=True,
        t2_context_only=True,
    )


def bootstrap_notes() -> Sequence[str]:
    """The two [G p.20] statements that travel with every bootstrap-derived report."""
    return (MC_NOTE, RESAMPLED_PATHS_NOTE)
