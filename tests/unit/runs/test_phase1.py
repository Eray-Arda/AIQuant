"""Phase 1: parameters from the frozen spec, date validation, determinism, structure."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from aiquant.equity.calibration import (
    CalibrationSpec,
    CalibrationSpecNotFrozenError,
    parse_calibration_spec,
)
from aiquant.factors.discontinuity import DiscontinuityReadings
from aiquant.runs.errors import RunnerError
from aiquant.runs.phase1 import PHASE1_STAGES, Phase1Parameters, run_phase1
from aiquant.runs.report import build_report, canonical_json, detail_rows, sha256_bytes
from aiquant.runs.results import FACTOR_LOWVOL, FACTOR_MOMENTUM, Phase1Result
from aiquant.runs.synthetic import FixtureInputs
from aiquant.runs.world import RunnerWorld

SPEC_TEXT = (Path(__file__).resolve().parents[3] / "specs" / "calibration_spec.yaml").read_text(
    encoding="utf-8"
)


def _changed(old: str, new: str) -> CalibrationSpec:
    assert old in SPEC_TEXT
    return parse_calibration_spec(SPEC_TEXT.replace(old, new, 1))


def test_parameters_come_from_the_frozen_spec(spec: CalibrationSpec) -> None:
    params = Phase1Parameters.from_spec(spec)
    assert params.max_gap_sessions == 5  # D37, read from the spec, not a code default
    assert (
        params.spec_sha256
        == spec.sha256
        == "edd299110667d446383824bbe3f6aa76f94522e9d549cc14f583ccfbab43cfba"
    )
    assert params.spec_status == "FROZEN_v2"
    assert params.checked["history.lowvol_max_gap_sessions"] == "5"
    assert params.checked["ranking_and_legs.min_total_names"] == "100"
    assert params.checked["screen.price_minimum_usd"] == "5"
    assert list(params.checked) == sorted(params.checked)


def test_the_d79_readings_come_from_the_frozen_spec(spec: CalibrationSpec) -> None:
    """D79/D81: the frozen readings are read from the spec and recorded in ``checked``."""
    params = Phase1Parameters.from_spec(spec)
    assert params.discontinuity == DiscontinuityReadings()
    assert params.discontinuity.momentum_window is not None
    assert params.checked["history.price_discontinuity.ratio"] == "10"
    assert params.checked["history.price_discontinuity.momentum_window"] == "B"
    assert params.checked["history.price_discontinuity.pairs"] == "U"
    assert params.checked["history.price_discontinuity.pair_window_membership"] == "both"
    assert params.checked["history.price_discontinuity.holding_window"] == (
        "later_session_after_d_both_closes_inside_holding_month"
    )
    assert params.checked["history.price_discontinuity.report_lists_flagged_cases"] == "True"


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            '    momentum_window:\n      value: "B"',
            '    momentum_window:\n      value: "A"',
            "momentum_window",
        ),
        ('    ratio:\n      value: "10"', '    ratio:\n      value: "12"', "ratio"),
        ('    pairs:\n      value: "U"', '    pairs:\n      value: "Ad"', "pairs"),
        (
            "    report_lists_flagged_cases:\n      value: true",
            "    report_lists_flagged_cases:\n      value: false",
            "report_lists_flagged_cases",
        ),
    ],
)
def test_a_spec_with_another_d79_reading_is_refused(old: str, new: str, message: str) -> None:
    """D81: the readings are frozen; a spec that disagrees with the code is refused."""
    with pytest.raises(RunnerError, match=message):
        Phase1Parameters.from_spec(_changed(old, new))


def test_a_spec_that_is_not_frozen_is_refused() -> None:
    draft = _changed('value: "FROZEN_v2"', 'value: "DRAFT"')
    with pytest.raises(CalibrationSpecNotFrozenError):
        Phase1Parameters.from_spec(draft)


def test_the_max_gap_is_read_from_the_spec() -> None:
    other = _changed(
        "  lowvol_max_gap_sessions:\n    value: 5", "  lowvol_max_gap_sessions:\n    value: 7"
    )
    assert Phase1Parameters.from_spec(other).max_gap_sessions == 7
    bad = _changed(
        "  lowvol_max_gap_sessions:\n    value: 5", '  lowvol_max_gap_sessions:\n    value: "five"'
    )
    with pytest.raises(RunnerError, match="must be an int"):
        Phase1Parameters.from_spec(bad)
    negative = _changed(
        "  lowvol_max_gap_sessions:\n    value: 5", "  lowvol_max_gap_sessions:\n    value: -1"
    )
    with pytest.raises(RunnerError, match="must be an int"):
        Phase1Parameters.from_spec(negative)


def test_a_spec_value_that_disagrees_with_the_code_constant_is_refused() -> None:
    other = _changed("  min_total_names:\n    value: 100", "  min_total_names:\n    value: 120")
    with pytest.raises(RunnerError, match="min_total_names"):
        Phase1Parameters.from_spec(other)


@pytest.mark.parametrize(
    ("dates", "message"),
    [
        ([], "at least one"),
        ([date(2024, 2, 29), date(2024, 1, 31)], "ascending"),
        ([date(2024, 1, 31), date(2024, 1, 31)], "ascending"),
        ([date(2022, 12, 30)], "outside the data window"),
        ([date(2024, 6, 28)], "outside the data window"),
        ([date(2024, 1, 30)], "not the last NYSE session"),
    ],
)
def test_bad_decision_dates_are_refused(
    world: RunnerWorld, params: Phase1Parameters, dates: list[date], message: str
) -> None:
    with pytest.raises(RunnerError, match=message):
        run_phase1(world, dates, params)


def test_two_runs_give_identical_hashes(
    world: RunnerWorld,
    inputs: FixtureInputs,
    params: Phase1Parameters,
    run_result: Phase1Result,
) -> None:
    lines: list[str] = []
    again = run_phase1(world, inputs.decision_dates, params, progress=lines.append)
    header = {"run_kind": "synthetic"}
    first = build_report(run_result, header)
    second = build_report(again, header)
    assert first == second
    assert sha256_bytes(canonical_json(first).encode()) == sha256_bytes(
        canonical_json(second).encode()
    )
    assert detail_rows(run_result) == detail_rows(again)
    # one progress line per stage group, no secrets, no clock in the published content
    assert lines
    assert all(isinstance(line, str) for line in lines)
    assert "time" not in canonical_json(first).lower().replace("timestamp", "")


def test_stages_are_counts_only_and_ordered(run_result: Phase1Result) -> None:
    assert (
        run_result.stages
        == PHASE1_STAGES
        == (
            "universe",
            "gate",
            "histories",
            "formations",
            "counts_and_distributions",
            "holding_month_counts",
            "open_case_precounts",
        )
    )


def test_every_month_is_gated_and_exact(run_result: Phase1Result) -> None:
    for month in run_result.months:
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
            fm = month.factor_month(factor)
            rebalance = fm.formation.rebalance
            assert rebalance.wp8_screens_applied is True
            assert rebalance.calibration_spec_sha256 == run_result.spec_sha256
            assert rebalance.universe_count == month.universe.universe_count
            assert fm.eligible_count == len(fm.ranked_names)
            assert fm.distribution.count == fm.eligible_count
            assert fm.no_valid_formation_close == ()  # U-R12: 0 by construction here
            if fm.rebalance_available:
                assert fm.flat_period is None
            else:
                assert fm.flat_period is not None
    assert month.factor_month(FACTOR_MOMENTUM) is month.momentum
    with pytest.raises(KeyError):
        month.factor_month("value")


def test_flat_months_carry_the_precounts(run_result: Phase1Result) -> None:
    by_date = {m.decision_date.isoformat(): m for m in run_result.months}
    flat = by_date["2024-02-29"].momentum.flat_period  # momentum unavailable at D2
    assert flat is not None
    assert flat.status == "counted"
    assert flat.execution_session == date(2024, 3, 1)
    # D1 momentum was available: its 40 leg names are held entering the flat month
    assert len(flat.held_names) == 40
    assert flat.unfilled_override_retries == 0
    # the next available momentum decision is D3 (03-28), executing on 04-01
    assert flat.next_available_decision == date(2024, 3, 28)
    assert flat.period_end_session == date(2024, 4, 1)
    low = by_date["2024-03-28"].lowvol.flat_period  # low-vol unavailable at D3
    assert low is not None
    assert len(low.held_names) == 40


_HASH_SCRIPT = """
import sys
from pathlib import Path
from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.report import build_report, canonical_json, sha256_bytes
from aiquant.runs.synthetic import load_fixture_inputs, synthetic_world

root = Path(sys.argv[1])
spec = load_frozen_calibration_spec(root / "specs" / "calibration_spec.yaml")
inputs = load_fixture_inputs(root / "tests" / "fixtures" / "hand" / "runner")
result = run_phase1(
    synthetic_world(inputs), inputs.decision_dates, Phase1Parameters.from_spec(spec)
)
report = build_report(result, {"run_kind": "synthetic"})
sys.stdout.write(sha256_bytes(canonical_json(report).encode()))
"""


def test_the_report_hash_does_not_depend_on_the_python_hash_seed() -> None:
    """Two processes with different string-hash seeds publish byte-identical content."""
    root = Path(__file__).resolve().parents[3]
    hashes = []
    for seed in ("1", "12345"):
        completed = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
            [sys.executable, "-c", _HASH_SCRIPT, str(root)],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
            cwd=root,
        )
        hashes.append(completed.stdout.strip())
    assert len(hashes[0]) == 64
    assert hashes[0] == hashes[1]
