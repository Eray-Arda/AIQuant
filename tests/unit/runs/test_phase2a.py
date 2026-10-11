"""Unit tests of the phase-2a helpers: exact returns, windows, parameters, invariants, report."""

from __future__ import annotations

import dataclasses
import json
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.equity.calibration import (
    CalibrationSpec,
    CalibrationSpecNotFrozenError,
    load_frozen_calibration_spec,
)
from aiquant.equity.returns import total_return
from aiquant.factors.months import month_label
from aiquant.factors.portfolios import TERMINAL_RECOVERY_FRACTIONS
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.histories import BarRow
from aiquant.runs.holding import HoldingFlagRecord, HoldingMonthEvents, HoldingPairRecord
from aiquant.runs.numbers import fraction_text
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2a import (
    KIND_REGULAR,
    KIND_STALE_MARK,
    MONTH_STATUS_AVAILABLE,
    MONTH_STATUS_BEYOND_DATA,
    MONTH_STATUS_MISSING,
    PERFORMANCE_DETAIL_NAME,
    PERFORMANCE_DETAIL_SCHEMA,
    PHASE2A_STAGES,
    HoldingSeries,
    Phase2aParameters,
    _member_return,
    _weights_for,
    build_performance_report,
    holding_return_decimal,
    leg_mean_decimal,
    no_account_path_keys,
    performance_detail_frame,
    performance_detail_rows,
    recovery_return_decimal,
    render_performance_markdown,
    run_phase2a,
    write_performance_outputs,
)
from aiquant.runs.results import FactorMonth
from aiquant.runs.synthetic import FixtureInputs, load_fixture_inputs, synthetic_world
from aiquant.runs.world import RunnerWorld

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"


@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def parameters(spec: CalibrationSpec) -> Phase2aParameters:
    return Phase2aParameters.from_spec(spec)


@pytest.fixture(scope="module")
def fixture_inputs() -> FixtureInputs:
    return load_fixture_inputs(FIXTURE_DIR)


@pytest.fixture(scope="module")
def world_and_phase1(
    fixture_inputs: FixtureInputs, spec: CalibrationSpec
) -> tuple[RunnerWorld, Any]:
    world = synthetic_world(fixture_inputs)
    phase1 = run_phase1(world, fixture_inputs.decision_dates, Phase1Parameters.from_spec(spec))
    return world, phase1


# --------------------------------------------------------------------------- the exact returns
def test_holding_return_is_the_guide_identity() -> None:
    """``(P_end + D)/P_start - 1`` must equal the engine's own ``total_return`` ([G p.8])."""
    cases = [
        (Fraction(100), Fraction(105), Fraction(0)),
        (Fraction(171), Fraction(17776, 100), Fraction(1, 2)),
        (Fraction(42), Fraction(37), Fraction(0)),
        (Fraction(5), Fraction(5), Fraction(0)),
        (Fraction(2001, 100), Fraction(2001, 100), Fraction(3, 10)),
    ]
    for start, end, dividends in cases:
        computed = holding_return_decimal(
            start_close_usd=start, end_close_usd=end, dividends_usd=dividends
        )
        assert computed == total_return(start, end, dividends)


def test_holding_return_refuses_a_missing_price_or_a_negative_dividend() -> None:
    with pytest.raises(InvariantViolationError, match="strictly positive start price"):
        holding_return_decimal(
            start_close_usd=Fraction(0), end_close_usd=Fraction(1), dividends_usd=Fraction(0)
        )
    with pytest.raises(InvariantViolationError, match="close cannot be negative"):
        holding_return_decimal(
            start_close_usd=Fraction(1), end_close_usd=Fraction(-1), dividends_usd=Fraction(0)
        )
    with pytest.raises(InvariantViolationError, match="cannot be negative"):
        holding_return_decimal(
            start_close_usd=Fraction(1), end_close_usd=Fraction(1), dividends_usd=Fraction(-1, 100)
        )


def test_a_usable_zero_close_is_a_quote_and_returns_the_formula_value() -> None:
    """D65/D104: a usable Close 0.00 is a quote; the period is valued, never raised.

    The account engine's ``total_return`` requires strictly positive prices and refuses this case;
    the academic path follows D65 (a usable 0.00 close is a quote, not a missing value) and applies
    the [G p.8] formula. The divergence is deliberate and stated here.
    """
    assert holding_return_decimal(
        start_close_usd=Fraction(2), end_close_usd=Fraction(0), dividends_usd=Fraction(0)
    ) == Fraction(-1)
    assert holding_return_decimal(
        start_close_usd=Fraction(2), end_close_usd=Fraction(0), dividends_usd=Fraction(1, 2)
    ) == Fraction(-3, 4)
    with pytest.raises(ValueError, match="strictly positive"):
        total_return(Fraction(2), Fraction(0), Fraction(0))


def test_recovery_return_is_the_d55_formula() -> None:
    start, last_valid = Fraction(42), Fraction(37)
    for fraction, expected in (
        (Fraction(1), Fraction(-5, 42)),
        (Fraction(7, 10), Fraction(-23, 60)),
        (Fraction(0), Fraction(-1)),  # a total loss is a value, not a missing one
    ):
        assert (
            recovery_return_decimal(
                start_close_usd=start,
                last_valid_close_usd=last_valid,
                dividends_before_usd=Fraction(0),
                recovery_fraction=fraction,
            )
            == expected
        )
    assert (
        recovery_return_decimal(
            start_close_usd=start,
            last_valid_close_usd=last_valid,
            dividends_before_usd=Fraction(1, 2),
            recovery_fraction=Fraction(1),
        )
        == (last_valid + Fraction(1, 2)) / start - 1
    )


def test_recovery_return_refuses_bad_inputs() -> None:
    with pytest.raises(InvariantViolationError, match=r"in \[0, 1\]"):
        recovery_return_decimal(
            start_close_usd=Fraction(1),
            last_valid_close_usd=Fraction(1),
            dividends_before_usd=Fraction(0),
            recovery_fraction=Fraction(11, 10),
        )
    with pytest.raises(InvariantViolationError, match="strictly positive start price"):
        recovery_return_decimal(
            start_close_usd=Fraction(0),
            last_valid_close_usd=Fraction(1),
            dividends_before_usd=Fraction(0),
            recovery_fraction=Fraction(1),
        )
    with pytest.raises(InvariantViolationError, match="cannot be negative"):
        recovery_return_decimal(
            start_close_usd=Fraction(1),
            last_valid_close_usd=Fraction(-1),
            dividends_before_usd=Fraction(0),
            recovery_fraction=Fraction(1),
        )
    with pytest.raises(InvariantViolationError, match="cannot be negative"):
        recovery_return_decimal(
            start_close_usd=Fraction(1),
            last_valid_close_usd=Fraction(1),
            dividends_before_usd=Fraction(-1, 100),
            recovery_fraction=Fraction(1),
        )


def test_a_usable_zero_last_close_makes_the_three_recovery_cases_coincide() -> None:
    """D65/D104: a usable 0.00 close is a quote, so ``rho x 0`` is 0 for every fraction."""
    values = {
        recovery_return_decimal(
            start_close_usd=Fraction(4),
            last_valid_close_usd=Fraction(0),
            dividends_before_usd=Fraction(1),
            recovery_fraction=fraction,
        )
        for fraction in TERMINAL_RECOVERY_FRACTIONS
    }
    assert values == {Fraction(1, 4) - 1}  # D/P_start - 1, the same value under every scenario


def test_leg_mean_is_exact_and_refuses_an_empty_leg() -> None:
    assert leg_mean_decimal([Fraction(1, 3), Fraction(2, 3)]) == Fraction(1, 2)
    assert leg_mean_decimal([Fraction(-1, 7)]) == Fraction(-1, 7)
    with pytest.raises(InvariantViolationError, match="at least one name"):
        leg_mean_decimal([])


# --------------------------------------------------------------------------- the close series
def _row(
    day: date,
    close: float | None,
    *,
    volume: int = 100,
    dividend: float | None = None,
    status: str = "ok",
    reason: str | None = None,
) -> BarRow:
    return (day, close, volume, dividend, status, reason)


def test_holding_series_keeps_only_usable_closes_and_sums_dividends() -> None:
    series = HoldingSeries.from_rows(
        [
            _row(date(2024, 1, 31), 171.0),
            _row(date(2024, 2, 15), 177.76, dividend=0.5),
            _row(date(2024, 2, 27), 0.0, volume=0, status="missing", reason="no_trade"),
            _row(date(2024, 2, 28), None, status="missing", reason="no_trade"),
            _row(date(2024, 2, 29), 178.0, dividend=0.25),
            _row(date(2024, 3, 4), 179.0),
        ]
    )
    assert series.sessions == (
        date(2024, 1, 31),
        date(2024, 2, 15),
        date(2024, 2, 29),
        date(2024, 3, 4),
    )
    assert series.close_on(date(2024, 2, 15)) == Fraction(17776, 100)
    assert series.close_on(date(2024, 2, 28)) is None
    assert series.last_usable_at_or_before(date(2024, 2, 29)) == (date(2024, 2, 29), Fraction(178))
    assert series.last_usable_at_or_before(date(2024, 2, 26)) == (
        date(2024, 2, 15),
        Fraction(17776, 100),
    )
    assert series.last_usable_at_or_before(date(2024, 1, 1)) is None
    # the ex-date window is exclusive at the start and inclusive at the end (P1, U-R6)
    assert series.dividends_ex_dated(date(2024, 1, 31), date(2024, 2, 15)) == Fraction(1, 2)
    assert series.dividends_ex_dated(date(2024, 1, 31), date(2024, 2, 29)) == Fraction(3, 4)
    assert series.dividends_ex_dated(date(2024, 2, 15), date(2024, 2, 15)) == Fraction(0)
    with pytest.raises(InvariantViolationError, match="after <= through"):
        series.dividends_ex_dated(date(2024, 2, 29), date(2024, 2, 1))


def test_holding_series_refuses_a_negative_close_and_a_negative_dividend() -> None:
    with pytest.raises(InvariantViolationError, match="negative close"):
        HoldingSeries.from_rows([_row(date(2024, 2, 1), -0.5)])
    with pytest.raises(InvariantViolationError, match="negative cash dividend"):
        HoldingSeries.from_rows([_row(date(2024, 2, 1), 10.0, dividend=-0.5)])


def test_a_usable_zero_close_is_kept_while_a_zero_ohlc_row_stays_missing() -> None:
    """D65/D104: usable + Close 0.00 is a quote; a zero-OHLC row (status missing) is skipped."""
    series = HoldingSeries.from_rows(
        [
            _row(date(2024, 1, 31), 2.0),
            _row(date(2024, 2, 20), 0.0),  # usable: the vendor's rounding of a sub-cent price
            _row(date(2024, 2, 21), 0.0, status="missing", reason="no_trade"),  # zero-OHLC row
        ]
    )
    assert series.close_on(date(2024, 2, 20)) == Fraction(0)
    assert series.close_on(date(2024, 2, 21)) is None  # zero-OHLC: a missing quote, never a price
    assert series.last_usable_at_or_before(date(2024, 2, 21)) == (date(2024, 2, 20), Fraction(0))
    assert holding_return_decimal(
        start_close_usd=Fraction(2), end_close_usd=Fraction(0), dividends_usd=Fraction(0)
    ) == Fraction(-1)


def test_a_holding_month_ending_on_a_usable_zero_close_is_valued_not_raised(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    """D104: HLT1's holding month valued at 0.00 gives ``-1`` exactly (the fixture world's case)."""
    _world, phase1 = world_and_phase1
    rebalance = phase1.months[0].momentum.formation.rebalance
    series = HoldingSeries.from_rows([_row(date(2024, 1, 31), 171.0), _row(date(2024, 2, 29), 0.0)])
    member = _member_return(
        "HLT1",
        "winner",
        decision_date=date(2024, 1, 31),
        holding_end=date(2024, 2, 29),
        phase1_holding=HoldingMonthEvents("counted", (), ()),
        series=series,
        rebalance=rebalance,
        parameters=parameters,
    )
    assert member.kind == KIND_REGULAR
    assert member.end_close_usd == Fraction(0)
    assert member.holding_return_decimal == Fraction(-1)


# --------------------------------------------------------------------------- the parameters
def test_parameters_come_from_the_frozen_spec(parameters: Phase2aParameters) -> None:
    assert parameters.spec_status == "FROZEN_v2"
    assert parameters.path_label == "ACADEMIC_CLOSE_TO_CLOSE_GROSS"
    assert parameters.recovery_fractions == TERMINAL_RECOVERY_FRACTIONS
    assert parameters.recovery_labels == ("1.0", "0.7", "0.0")
    assert parameters.funded_leg_weight == Fraction(1, 2)
    assert parameters.economic_label == "ECONOMIC_FACTOR_SPREAD"
    assert parameters.funded_label == "FUNDED_RESEARCH_PORTFOLIO"
    assert "holding_and_returns.total_return_formula" in parameters.checked


def test_parameters_refuse_a_non_frozen_spec(tmp_path: Path) -> None:
    draft = tmp_path / "draft.yaml"
    draft.write_text(
        SPEC_PATH.read_text("utf-8").replace('value: "FROZEN_v2"', 'value: "DRAFT"'), "utf-8"
    )
    with pytest.raises(CalibrationSpecNotFrozenError):
        Phase2aParameters.from_spec(load_frozen_calibration_spec(draft))


def test_parameters_refuse_a_changed_frozen_value(tmp_path: Path) -> None:
    changed = tmp_path / "changed.yaml"
    changed.write_text(
        SPEC_PATH.read_text("utf-8").replace(
            'value: "(P_end + D)/P_start - 1"', 'value: "P_end/P_start - 1"'
        ),
        "utf-8",
    )
    with pytest.raises(RunnerError, match="total_return_formula"):
        Phase2aParameters.from_spec(load_frozen_calibration_spec(changed))


def test_parameters_refuse_a_changed_frozen_number(tmp_path: Path) -> None:
    changed = tmp_path / "changed.yaml"
    changed.write_text(
        SPEC_PATH.read_text("utf-8").replace(
            'funded_long_weight:\n    value: "0.5"', 'funded_long_weight:\n    value: "0.6"'
        ),
        "utf-8",
    )
    with pytest.raises(RunnerError, match="funded_long_weight"):
        Phase2aParameters.from_spec(load_frozen_calibration_spec(changed))


def test_parameters_refuse_a_changed_frozen_flag(tmp_path: Path) -> None:
    changed = tmp_path / "changed.yaml"
    changed.write_text(
        SPEC_PATH.read_text("utf-8").replace(
            "headline_selects_a_scenario:\n    value: false",
            "headline_selects_a_scenario:\n    value: true",
        ),
        "utf-8",
    )
    with pytest.raises(RunnerError, match="headline_selects_a_scenario"):
        Phase2aParameters.from_spec(load_frozen_calibration_spec(changed))


def test_the_recovery_fractions_must_match_the_code_constants(tmp_path: Path) -> None:
    changed = tmp_path / "changed.yaml"
    changed.write_text(
        SPEC_PATH.read_text("utf-8").replace(
            'value: ["1.0", "0.7", "0.0"]', 'value: ["1.0", "0.5", "0.0"]'
        ),
        "utf-8",
    )
    with pytest.raises(RunnerError, match="recovery scenarios"):
        Phase2aParameters.from_spec(load_frozen_calibration_spec(changed))


# --------------------------------------------------------------------------- the run invariants
def test_the_entry_point_needs_a_complete_phase_1_run(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    with pytest.raises(RunnerError, match="COMPLETE phase-1 run"):
        run_phase2a(world, dataclasses.replace(phase1, stages=("universe",)), parameters)
    with pytest.raises(RunnerError, match="different specs"):
        run_phase2a(world, dataclasses.replace(phase1, spec_sha256="0" * 64), parameters)
    with pytest.raises(RunnerError, match="export windows"):
        run_phase2a(
            world, dataclasses.replace(phase1, export_last_date=date(2024, 1, 31)), parameters
        )
    with pytest.raises(RunnerError, match="strictly ascending"):
        run_phase2a(world, dataclasses.replace(phase1, months=()), parameters)


def test_a_leg_name_without_a_formation_close_is_refused(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    """A leg name without a usable formation close is an invariant violation, never a default."""
    world, phase1 = world_and_phase1
    broken = dataclasses.replace(
        world,
        bars=world.bars.filter(
            ~((world.bars["Date"] == date(2024, 1, 31)) & (world.bars["security_id"] == "K007"))
        ),
    )
    with pytest.raises(InvariantViolationError, match="no usable split-adjusted close"):
        run_phase2a(broken, phase1, parameters)


def test_a_stale_or_terminal_mismatch_with_phase_one_is_refused(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    first = phase1.months[0]
    moved = dataclasses.replace(first.momentum.holding, stale_mark_ids=())
    broken = dataclasses.replace(first, momentum=dataclasses.replace(first.momentum, holding=moved))
    doctored = dataclasses.replace(phase1, months=(broken, *phase1.months[1:]))
    with pytest.raises(InvariantViolationError, match="does not list the name"):
        run_phase2a(world, doctored, parameters)


def test_the_weight_lookup_refuses_a_broken_formation(
    world_and_phase1: tuple[RunnerWorld, Any],
) -> None:
    """M08: a leg name without its economic and funded weights is an invariant violation."""
    _world, phase1 = world_and_phase1
    rebalance = phase1.months[0].momentum.formation.rebalance
    with pytest.raises(InvariantViolationError, match="carries no weights"):
        _weights_for("HLT1", dataclasses.replace(rebalance, economic=None))
    with pytest.raises(InvariantViolationError, match="without a weight"):
        _weights_for(
            "HLT1",
            dataclasses.replace(
                rebalance,
                economic=dataclasses.replace(rebalance.economic, weights={}),
            ),
        )
    with pytest.raises(InvariantViolationError, match="not half the economic weight"):
        _weights_for(
            "HLT1",
            dataclasses.replace(
                rebalance,
                funded=dataclasses.replace(
                    rebalance.funded,
                    weights={**rebalance.funded.weights, "HLT1": Fraction(1, 5)},
                ),
            ),
        )


def test_a_stale_mark_without_a_quote_inside_the_holding_month_uses_the_formation_close(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    """The D78 U-R5 edge read literally: the last valid close is then the formation close."""
    _world, phase1 = world_and_phase1
    rebalance = phase1.months[0].momentum.formation.rebalance
    series = HoldingSeries.from_rows([_row(date(2024, 1, 31), 171.0)])
    member = _member_return(
        "HLT1",
        "winner",
        decision_date=date(2024, 1, 31),
        holding_end=date(2024, 2, 29),
        phase1_holding=HoldingMonthEvents("counted", ("HLT1",), ()),
        series=series,
        rebalance=rebalance,
        parameters=parameters,
    )
    assert member.kind == KIND_STALE_MARK
    assert member.last_valid_session == date(2024, 1, 31)
    assert member.last_valid_close_usd == Fraction(171)
    assert member.dividends_before_usd == Fraction(0)
    assert member.holding_return_decimal == Fraction(0)


def test_a_stale_or_terminal_id_set_that_the_bars_do_not_confirm_is_refused(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    first = phase1.months[0]
    moved = dataclasses.replace(first.momentum.holding, stale_mark_ids=("HLT1", "K001"))
    broken = dataclasses.replace(first, momentum=dataclasses.replace(first.momentum, holding=moved))
    doctored = dataclasses.replace(phase1, months=(broken, *phase1.months[1:]))
    with pytest.raises(InvariantViolationError, match="phase 1 classified"):
        run_phase2a(world, doctored, parameters)


def test_a_leg_name_without_a_key_or_without_bars_is_refused(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    kept = tuple(key for key in world.keys if world.name_of[key] != "K007")
    renamed = dataclasses.replace(
        world,
        keys=kept,
        name_of={key: name for key, name in world.name_of.items() if name != "K007"},
    )
    with pytest.raises(InvariantViolationError, match="without a security key"):
        run_phase2a(renamed, phase1, parameters)
    stripped = dataclasses.replace(
        world, bars=world.bars.filter(world.bars["security_id"] != "K007")
    )
    with pytest.raises(InvariantViolationError, match="have no bars"):
        run_phase2a(stripped, phase1, parameters)


def test_a_month_whose_holding_month_is_beyond_the_data_has_no_value(
    fixture_inputs: FixtureInputs, spec: CalibrationSpec, parameters: Phase2aParameters
) -> None:
    """The truncated run: the holding month is not in the data, so there is no value (never 0)."""
    first_date = fixture_inputs.decision_dates[0]
    prefix = [bar for bar in fixture_inputs.bars if bar.session <= first_date]
    world = synthetic_world(fixture_inputs, prefix)
    phase1 = run_phase1(world, [first_date], Phase1Parameters.from_spec(spec))
    result = run_phase2a(world, phase1, parameters)
    assert result.stages == PHASE2A_STAGES
    assert {month.status for month in result.months} == {MONTH_STATUS_BEYOND_DATA}
    for month in result.months:
        assert month.r_high is None
        assert month.spread is None
        assert month.funded is None
        assert month.members == ()
        assert month.recovery_cases == ()
        assert month.leg_size is not None  # the legs exist, the holding month does not
        assert month.winners
        assert month.losers
    for tracks in result.cumulative.values():
        for track in tracks:
            assert track.points[0].status == "skipped_holding_month_beyond_data"
            assert track.points[0].monthly_spread is None
            assert track.points[0].cumulative_spread == 0


def test_the_missing_months_are_the_unavailable_rebalances(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    result = run_phase2a(world, phase1, parameters)
    missing = [m for m in result.months if m.status == MONTH_STATUS_MISSING]
    assert {(m.factor, m.decision_date.isoformat()) for m in missing} == {
        ("momentum", "2024-02-29"),
        ("lowvol", "2024-03-28"),
    }
    phase1_months = {m.decision_date: m for m in phase1.months}
    for month in result.months:
        factor_month: FactorMonth = phase1_months[month.decision_date].factor_month(month.factor)
        if month.status == MONTH_STATUS_MISSING:
            assert month.leg_size is None
            assert month.winners == ()
            assert month.losers == ()
            assert month.reason_code == factor_month.formation.rebalance.reason_code.value
            assert month.details == tuple(
                sorted(detail.value for detail in factor_month.formation.rebalance.details)
            )
            assert month.spread is None
            assert month.funded is None
        elif month.status == MONTH_STATUS_AVAILABLE:
            assert month.leg_size == factor_month.leg_size


# --------------------------------------------------------------------------- the report
def test_report_has_no_cost_borrow_or_account_key(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    world, phase1 = world_and_phase1
    result = run_phase2a(world, phase1, parameters)
    report = build_performance_report(result, {"release_version": "v1-test"})
    assert no_account_path_keys(report) == []
    assert report["schema"] == "runner_phase2a_performance_v1"
    header = report["header"]
    assert header["release_version"] == "v1-test"
    assert header["path_label"] == "ACADEMIC_CLOSE_TO_CLOSE_GROSS"
    assert header["calibration_spec_sha256"] == result.spec_sha256
    assert header["decision_dates"] == {
        "first": "2024-01-31",
        "last": "2024-04-30",
        "count": 4,
    }
    counts = header["counts"]
    assert counts["total_stale_marks"] == 4
    assert counts["total_terminal_events"] == 4
    assert counts["total_holding_flags"] == 0
    assert counts["total_months_missing_unavailable_rebalance"] == 2
    assert counts["per_factor"]["momentum"]["months_holding_month_beyond_data"] == 0
    assert report["flagged_cases"] == []
    assert "no costs" in str(header["path_statement"])


def test_the_account_key_scan_finds_a_planted_key() -> None:
    assert no_account_path_keys({"a": [{"borrow_rate": 1}]}) == ["a[0].borrow_rate"]
    assert no_account_path_keys({"ok": {"spread": 1}}) == []


def test_write_outputs_are_byte_identical_on_two_runs(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters, tmp_path: Path
) -> None:
    """Two runs give byte-identical committed aggregates AND a byte-identical detail parquet."""
    world, phase1 = world_and_phase1
    result = run_phase2a(world, phase1, parameters)
    detail_dir = tmp_path / "detail"  # one path: the committed header references it
    first = write_performance_outputs(
        result, {}, tmp_path / "one", detail_dir, max_fraction_chars=None
    )
    detail_bytes = (detail_dir / PERFORMANCE_DETAIL_NAME).read_bytes()
    second = write_performance_outputs(
        result, {}, tmp_path / "two", detail_dir, max_fraction_chars=None
    )
    assert first == second
    for name in ("performance.json", "performance.md"):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    assert (detail_dir / PERFORMANCE_DETAIL_NAME).read_bytes() == detail_bytes
    document = json.loads((tmp_path / "one" / "performance.json").read_text("utf-8"))
    assert document["cumulative"]["momentum"][0]["recovery_fraction"] == "1.0"
    detail = pl.read_parquet(detail_dir / PERFORMANCE_DETAIL_NAME)
    reference = document["header"]["detail"]
    assert reference["path"] == (detail_dir / PERFORMANCE_DETAIL_NAME).as_posix()
    assert reference["sha256"] == first["detail"]
    assert reference["rows"] == detail.height
    assert reference["columns"] == list(PERFORMANCE_DETAIL_SCHEMA)
    assert detail.height == sum(len(month.members) for month in result.months)
    markdown = (tmp_path / "one" / "performance.md").read_text("utf-8")
    assert "Flagged cases" in markdown
    assert "none: no leg name" in markdown


def test_the_committed_summary_carries_no_per_name_return_and_the_detail_does(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    """The committed report is a summary; every per-name value lives in the detail rows."""
    world, phase1 = world_and_phase1
    result = run_phase2a(world, phase1, parameters)
    report = build_performance_report(result, {})
    for month, document in zip(result.months, report["months"], strict=True):
        assert "members" not in document
        assert "winners" not in document
        assert "losers" not in document
        if month.status == MONTH_STATUS_MISSING:
            assert document["winner_count"] is None  # no legs exist: never 0
            assert document["loser_count"] is None
        else:
            assert document["winner_count"] == len(month.winners)
            assert document["loser_count"] == len(month.losers)
        assert len(month_label(month.formation_month)) == len(document["formation_month"])
    rows = performance_detail_rows(result)
    assert len(rows) == sum(len(month.members) for month in result.months)
    expected_keys = sorted(
        (month.decision_date.isoformat(), month.factor, member.security_id)
        for month in result.months
        for member in month.members
    )
    assert [
        (row["decision_date"], row["factor"], row["security_id"]) for row in rows
    ] == expected_keys
    by_name = {(row["decision_date"], row["factor"], row["security_id"]): row for row in rows}
    for month in result.months:
        for member in month.members:
            row = by_name[(month.decision_date.isoformat(), month.factor, member.security_id)]
            assert row["leg"] == member.leg
            assert row["kind"] == member.kind
            assert row["start_close_usd"] == fraction_text(member.start_close_usd)
            assert row["holding_return"] == (
                None
                if member.holding_return_decimal is None
                else fraction_text(member.holding_return_decimal)
            )
            assert row["weight_funded"] == fraction_text(member.weight_funded)
            for case in member.recovery_cases:
                assert row[f"recovery_return_{case.label}"] == fraction_text(case.return_decimal)
            flagged = {record.security_id for record in (month.flagged_names or ())}
            assert row["holding_flagged"] == (member.security_id in flagged)
            if member.kind == KIND_REGULAR:
                assert "P_end" in row["derivation"]
            elif member.kind == KIND_STALE_MARK:
                assert "P_last" in row["derivation"]
            else:
                assert row["derivation"].startswith("terminal event")
            if member.recovery_cases:
                for case in member.recovery_cases:
                    assert fraction_text(case.return_decimal) in row["derivation"]
            else:
                assert member.holding_return_decimal is not None
                assert fraction_text(member.holding_return_decimal) in row["derivation"]
    frame = performance_detail_frame(result)
    assert frame.height == len(rows)
    assert frame.columns == list(PERFORMANCE_DETAIL_SCHEMA)


def test_the_markdown_renders_a_flagged_case(
    world_and_phase1: tuple[RunnerWorld, Any], parameters: Phase2aParameters
) -> None:
    """The flagged-case branch of the markdown (the fixture world itself carries no flag)."""
    world, phase1 = world_and_phase1
    result = run_phase2a(world, phase1, parameters)
    first = result.months[0]
    flagged = dataclasses.replace(
        first,
        month_flag="price_discontinuity_in_holding",
        flagged_names=(
            HoldingFlagRecord(
                security_id="K007",
                leg="winner",
                pairs=(
                    HoldingPairRecord(
                        prev_session=date(2024, 2, 19),
                        session=date(2024, 2, 20),
                        ratio=Fraction(22),
                        adjacent_sessions=True,
                    ),
                ),
            ),
        ),
    )
    report = build_performance_report(dataclasses.replace(result, months=(flagged,)), {})
    cases = report["flagged_cases"]
    assert [case["id"] for case in cases] == ["K007"]
    assert cases[0]["pairs"][0]["session"] == "2024-02-20"
    assert cases[0]["kept_return"] is not None
    markdown = render_performance_markdown(report)
    assert "K007" in markdown
    assert "kept return" in markdown
    assert "price_discontinuity_in_holding" in markdown


# --------------------------------------------------------------------------- the CLI target
def _cli_args(tmp_path: Path, out: str) -> list[str]:
    sec_index = tmp_path / "sec_index.json"
    sec_index.write_text("{}\n", encoding="utf-8")
    return [
        "--normalized-root",
        str(tmp_path / "normalized"),
        "--registry",
        str(tmp_path / "registry.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--sec-index",
        str(sec_index),
        "--spec",
        str(SPEC_PATH),
        "--wp8-report",
        str(tmp_path / "no-wp8.json"),
        "--out-dir",
        str(tmp_path / out),
        "--detail-dir",
        str(tmp_path / "out" / "detail"),  # one gitignored detail zone for both runs
        "--repo-root",
        str(REPO_ROOT),
        "--allow-dirty",
    ]


def test_the_cli_writes_the_two_report_files_twice_with_identical_hashes(
    tmp_path: Path,
    fixture_inputs: FixtureInputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real-data entry point on the fixture world (the release layer is stubbed here)."""
    from aiquant.runs import performance_cli
    from aiquant.runs.real import TABLES, ReleaseSet

    world = synthetic_world(fixture_inputs)
    releases = ReleaseSet(
        version="v1-test",
        release_ids={table: f"{table}@v1-test" for table in TABLES},
        paths={},
        sha256=dict.fromkeys(TABLES, "0" * 64),
        input_snapshot_ids=dict.fromkeys(TABLES, ("snapshot-1",)),
        run_manifest_data_version="1" * 64,
    )
    monkeypatch.setattr(performance_cli, "resolve_releases", lambda *_a, **_k: releases)
    monkeypatch.setattr(
        performance_cli,
        "build_real_world",
        lambda *_a, **_k: (world, {"sec_submissions_ciks": 0}),
    )
    assert performance_cli.main(_cli_args(tmp_path, "one")) == 0
    first = capsys.readouterr().out
    assert performance_cli.main(_cli_args(tmp_path, "two")) == 0
    second = capsys.readouterr().out
    hashes = [line for line in first.splitlines() if "sha256=" in line]
    assert len(hashes) == 3  # performance.json, performance.md and the detail parquet
    assert hashes == [line for line in second.splitlines() if "sha256=" in line]
    assert (tmp_path / "one" / "performance.json").read_bytes() == (
        tmp_path / "two" / "performance.json"
    ).read_bytes()
    document = json.loads((tmp_path / "one" / "performance.json").read_text("utf-8"))
    header = document["header"]
    assert header["run_kind"] == "real_data"
    assert header["release_ids"] == {table: f"{table}@v1-test" for table in TABLES}
    assert header["calibration_spec"]["status"] == "FROZEN_v2"
    assert header["calibration_spec_sha256"] == header["calibration_spec"]["sha256"]
    assert header["wp8_cross_check"]["status"] == "skipped"
    # the committed report references the gitignored per-name detail by path, digest and rows
    detail = pl.read_parquet(tmp_path / "out" / "detail" / PERFORMANCE_DETAIL_NAME)
    assert header["detail"]["rows"] == detail.height > 0
    expected_path = (tmp_path / "out" / "detail" / PERFORMANCE_DETAIL_NAME).as_posix()
    assert header["detail"]["path"] == expected_path
    assert header["detail"]["sha256"] in hashes[-1]
    assert "holding_return" in detail.columns
    assert header["phase1_stages"] == [
        "universe",
        "gate",
        "histories",
        "formations",
        "counts_and_distributions",
        "holding_month_counts",
        "open_case_precounts",
    ]
    assert header["counts"]["total_terminal_events"] == 4
    assert document["schema"] == "runner_phase2a_performance_v1"
    assert no_account_path_keys(document) == []
    assert "stale_marks=" in first
