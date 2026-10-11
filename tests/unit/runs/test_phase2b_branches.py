"""Branch tests of the phase-2b account path: every rejection and every degenerate input."""

from __future__ import annotations

import copy
import dataclasses
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.engine.scenario import Scenario
from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.runs.errors import RunnerError
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2b import (
    AccountPlan,
    Phase2bParameters,
    _as_int,
    _flat_windows,
    _sequence,
    _worst_week,
    affected_assets_for,
    daily_autocorrelation,
    load_account_fixture_inputs,
    parse_exact,
    parse_exact_number,
    plan_account,
    run_account,
    run_phase2b,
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
def world() -> RunnerWorld:
    return synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR))


@pytest.fixture(scope="module")
def phase1(world: RunnerWorld, spec: CalibrationSpec) -> Phase1Result:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    return run_phase1(world, inputs.decision_dates, Phase1Parameters.from_spec(spec))


@pytest.fixture(scope="module")
def parameters(spec: CalibrationSpec) -> Phase2bParameters:
    return Phase2bParameters.from_spec(spec)


def _doctored(spec: CalibrationSpec, path: str, value: object) -> CalibrationSpec:
    """A copy of the frozen spec with ONE parameter's value replaced."""
    tree = copy.deepcopy(dict(spec.tree))
    node = tree
    parts = path.split(".")
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = {"value": value, "source": "test"}
    return CalibrationSpec(tree=tree, sha256=spec.sha256)


# --------------------------------------------------------------------------- parameter guards
@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("metadata.status", "FROZEN_v1"),
        ("costs.cost_scenario_multipliers", []),
        ("costs.cost_scenario_multipliers", [1, 0]),
        ("costs.borrow_sessions_per_year", 0),
        ("costs.borrow_rate_per_session", "0.5"),
        ("costs.net_result_label", "net of costs"),
        ("portfolios.funded_gross_exposure", 2),
        ("portfolios.labels_never_merged", False),
        ("terminal_events.headline_selects_a_scenario", True),
        ("terminal_events.recovery_scenarios_fraction_of_last_valid_close", []),
        ("terminal_events.recovery_scenarios_fraction_of_last_valid_close", ["2.0"]),
        ("labels.strict_portfolio_label_exposure", False),
        ("labels.end_of_sample_liquidation", "liquidate_at_the_last_close"),
        ("portfolios.funded_research_portfolio_label", "FUNDED"),
        ("portfolios.economic_factor_spread_label", "FUNDED_RESEARCH_PORTFOLIO"),
    ],
)
def test_from_spec_rejects_a_doctored_value(
    spec: CalibrationSpec, path: str, value: object
) -> None:
    with pytest.raises((RunnerError, ValueError)):
        Phase2bParameters.from_spec(_doctored(spec, path, value))


def test_from_spec_rejects_a_rate_that_does_not_match_the_year(spec: CalibrationSpec) -> None:
    with pytest.raises(RunnerError, match="borrow_rate_per_session"):
        Phase2bParameters.from_spec(_doctored(spec, "costs.borrow_rate_per_session", "0.0025/360"))


def test_from_spec_rejects_a_missing_rate_text(spec: CalibrationSpec) -> None:
    with pytest.raises(RunnerError):
        Phase2bParameters.from_spec(_doctored(spec, "costs.borrow_rate_per_session", "banana"))


def test_from_spec_rejects_a_zero_denominator(spec: CalibrationSpec) -> None:
    with pytest.raises(RunnerError, match="divided by zero"):
        Phase2bParameters.from_spec(_doctored(spec, "costs.borrow_rate_per_session", "0.5/0"))


def test_from_spec_rejects_a_label_that_is_not_a_wp3_label(spec: CalibrationSpec) -> None:
    with pytest.raises(RunnerError):
        Phase2bParameters.from_spec(
            _doctored(spec, "portfolios.funded_research_portfolio_label", "FUNDED")
        )
    with pytest.raises(RunnerError):
        Phase2bParameters.from_spec(
            _doctored(spec, "portfolios.economic_factor_spread_label", "FUNDED_RESEARCH_PORTFOLIO")
        )


def test_number_parsers_reject_bad_values() -> None:
    with pytest.raises(RunnerError):
        parse_exact(True)
    with pytest.raises(RunnerError):
        parse_exact(object())
    with pytest.raises(RunnerError):
        parse_exact_number(1.5)  # type: ignore[arg-type]
    with pytest.raises(RunnerError):
        parse_exact_number("")
    with pytest.raises(RunnerError):
        parse_exact_number("1/0")
    with pytest.raises(RunnerError):
        _as_int("1")
    with pytest.raises(RunnerError):
        _as_int(True)
    with pytest.raises(RunnerError):
        _sequence("not a list")
    assert _as_int(3) == 3
    assert _sequence([1, 2]) == [1, 2]


# --------------------------------------------------------------------------- degenerate plans
def test_plan_account_needs_a_decision_date(world: RunnerWorld) -> None:
    empty = Phase1Result(
        spec_sha256="x",
        max_gap_sessions=5,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        months=(),
        stages=(),
        readings=None,  # type: ignore[arg-type]
    )
    with pytest.raises(RunnerError, match="at least one decision date"):
        plan_account(empty, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")


def test_run_phase2b_can_reuse_a_phase1_result(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    spec = load_frozen_calibration_spec(SPEC_PATH)
    result = run_phase2b(
        world,
        inputs.decision_dates,
        Phase1Parameters.from_spec(spec),
        parameters,
        progress=lambda _line: None,
        phase1=phase1,
    )
    assert result.spec_sha256 == parameters.spec_sha256
    assert len(result.accounts) == 36


# --------------------------------------------------------------------------- market data edges
def test_an_asset_without_rows_is_pre_listing(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """A leg name whose first row is after the window start is ``pre_listing``, never 0 (C22)."""
    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    modified = RunnerWorld(
        bars=world.bars.filter(
            ~((world.bars["security_id"] == "DV1") & (world.bars["Date"] < date(2024, 3, 15)))
        ),
        raw_close=world.raw_close,
        keys=world.keys,
        name_of=world.name_of,
        type_decision=world.type_decision,
        identifier_exclusion=world.identifier_exclusion,
        financial_class=world.financial_class,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        first_row_date={key: date(2024, 3, 15) for key in world.keys},
        accepted_splits=world.accepted_splits,
        accepted_split_events=world.accepted_split_events,
    )
    from aiquant.runs.phase2b import build_scenario

    scenario = build_scenario(
        plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    early = next(s for s in scenario.sessions if s.date == "2024-03-01")
    assert early.quotes["DV1"].is_missing
    assert early.quotes["DV1"].missing_reason == "pre_listing"


def test_an_interior_absent_row_is_unknown(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    modified = RunnerWorld(
        bars=world.bars.filter(
            ~((world.bars["security_id"] == "DV1") & (world.bars["Date"] == date(2024, 3, 5)))
        ),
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
    from aiquant.runs.phase2b import build_scenario

    scenario = build_scenario(
        plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    gap = next(s for s in scenario.sessions if s.date == "2024-03-05")
    assert gap.quotes["DV1"].missing_reason == "unknown"


def test_a_usable_zero_close_is_a_quote_not_a_missing_price(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """D104: a sub-cent vendor Close (0.00) is a QUOTE: the position is marked at 0.00."""
    import polars as pl

    from aiquant.runs.phase2b import _close_events, build_scenario, compute_statistics

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    bars = world.bars.with_columns(
        pl.when((pl.col("security_id") == "DV1") & (pl.col("Date") == date(2024, 3, 5)))
        .then(pl.lit(0.0))
        .otherwise(pl.col("Close"))
        .alias("Close")
    )
    modified = dataclasses.replace(world, bars=bars)
    scenario = build_scenario(
        plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    zero = next(s for s in scenario.sessions if s.date == "2024-03-05")
    quote = zero.quotes["DV1"]
    assert quote.is_missing is False
    assert quote.close == 0
    assert quote.open is not None
    assert quote.open > 0
    # the engine marks the position at 0.00 and is never asked to divide by it
    run = run_account(
        plan,
        modified,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.result is not None
    close = {str(e["session"]): e for e in _close_events(run.result)}["2024-03-05"]
    assert close["positions"]["DV1"]["close_price"] == 0
    assert close["positions"]["DV1"]["stale"] is False
    assert close["positions"]["DV1"]["market_value"] == 0
    statistics = compute_statistics(run, precision="exact")
    assert statistics.segments[0].daily_observations > 0


def test_a_usable_zero_open_is_not_tradable(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """D104-R: a raw OPEN of 0.00 cannot price a fill (C03): the session is unusable, never zero."""
    import polars as pl

    from aiquant.runs.phase2b import build_scenario

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    bars = world.bars.with_columns(
        pl.when((pl.col("security_id") == "DV1") & (pl.col("Date") == date(2024, 3, 5)))
        .then(pl.lit(0.0))
        .otherwise(pl.col("Open"))
        .alias("Open")
    )
    modified = dataclasses.replace(world, bars=bars)
    scenario = build_scenario(
        plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    zero = next(s for s in scenario.sessions if s.date == "2024-03-05")
    assert zero.quotes["DV1"].is_missing
    assert zero.quotes["DV1"].missing_reason == "unknown"


def test_a_zero_dividend_is_not_an_event(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    import polars as pl

    from aiquant.runs.phase2b import build_scenario

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    bars = world.bars.with_columns(
        pl.when(pl.col("security_id") == "L01")
        .then(pl.lit(0.0))
        .otherwise(pl.col("Dividend"))
        .alias("Dividend")
    )
    modified = dataclasses.replace(world, bars=bars)
    scenario = build_scenario(
        plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    assert all(d.asset != "L01" for d in scenario.dividends)


def test_a_terminal_event_off_the_window_is_not_declared(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """A name whose data end lies beyond the window has no terminal event inside it."""
    from aiquant.runs.phase2b import _row_presence, build_scenario, terminal_event_session

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    short = AccountPlan(
        factor=plan.factor,
        label=plan.label,
        sessions=plan.sessions[:3],
        assets=plan.assets,
        months=plan.months[:1],
    )
    presence = _row_presence(world, short)
    assert terminal_event_session(short, presence, "TRM1") is None
    scenario = build_scenario(short, world, parameters, multiplier=1, recovery_fraction=Fraction(1))
    assert scenario.terminal_events == ()


# --------------------------------------------------------------------------- helpers
def test_flat_windows_of_an_unsegmented_scenario() -> None:
    """An unsegmented run has no flat segment (and never reaches the segment overlay)."""
    from aiquant.engine.scenario import Asset, CostRate, Quote, Session

    scenario = Scenario(
        name="unsegmented",
        currency="USD",
        starting_cash=Fraction(1_000_000),
        cost_rate=CostRate(Fraction(0), Fraction(0), Fraction(0), Fraction(0)),
        borrow_rate_daily=Fraction(0),
        borrow_data_provenance=None,
        cash_rate_daily=Fraction(0),
        portfolio_label=None,
        assets=(Asset("A", "raw"),),
        sessions=(Session("2024-03-01", {"A": Quote(Fraction(1), Fraction(1), None)}),),
        dividends=(),
        splits=(),
        terminal_events=(),
        targets=(),
        fill_overrides=(),
    )
    assert scenario.segmented is False
    assert _flat_windows(scenario) == ()


def test_worst_week_of_no_observation_is_none() -> None:
    assert _worst_week([]) is None


def test_daily_autocorrelation_edges() -> None:
    assert daily_autocorrelation([Fraction(1), Fraction(2)]) is None
    assert daily_autocorrelation([Fraction(1)] * 5) is None
    value = daily_autocorrelation([Fraction(1), Fraction(2), Fraction(3), Fraction(4)])
    assert value is not None


def test_affected_assets_of_a_raise_at_the_first_session(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    from aiquant.engine.errors import UnsupportedCode, UnsupportedScenarioError
    from aiquant.runs.phase2b import build_scenario

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    scenario = build_scenario(
        plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1), validate=False
    )
    first = plan.sessions[0].isoformat()
    error = UnsupportedScenarioError(UnsupportedCode.U26_EXIT_STILL_BLOCKED_AT_RETRY, "t", first)
    assert affected_assets_for(plan, error, scenario) == ()


def test_a_missing_usable_close_at_a_terminal_event_is_refused(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """The D76 proceeds need a last valid close: without one the run refuses, never guesses."""
    import polars as pl

    from aiquant.runs.phase2b import build_scenario

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    # a MISSING row (not a 0.00 quote, which D104 says is a real price)
    bars = world.bars.with_columns(
        pl.when(pl.col("security_id") == "TRM1")
        .then(pl.lit(0.0))
        .otherwise(pl.col("Close"))
        .alias("Close"),
        pl.when(pl.col("security_id") == "TRM1")
        .then(pl.lit("missing"))
        .otherwise(pl.col("quote_status"))
        .alias("quote_status"),
        pl.when(pl.col("security_id") == "TRM1")
        .then(pl.lit("no_trade"))
        .otherwise(pl.col("missing_reason"))
        .alias("missing_reason"),
    )
    modified = dataclasses.replace(world, bars=bars)
    with pytest.raises(RunnerError, match="no usable raw close"):
        build_scenario(plan, modified, parameters, multiplier=1, recovery_fraction=Fraction(1))


def test_run_account_refuses_a_missing_usable_close(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    import polars as pl

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    bars = world.bars.with_columns(
        pl.when(pl.col("security_id") == "TRM1")
        .then(pl.lit(None, dtype=pl.Float64))
        .otherwise(pl.col("Close"))
        .alias("Close")
    )
    modified = dataclasses.replace(world, bars=bars)
    with pytest.raises(RunnerError):
        run_account(
            plan,
            modified,
            parameters,
            multiplier=1,
            recovery_fraction=Fraction(1),
            precision="exact",
        )


def test_plan_account_needs_the_data_to_reach_the_first_decision(
    phase1: Phase1Result, world: RunnerWorld
) -> None:
    """A decision date after the data end is refused: nothing is extrapolated."""
    from aiquant.runs.errors import RunnerError as _RunnerError

    earlier = dataclasses.replace(world, export_last_date=date(2024, 1, 31))
    with pytest.raises(_RunnerError, match="after the data end"):
        plan_account(earlier and phase1, earlier, "momentum", "FUNDED_RESEARCH_PORTFOLIO")


def test_an_asset_with_no_row_in_the_window_is_pre_listing(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """A leg name with no row at all in the window is ``pre_listing`` and has no terminal event."""
    from aiquant.runs.phase2b import _row_presence, build_scenario, terminal_event_session

    plan = plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    without_dv1 = RunnerWorld(
        bars=world.bars.filter(world.bars["security_id"] != "DV1"),
        raw_close=world.raw_close,
        keys=world.keys,
        name_of=world.name_of,
        type_decision=world.type_decision,
        identifier_exclusion=world.identifier_exclusion,
        financial_class=world.financial_class,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        first_row_date={k: v for k, v in world.first_row_date.items() if world.name_of[k] != "DV1"},
        accepted_splits=world.accepted_splits,
        accepted_split_events=world.accepted_split_events,
    )
    presence = _row_presence(without_dv1, plan)
    assert "DV1" not in presence
    assert terminal_event_session(plan, presence, "DV1") is None
    scenario = build_scenario(
        plan, without_dv1, parameters, multiplier=1, recovery_fraction=Fraction(1)
    )
    session = scenario.sessions[0]
    assert session.quotes["DV1"].is_missing
    assert session.quotes["DV1"].missing_reason == "pre_listing"
    assert all(event.asset != "DV1" for event in scenario.terminal_events)


def test_to_fraction_and_exactify_convert_a_decimal() -> None:
    """D21: ``decimal34`` mode hands back ``Decimal``; the statistics need exact rationals."""
    from decimal import Decimal

    from aiquant.runs.phase2b import exactify, to_fraction

    assert to_fraction(Decimal("0.5")) == Fraction(1, 2)
    assert to_fraction(Fraction(1, 3)) == Fraction(1, 3)
    assert to_fraction(2) == Fraction(2)
    node = {"a": Decimal("1.5"), "b": [{"c": Decimal("2.5")}], "d": "text"}
    assert exactify(node) is node
    assert node["a"] == Fraction(3, 2)
    assert node["b"][0]["c"] == Fraction(5, 2)
    assert node["d"] == "text"
    assert exactify((node,)) == (node,)


def test_decision_of_a_session_that_is_not_an_execution() -> None:
    """A rejection at a close-only session has no decision date (the month cannot be named)."""
    from aiquant.runs.phase2b import _decision_of

    plan = AccountPlan(
        factor="momentum",
        label="FUNDED_RESEARCH_PORTFOLIO",
        sessions=(date(2024, 2, 29), date(2024, 3, 1), date(2024, 3, 4)),
        assets=(),
        months=(),
    )
    assert _decision_of(plan, None) is None
    assert _decision_of(plan, "2024-03-01") is None
    assert _decision_of(plan, "2024-03-04") is None


def test_optional_handles_a_missing_continuity() -> None:
    from aiquant.runs.phase2b import _optional

    assert _optional(None, "final_equity") is None
    assert _optional({"final_equity": Fraction(5)}, "final_equity") == Fraction(5)
    assert _optional({}, "final_equity") is None


def test_a_dividend_on_a_short_leg_is_a_short_contribution(
    phase1: Phase1Result, world: RunnerWorld, parameters: Phase2bParameters
) -> None:
    """C07: a short pays the dividend, so it is a SHORT contribution ([G p.20])."""
    import polars as pl

    from aiquant.runs.phase2b import compute_statistics

    loser = "L01"  # a D1 loser: held short from the 2024-03-01 open
    bars = world.bars.with_columns(
        pl.when((pl.col("security_id") == loser) & (pl.col("Date") == date(2024, 3, 14)))
        .then(pl.lit(0.25))
        .otherwise(pl.col("Dividend"))
        .alias("Dividend")
    )
    modified = dataclasses.replace(world, bars=bars)
    plan = plan_account(phase1, modified, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    run = run_account(
        plan,
        modified,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.result is not None
    statistics = compute_statistics(run, precision="exact")
    baseline_run = run_account(
        plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO"),
        world,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    baseline = compute_statistics(baseline_run, precision="exact")
    first = statistics.segments[0]
    reference = baseline.segments[0]
    # C07: the entitled shares of a short are NEGATIVE, so the cash flow is negative too
    short_dividend = Fraction(1, 4) * _entitled_shares(baseline_run)
    # a short PAYS the dividend (C07), so the added cash flow is exactly negative and lands
    # in the SHORT contribution, while the long dividend is unchanged
    assert short_dividend < 0
    assert first.dividends_total == reference.dividends_total + short_dividend
    # the segment's own price P&L differs after the 2024-04-01 rebalance (the cash changed, so the
    # sizing changed), so only the dividend side is asserted: it is the SHORT's, and negative.


def _entitled_shares(baseline_run: object) -> Fraction:
    """The shares of L01 held at the close before the 2024-03-14 ex-date (C07 entitlement)."""
    from aiquant.runs.phase2b import _close_events

    for event in _close_events(baseline_run.result):
        if str(event["session"]) == "2024-03-13":
            return event["positions"]["L01"]["shares"]
    raise AssertionError("the baseline account has no 2024-03-13 close")


def _fixture_dir(tmp_path: Path, **overrides: object) -> Path:
    """A minimal runner-account fixture directory the loader accepts, plus overrides."""
    import yaml

    directory = tmp_path / "fixture"
    directory.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "securities": [{"id": "AAA"}],
        "split_events_accepted": [],
        "calendar": {"decision_dates": [{"decision_date": "2024-01-31"}]},
        "account_sessions_first": "2024-01-31",
    }
    payload.update(overrides)
    (directory / "00_inputs.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    (directory / "bars.csv").write_text(
        "id,session,open,close,volume,dividend\nAAA,2024-01-31,1.00,1.00,10,\n", encoding="utf-8"
    )
    return directory


def test_account_fixture_loader_rejects_a_bad_split(tmp_path: Path) -> None:
    directory = _fixture_dir(
        tmp_path,
        split_events_accepted=[{"asset": "ZZZ", "effective_date": "2024-01-31", "ratio": 2}],
    )
    with pytest.raises(RunnerError, match="unknown security"):
        load_account_fixture_inputs(directory)
    directory = _fixture_dir(
        tmp_path / "b",
        split_events_accepted=[{"asset": "AAA", "effective_date": "2024-01-31", "ratio": 1}],
    )
    with pytest.raises(RunnerError, match="int >= 2"):
        load_account_fixture_inputs(directory)


def test_account_fixture_loader_needs_its_calendar(tmp_path: Path) -> None:
    import yaml

    directory = _fixture_dir(tmp_path)
    payload = yaml.safe_load((directory / "00_inputs.yaml").read_text("utf-8"))
    del payload["calendar"]
    (directory / "00_inputs.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    with pytest.raises(RunnerError, match="no decision dates"):
        load_account_fixture_inputs(directory)
    payload = yaml.safe_load((directory / "00_inputs.yaml").read_text("utf-8"))
    payload["calendar"] = {"decision_dates": [{"decision_date": "2024-01-31"}]}
    del payload["account_sessions_first"]
    (directory / "00_inputs.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    with pytest.raises(RunnerError, match="account_sessions_first"):
        load_account_fixture_inputs(directory)


def test_a_declared_zero_row_volume_above_zero_is_unknown(
    phase1: Phase1Result, world: RunnerWorld
) -> None:
    """The fixture's own family rule: volume 0 -> ``no_trade``, volume > 0 -> ``unknown``."""
    import polars as pl

    from aiquant.runs.phase2b import AccountFixtureBar

    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    zero = load_account_fixture_inputs(FIXTURE_DIR)
    bars = tuple(
        AccountFixtureBar(
            bar.security_id,
            bar.session,
            bar.open_usd,
            bar.close_usd,
            bar.volume,
            bar.dividend_usd,
        )
        for bar in inputs.bars
    )
    declared = tuple((name, session, 5) for name, session, _volume in inputs.zero_ohlc_volumes)
    with_volume = dataclasses.replace(inputs, zero_ohlc_volumes=declared)
    modified = synthetic_account_world(with_volume, bars)
    rows = modified.bars.filter(
        (pl.col("security_id") == "STL1") & (pl.col("Date") == date(2024, 5, 1))
    )
    assert rows["missing_reason"][0] == "unknown"
    assert rows["missing_detail"][0] == "zero_ohlc_with_positive_volume"
    del zero, phase1, world


def test_factor_month_plans_needs_a_known_factor(phase1: Phase1Result) -> None:
    from aiquant.runs.phase2b import factor_month_plans

    with pytest.raises(RunnerError, match="factor must be one of"):
        factor_month_plans(phase1, "value", "FUNDED_RESEARCH_PORTFOLIO", ())
