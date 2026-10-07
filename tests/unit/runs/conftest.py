"""Shared fixtures of the runner unit tests (the hand fixture world, the frozen spec, one run)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.results import Phase1Result
from aiquant.runs.synthetic import FixtureInputs, load_fixture_inputs, synthetic_world
from aiquant.runs.world import RunnerWorld

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"


@pytest.fixture(scope="session")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="session")
def params(spec: CalibrationSpec) -> Phase1Parameters:
    return Phase1Parameters.from_spec(spec)


@pytest.fixture(scope="session")
def inputs() -> FixtureInputs:
    return load_fixture_inputs(FIXTURE_DIR)


@pytest.fixture(scope="session")
def world(inputs: FixtureInputs) -> RunnerWorld:
    return synthetic_world(inputs)


@pytest.fixture(scope="session")
def run_result(world: RunnerWorld, inputs: FixtureInputs, params: Phase1Parameters) -> Phase1Result:
    return run_phase1(world, inputs.decision_dates, params)
