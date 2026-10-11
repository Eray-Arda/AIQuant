"""The D74/U26 and U23 recording path of the phase-2b account runner (a raise is an OUTCOME)."""

from __future__ import annotations

import dataclasses
from datetime import date
from fractions import Fraction
from pathlib import Path

import polars as pl
import pytest

from aiquant.engine.errors import UnsupportedCode, UnsupportedScenarioError
from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.factors.discontinuity import AcceptedSplit
from aiquant.factors.portfolios import PortfolioLabel
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2b import (
    RECORDED_RAISE_CODES,
    STATUS_COMPLETE,
    STATUS_UNAVAILABLE,
    AccountPlan,
    FactorMonthPlan,
    Phase2bParameters,
    affected_assets_for,
    build_scenario,
    load_account_fixture_inputs,
    plan_account,
    run_account,
    synthetic_account_world,
)
from aiquant.runs.results import Phase1Result
from aiquant.runs.world import RunnerWorld

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner_account"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"


@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def parameters(spec: CalibrationSpec) -> Phase2bParameters:
    return Phase2bParameters.from_spec(spec)


@pytest.fixture(scope="module")
def world() -> RunnerWorld:
    return synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR))


@pytest.fixture(scope="module")
def funded_plan(world: RunnerWorld, spec: CalibrationSpec) -> AccountPlan:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    phase1: Phase1Result = run_phase1(
        world, inputs.decision_dates, Phase1Parameters.from_spec(spec)
    )
    return plan_account(phase1, world, "momentum", PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value)


def _u26_plan(funded_plan: AccountPlan) -> AccountPlan:
    """A plan in which a NEW decision executes at the retry open of the D72 flat exit (D74 a).

    ``STL1`` has no usable quote on 2024-05-01 (the flat execution session), so the flat exit of
    the 2024-04-30 decision is blocked and a retry is pending; the decision of 2024-05-01 executes
    at the 2024-05-02 open, which is that retry open.
    """
    funded = PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
    sessions = tuple(
        day for day in funded_plan.sessions if date(2024, 4, 29) <= day <= date(2024, 5, 3)
    )
    assert sessions, "the fixture window must contain the flat period"
    weights = next(month.weights for month in funded_plan.months if month.available)
    return AccountPlan(
        factor=funded_plan.factor,
        label=funded_plan.label,
        sessions=sessions,
        assets=funded_plan.assets,
        months=(
            FactorMonthPlan(
                decision_date=sessions[0],
                execution_session=sessions[1],
                segment_tag=funded,
                available=True,
                eligible_count=102,
                leg_size=20,
                reason_code=None,
                details=(),
                weights=weights,
                winner_weight=Fraction(1, 40),
                loser_weight=Fraction(-1, 40),
            ),
            FactorMonthPlan(
                decision_date=sessions[1],
                execution_session=sessions[2],
                segment_tag="FLAT_UNAVAILABLE",
                available=False,
                eligible_count=98,
                leg_size=19,
                reason_code="unknown",
                details=("BELOW_MIN_TOTAL_NAMES",),
                weights={},
                winner_weight=None,
                loser_weight=None,
            ),
            FactorMonthPlan(
                decision_date=sessions[2],
                execution_session=sessions[3],
                segment_tag=funded,
                available=True,
                eligible_count=100,
                leg_size=20,
                reason_code=None,
                details=(),
                weights=weights,
                winner_weight=Fraction(1, 40),
                loser_weight=Fraction(-1, 40),
            ),
        ),
    )


def test_u26_new_decision_at_a_pending_retry_is_recorded(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    plan = _u26_plan(funded_plan)
    assert plan.months[2].execution_session.isoformat() == "2024-05-02"
    run = run_account(
        plan,
        world,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.status == STATUS_UNAVAILABLE
    assert run.result is None
    assert len(run.raises) == 1
    recorded = run.raises[0]
    assert recorded.code == UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY.value
    assert recorded.code in RECORDED_RAISE_CODES
    assert recorded.session == "2024-05-02"
    assert recorded.decision_date == "2024-05-01"
    assert recorded.factor == "momentum"
    assert recorded.label == "FUNDED_RESEARCH_PORTFOLIO"
    assert recorded.multiplier == 1
    assert recorded.recovery_fraction == Fraction(1)
    assert recorded.affected_assets == ("STL1",)
    assert "U26" in recorded.message
    assert "retry" in recorded.message


def test_the_same_plan_records_the_raise_on_every_scenario_and_variant(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    plan = _u26_plan(funded_plan)
    recorded = []
    for multiplier in parameters.cost_scenario_multipliers:
        for fraction in parameters.recovery_fractions:
            run = run_account(
                plan,
                world,
                parameters,
                multiplier=multiplier,
                recovery_fraction=fraction,
                precision="exact",
            )
            assert run.status == STATUS_UNAVAILABLE
            assert run.raises[0].code == UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY.value
            recorded.append((multiplier, fraction))
    assert recorded == [(m, f) for m in (1, 2, 3) for f in parameters.recovery_fractions]


def test_u23_corporate_action_in_a_flat_segment_is_recorded(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """A dividend inside the flat window raises U23 and is RECORDED, never resolved (D77)."""
    bars = world.bars.with_columns(
        pl.when((pl.col("security_id") == "DV1") & (pl.col("Date") == date(2024, 5, 2)))
        .then(pl.lit(0.25))
        .otherwise(pl.col("Dividend"))
        .alias("Dividend")
    )
    modified = dataclasses.replace(world, bars=bars)
    run = run_account(
        funded_plan,
        modified,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.status == STATUS_UNAVAILABLE
    assert run.result is None
    recorded = run.raises[0]
    assert recorded.code == UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT.value
    assert recorded.affected_assets == ("DV1",)
    assert recorded.session is None
    assert recorded.decision_date is None


def test_a_non_recorded_rejection_propagates(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """C05 P8: a dividend and a split on the same day is U5, which must NOT be swallowed."""
    events = dict(world.accepted_split_events)
    events["DV1"] = (
        AcceptedSplit(effective_date=date(2024, 3, 14), factor=2, uncertain_from_date=None),
    )
    modified = dataclasses.replace(world, accepted_split_events=events)
    with pytest.raises(UnsupportedScenarioError) as caught:
        run_account(
            funded_plan,
            modified,
            parameters,
            multiplier=1,
            recovery_fraction=Fraction(1),
            precision="exact",
        )
    assert caught.value.code == UnsupportedCode.U5_SPLIT_AND_DIVIDEND_SAME_DAY.value
    assert caught.value.code not in RECORDED_RAISE_CODES


def test_a_clean_run_records_nothing(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    run = run_account(
        funded_plan,
        world,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.status == STATUS_COMPLETE
    assert run.raises == ()
    assert run.result is not None


def test_affected_assets_of_a_u26_raise_are_the_blocked_names(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    plan = _u26_plan(funded_plan)
    scenario = build_scenario(plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1))
    error = UnsupportedScenarioError(
        UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY, "test", "2024-05-02"
    )
    assert affected_assets_for(plan, error, scenario) == ("STL1",)
    absent = UnsupportedScenarioError(
        UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY, "test", "1999-01-01"
    )
    assert affected_assets_for(plan, absent, scenario) == ()


def test_affected_assets_of_a_u23_raise_are_the_action_names(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    bars = world.bars.with_columns(
        pl.when((pl.col("security_id") == "L01") & (pl.col("Date") == date(2024, 5, 10)))
        .then(pl.lit(1.5))
        .otherwise(pl.col("Dividend"))
        .alias("Dividend")
    )
    modified = dataclasses.replace(world, bars=bars)
    scenario = build_scenario(
        funded_plan,
        modified,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        validate=False,
    )
    error = UnsupportedScenarioError(
        UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT, "test", "inputs"
    )
    assert affected_assets_for(funded_plan, error, scenario) == ("L01",)
