"""Unit tests of the phase-2b account path: parameters, planning, statistics and the run."""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from pathlib import Path

import polars as pl
import pytest
import yaml

from aiquant.equity.calibration import (
    CalibrationSpec,
    load_frozen_calibration_spec,
)
from aiquant.factors.portfolios import PortfolioLabel
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2b import (
    ACCOUNT_PATH_LABEL,
    FACTORS,
    STATUS_COMPLETE,
    STATUS_UNAVAILABLE,
    AccountPlan,
    Phase2bParameters,
    build_scenario,
    compute_statistics,
    daily_series,
    drawdown,
    factor_month_plans,
    fraction_text_large,
    load_account_fixture_inputs,
    parse_exact,
    parse_exact_number,
    plan_account,
    plan_accounts,
    run_account,
    run_phase2b,
    segment_observations,
    sharpe,
    synthetic_account_world,
)
from aiquant.runs.report2b import segment_json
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
def phase1(world: RunnerWorld, spec: CalibrationSpec) -> Phase1Result:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    return run_phase1(world, inputs.decision_dates, Phase1Parameters.from_spec(spec))


@pytest.fixture(scope="module")
def funded_plan(phase1: Phase1Result, world: RunnerWorld) -> AccountPlan:
    return plan_account(phase1, world, FACTORS[0], PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value)


@pytest.fixture(scope="module")
def funded_run(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> object:
    return run_account(
        funded_plan,
        world,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )


# --------------------------------------------------------------------------- parameters
def test_parameters_from_the_frozen_spec(parameters: Phase2bParameters) -> None:
    assert parameters.spec_status == "FROZEN_v2"
    assert parameters.cost_bp_per_side_1x == Fraction(10)
    assert parameters.cost_scenario_multipliers == (1, 2, 3)
    assert parameters.borrow_rate_per_year == Fraction(25, 10_000)
    assert parameters.borrow_rate_per_session == Fraction(1, 100_800)
    assert parameters.borrow_sessions_per_year == 252
    assert parameters.recovery_fractions == (Fraction(1), Fraction(7, 10), Fraction(0))
    assert parameters.net_result_label == "cost scenario"
    assert parameters.starting_cash == Fraction(1_000_000)
    assert parameters.portfolio_labels == ("ECONOMIC_FACTOR_SPREAD", "FUNDED_RESEARCH_PORTFOLIO")
    assert parameters.cost_rate_total(1) == Fraction(1, 1000)
    assert parameters.cost_rate_total(2) == Fraction(2, 1000)
    assert parameters.cost_rate_total(3) == Fraction(3, 1000)
    assert parameters.cost_bp_per_side(3) == Fraction(30)
    assert parameters.checked["costs.execution_cost_bp_per_side"] == "10"


def test_parameters_reject_a_non_positive_starting_cash(spec: CalibrationSpec) -> None:
    with pytest.raises(RunnerError):
        Phase2bParameters.from_spec(spec, starting_cash=Fraction(0))


def test_parse_exact_number() -> None:
    from decimal import Decimal

    assert parse_exact_number("0.0025") == Fraction(25, 10_000)
    assert parse_exact_number("0.0025/252") == Fraction(1, 100_800)
    assert parse_exact_number("10") == Fraction(10)
    assert parse_exact(7) == Fraction(7)
    assert parse_exact(Fraction(3, 4)) == Fraction(3, 4)
    assert parse_exact(Decimal("0.5")) == Fraction(1, 2)
    with pytest.raises(RunnerError):
        parse_exact(True)
    with pytest.raises(RunnerError):
        parse_exact_number("")


def test_fraction_text_large_is_digit_limit_free() -> None:
    big = Fraction(10**6000, 3)
    text = fraction_text_large(big)
    assert text.startswith("1000")
    assert "/3" in text
    assert len(text) > 4300


# --------------------------------------------------------------------------- the plan
def test_factor_month_plans(funded_plan: AccountPlan) -> None:
    assert funded_plan.factor == "momentum"
    assert funded_plan.label == PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
    assert len(funded_plan.months) == 4
    assert [month.available for month in funded_plan.months] == [True, True, False, True]
    assert funded_plan.months[2].segment_tag == "FLAT_UNAVAILABLE"
    assert funded_plan.months[2].weights == {}
    assert funded_plan.months[2].reason_code == "unknown"
    assert funded_plan.months[2].details == ("BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES")
    assert funded_plan.months[0].asset_count == 40
    assert funded_plan.months[0].winner_weight == Fraction(1, 40)
    assert funded_plan.months[0].loser_weight == Fraction(-1, 40)
    assert funded_plan.months[0].execution_session == date(2024, 3, 1)


def test_plan_accounts_covers_every_factor_and_label(
    phase1: Phase1Result, world: RunnerWorld
) -> None:
    plans = plan_accounts(phase1, world)
    assert len(plans) == 4
    assert {(plan.factor, plan.label) for plan in plans} == {
        (factor, label.value) for factor in FACTORS for label in PortfolioLabel
    }
    spread = plan_account(phase1, world, FACTORS[0], "ECONOMIC_FACTOR_SPREAD")
    assert spread.months[0].winner_weight == Fraction(1, 20)
    assert spread.months[0].loser_weight == Fraction(-1, 20)


def test_factor_month_plans_reject_an_unknown_factor(
    phase1: Phase1Result, world: RunnerWorld
) -> None:
    with pytest.raises(RunnerError):
        plan_account(phase1, world, "value", PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value)


def test_factor_month_plans_reject_a_decision_without_a_later_session(
    phase1: Phase1Result, world: RunnerWorld
) -> None:
    sessions = (date(2024, 2, 29), date(2024, 3, 1))
    with pytest.raises(InvariantViolationError):
        factor_month_plans(phase1, "momentum", "FUNDED_RESEARCH_PORTFOLIO", sessions)


def test_plan_account_rejects_an_empty_result(world: RunnerWorld) -> None:
    empty = Phase1Result(
        spec_sha256="x",
        max_gap_sessions=5,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        months=(),
        stages=(),
        readings=None,  # type: ignore[arg-type]
    )
    with pytest.raises(RunnerError):
        plan_account(empty, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")


def test_factor_month_plans_reject_a_missing_decision_session(
    phase1: Phase1Result,
) -> None:
    """Every decision date must be a listed session: nothing is defaulted (C01)."""
    sessions = (date(2024, 2, 29), date(2024, 3, 1), date(2024, 3, 28), date(2024, 4, 1))
    with pytest.raises(InvariantViolationError):
        factor_month_plans(
            phase1, "momentum", PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value, sessions
        )


# --------------------------------------------------------------------------- the scenario
def test_build_scenario_is_one_continuous_segmented_account(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    scenario = build_scenario(
        funded_plan, world, parameters, multiplier=2, recovery_fraction=Fraction(7, 10)
    )
    assert scenario.segmented
    assert scenario.portfolio_label is None
    assert scenario.starting_cash == Fraction(1_000_000)
    assert scenario.cost_rate.total == Fraction(2, 1000)
    assert scenario.cost_rate.fee == Fraction(2, 1000)
    assert scenario.cost_rate.half_spread == 0
    assert scenario.borrow_rate_daily == Fraction(1, 100_800)
    assert scenario.borrow_data_provenance is None
    assert scenario.cash_rate_daily == 0
    assert scenario.asset_ids == funded_plan.assets
    assert [s.date for s in scenario.sessions] == [day.isoformat() for day in funded_plan.sessions]
    assert [t.decision_date for t in scenario.targets] == [
        month.decision_date.isoformat() for month in funded_plan.months
    ]
    assert [t.segment for t in scenario.targets] == [
        month.segment_tag for month in funded_plan.months
    ]
    assert scenario.fill_overrides == ()
    assert len(scenario.splits) >= 1
    assert len(scenario.terminal_events) >= 1
    assert abs(scenario.cost_rate.total) == Fraction(2, 1000)


def test_build_scenario_uses_raw_prices(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    scenario = build_scenario(
        funded_plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    first = scenario.sessions[0]
    for asset in scenario.asset_ids:
        quote = first.quotes[asset]
        assert quote.open is None or quote.open > 0
        assert quote.close is None or quote.close > 0


def test_build_scenario_requires_an_open_column(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    without_open = RunnerWorld(
        bars=world.bars.drop("Open"),
        raw_close=world.raw_close,
        keys=world.keys,
        name_of=world.name_of,
        type_decision=world.type_decision,
        identifier_exclusion=world.identifier_exclusion,
        financial_class=world.financial_class,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        first_row_date=world.first_row_date,
        accepted_splits=world.accepted_splits,
        accepted_split_events=world.accepted_split_events,
    )
    with pytest.raises(InvariantViolationError):
        build_scenario(
            funded_plan, without_open, parameters, multiplier=1, recovery_fraction=Fraction(1)
        )


def test_recovery_variants_differ_only_in_the_terminal_proceeds(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    best = build_scenario(
        funded_plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    worst = build_scenario(
        funded_plan, world, parameters, multiplier=1, recovery_fraction=Fraction(0)
    )
    assert len(best.terminal_events) == len(worst.terminal_events) >= 1
    for high, low in zip(best.terminal_events, worst.terminal_events, strict=True):
        assert high.asset == low.asset
        assert high.effective_date == low.effective_date
        assert low.proceeds_per_share == 0
        assert high.proceeds_per_share is not None
    assert high.proceeds_per_share > 0


# --------------------------------------------------------------------------- the run
def test_run_account_produces_the_segmented_series(funded_run: object) -> None:
    assert funded_run.status == STATUS_COMPLETE
    assert funded_run.raises == ()
    assert funded_run.result is not None
    assert funded_run.identical_by_construction is False
    labels = funded_run.result.labels
    assert labels == ("cost_scenario",)
    assert len(funded_run.result.segments) == 3
    assert funded_run.result.account_continuity is not None


def test_run_phase2b_on_the_fixture(phase1: Phase1Result, world: RunnerWorld) -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    spec = load_frozen_calibration_spec(SPEC_PATH)
    parameters = Phase2bParameters.from_spec(spec, starting_cash=inputs.starting_cash)
    result = run_phase2b(
        world,
        inputs.decision_dates,
        Phase1Parameters.from_spec(spec),
        parameters,
        precision="exact",
    )
    assert len(result.accounts) == 4 * 3 * 3
    assert all(account.plan.label in parameters.portfolio_labels for account in result.accounts)
    assert result.phases == (
        "phase1_legs",
        "account_plans",
        "engine_accounts",
        "statistics",
    )
    assert result.spec_status == "FROZEN_v2"
    assert result.decision_dates == inputs.decision_dates
    assert result.spec_sha256 == parameters.spec_sha256
    assert result.export_last_date == world.export_last_date
    assert all(ACCOUNT_PATH_LABEL == "NEXT_OPEN_EXECUTION" for _ in result.accounts)


def test_run_phase2b_is_deterministic(funded_run: object) -> None:
    series = daily_series(funded_run.result)
    from aiquant.runs.phase2b import series_digest

    assert series_digest(series) == series_digest(daily_series(funded_run.result))
    assert all(isinstance(value, Fraction) for value in series.equities)


# --------------------------------------------------------------------------- statistics
def test_sharpe_of_a_constant_series_is_undefined() -> None:
    stat = sharpe([Fraction(1, 100)] * 10)
    assert stat.observations == 10
    assert stat.annualised_square is None
    assert stat.reason == "zero_standard_deviation"
    assert stat.mean_daily == Fraction(1, 100)


def test_sharpe_of_an_empty_and_of_a_single_observation() -> None:
    empty = sharpe([])
    assert empty.observations == 0
    assert empty.reason == "no_observations"
    assert empty.mean_daily is None
    single = sharpe([Fraction(1, 100)])
    assert single.reason == "fewer_than_two_observations"
    assert single.mean_daily == Fraction(1, 100)
    assert single.annualised_mean == Fraction(252, 100)


def test_sharpe_of_a_real_series() -> None:
    stat = sharpe([Fraction(1, 100), Fraction(-1, 200), Fraction(3, 100)])
    assert stat.reason is None
    assert stat.annualised_square is not None
    assert stat.standard_error_square is not None
    assert stat.sd_daily is not None
    assert stat.annualised_volatility_square == stat.sd_daily * 252
    assert stat.confidence_level == Fraction(95, 100)
    assert stat.z > 1
    assert stat.z < 2


def test_drawdown_of_a_flat_path() -> None:
    path = [Fraction(1), Fraction(1), Fraction(1)]
    result = drawdown(path, ["a", "b", "c"])
    assert result is not None
    assert result.amount_usd == 0
    assert result.peak_to_trough_sessions == 0
    assert result.recovery_sessions == 0


def test_drawdown_with_a_recovery() -> None:
    path = [Fraction(10), Fraction(8), Fraction(9), Fraction(11)]
    result = drawdown(path, ["a", "b", "c", "d"])
    assert result is not None
    assert result.amount_usd == 2
    assert result.fraction_of_peak == Fraction(2, 10)
    assert result.peak_session == "a"
    assert result.trough_session == "b"
    assert result.peak_to_trough_sessions == 1
    assert result.recovery_sessions == 3


def test_drawdown_without_a_recovery() -> None:
    result = drawdown([Fraction(10), Fraction(4)], ["a", "b"])
    assert result is not None
    assert result.recovery_sessions is None


def test_drawdown_needs_two_points() -> None:
    assert drawdown([Fraction(1)], ["a"]) is None
    assert drawdown([], []) is None


def test_segment_observations_and_statistics(funded_run: object) -> None:
    segment = funded_run.result.segments[0]
    observations = segment_observations(funded_run.result, int(segment["segment_id"]))
    assert observations
    assert {item[1] for item in observations} <= {
        "open_to_close",
        "prior_close_to_open",
        "prior_close_to_close",
    }
    assert "open_to_close" in {item[1] for item in observations}
    statistics = compute_statistics(funded_run, precision="exact")
    assert statistics.status == STATUS_COMPLETE
    assert statistics.final_equity is not None
    assert statistics.total_costs > 0
    assert statistics.total_borrow > 0
    assert statistics.executions >= 4
    assert statistics.retries == 1
    assert statistics.corporate_actions["dividend"] == 1
    assert statistics.corporate_actions["split"] == 1
    assert statistics.corporate_actions["terminal_resolved"] == 1
    assert statistics.ledger_residual_max_abs == 0
    assert statistics.daily_series_sha256.startswith("sha256:")
    assert statistics.continuity["agrees"] is True
    assert statistics.metadata["precision"] == "exact"
    assert len(statistics.daily) == len(statistics.plan.sessions)


def test_compute_statistics_of_an_unavailable_run(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    from aiquant.runs.phase2b import AccountRun

    run = AccountRun(
        plan=funded_plan,
        multiplier=1,
        recovery_fraction=Fraction(1),
        status=STATUS_UNAVAILABLE,
        result=None,
        raises=(),
        identical_by_construction=False,
    )
    statistics = compute_statistics(run, precision="exact")
    assert statistics.status == STATUS_UNAVAILABLE
    assert statistics.final_equity is None
    assert statistics.segments == ()
    assert statistics.daily == ()
    assert statistics.continuity == {}
    assert statistics.total_costs == 0
    assert statistics.labels == ()


def test_momentum_funded_statistics(funded_run: object) -> None:
    statistics = compute_statistics(funded_run, precision="exact")
    assert [segment.tag for segment in statistics.segments] == [
        "FUNDED_RESEARCH_PORTFOLIO",
        "FLAT_UNAVAILABLE",
        "FUNDED_RESEARCH_PORTFOLIO",
    ]
    flat = statistics.segments[1]
    assert flat.labels == ("cost_scenario",)
    assert flat.not_fully_flat is True
    assert flat.residual_exposure_closes == ("2024-05-01",)
    assert flat.daily_observations >= 20
    assert flat.drawdown is not None
    assert flat.sharpe.observations == flat.daily_observations
    assert flat.monthly
    assert all(month.month.startswith("2024-0") for month in flat.monthly)
    assert flat.worst_day is not None
    assert flat.worst_week is not None
    assert flat.closing_gross_exposure is not None
    assert flat.maximum_gross_exposure is not None
    first = statistics.segments[0]
    assert first.tag == "FUNDED_RESEARCH_PORTFOLIO"
    assert first.short_held_at_a_close is True
    assert first.dividends_total != 0
    assert first.long_contribution != 0
    assert first.short_contribution != 0


def test_segment_gross_exposure_is_the_sum_of_absolute_notionals(funded_run: object) -> None:
    """The segment packet's gross exposure is ``sum |market value|`` over the close equity.

    The funded book holds a long AND a short leg at every close (D52: gross 1, net 0), so the two
    exposures MUST differ. Both were summed with the net expression before this fix, which made
    them identical by construction (and ``maximum_gross`` a maximum of net ratios). The packet must
    also agree with the per-session detail rows, which always used the absolute value
    (``_daily_rows``: ``gross_market_value``), and the definition is the engine's own
    (``engine.scenario.target_gross_net``: gross = sum of absolute values, net = sum of values).
    """
    statistics = compute_statistics(funded_run, precision="exact")
    segment = statistics.segments[0]
    assert segment.tag == "FUNDED_RESEARCH_PORTFOLIO"
    rows = [
        row
        for row in statistics.daily
        if segment.first_close_session <= row.session <= segment.last_close_session
        and row.equity != 0
    ]
    closing = rows[-1]
    assert closing.session == segment.last_close_session
    assert segment.closing_gross_exposure == closing.gross_market_value / closing.equity
    assert segment.closing_net_exposure == closing.net_market_value / closing.equity
    assert segment.maximum_gross_exposure == max(
        row.gross_market_value / row.equity for row in rows
    )
    # The differing case: the book is long one leg and short the other, so the absolute sum is
    # strictly larger than the signed one (+1/(2k) longs, -1/(2k) shorts).
    assert closing.gross_market_value != closing.net_market_value
    assert segment.closing_gross_exposure is not None
    assert segment.closing_net_exposure is not None
    assert segment.closing_gross_exposure > abs(segment.closing_net_exposure)
    exposure = segment_json(segment)["exposure"]
    assert exposure["basis"] == (
        "|market value| and market value over the close equity of the segment"
    )
    assert exposure["closing_gross"]["decimal"] == "1.00603463495059"
    assert exposure["closing_gross"]["fraction_sha256"] == (
        "f057c108c1f46a33931fcf74bf40b220c864f99c544deeaa937676f2e47f5843"
    )
    assert exposure["closing_net"]["decimal"] == "-0.00234073243393724"
    assert exposure["closing_net"]["fraction_sha256"] == (
        "af924b46a6318ad55b142b8bbd06f4fa6e5c2d511f4036eb9b935938b3e4aa13"
    )
    assert exposure["maximum_gross"]["decimal"] == "1.00633131573018"


def test_segment_gross_exposure_of_a_close_without_positions_is_exactly_zero(
    funded_run: object,
) -> None:
    """A fully flat close holds no position: both exposures are the genuine exact zero (C26)."""
    statistics = compute_statistics(funded_run, precision="exact")
    flat = statistics.segments[1]
    assert flat.tag == "FLAT_UNAVAILABLE"
    # the residual position of the unfilled flat exit raises the MAXIMUM gross exposure of the flat
    # segment above zero (D72), while the close that holds nothing stays at the exact zero
    assert flat.closing_gross_exposure == 0
    assert flat.closing_net_exposure == 0
    assert flat.maximum_gross_exposure is not None
    assert flat.maximum_gross_exposure > 0
    exposure = segment_json(flat)["exposure"]
    assert exposure["closing_gross"] == {"decimal": "0", "decimal_is_exact": True, "fraction": "0"}
    assert exposure["maximum_gross"]["decimal"] == "0.0231533745100691"


def test_statistics_are_reproducible(funded_run: object) -> None:
    first = compute_statistics(funded_run, precision="exact")
    second = compute_statistics(funded_run, precision="exact")
    assert first.daily_series_sha256 == second.daily_series_sha256
    assert [row.session for row in first.daily] == [row.session for row in second.daily]
    assert first.final_equity == second.final_equity


def test_the_decimal34_mode_reproduces_the_exact_account(
    funded_plan: AccountPlan, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """D21: the real run uses checked 34-digit decimals; the ledger must land in the same place."""
    exact = compute_statistics(
        run_account(
            funded_plan,
            world,
            parameters,
            multiplier=1,
            recovery_fraction=Fraction(1),
            precision="exact",
        ),
        precision="exact",
    )
    checked = compute_statistics(
        run_account(
            funded_plan,
            world,
            parameters,
            multiplier=1,
            recovery_fraction=Fraction(1),
            precision="decimal34",
        ),
        precision="decimal34",
    )
    assert exact.metadata["precision"] == "exact"
    assert checked.metadata["precision"] == "decimal34"
    assert checked.metadata["decimal_precision"] == 34
    assert checked.metadata["operations"] > 0
    assert checked.ledger_residual_max_abs is not None
    assert exact.final_equity is not None
    assert checked.final_equity is not None
    difference = abs(checked.final_equity - exact.final_equity) / exact.final_equity
    assert difference < Fraction(1, 10**10), difference
    assert checked.total_costs is not None
    assert checked.segments[0].tag == exact.segments[0].tag
    assert len(checked.daily) == len(exact.daily)


def test_account_fixture_input_shapes() -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    assert inputs.zero_ohlc_volumes == (
        ("STL1", date(2024, 5, 1), 0),
        ("W15", date(2024, 4, 8), 0),
        ("W15", date(2024, 4, 9), 0),
    )
    assert len(inputs.securities) == 102
    assert inputs.cost_scenario_multipliers == (1, 2, 3)
    assert inputs.flat_exit_assets == ("STL1",)


def test_account_fixture_loader_rejects_a_bar_of_an_unknown_security(tmp_path: Path) -> None:
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "00_inputs.yaml").write_text(
        yaml.safe_dump(
            {
                "securities": [{"id": "A"}],
                "calendar": {"decision_dates": [{"decision_date": "2024-01-31"}]},
                "account_sessions_first": "2024-01-31",
            }
        ),
        encoding="utf-8",
    )
    (fixture / "bars.csv").write_text(
        "id,session,open,close,volume,dividend\nB,2024-01-31,1.00,1.00,10,\n", encoding="utf-8"
    )
    with pytest.raises(RunnerError):
        load_account_fixture_inputs(fixture)


def test_synthetic_account_world_needs_bars() -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    with pytest.raises(RunnerError):
        synthetic_account_world(inputs, ())


def test_synthetic_account_world_marks_a_zero_row_by_the_declared_volume() -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    world = synthetic_account_world(inputs)
    rows = world.bars.filter(
        (pl.col("security_id") == "STL1") & (pl.col("Date") == date(2024, 5, 1))
    )
    assert rows.height == 1
    assert rows["quote_status"][0] == "missing"
    assert rows["missing_reason"][0] == "no_trade"
    w15 = world.bars.filter((pl.col("security_id") == "W15") & (pl.col("Date") == date(2024, 4, 8)))
    assert w15["missing_reason"][0] == "no_trade"
