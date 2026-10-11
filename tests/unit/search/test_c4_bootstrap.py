"""C4 unit: the block bootstrap — the two operations, the draw order, the estimator and the cap.

The fixture module reproduces the enumerated tiny cases; this module checks semantics the fixture
states but cannot exercise: ``random.Random(seed)`` replayed independently in the test produces the
same count, the centering is load-bearing, the add-one estimator is what a finite ``B`` needs, the
two distinct entry points really are distinct, a degenerate resample is counted and never a NaN, the
Monte-Carlo standard error and the [G p.20] note travel with every p-value, and the block grid is
capped above 30 days with the cap recorded (the controller's A1 decision).
"""

from __future__ import annotations

import inspect
import math
import random
from fractions import Fraction

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.stats import (
    MC_NOTE,
    BlockSpec,
    ExhaustivePlan,
    IntervalResult,
    PValueResult,
    SeededPlan,
    StatisticInputError,
    block_length_for_holding_horizon,
    confidence_interval,
    default_block_spec,
    hypothesis_test,
    load_c4_parameters,
    resample_indices,
    synchronized_hypothesis_test,
    zero_variance_columns,
)

DISCOVERY = Region.DISCOVERY
SERIES = (Fraction(3),) * 7 + (Fraction(0),) * 6


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


def test_the_seeded_plan_replays_random_dot_random_exactly() -> None:
    """R11: one ``randrange(K)`` per block, resamples in order, blocks in order, K = n - L + 1."""
    series = (
        Fraction(1),
        Fraction(2),
        Fraction(3),
        Fraction(4),
        Fraction(5),
        Fraction(6),
        Fraction(7),
        Fraction(8),
        Fraction(9),
        Fraction(10),
        Fraction(11),
        Fraction(12),
    )
    length, repetitions, seed = 5, 200, 20261011
    result = hypothesis_test(
        series,
        block_length=length,
        plan=SeededPlan(seed=seed, repetitions=repetitions),
        region=DISCOVERY,
    )
    assert isinstance(result, PValueResult)
    assert result.seed == seed
    assert result.repetitions == repetitions
    starts_count = len(series) - length + 1
    blocks_per_resample = math.ceil(len(series) / length)
    generator = random.Random(seed)  # noqa: S311 - replaying the pinned statistical RNG
    centre = sum(series) / len(series)
    observed = sum(series) / len(series)
    count = 0
    for _ in range(repetitions):
        indices: list[int] = []
        by_block = [generator.randrange(starts_count) for _ in range(blocks_per_resample)]
        for start in by_block:
            for offset in range(length):
                if len(indices) == len(series):
                    break
                indices.append(start + offset)
        mean = sum(series[index] - centre for index in indices) / len(indices)
        if mean >= observed:
            count += 1
    assert result.count_ge_observed == count
    assert result.p_value == Fraction(1 + count, repetitions + 1)


def test_the_two_operations_are_distinct_functions() -> None:
    """[G p.20] "Those are different operations": two entry points, two result types."""
    assert hypothesis_test is not confidence_interval
    test_parameters = inspect.signature(hypothesis_test).parameters
    interval_parameters = inspect.signature(confidence_interval).parameters
    assert "level" not in test_parameters
    assert "level" in interval_parameters
    seeded = hypothesis_test(
        SERIES, block_length=7, plan=SeededPlan(seed=7, repetitions=64), region=DISCOVERY
    )
    interval = confidence_interval(
        SERIES, block_length=7, plan=SeededPlan(seed=7, repetitions=64), region=DISCOVERY
    )
    assert isinstance(seeded, PValueResult)
    assert isinstance(interval, IntervalResult)
    assert seeded.operation == "hypothesis_test"
    assert interval.operation == "confidence_interval"
    assert seeded.centered is True
    assert interval.method == "percentile"
    assert not hasattr(interval, "p_value")


def test_the_centering_happens_before_resampling() -> None:
    """The test centers the differential process first; without it the count would differ."""
    result = hypothesis_test(SERIES, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY)
    assert result.count_ge_observed == 0
    assert result.p_value == Fraction(1, 50)
    # the same enumeration without centering: the (0, 0) resample reproduces the observed mean
    generator = (Fraction(3),) * 7 + (Fraction(0),) * 6
    observed = sum(generator) / len(generator)
    uncentred = 0
    for first in range(7):
        for second in range(7):
            indices = [first + offset for offset in range(7)]
            indices += [second + offset for offset in range(6)]
            mean = sum(generator[index] for index in indices) / 13
            uncentred += mean >= observed
    assert uncentred >= 1
    assert Fraction(1 + uncentred, 50) != result.p_value


def test_the_add_one_estimator_is_load_bearing() -> None:
    """A finite ``B`` can never report ``p = 0``; the plain-frequency mutation is recomputable."""
    result = hypothesis_test(SERIES, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY)
    assert result.plain_frequency_p_value == 0
    assert result.p_value == Fraction(1, 50) > 0
    assert result.count_ge_observed == 0
    assert result.n_degenerate == 0
    assert result.repetitions == 49


def test_a_degenerate_resample_is_excluded_and_counted() -> None:
    """An undefined resample statistic is counted, never zeroed and never a NaN."""

    def sometimes_undefined(values: list[Fraction]) -> Fraction | None:
        # undefined whenever the resample reaches the centered series' negative rows: several of
        # the 49 resamples do, and the rest are defined (a synthetic degenerate case)
        return None if min(values) < 0 else sum(values) / len(values)

    result = hypothesis_test(
        SERIES,
        block_length=7,
        plan=ExhaustivePlan(),
        statistic=sometimes_undefined,
        region=DISCOVERY,
    )
    assert result.n_degenerate > 0
    assert result.repetitions == 49
    assert result.count_ge_observed + result.n_degenerate <= 49
    assert not math.isnan(result.mc_standard_error)
    interval = confidence_interval(
        SERIES,
        block_length=7,
        plan=ExhaustivePlan(),
        statistic=sometimes_undefined,
        region=DISCOVERY,
    )
    assert interval.n_valid + interval.n_degenerate == 49
    assert interval.n_valid > 0
    assert interval.lower_index < interval.n_valid
    assert interval.upper_index < interval.n_valid


def test_the_monte_carlo_standard_error_and_the_note_travel_with_every_p_value() -> None:
    """[G p.20]: the MC SE and the 0.001 note are printed with every reported p-value."""
    for plan in (ExhaustivePlan(), SeededPlan(seed=1, repetitions=1000)):
        result = hypothesis_test(SERIES, block_length=7, plan=plan, region=DISCOVERY)
        expected = math.sqrt(
            float(result.p_value) * (1 - float(result.p_value)) / result.repetitions
        )
        assert result.mc_standard_error == pytest.approx(expected, abs=1e-15)
        assert result.mc_note == MC_NOTE
        assert "about 0.001" in result.mc_note
        assert "simulation error" in result.mc_note
        assert result.seed == (1 if isinstance(plan, SeededPlan) else None)
        assert result.block_length_days == 7
    family = synchronized_hypothesis_test(
        {"a": SERIES, "b": tuple(value * 2 for value in SERIES)},
        block_length=7,
        plan=ExhaustivePlan(),
        region=DISCOVERY,
    )
    assert set(family) == {"a", "b"}
    assert all(result.mc_note == MC_NOTE for result in family.values())


def test_one_start_sequence_per_resample_for_every_column() -> None:
    """The synchronization: the columns keep their alignment, so a ratio statistic is preserved."""

    def ratio(values: list[Fraction]) -> Fraction | None:
        total = sum(values)
        return None if total == 0 else values[0] / total

    family = synchronized_hypothesis_test(
        {"a": SERIES, "b": tuple(value * 2 for value in SERIES)},
        block_length=7,
        plan=ExhaustivePlan(),
        statistic=ratio,
        region=DISCOVERY,
    )
    assert family["a"].p_value == family["b"].p_value
    assert family["a"].count_ge_observed == family["b"].count_ge_observed
    with pytest.raises(StatisticInputError):
        synchronized_hypothesis_test(
            {"a": SERIES, "b": SERIES[:-1]},
            block_length=7,
            plan=ExhaustivePlan(),
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        synchronized_hypothesis_test({}, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY)


def test_the_block_length_grid_and_the_cap_above_thirty_days(parameters) -> None:  # type: ignore[no-untyped-def]
    """PD37's nearest declared length above the horizon; above 30 days the controller's cap."""
    for horizon, expected in ((1, 7), (2, 7), (7, 7), (8, 14), (14, 14), (15, 30), (30, 30)):
        choice = block_length_for_holding_horizon(horizon, parameters=parameters)
        assert choice.block_length_days == expected
        assert choice.capped is False
        assert choice.from_declared_grid is True
    capped = block_length_for_holding_horizon(31, parameters=parameters)
    assert capped.block_length_days == 30
    assert capped.capped is True
    assert "capped" in capped.note
    assert "never invoke" not in capped.note
    long_horizon = block_length_for_holding_horizon(365, parameters=parameters)
    assert long_horizon.block_length_days == 30
    assert long_horizon.capped is True
    assert str(365) in long_horizon.note
    with pytest.raises(StatisticInputError):
        block_length_for_holding_horizon(0, parameters=parameters)
    # the certification horizons (1- and 5-day) never invoke the cap
    assert parameters.block_lengths_days == (7, 14, 30)
    diagnostic = default_block_spec(parameters=parameters, horizon_days=1, seed=5, finalist=False)
    finalist = default_block_spec(parameters=parameters, horizon_days=5, seed=5, finalist=True)
    assert diagnostic.repetitions == 1000
    assert finalist.repetitions == 10000
    assert finalist.block_length_days == 7
    assert finalist.method == "moving_block"
    assert finalist.plan() == SeededPlan(seed=5, repetitions=10000)
    assert BlockSpec(block_length_days=7, repetitions=1000, seed=1).plan().seed == 1


def test_an_impossible_plan_refuses() -> None:
    """A block longer than the series, an empty series or a zero-repetition plan refuse."""
    with pytest.raises(StatisticInputError):
        hypothesis_test(SERIES, block_length=14, plan=ExhaustivePlan(), region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        hypothesis_test((), block_length=1, plan=ExhaustivePlan(), region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        hypothesis_test(SERIES, block_length=0, plan=ExhaustivePlan(), region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        hypothesis_test(
            SERIES, block_length=1, plan=SeededPlan(seed=1, repetitions=0), region=DISCOVERY
        )
    with pytest.raises(StatisticInputError):
        confidence_interval(
            SERIES, block_length=7, plan=ExhaustivePlan(), level=Fraction(1), region=DISCOVERY
        )
    with pytest.raises(StatisticInputError):
        confidence_interval(
            SERIES, block_length=7, plan=ExhaustivePlan(), level=Fraction(0), region=DISCOVERY
        )


def test_the_remaining_guards_refuse_rather_than_compute() -> None:
    """The defensive paths: an undefined observed statistic, an all-undefined interval."""
    with pytest.raises(StatisticInputError):
        hypothesis_test(
            SERIES,
            block_length=7,
            plan=ExhaustivePlan(),
            statistic=lambda values: None,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        synchronized_hypothesis_test(
            {"a": SERIES},
            block_length=7,
            plan=ExhaustivePlan(),
            statistic=lambda values: None,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        confidence_interval(
            SERIES,
            block_length=7,
            plan=ExhaustivePlan(),
            statistic=lambda values: None,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        confidence_interval(
            SERIES,
            block_length=7,
            plan=ExhaustivePlan(),
            statistic=lambda values: None,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        resample_indices((0, 1), 0, 13)
    with pytest.raises(StatisticInputError):
        hypothesis_test(
            SERIES, block_length=7, plan=SeededPlan(seed=1, repetitions=0), region=DISCOVERY
        )
    with pytest.raises(StatisticInputError):
        hypothesis_test(
            (1.0, float("nan"), *SERIES),
            block_length=7,
            plan=ExhaustivePlan(),
            region=DISCOVERY,
        )
    assert zero_variance_columns({"a": SERIES, "b": (1.0,) * 13}) == ("b",)
    assert zero_variance_columns({"a": SERIES}) == ()
    assert ExhaustivePlan().repetitions(6, 3) == 16
    assert BlockSpec(block_length_days=3, repetitions=4, seed=2).plan().repetitions == 4
