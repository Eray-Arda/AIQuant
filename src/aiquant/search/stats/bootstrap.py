"""The moving-block bootstrap of the 0C statistics ([G p.20]; PD37; fixture R11-R14).

[G p.20], verbatim: "Resample synchronized calendar blocks of the portfolio or strategy-return
matrix, preserving contemporaneous cross-strategy dependence. Use a stationary or moving-block
bootstrap. Select candidate block lengths from development-period dependence and holding horizons; a
proposed sensitivity set is 7, 14 and 30 days for daily crypto strategies. Longer-lived signals may
need longer blocks." / "Use 1,000 repetitions for a cheap diagnostic and 10,000 for a finalist test.
Set and log the seed. For hypothesis testing, impose the null by centering the relevant
differential-return process before resampling; for a confidence interval, bootstrap the observed
process with the chosen interval method. **Those are different operations.**" / "At p = 0.01 and
10,000 independent bootstrap draws, Monte Carlo standard error is about 0.001. This quantifies
simulation error, not errors in the bootstrap model. Varying the block length and using
chronological holdouts remain necessary. Never treat many resampled paths as many new years of
economic history."

The two operations are two functions here (:func:`hypothesis_test` centers first;
:func:`confidence_interval` resamples the observed process), each with its own tests -- the fixture
pins them separately and the mutation reference (the plain-frequency p-value) is reproducible from
the counts the result carries.

The resampling semantics are the ratified reading R11: ``K = n - L + 1`` block start positions, one
``randrange(K)`` draw per block, ``ceil(n/L)`` blocks per resample, concatenate in draw order then
truncate to ``n``, one start sequence per resample applied to **every** column (that is how the
sibling dependence structure is fed in), draws in resample order and then block order from
``random.Random(seed)``. :class:`ExhaustivePlan` enumerates every start sequence in
:func:`itertools.product` order -- the deterministic mode the fixture's exactly enumerable tiny case
uses, and the mode that lets a test check the estimator itself.

The **hypothesis test's default mean statistic over an exact family** takes the integer route of
:func:`_exact_mean_counts` (``specs/p2_design.md`` section 20): every value is written over the
series' shared denominator, a resample's sum is an integer sum of its blocks, and the
``resampled >= observed`` comparison is an integer comparison -- the identical count the
:class:`Fraction` route computes, without one gcd per added term. The generic route below is the
fallback for a float series and for any other statistic, and it is the one every expectation of the
fixture pins (the two routes are tested equal on an adversarial series)."""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from aiquant.holdout.seal import Region
from aiquant.search.stats.numeric import (
    Number,
    Series,
    SeriesMap,
    StatisticInputError,
    _exact,
    has_zero_variance,
    is_finite_series,
    mean,
    percentile_index,
)
from aiquant.search.stats.region import require_discovery_region
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "MC_NOTE",
    "BlockChoice",
    "BlockSpec",
    "ExhaustivePlan",
    "IntervalResult",
    "PValueResult",
    "ResamplePlan",
    "SeededPlan",
    "Statistic",
    "block_length_for_holding_horizon",
    "confidence_interval",
    "default_block_spec",
    "hypothesis_test",
    "mean_statistic",
    "resample_indices",
    "synchronized_hypothesis_test",
]

#: The [G p.20] sentence printed beside every p-value ("This quantifies simulation error, not errors
#: in the bootstrap model").
MC_NOTE: str = (
    "At p = 0.01 and 10,000 independent bootstrap draws, Monte Carlo standard error is "
    "about 0.001; this quantifies simulation error, not errors in the bootstrap model "
    "([G p.20])."
)

#: The [G p.20] statement that must accompany every bootstrap report.
RESAMPLED_PATHS_NOTE: str = (
    "Never treat many resampled paths as many new years of economic history ([G p.20])."
)

#: A bootstrap statistic of one resampled series; ``None`` means undefined for that resample (it is
#: then excluded and counted, never zeroed and never a NaN).
Statistic = Callable[[Sequence[Number]], "Number | None"]


def mean_statistic(values: Sequence[Number]) -> Number | None:
    """The mean of the resampled series -- the fixture's tiny-case statistic."""
    return mean(values) if values else None


@dataclass(frozen=True, slots=True)
class SeededPlan:
    """A seeded run: ``repetitions`` draws from ``random.Random(seed)`` in the ratified order."""

    seed: int
    repetitions: int


@dataclass(frozen=True, slots=True)
class ExhaustivePlan:
    """Every block-start sequence of ``K ** ceil(n/L)``, in :func:`itertools.product` order."""

    def repetitions(self, n_obs: int, block_length: int) -> int:
        """``K ** ceil(n/L)`` -- the number of start sequences the plan enumerates."""
        blocks = math.ceil(n_obs / block_length)
        return int((n_obs - block_length + 1) ** blocks)


ResamplePlan = SeededPlan | ExhaustivePlan


@dataclass(frozen=True, slots=True)
class BlockSpec:
    """The frozen bootstrap parameters of one run: block length, repetitions, seed."""

    block_length_days: int
    repetitions: int
    seed: int
    method: str = "moving_block"

    def plan(self) -> SeededPlan:
        """The seeded plan this spec describes."""
        return SeededPlan(seed=self.seed, repetitions=self.repetitions)


def _check(series: Series, block_length: int, *, what: str) -> None:
    """Validate the series and the block length of one bootstrap run."""
    if block_length < 1:
        raise StatisticInputError(f"{what}: a block holds at least one row, got {block_length}")
    if not series:
        raise StatisticInputError(f"{what}: the series is empty")
    if block_length > len(series):
        raise StatisticInputError(
            f"{what}: a block of {block_length} rows does not fit a series of {len(series)} rows"
        )


def _start_sequences(
    n_obs: int, block_length: int, plan: ResamplePlan
) -> Iterator[tuple[int, ...]]:
    """The block-start sequence of every resample, in the ratified draw order (R11)."""
    starts = n_obs - block_length + 1
    blocks = math.ceil(n_obs / block_length)
    if isinstance(plan, ExhaustivePlan):
        yield from itertools.product(range(starts), repeat=blocks)
        return
    if plan.repetitions < 1:
        raise StatisticInputError("a seeded plan needs at least one repetition")
    rng = random.Random(plan.seed)  # noqa: S311 - a seeded statistical bootstrap, not crypto
    for _ in range(plan.repetitions):
        yield tuple(rng.randrange(starts) for _ in range(blocks))


def resample_indices(starts: Sequence[int], block_length: int, n_obs: int) -> tuple[int, ...]:
    """The row indices of one resample: the blocks concatenated in draw order, truncated to ``n``.

    Raises:
        StatisticInputError: the block length is not positive.
    """
    if block_length < 1:
        raise StatisticInputError("a block holds at least one row")
    indices: list[int] = []
    for start in starts:
        for offset in range(block_length):
            if len(indices) == n_obs:
                return tuple(indices)
            indices.append(start + offset)
    return tuple(indices)


def _repetitions(n_obs: int, block_length: int, plan: ResamplePlan) -> int:
    """How many resamples the plan draws for this series."""
    if isinstance(plan, ExhaustivePlan):
        return plan.repetitions(n_obs, block_length)
    if plan.repetitions < 1:
        raise StatisticInputError("a seeded plan needs at least one repetition")
    return plan.repetitions


def _check_values(series: Series, *, what: str) -> None:
    """Refuse a series carrying a non-finite value (it is not an observation)."""
    if not is_finite_series(series):
        raise StatisticInputError(f"{what}: the series carries a non-finite value")


@dataclass(frozen=True, slots=True)
class PValueResult:
    """A one-sided bootstrap p-value with its counts, its seed and its Monte-Carlo error."""

    candidate: str
    p_value: Fraction
    count_ge_observed: int
    repetitions: int
    n_degenerate: int
    seed: int | None
    block_length_days: int
    observed_statistic: Number
    mc_standard_error: float
    mc_note: str
    operation: str
    centered: bool

    @property
    def plain_frequency_p_value(self) -> Fraction:
        """The mutation reference ``count/B`` the fixture records -- never the frozen estimator."""
        return Fraction(self.count_ge_observed, self.repetitions)


@dataclass(frozen=True, slots=True)
class IntervalResult:
    """A percentile bootstrap interval with its indices, its valid count and its seed."""

    candidate: str
    lower: Number
    upper: Number
    lower_index: int
    upper_index: int
    level: Fraction
    q_low: Fraction
    q_high: Fraction
    n_valid: int
    n_degenerate: int
    repetitions: int
    seed: int | None
    block_length_days: int
    observed_statistic: Number
    method: str
    operation: str


def _resample_statistics(
    series_map: Mapping[str, Series],
    *,
    block_length: int,
    plan: ResamplePlan,
    statistic: Statistic,
    center: bool,
) -> tuple[dict[str, list[Number]], dict[str, int], int]:
    """One synchronized pass: apply one start sequence per resample to every column.

    Returns the per-column lists of defined resample statistics, the per-column degenerate counts
    and the number of resamples drawn."""
    prepared: dict[str, tuple[Number, ...]] = {}
    for candidate, values in series_map.items():
        _check_values(values, what=candidate)
        if center:
            centre = mean(values)
            prepared[candidate] = tuple(value - centre for value in values)
        else:
            prepared[candidate] = tuple(values)
    collected: dict[str, list[Number]] = {candidate: [] for candidate in prepared}
    degenerate: dict[str, int] = dict.fromkeys(prepared, 0)
    drawn = 0
    n_obs = len(next(iter(prepared.values())))
    for starts in _start_sequences(n_obs, block_length, plan):
        drawn += 1
        indices = resample_indices(starts, block_length, n_obs)
        for candidate, values in prepared.items():
            value = statistic([values[index] for index in indices])
            if value is None:
                degenerate[candidate] += 1
            else:
                collected[candidate].append(value)
    return collected, degenerate, drawn


def _exact_scaled_terms(values: Series) -> tuple[tuple[int, ...], int] | None:
    """The series' exact values over one **shared** denominator, or ``None`` for a float series.

    Every exact value ``x_i`` is written ``s_i / D`` with ``D`` the least common multiple of the
    series' own denominators: the identical rationals, but with the denominator shared across the
    whole series, so a resample's sum is an integer sum with no per-term reduction (see
    :func:`_exact_mean_counts`). A float anywhere in the series returns ``None`` -- the caller then
    keeps the generic :class:`Fraction` route, whose float results must not move.
    """
    if not _exact(values):
        return None
    terms = [Fraction(value) for value in values]
    denominator = math.lcm(*(term.denominator for term in terms))
    return (
        tuple(term.numerator * (denominator // term.denominator) for term in terms),
        denominator,
    )


def _block_sums(scaled: Sequence[int], *, starts: int, length: int) -> tuple[int, ...]:
    """``Σ scaled[s : s + length]`` for every block start ``s``, by a sliding window.

    The blocks of a resample overlap, so their sums are the same few large integers every draw:
    computing each one once turns a draw's sum into one addition per block instead of one per term.
    """
    window = sum(scaled[:length])
    sums = [window]
    for start in range(1, starts):
        window += scaled[start + length - 1] - scaled[start - 1]
        sums.append(window)
    return tuple(sums)


@dataclass(frozen=True, slots=True)
class _ExactCounts:
    """The exact-tower resample outcome: per-column counts, degenerates and draws drawn."""

    counts: dict[str, int]
    degenerate: dict[str, int]
    drawn: int


def _exact_mean_counts(
    series_map: Mapping[str, Series], *, block_length: int, plan: ResamplePlan
) -> _ExactCounts | None:
    """``count(resampled mean >= observed mean)`` per column, exactly, with no per-term gcd.

    The resampled statistic of :func:`mean_statistic` on the centered series is
    ``(Σ_{drawn}(x_i - m)) / n`` with ``m = (Σx)/n``; written over the series' shared denominator
    ``D`` (``x_i = s_i / D``, ``m = S / (n·D)``, ``S = Σ s_i``, ``A = Σ_{drawn} s_i``) it is

    ``(A - S) / (n·D)``,

    and the observed statistic -- the mean of the **un-centered** series (:func:`hypothesis_test`
    computes it before centering) -- is ``S / (n·D)``. Both carry the same positive denominator, so
    ``resampled >= observed`` is exactly the integer comparison ``A - S >= S``: one addition per
    drawn block and one comparison per resample, and no gcd at all. The generic route instead
    reduces every addition of two enormous, increasingly coprime :class:`Fraction` objects
    (measured on the complete tape: 6.9 s per resample, 13,291 of 13,738 profiled seconds inside
    ``math.gcd``; see ``specs/p2_design.md`` section 20).

    Nothing about the estimator moves: the draws come from the same :func:`_start_sequences` in the
    same seeded order, the resampled statistic is the same rational (``D`` is positive), the
    comparison is the same comparison, and ``mean_statistic`` is defined for every non-empty
    resample, so the degenerate count is the same zero. ``None`` means the route does not apply (a
    float series) and the caller must take the generic route.

    Raises:
        StatisticInputError: an empty family, unaligned columns, or a non-finite value.
    """
    if not series_map:
        raise StatisticInputError("the synchronized test needs at least one column")
    lengths = {len(values) for values in series_map.values()}
    if len(lengths) > 1:
        raise StatisticInputError("the family's columns must share one common calendar")
    n_obs = len(next(iter(series_map.values())))
    blocks = math.ceil(n_obs / block_length)
    tail = n_obs - (blocks - 1) * block_length
    starts = n_obs - block_length + 1
    totals: dict[str, int] = {}
    full: dict[str, tuple[int, ...]] = {}
    tails: dict[str, tuple[int, ...]] = {}
    for candidate, values in series_map.items():
        _check_values(values, what=candidate)
        scaled = _exact_scaled_terms(values)
        if scaled is None:
            return None
        terms, _denominator = scaled
        totals[candidate] = sum(terms)
        full[candidate] = _block_sums(terms, starts=starts, length=block_length)
        if tail < block_length:
            tails[candidate] = _block_sums(terms, starts=starts, length=tail)
    counts = dict.fromkeys(series_map, 0)
    drawn = 0
    for start_sequence in _start_sequences(n_obs, block_length, plan):
        drawn += 1
        final = start_sequence[-1]
        for candidate in series_map:
            total_draw = sum((full[candidate][start] for start in start_sequence[:-1]), 0)
            total_draw += tails[candidate][final] if tails else full[candidate][final]
            if total_draw - totals[candidate] >= totals[candidate]:
                counts[candidate] += 1
    return _ExactCounts(counts=counts, degenerate=dict.fromkeys(series_map, 0), drawn=drawn)


def hypothesis_test(
    differential: Series,
    *,
    block_length: int,
    plan: ResamplePlan,
    statistic: Statistic = mean_statistic,
    candidate: str = "differential",
    region: Region,
) -> PValueResult:
    """The [G p.20] hypothesis-test operation: center the differential process, then resample.

    "For hypothesis testing, impose the null by centering the relevant differential-return process
    before resampling." The p-value is the add-one estimator ``(1 + count)/(B + 1)`` (fixture R12),
    so a finite ``B`` can never report ``p = 0``; the observed statistic is computed on the
    **un-centered** series.

    Args:
        differential: the daily differential-return series (candidate net minus the baseline).
        block_length: the moving-block length in rows (PD37's 7/14/30 sensitivity set).
        plan: the seeded or exhaustive resample plan.
        statistic: the resampled statistic (the mean by default).
        candidate: the id that travels in the result.
        region: the read region -- family statistics are discovery-only (PD51).

    Returns:
        The :class:`PValueResult` with its counts, seed, block length and Monte-Carlo error.

    Raises:
        StatisticInputError: an empty series, a block longer than the series, a non-finite value.
    """
    require_discovery_region(region, what="the bootstrap hypothesis test")
    _check(differential, block_length, what="the bootstrap hypothesis test")
    observed = statistic(differential)
    if observed is None:
        raise StatisticInputError("the observed statistic is undefined")
    exact = (
        _exact_mean_counts({candidate: differential}, block_length=block_length, plan=plan)
        if statistic is mean_statistic
        else None
    )
    if exact is None:
        collected, degenerate, drawn = _resample_statistics(
            {candidate: differential},
            block_length=block_length,
            plan=plan,
            statistic=statistic,
            center=True,
        )
        values = collected[candidate]
        count = sum(1 for value in values if value >= observed)
        n_degenerate = degenerate[candidate]
    else:
        count = exact.counts[candidate]
        n_degenerate = exact.degenerate[candidate]
        drawn = exact.drawn
    p_value = Fraction(1 + count, drawn + 1)
    return PValueResult(
        candidate=candidate,
        p_value=p_value,
        count_ge_observed=count,
        repetitions=drawn,
        n_degenerate=n_degenerate,
        seed=plan.seed if isinstance(plan, SeededPlan) else None,
        block_length_days=block_length,
        observed_statistic=observed,
        mc_standard_error=math.sqrt(float(p_value) * (1 - float(p_value)) / drawn),
        mc_note=MC_NOTE,
        operation="hypothesis_test",
        centered=True,
    )


def synchronized_hypothesis_test(
    series_map: SeriesMap,
    *,
    block_length: int,
    plan: ResamplePlan,
    statistic: Statistic = mean_statistic,
    region: Region,
) -> Mapping[str, PValueResult]:
    """The same operation over a family: **one** start sequence per resample for every column.

    This is [G p.20]'s "synchronized calendar blocks … preserving contemporaneous cross-strategy
    dependence": the columns keep their contemporaneous alignment inside every resample, so the
    family's dependence structure enters the resampling instead of being averaged away.

    Raises:
        StatisticInputError: an empty family, columns of different lengths, or an invalid series.
    """
    require_discovery_region(region, what="the synchronized bootstrap hypothesis test")
    if not series_map:
        raise StatisticInputError("the synchronized test needs at least one column")
    lengths = {len(values) for values in series_map.values()}
    if len(lengths) > 1:
        raise StatisticInputError("the family's columns must share one common calendar")
    for candidate, values in series_map.items():
        _check(values, block_length, what=f"the synchronized hypothesis test for {candidate}")
    observed = {candidate: statistic(values) for candidate, values in series_map.items()}
    exact = (
        _exact_mean_counts(dict(series_map), block_length=block_length, plan=plan)
        if statistic is mean_statistic
        else None
    )
    collected: dict[str, list[Number]] = {}
    degenerate: dict[str, int] = {}
    if exact is None:
        collected, degenerate, drawn = _resample_statistics(
            dict(series_map),
            block_length=block_length,
            plan=plan,
            statistic=statistic,
            center=True,
        )
    else:
        degenerate, drawn = exact.degenerate, exact.drawn
    results: dict[str, PValueResult] = {}
    for candidate in series_map:
        observed_value = observed[candidate]
        if observed_value is None:
            raise StatisticInputError(f"{candidate}: the observed statistic is undefined")
        count = (
            exact.counts[candidate]
            if exact is not None
            else sum(1 for value in collected[candidate] if value >= observed_value)
        )
        p_value = Fraction(1 + count, drawn + 1)
        results[candidate] = PValueResult(
            candidate=candidate,
            p_value=p_value,
            count_ge_observed=count,
            repetitions=drawn,
            n_degenerate=degenerate[candidate],
            seed=plan.seed if isinstance(plan, SeededPlan) else None,
            block_length_days=block_length,
            observed_statistic=observed_value,
            mc_standard_error=math.sqrt(float(p_value) * (1 - float(p_value)) / drawn),
            mc_note=MC_NOTE,
            operation="hypothesis_test",
            centered=True,
        )
    return results


def confidence_interval(
    observed_process: Series,
    *,
    block_length: int,
    plan: ResamplePlan,
    level: Fraction = Fraction(95, 100),
    statistic: Statistic = mean_statistic,
    candidate: str = "observed",
    region: Region,
) -> IntervalResult:
    """The [G p.20] interval operation: resample the **observed** process, percentile method.

    "for a confidence interval, bootstrap the observed process with the chosen interval method" --
    no centering, so this is a different function from :func:`hypothesis_test`, not a flag. The
    percentile indexes follow the ratified rule ``floor(q x n_valid)``, 0-based on the ascending
    list of the valid resampled statistics (R13; BCa is not used).

    Raises:
        StatisticInputError: an empty series, an invalid block, or a level outside ``(0, 1)``.
    """
    require_discovery_region(region, what="the bootstrap confidence interval")
    _check(observed_process, block_length, what="the bootstrap confidence interval")
    if not 0 < level < 1:
        raise StatisticInputError(f"a confidence level lies strictly between 0 and 1, got {level}")
    q_low = (1 - level) / 2
    q_high = 1 - q_low
    observed = statistic(observed_process)
    if observed is None:
        raise StatisticInputError("the observed statistic is undefined")
    collected, degenerate, drawn = _resample_statistics(
        {candidate: observed_process},
        block_length=block_length,
        plan=plan,
        statistic=statistic,
        center=False,
    )
    valid = sorted(collected[candidate])
    if not valid:
        raise StatisticInputError("every resample statistic was undefined: no interval exists")
    lower_index = percentile_index(q_low, len(valid))
    upper_index = percentile_index(q_high, len(valid))
    return IntervalResult(
        candidate=candidate,
        lower=valid[lower_index],
        upper=valid[upper_index],
        lower_index=lower_index,
        upper_index=upper_index,
        level=level,
        q_low=q_low,
        q_high=q_high,
        n_valid=len(valid),
        n_degenerate=degenerate[candidate],
        repetitions=drawn,
        seed=plan.seed if isinstance(plan, SeededPlan) else None,
        block_length_days=block_length,
        observed_statistic=observed,
        method="percentile",
        operation="confidence_interval",
    )


@dataclass(frozen=True, slots=True)
class BlockChoice:
    """The block length a holding horizon selects, with the record of how it was derived."""

    horizon_days: int
    block_length_days: int
    from_declared_grid: bool
    capped: bool
    note: str


def block_length_for_holding_horizon(horizon_days: int, *, parameters: C4Parameters) -> BlockChoice:
    """PD37's block length for a holding horizon, with the controller's > 30-day cap recorded.

    "block lengths 7/14/30 days, and the nearest length above the candidate's holding horizon when
    it exceeds 30 days" (PD37; [G p.20] "Longer-lived signals may need longer blocks"). The grid
    above 30 days is **unnamed** ([G] and the spec give none; the fixture records it as ambiguity
    A1), so the controller's decision is implemented: the grid is capped at the largest declared
    block and the cap is recorded explicitly whenever it is invoked. The certification's horizons
    (1- and 5-day, PD46) never invoke it.

    Raises:
        StatisticInputError: a horizon below one day.
    """
    if horizon_days < 1:
        raise StatisticInputError("a holding horizon is at least one day")
    declared = tuple(sorted(parameters.block_lengths_days))
    largest = declared[-1]
    if horizon_days > largest:
        return BlockChoice(
            horizon_days=horizon_days,
            block_length_days=largest,
            from_declared_grid=True,
            capped=True,
            note=(
                f"holding horizon {horizon_days} days exceeds the largest declared block "
                f"({largest} days): the grid is capped at {largest} days and the cap is recorded "
                "explicitly (fixture ambiguity A1; controller decision 2026-10-11). [G p.20] "
                "'Longer-lived signals may need longer blocks' is a stated limitation, not a "
                "licence to invent a length"
            ),
        )
    chosen = next(length for length in declared if length >= horizon_days)
    return BlockChoice(
        horizon_days=horizon_days,
        block_length_days=chosen,
        from_declared_grid=True,
        capped=False,
        note=f"the nearest declared block length above a {horizon_days}-day holding horizon",
    )


def default_block_spec(
    *,
    parameters: C4Parameters,
    horizon_days: int,
    seed: int,
    finalist: bool,
) -> BlockSpec:
    """The frozen run parameters: 1,000 diagnostic / 10,000 finalist repetitions ([G p.20]).

    Raises:
        StatisticInputError: a horizon below one day.
    """
    choice = block_length_for_holding_horizon(horizon_days, parameters=parameters)
    return BlockSpec(
        block_length_days=choice.block_length_days,
        repetitions=(
            parameters.finalist_repetitions if finalist else parameters.diagnostic_repetitions
        ),
        seed=seed,
    )


def zero_variance_columns(series_map: SeriesMap) -> tuple[str, ...]:
    """The columns with zero variance (a bootstrap statistic of them is not a statistic).

    Exposed so a caller can refuse a family before drawing: a constant differential series has no
    null distribution to resample, and reporting a p-value for it would be a number from nowhere.
    """
    return tuple(candidate for candidate, values in series_map.items() if has_zero_variance(values))
