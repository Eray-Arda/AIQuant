"""C4 unit: PSR/DSR — the formula contract, the refusal table, the diagnostic and PD36's counts.

The fixture module (``tests/integration/test_c4_fixtures.py``) checks the fixture's own values; this
module checks the properties the fixture cannot state: the formula strings are the code's contract,
the declared-benchmark variant is the only single-trial route, the refusal table is total over the
closed reason list, the ``> 0.95`` gate is a diagnostic and never a posterior, the sensitivity is
live (its mutation is detected), and the headline count is the registry's unique-evaluation count.
"""

from __future__ import annotations

import inspect
import math
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.holdout.seal import Region
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import AttemptRecord, record_attempt, record_campaign
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.stats import (
    CLOSED_REFUSAL_REASONS,
    DSR_DIAGNOSTIC_GATE,
    DSR_DIAGNOSTIC_STATEMENT,
    GAMMA_DEFAULT,
    DsrReport,
    DsrSensitivity,
    Refused,
    StatisticInputError,
    StatisticRefusalReason,
    TrialCountReport,
    count_sensitivity,
    denominator_radicand,
    dsr,
    dsr_reference_s0,
    dsr_sensitivity,
    load_c4_parameters,
    psr,
    psr_declared_benchmark,
    psr_from_returns,
    trial_count_report,
)

DISCOVERY = Region.DISCOVERY
CLOCK = datetime(2026, 10, 11, 9, 0, 46, tzinfo=UTC)
COMMIT = "c" * 40


def test_the_p23_formula_strings_are_the_code_contract() -> None:
    """Each line of the [G p.23] box names the function that implements it."""
    contract = {
        "PSR(s0)": psr,
        "s0 = sd(trial Sharpes)": dsr_reference_s0,
        "DSR uses a selection-adjusted reference": dsr,
    }
    for line, function in contract.items():
        source = inspect.getsource(inspect.getmodule(function))
        assert line.split()[0] in source, line
    assert "gamma = 0.5772156649" in inspect.getsource(inspect.getmodule(dsr_reference_s0))
    assert "N > 1" in inspect.getsource(inspect.getmodule(dsr_reference_s0))
    assert Fraction(5772156649, 10**10) == GAMMA_DEFAULT
    # the radicand is the literal expression, exactly, on the fixture's own numbers
    assert denominator_radicand(Fraction(1, 10), Fraction(0), Fraction(3)) == Fraction(201, 200)
    assert denominator_radicand(Fraction(3, 20), Fraction(-1, 2), Fraction(9, 2)) == Fraction(
        17515, 16000
    )


def test_the_declared_benchmark_variant_needs_no_trial_family() -> None:
    """One fixed trial takes the declared benchmark; the extreme-value route refuses N = 1."""
    one_trial = dsr(
        Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), 1, region=DISCOVERY
    )
    assert isinstance(one_trial, Refused)
    assert one_trial.reason is StatisticRefusalReason.DSR_REQUIRES_N_GT_1
    benchmark = psr_declared_benchmark(
        Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 20), region=DISCOVERY
    )
    assert not isinstance(benchmark, Refused)
    assert benchmark.s0 == Fraction(1, 20)
    # the declared variant is exactly the PSR at the declared benchmark Sharpe
    direct = psr(Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 20), region=DISCOVERY)
    assert benchmark.value == direct.value
    # and it is not the extreme-value reference (which would need a family)
    assert (
        benchmark.value
        != psr(
            Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), region=DISCOVERY
        ).value
    )


def test_the_refusal_table_is_total_over_the_closed_list() -> None:
    """Every closed reason has a triggering input; T = 4 is the first defined row."""
    cases = {
        StatisticRefusalReason.TOO_FEW_OBSERVATIONS: psr(
            Fraction(1, 10), 3, Fraction(0), Fraction(3), Fraction(0), region=DISCOVERY
        ),
        StatisticRefusalReason.UNSTABLE_MOMENTS: psr(
            Fraction(1, 2), 252, Fraction(0), Fraction(1, 2), Fraction(0), region=DISCOVERY
        ),
        StatisticRefusalReason.INVALID_DENOMINATOR: psr(
            Fraction(1, 2), 252, Fraction(4), Fraction(3), Fraction(0), region=DISCOVERY
        ),
        StatisticRefusalReason.DSR_REQUIRES_N_GT_1: dsr_reference_s0(
            Fraction(1, 5), 1, region=DISCOVERY
        ),
        StatisticRefusalReason.ZERO_VARIANCE: dsr_reference_s0(Fraction(0), 100, region=DISCOVERY),
        StatisticRefusalReason.MISSING_INPUT: psr_from_returns(
            None, s0=Fraction(0), region=DISCOVERY
        ),
    }
    for reason, result in cases.items():
        assert isinstance(result, Refused), reason
        assert result.reason is reason
        assert reason.value in {item.value for item in CLOSED_REFUSAL_REASONS}
    assert set(CLOSED_REFUSAL_REASONS) == set(StatisticRefusalReason)
    # the boundary: T = 4 is defined, T = 3 is not
    assert not isinstance(
        psr(Fraction(1, 10), 4, Fraction(0), Fraction(3), Fraction(0), region=DISCOVERY), Refused
    )
    # a zero denominator refuses as invalid_denominator, not as a division by zero
    zero = psr(Fraction(1), 252, Fraction(3, 2), Fraction(3), Fraction(0), region=DISCOVERY)
    assert isinstance(zero, Refused)
    assert zero.reason is StatisticRefusalReason.INVALID_DENOMINATOR


def test_the_reference_refuses_a_quantile_the_frozen_precision_cannot_express() -> None:
    """A huge N whose ``1 - 1/N`` rounds to 1.0 returns Refused, never an uncaught StatisticsError.

    [G p.23]'s reference is evaluated in double precision; beyond ``N ~ 1e16`` the quantile's
    probability is not strictly below 1 and the term is undefined. The refusal carries the closed
    list's undefined-case reason, and the last representable count below the boundary still
    evaluates - so the gate is the arithmetic, not an arbitrary cap.
    """
    last_defined = dsr_reference_s0(Fraction(1, 5), 6 * 10**15, region=DISCOVERY)
    assert not isinstance(last_defined, Refused)
    for count in (10**16, 10**17, 10**30):
        result = dsr_reference_s0(Fraction(1, 5), count, region=DISCOVERY)
        assert isinstance(result, Refused), count
        assert result.reason is StatisticRefusalReason.INVALID_DENOMINATOR
        assert str(count) in result.detail
    # the whole DSR refuses the same way rather than raising out of its reference
    assert isinstance(
        dsr(
            Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), 10**16, region=DISCOVERY
        ),
        Refused,
    )


def test_the_refusal_order_is_the_documented_order() -> None:
    """``T < 4`` precedes ``g4 < 1``, which precedes the denominator check (the fixture's order)."""
    both = psr(Fraction(1, 2), 3, Fraction(0), Fraction(1, 2), Fraction(0), region=DISCOVERY)
    assert isinstance(both, Refused)
    assert both.reason is StatisticRefusalReason.TOO_FEW_OBSERVATIONS
    impossible_and_bad_denominator = psr(
        Fraction(1, 2), 252, Fraction(4), Fraction(1, 2), Fraction(0), region=DISCOVERY
    )
    assert isinstance(impossible_and_bad_denominator, Refused)
    assert impossible_and_bad_denominator.reason is StatisticRefusalReason.UNSTABLE_MOMENTS


def test_impossible_arguments_raise_and_are_never_results() -> None:
    """A negative dispersion or gamma is a programming error, not a statistical refusal."""
    with pytest.raises(StatisticInputError):
        dsr_reference_s0(Fraction(-1, 5), 100, region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        dsr_reference_s0(Fraction(1, 5), 100, gamma=Fraction(3, 2), region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        trial_count_report(
            _Counts(attempts=1, unique=1, analyzable=1),
            family_count=0,
            series=None,
            thresholds=(Fraction(99, 100),),
            region=DISCOVERY,
        )


class _Counts:
    """A stand-in for C1's ``registry.Counts`` (the same three published counts)."""

    def __init__(self, *, attempts: int, unique: int, analyzable: int) -> None:
        self.attempts = attempts
        self.unique_evaluated_specifications = unique
        self.statistically_analyzable_trials = analyzable


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "c4.sqlite3", clock=lambda: CLOCK)


def _attempt(
    attempt_id: str, *, trial_id: str, canonical_hash: str, outcome: str, return_vector: bool
) -> AttemptRecord:
    return AttemptRecord(
        attempt_id=attempt_id,
        hypothesis_id="HYP-C4",
        campaign_id="CAMP-C4",
        outcome=outcome,
        trial_id=trial_id,
        canonical_hash=canonical_hash,
        return_vector=return_vector,
    )


def test_the_headline_count_is_the_registry_unique_evaluation_count(tmp_path: Path) -> None:
    """The headline N is C1's unique-evaluation count; every clustering-curve point is reported."""
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-C4", code_commit=COMMIT)
        for index, (hash_suffix, outcome) in enumerate(
            (("a", "completed"), ("a", "duplicate"), ("b", "completed"), ("c", "rejected"))
        ):
            record_attempt(
                registry,
                _attempt(
                    f"ATT-{index}",
                    trial_id=f"TR-{index}",
                    canonical_hash=hash_suffix * 64,
                    outcome=outcome,
                    return_vector=outcome == "completed",
                ),
                state_sequence=(
                    ("proposed", "queued", "running", "completed")
                    if outcome == "completed"
                    else ("proposed", "duplicate")
                    if outcome == "duplicate"
                    else ("proposed", "queued", "running", "completed", "rejected")
                ),
                code_commit=COMMIT,
            )
        published = registry_counts(registry, "CAMP-C4")
    finally:
        registry.close()
    assert published.attempts == 4
    assert published.unique_evaluated_specifications == 3
    series = {
        f"TR-{index}": tuple(Fraction(step + 1 + index, 1000) for step in range(12))
        for index in range(3)
    }
    parameters = load_c4_parameters()
    report = trial_count_report(
        published,
        family_count=2,
        series=series,
        thresholds=parameters.clustering_thresholds,
        region=DISCOVERY,
    )
    assert isinstance(report, TrialCountReport)
    assert report.headline_n == published.unique_evaluated_specifications == 3
    assert report.attempts == published.attempts
    assert report.statistically_analyzable_trials == published.statistically_analyzable_trials
    curve_thresholds = [point.threshold for point in report.cluster_curve]
    assert curve_thresholds == list(parameters.clustering_thresholds)
    sensitivity = count_sensitivity(report, sd_trial_sharpes=Fraction(1, 5), region=DISCOVERY)
    assert isinstance(sensitivity, DsrSensitivity)
    assert sensitivity.headline_n == published.unique_evaluated_specifications
    counts_in_grid = {row.trial_count for row in sensitivity.rows}
    assert counts_in_grid >= {published.unique_evaluated_specifications, report.family_count}
    assert counts_in_grid >= {point.clusters for point in report.cluster_curve}
    # every row's origin is recorded, and the raw unique count is the headline
    origins = {row.origin.value for row in sensitivity.rows}
    assert "raw_unique_evaluated_specifications" in origins
    # this family's three series are perfectly correlated: every curve point is one cluster, so
    # the N = 1 rows refuse ([G p.23] N > 1) and stay in the report with their reason
    refused = [row for row in sensitivity.rows if row.s0 is None]
    assert refused, sensitivity.rows
    for row in refused:
        assert row.reason is StatisticRefusalReason.DSR_REQUIRES_N_GT_1
        with pytest.raises(StatisticInputError):
            sensitivity.s0_for(row.trial_count)


def test_the_report_has_no_field_that_names_a_selected_effective_count() -> None:
    """[G p.23] "Do not select the smallest cluster count": there is no field to select with."""
    report = trial_count_report(
        _Counts(attempts=9, unique=7, analyzable=6),
        family_count=3,
        series={
            f"t{index}": tuple(Fraction(step + index, 100) for step in range(9))
            for index in range(4)
        },
        thresholds=(Fraction(99, 100), Fraction(9, 10)),
        region=DISCOVERY,
    )
    assert isinstance(report, TrialCountReport)
    names = set(dir(report))
    assert not ({"selected_n", "effective_n", "chosen_n", "headline_effective_n"} & names)
    assert report.smallest_cluster_never_selected is True
    assert report.clustering_method == (
        "single_linkage_connected_components_of_the_correlation_graph"
    )
    assert report.smallest_trial_count <= report.headline_n
    counts = [point.clusters for point in report.cluster_curve]
    assert counts[0] >= counts[1], "a lower threshold never splits a cluster further"


def test_the_clustering_curve_uses_the_declared_thresholds_and_columns() -> None:
    """A perfectly correlated pair clusters at every threshold; an independent pair does not."""
    first = tuple(Fraction(step, 10) for step in range(12))
    twin = tuple(value * 3 for value in first)
    independent = tuple(Fraction((step * 7) % 11 - 5, 10) for step in range(12))
    report = trial_count_report(
        _Counts(attempts=3, unique=3, analyzable=3),
        family_count=1,
        series={"a": first, "b": twin, "c": independent},
        thresholds=(Fraction(99, 100), Fraction(1, 2)),
        region=DISCOVERY,
    )
    assert isinstance(report, TrialCountReport)
    strict, loose = report.cluster_curve
    assert strict.threshold == Fraction(99, 100)
    assert strict.clusters == 2, "a and b are one cluster; c is its own"
    assert loose.clusters == 2
    constant = trial_count_report(
        _Counts(attempts=1, unique=1, analyzable=1),
        family_count=1,
        series={"a": first, "b": tuple(Fraction(1) for _ in range(12))},
        thresholds=(Fraction(99, 100),),
        region=DISCOVERY,
    )
    assert report.smallest_trial_count == 1
    assert constant.smallest_trial_count == 1  # the constant column carries no correlation


def test_the_dsr_sensitivity_moves_with_the_trial_count() -> None:
    """The mutation check: a code path with a frozen N could not produce these rows."""
    parameters = load_c4_parameters()
    sd = Fraction(1, 5)
    grid = [2, 10, 100, 1000]
    sensitivity = dsr_sensitivity(sd_trial_sharpes=sd, trial_counts=grid, region=DISCOVERY)
    values = [sensitivity.s0_for(count) for count in grid]
    assert values == sorted(values)
    assert len(set(values)) == len(grid)
    assert values[0] < values[-1]
    # the reference's own definition: s0 is monotone in PhiInv(1 - 1/N) and PhiInv(1 - 1/(N e))
    for count in grid:
        reference = dsr_reference_s0(sd, count, region=DISCOVERY)
        assert reference.s0 == sensitivity.s0_for(count)
    # using the smallest cluster count instead of the headline would *raise* the DSR value: the
    # [G p.23] reason the smallest cluster may never be selected.
    headline = values[-1]
    smallest = values[0]
    assert smallest < headline
    assert Fraction(1, 5) * Fraction(1, 100) < smallest  # a sanity anchor, not a threshold
    assert min(parameters.clustering_thresholds) == Fraction(4, 5)
    enlarged = dsr_sensitivity(sd_trial_sharpes=sd, trial_counts=[*grid, 5], region=DISCOVERY)
    assert enlarged.s0_for(5) > smallest
    assert enlarged.s0_for(5) < sensitivity.s0_for(10)


def test_a_mutated_frozen_count_is_detected_by_the_sensitivity() -> None:
    """A mutant that returned one count's s0 for every row fails the "moves with N" property."""
    sensitivity = dsr_sensitivity(
        sd_trial_sharpes=Fraction(1, 5), trial_counts=[10, 100, 1000], region=DISCOVERY
    )
    frozen = tuple(
        (row.trial_count, sensitivity.s0_for(100)) for row in sensitivity.rows
    )  # the mutation: one count's value for every row
    assert len({value for _, value in frozen}) == 1
    assert len({row.s0 for row in sensitivity.rows}) == 3
    with pytest.raises(StatisticInputError):
        dsr_sensitivity(sd_trial_sharpes=Fraction(1, 5), trial_counts=[], region=DISCOVERY)
    with pytest.raises(StatisticInputError):
        dsr_sensitivity(sd_trial_sharpes=Fraction(1, 5), trial_counts=[1], region=DISCOVERY)


def test_dsr_above_the_gate_is_a_diagnostic_never_a_posterior() -> None:
    """[G p.23]: preserve DSR > 0.95 as a diagnostic, never describe it as a posterior."""
    strong = dsr(
        Fraction(2, 1), 252, Fraction(0), Fraction(3), Fraction(1, 20), 10, region=DISCOVERY
    )
    assert isinstance(strong, DsrReport)
    assert strong.value > float(DSR_DIAGNOSTIC_GATE)
    assert strong.above_diagnostic_gate is True
    assert strong.diagnostic_statement == DSR_DIAGNOSTIC_STATEMENT
    assert "diagnostic" in (strong.diagnostic_statement or "")
    assert "posterior" in (strong.diagnostic_statement or "")
    assert "posterior" not in set(dir(strong))
    weak = dsr(
        Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), 100, region=DISCOVERY
    )
    assert isinstance(weak, DsrReport)
    assert weak.value < 0.95
    assert weak.above_diagnostic_gate is False
    assert weak.diagnostic_statement is None
    assert weak.diagnostic_gate == DSR_DIAGNOSTIC_GATE == Fraction(95, 100)


def test_psr_on_simulated_normal_returns_matches_an_independent_computation() -> None:
    """Simulated normal returns ([G p.23]): the value re-derived independently in this test."""
    generator = _Lcg(seed=20261011)
    returns = tuple(generator.normal() * 0.01 + 0.0004 for _ in range(500))
    result = psr_from_returns(returns, s0=Fraction(0), region=DISCOVERY)
    assert not isinstance(result, Refused)
    count = len(returns)
    centre = sum(returns) / count
    second = sum((value - centre) ** 2 for value in returns) / count
    third = sum((value - centre) ** 3 for value in returns) / count
    fourth = sum((value - centre) ** 4 for value in returns) / count
    deviation = math.sqrt(second)
    sharpe = centre / deviation
    skew = third / deviation**3
    kurtosis = fourth / second**2
    radicand = 1 - skew * sharpe + (kurtosis - 1) * sharpe * sharpe / 4
    z = sharpe * math.sqrt(count - 1) / math.sqrt(radicand)
    expected = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    assert result.value == pytest.approx(expected, abs=1e-12)
    assert count == result.T
    assert result.frequency == "per_period"
    assert result.s0 == 0
    # the same-frequency rule: the moments that enter are the series' own (no annualisation)
    assert round(result.z, 9) == round(z, 9)


class _Lcg:
    """A tiny deterministic generator with an explicit seed (no hidden global state)."""

    def __init__(self, *, seed: int) -> None:
        self._state = seed

    def _next(self) -> float:
        self._state = (1103515245 * self._state + 12345) % (2**31)
        return self._state / float(2**31)

    def normal(self) -> float:
        """A standard normal draw by the Box-Muller transform (deterministic)."""
        left = max(self._next(), 1e-12)
        right = self._next()
        return math.sqrt(-2 * math.log(left)) * math.cos(2 * math.pi * right)


def test_psr_from_returns_refuses_a_non_finite_series() -> None:
    """ES-6: a NaN in a series is not an observation — it refuses as missing_input."""
    result = psr_from_returns(
        (Fraction(1, 100), float("nan"), Fraction(1, 100), Fraction(1, 100)),
        s0=Fraction(0),
        region=DISCOVERY,
    )
    assert isinstance(result, Refused)
    assert result.reason is StatisticRefusalReason.MISSING_INPUT
    missing = psr_from_returns(
        (Fraction(1, 100),) * 10,
        s0=Fraction(0),
        missing_reason="results_unreadable",
        region=DISCOVERY,
    )
    assert isinstance(missing, Refused)
    assert missing.reason is StatisticRefusalReason.MISSING_INPUT
