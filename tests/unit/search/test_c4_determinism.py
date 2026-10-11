"""C4 unit: determinism and the no-NaN invariant.

Two runs on identical inputs must produce identical values — every statistic here is a pure function
of its arguments, and the only randomness (the bootstrap) takes an explicit seed. And **no statistic
returns NaN**: a battery of inputs (including the degenerate and refusing ones) is swept and every
returned number is checked to be finite, with every missing result carrying a reason instead.
"""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.stats import (
    CommonOverlap,
    ExhaustivePlan,
    FamilyMatrix,
    MatrixMember,
    SeededPlan,
    Unavailable,
    blocks_plan,
    campaign_error_bound,
    confidence_interval,
    cpcv_layout,
    cpcv_paths,
    cpcv_splits,
    dsr,
    dsr_reference_s0,
    dsr_sensitivity,
    equal_groups,
    hypothesis_test,
    load_c4_parameters,
    pbo,
    pooled_bound,
    primary_test,
    psr,
    psr_from_returns,
    synchronized_hypothesis_test,
    trial_count_report,
)

DISCOVERY = Region.DISCOVERY
SERIES = (Fraction(3),) * 7 + (Fraction(0),) * 6


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


def _family_matrix() -> FamilyMatrix:
    values = {"aaa": [1, 1, 1, 1, -1, -1, -1, -1], "bbb": [1, 1, -1, -1, 1, 1, -1, -1]}
    return FamilyMatrix(
        blocks=tuple(f"blk_{index}" for index in range(1, 9)),
        members=tuple(
            MatrixMember(trial_id=name, block_values=tuple(Fraction(value) for value in series))
            for name, series in values.items()
        ),
    )


def _splits(parameters):  # type: ignore[no-untyped-def]
    groups = equal_groups(36, groups=6, group_ids=("G1", "G2", "G3", "G4", "G5", "G6"))
    layout = cpcv_layout(parameters=parameters)
    return (
        groups,
        layout,
        cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            region=DISCOVERY,
        ),
    )


def test_two_runs_are_identical(parameters) -> None:  # type: ignore[no-untyped-def]
    """Every statistic is a pure function: a second call returns the identical object."""
    groups, layout, splits = _splits(parameters)
    family = {"aaa": SERIES, "bbb": tuple(Fraction(v) for v in [1, -1] * 6 + [0])}
    runs = [
        {
            "psr": psr(
                Fraction(1, 10),
                252,
                Fraction(0),
                Fraction(3),
                Fraction(0),
                region=DISCOVERY,
            ),
            "psr_returns": psr_from_returns(SERIES, s0=Fraction(0), region=DISCOVERY),
            "dsr": dsr(
                Fraction(1, 10),
                252,
                Fraction(0),
                Fraction(3),
                Fraction(1, 5),
                100,
                region=DISCOVERY,
            ),
            "reference": dsr_reference_s0(Fraction(1, 5), 100, region=DISCOVERY),
            "sensitivity": dsr_sensitivity(
                sd_trial_sharpes=Fraction(1, 5), trial_counts=[10, 100], region=DISCOVERY
            ),
            "counts": trial_count_report(
                _Counts(),
                family_count=2,
                series=family,
                thresholds=(Fraction(9, 10),),
                region=DISCOVERY,
            ),
            "pbo": pbo(
                _family_matrix(),
                plan=blocks_plan(60, parameters=parameters),
                overlap=CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=6),
                region=DISCOVERY,
            ),
            "splits": cpcv_splits(
                groups,
                layout=layout,
                label_horizon_days=1,
                embargo_fraction=Fraction(1, 100),
                embargo_floor_days=1,
                region=DISCOVERY,
            ),
            "paths": cpcv_paths(groups, splits, layout=layout),
            "p_value": hypothesis_test(
                SERIES, block_length=7, plan=SeededPlan(seed=11, repetitions=250), region=DISCOVERY
            ),
            "interval": confidence_interval(
                SERIES, block_length=7, plan=SeededPlan(seed=11, repetitions=250), region=DISCOVERY
            ),
            "primary": primary_test(
                family,
                block_length=7,
                plan=SeededPlan(seed=11, repetitions=250),
                parameters=parameters,
                region=DISCOVERY,
            ),
            "bound": campaign_error_bound(1, 100, parameters=parameters),
            "pooled": pooled_bound(0, 400, parameters=parameters),
        }
        for _ in range(2)
    ]
    assert runs[0] == runs[1]
    assert runs[0]["pbo"] == runs[1]["pbo"]
    assert runs[0]["splits"] == runs[1]["splits"]
    assert runs[0]["p_value"] == runs[1]["p_value"]
    assert runs[0]["interval"] == runs[1]["interval"]
    assert runs[0]["primary"] == runs[1]["primary"]


def test_the_seeded_bootstrap_reproduces_its_p_values_and_intervals() -> None:
    """The seed is logged and it is the only source of randomness ([G p.20])."""
    first = hypothesis_test(
        SERIES, block_length=7, plan=SeededPlan(seed=20261011, repetitions=1000), region=DISCOVERY
    )
    second = hypothesis_test(
        SERIES, block_length=7, plan=SeededPlan(seed=20261011, repetitions=1000), region=DISCOVERY
    )
    third = hypothesis_test(
        SERIES, block_length=7, plan=SeededPlan(seed=20261012, repetitions=1000), region=DISCOVERY
    )
    assert first == second
    assert first.seed == 20261011
    assert third.seed == 20261012
    assert first.plain_frequency_p_value == third.plain_frequency_p_value
    interval = confidence_interval(
        SERIES, block_length=7, plan=SeededPlan(seed=20261011, repetitions=1000), region=DISCOVERY
    )
    again = confidence_interval(
        SERIES, block_length=7, plan=SeededPlan(seed=20261011, repetitions=1000), region=DISCOVERY
    )
    assert interval == again
    assert interval.seed == 20261011


def _numbers(value: object) -> list[float]:
    """Every float reachable inside a result object (dataclass fields, recursively)."""
    found: list[float] = []
    if isinstance(value, (float, Fraction, Decimal)):
        found.append(float(value))
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_numbers(item))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            found.extend(_numbers(item))
    elif hasattr(value, "__dataclass_fields__"):
        for field in value.__dataclass_fields__:
            found.extend(_numbers(getattr(value, field)))
    return found


def test_no_statistic_returns_nan(parameters) -> None:  # type: ignore[no-untyped-def]
    """The sweep: every returned number is finite, and every missing result carries a reason."""
    groups, layout, _splits_tuple = _splits(parameters)
    family = {"aaa": SERIES, "bbb": tuple(Fraction(v) for v in [1, -1] * 6 + [0])}
    results: list[object] = [
        psr(Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(0), region=DISCOVERY),
        psr(Fraction(1, 2), 4, Fraction(-1), Fraction(5), Fraction(1, 3), region=DISCOVERY),
        psr_from_returns(SERIES, s0=Fraction(0), region=DISCOVERY),
        psr_from_returns((Fraction(1, 100),) * 252, s0=Fraction(0), region=DISCOVERY),
        psr_from_returns(None, s0=Fraction(0), region=DISCOVERY),
        psr_from_returns(
            (Fraction(1, 100), float("nan"), Fraction(1, 100), Fraction(1, 100)),
            s0=Fraction(0),
            region=DISCOVERY,
        ),
        dsr(Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), 100, region=DISCOVERY),
        dsr(Fraction(2), 252, Fraction(0), Fraction(3), Fraction(1, 20), 10, region=DISCOVERY),
        dsr_reference_s0(Fraction(1, 5), 100, region=DISCOVERY),
        dsr_reference_s0(Fraction(0), 100, region=DISCOVERY),
        dsr_sensitivity(
            sd_trial_sharpes=Fraction(1, 5), trial_counts=[2, 100, 1000], region=DISCOVERY
        ),
        trial_count_report(
            _Counts(),
            family_count=2,
            series=family,
            thresholds=(Fraction(99, 100), Fraction(4, 5)),
            region=DISCOVERY,
        ),
        pbo(
            _family_matrix(),
            plan=blocks_plan(60, parameters=parameters),
            overlap=CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=6),
            region=DISCOVERY,
        ),
        pbo(
            _family_matrix(),
            plan=blocks_plan(60, parameters=parameters),
            overlap=CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=2),
            region=DISCOVERY,
        ),
        cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            region=DISCOVERY,
        ),
        hypothesis_test(SERIES, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY),
        confidence_interval(SERIES, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY),
        synchronized_hypothesis_test(
            family, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY
        ),
        primary_test(
            family, block_length=7, plan=ExhaustivePlan(), parameters=parameters, region=DISCOVERY
        ),
        campaign_error_bound(0, 100, parameters=parameters),
        campaign_error_bound(2, 100, parameters=parameters),
        pooled_bound(0, 400, parameters=parameters),
        blocks_plan(90, parameters=parameters),
        cpcv_layout(parameters=parameters),
    ]
    checked = 0
    for result in results:
        for number in _numbers(result):
            assert math.isfinite(number), result
            assert not math.isnan(number), result
            checked += 1
    assert checked > 100, checked
    # the refusing inputs return reason-carrying values, never a number that happens to exist
    unavailable = [result for result in results if isinstance(result, Unavailable)]
    assert len(unavailable) == 1
    assert unavailable[0].reason.value
    assert unavailable[0].detail
    for result in (results[4], results[5], results[8]):
        assert not isinstance(result, float)


def test_the_same_call_with_the_same_seed_writes_the_same_counts() -> None:
    """The bootstrap's counts are a function of (series, block length, seed) — nothing else."""
    counts = [
        hypothesis_test(
            SERIES, block_length=7, plan=SeededPlan(seed=7, repetitions=64), region=DISCOVERY
        ).count_ge_observed
        for _ in range(3)
    ]
    assert len(set(counts)) == 1
    assert (
        counts[0]
        == hypothesis_test(
            SERIES, block_length=7, plan=SeededPlan(seed=7, repetitions=64), region=DISCOVERY
        ).count_ge_observed
    )


class _Counts:
    """A stand-in for C1's ``registry.Counts``."""

    attempts = 4
    unique_evaluated_specifications = 3
    statistically_analyzable_trials = 2
