"""Unit tests of PB4's stress set, the capacity primitives and the PD13 v2 tolerance application.

Sources: [G p.18] (the cost scenario, capacity, the delay/volume stresses, the adverse-funding
scenario) and [G p.19] (the five project stress scenarios, margin realism, the tolerance record);
PD8/PD10/PD13 v2/PD16 v2/PD20/PD21/PD24/PD27 and the D102 readings. Each rejection path is exercised
(a stress number is never assumed, a residual stream that misses an event is not a comparison).
"""

from __future__ import annotations

from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.costs import (
    CostModel,
    impact_scenarios,
    lot_round_toward_zero,
    participation_cap_notional,
    scenario_arithmetic,
    turnover,
    turnover_cost,
)
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import load_fixture_world, load_ledger_parameters
from aiquant.crypto.ledger.inputs import MarketWorld, parse_instant
from aiquant.crypto.ledger.parity import ParityTolerance
from aiquant.crypto.ledger.tolerance import (
    StreamVerdict,
    ToleranceEvent,
    apply_residual_stream,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PB4_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb4"


@pytest.fixture(scope="module")
def parameters() -> Any:
    return load_ledger_parameters(SPEC_PATH)


@pytest.fixture(scope="module")
def world() -> MarketWorld:
    return load_fixture_world(PB4_FIXTURE_DIR).world


# ----------------------------------------------------------------------------------- cost model
def test_cost_model_double_charge_and_fees(parameters: Any) -> None:
    """Fees on filled notional only; no double charge when the price already carries spread."""
    model = CostModel.from_parameters(parameters)
    full = model.fill_cost(instrument_id="X", fill_notional=Fraction(10_000))
    # 10,000 x 5 bp = 5.00 fee, x 2 bp = 2.00 half-spread, x 3 bp = 3.00 impact, 10 bp = 10.00
    assert (full.fee, full.half_spread, full.slippage_impact, full.total) == (
        Fraction(5),
        Fraction(2),
        Fraction(3),
        Fraction(10),
    )
    assert full.rate_per_side == Fraction(1, 1000)
    assert full.spread_impact_charged is True
    inside = model.fill_cost(
        instrument_id="X", fill_notional=Fraction(10_000), spread_impact_already_in_price=True
    )
    assert inside.total == inside.fee == Fraction(5)
    assert inside.half_spread == 0
    assert inside.slippage_impact == 0
    assert inside.spread_impact_charged is False
    partial = model.fill_cost(instrument_id="X", fill_notional=Fraction(1_000))
    assert partial.total == Fraction(1)  # pro rata on the FILLED notional (PD9)
    doubled = model.fill_cost(instrument_id="X", fill_notional=Fraction(10_000), multiplier=2)
    assert doubled.total == Fraction(20)
    assert model.fill_cost(instrument_id="X", fill_notional=Fraction(0)).total == 0
    assert model.label == "declared conservative cost scenario"  # costs.cost_scenario_label
    assert "maker" in model.maker_rebate


def test_cost_model_rejections(parameters: Any) -> None:
    """A negative notional, a bad multiplier and a bad equity refuse."""
    model = CostModel.from_parameters(parameters)
    with pytest.raises(InputError, match="negative"):
        model.fill_cost(instrument_id="X", fill_notional=Fraction(-1))
    with pytest.raises(InputError, match="cost multiplier"):
        model.rate_per_side(7)
    with pytest.raises(InputError, match="multiplier"):
        model.rate_per_side(True)  # type: ignore[arg-type]
    with pytest.raises(InputError, match="positive account equity"):
        scenario_arithmetic(model=model, equity_usd=Fraction(0), traded_notional_usd=Fraction(1))
    with pytest.raises(InputError, match="traded notional"):
        scenario_arithmetic(model=model, equity_usd=Fraction(1), traded_notional_usd=Fraction(-1))


def test_turnover_and_capacity_primitives(parameters: Any) -> None:
    """[G p.18]'s turnover definition, the participation cap and the lot rounding."""
    model = CostModel.from_parameters(parameters)
    assert turnover(
        pretrade_weights={"A": Fraction(1, 10)}, target_weights={"A": Fraction(-1, 10)}
    ) == Fraction(1, 5)
    assert turnover(
        pretrade_weights={"A": Fraction(1, 10), "B": Fraction(-1, 10)},
        target_weights={"B": Fraction(-1, 10), "C": Fraction(1, 10)},
    ) == Fraction(1, 5)
    assert turnover(pretrade_weights={}, target_weights={}) == 0
    cost = turnover_cost(
        model=model,
        pretrade_weights={"A": Fraction(1, 10)},
        target_weights={"A": Fraction(-1, 10)},
        equity=Fraction(100_000),
    )
    assert cost.cost_usd == Fraction(20)
    assert cost.per_asset["A"] == Fraction(20)
    assert cost.turnover == Fraction(1, 5)
    assert cost.equity == Fraction(100_000)
    with pytest.raises(InputError, match="negative"):
        turnover_cost(model=model, pretrade_weights={}, target_weights={}, equity=Fraction(-1))
    cap = participation_cap_notional(
        median_hourly_quote_volume=Fraction(24_000_000), participation_max=Fraction(1, 1000)
    )
    assert cap.cap_notional_usd == Fraction(24_000)
    assert "PD27" in cap.label
    with pytest.raises(InputError, match="negative"):
        participation_cap_notional(
            median_hourly_quote_volume=Fraction(-1), participation_max=Fraction(1, 1000)
        )
    with pytest.raises(InputError, match="participation limit"):
        participation_cap_notional(
            median_hourly_quote_volume=Fraction(1), participation_max=Fraction(2)
        )
    exact = lot_round_toward_zero(Fraction(166, 10), Fraction(1, 10))
    assert exact.rounded == Fraction(83, 5)
    assert exact.remainder == 0
    down = lot_round_toward_zero(Fraction(1666, 100), Fraction(1, 10))
    assert down.rounded == Fraction(83, 5)
    assert down.remainder == Fraction(3, 50)
    negative = lot_round_toward_zero(Fraction(-833, 100), Fraction(1, 10))
    assert negative.rounded == Fraction(-83, 10)
    assert negative.remainder == Fraction(3, 100)
    with pytest.raises(InputError, match="lot step"):
        lot_round_toward_zero(Fraction(1), Fraction(0))


def test_impact_scenarios_keys_and_units(parameters: Any) -> None:
    """The Y sensitivity: scenario coefficients from the spec, exact radicands, bp scaling."""
    estimates = impact_scenarios(
        parameters=parameters,
        order_notional=Fraction(8_000_000),
        daily_volume=Fraction(1_000_000_000),
        daily_volatility=Fraction(3, 100),
    )
    assert set(estimates) == {"0.5", "1", "2"}
    assert [e.coefficient_y for e in estimates.values()] == [
        Fraction(1, 2),
        Fraction(1),
        Fraction(2),
    ]
    half = estimates["0.5"]
    assert half.radicand == Fraction(1, 125)
    assert half.as_radical_mapping() == {
        "coefficient": "3/5000",
        "radicand": "5",
        "decimal": "0.001341640786499873817845504",
    }
    assert half.bp_decimal() == "13.41640786499873817845504"
    assert half.exact_square_bp == half.exact_square * 10_000**2
    with pytest.raises(InputError, match="daily volume"):
        impact_scenarios(
            parameters=parameters,
            order_notional=Fraction(1),
            daily_volume=Fraction(0),
            daily_volatility=Fraction(1, 100),
        )
    with pytest.raises(InputError, match="must not be negative"):
        impact_scenarios(
            parameters=parameters,
            order_notional=Fraction(-1),
            daily_volume=Fraction(1),
            daily_volatility=Fraction(1, 100),
        )


# ------------------------------------------------------------------------------------- stresses
def test_dislocation_and_depeg() -> None:
    """The mark/trade dislocation and the collateral depeg publish both figures."""
    outcome = risk_policy.mark_trade_dislocation(
        position=Fraction(1, 5),
        entry_price=Fraction(30_000),
        trade_price=Fraction(29_000),
        mark_price=Fraction(32_000),
        wallet=Fraction(99_994),
    )
    assert outcome.equity_marked == Fraction(100_394)
    assert outcome.equity_at_trade_close == Fraction(99_794)
    assert outcome.marking_sensitivity == Fraction(600)
    assert outcome.variance_margin_requirement == Fraction(1, 80) * Fraction(1, 5) * 32_000
    assert "frequency claim" in outcome.label
    with pytest.raises(InputError, match="positive"):
        risk_policy.mark_trade_dislocation(
            position=Fraction(1),
            entry_price=Fraction(0),
            trade_price=Fraction(1),
            mark_price=Fraction(1),
            wallet=Fraction(1),
        )
    depeg = risk_policy.collateral_depeg_outcome(
        collateral_native=Fraction(65_000),
        spot_leg_native=Fraction(50_000),
        depeg_factor=Fraction(19, 20),
    )
    assert depeg.collateral_depegged_usd == Fraction(61_750)
    assert depeg.loss_usd == Fraction(3_250)
    assert depeg.loss_fraction == Fraction(13, 460)
    assert depeg.total_committed_at_par_usd == Fraction(115_000)
    assert "not automatically a USD return" in depeg.currency_limitation
    zero = risk_policy.collateral_depeg_outcome(
        collateral_native=Fraction(0), spot_leg_native=Fraction(0), depeg_factor=Fraction(1, 2)
    )
    assert zero.loss_fraction == 0
    with pytest.raises(InputError, match="not be negative"):
        risk_policy.collateral_depeg_outcome(
            collateral_native=Fraction(-1), spot_leg_native=Fraction(0), depeg_factor=Fraction(1)
        )
    with pytest.raises(InputError, match="depeg factor"):
        risk_policy.collateral_depeg_outcome(
            collateral_native=Fraction(1), spot_leg_native=Fraction(0), depeg_factor=Fraction(0)
        )


def test_funding_path_and_adverse_scenario() -> None:
    """Several settlements at their actual rates; the adverse scenario is separate (never x2)."""
    instants = [
        parse_instant("2026-08-29T00:00:00.000Z"),
        parse_instant("2026-08-29T08:00:00.000Z"),
        parse_instant("2026-08-30T00:00:00.000Z"),
    ]
    path = risk_policy.funding_path(
        quantity=Fraction(-10_000),
        entry_price=Fraction(2),
        settlements=list(
            zip(
                instants,
                [Fraction(3, 10_000), Fraction(3, 10_000), Fraction(-3, 1000)],
                strict=True,
            )
        ),
        starting_wallet=Fraction(99_980),
        settlement_marks=[Fraction(2)] * 3,
    )
    assert [row.charged for row in path] == [Fraction(-6), Fraction(-6), Fraction(60)]
    assert [row.wallet_after for row in path] == [
        Fraction(99_986),
        Fraction(99_992),
        Fraction(99_932),
    ]
    assert path[-1].cumulative_charged == Fraction(48)
    assert path[-1].equity == path[-1].wallet_after
    with pytest.raises(InputError, match="one settlement mark"):
        risk_policy.funding_path(
            quantity=Fraction(1),
            entry_price=Fraction(1),
            settlements=list(zip(instants, [Fraction(1, 1000)] * 3, strict=True)),
            starting_wallet=Fraction(1),
            settlement_marks=[Fraction(1)],
        )
    scenario = risk_policy.adverse_funding_scenario(
        quantity=Fraction(-10_000),
        settlement_mark_price=Fraction(2),
        typical_rate=Fraction(3, 10_000),
        adverse_rate=Fraction(-3, 1000),
    )
    assert scenario.magnitude_multiple == 10
    assert scenario.payment_increase == Fraction(66)
    assert scenario.receiver_flipped is True
    assert scenario.refused_signed_doubling_charged == Fraction(-12)
    assert scenario.refuses_doubling is True
    with pytest.raises(InputError, match="positive"):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(0),
            typical_rate=Fraction(1, 1000),
            adverse_rate=Fraction(-1, 1000),
        )
    with pytest.raises(InputError, match="exceed"):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(1),
            typical_rate=Fraction(1, 1000),
            adverse_rate=Fraction(-1, 1000),
            magnitude_multiple=Fraction(1),
        )
    with pytest.raises(InputError, match="nonzero"):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(1),
            typical_rate=Fraction(0),
            adverse_rate=Fraction(-1, 1000),
        )
    with pytest.raises(InputError, match="x the typical"):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(1),
            typical_rate=Fraction(1, 1000),
            adverse_rate=Fraction(-2, 1000),
        )


def test_carry_capital_refusals(parameters: Any) -> None:
    """The carry's own rejections and the adverse move's sign rule."""
    with pytest.raises(InputError, match="positive starting equity"):
        risk_policy.carry_open(
            starting_equity=Fraction(0),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )
    with pytest.raises(InputError, match="prices must be positive"):
        risk_policy.carry_open(
            starting_equity=Fraction(100),
            spot_reference_price=Fraction(0),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )
    with pytest.raises(InputError, match="rounds to zero"):
        risk_policy.carry_open(
            starting_equity=Fraction(1),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(10),
            perp_lot_step=Fraction(10),
            cost_rate=Fraction(0),
        )
    opening = risk_policy.carry_open(
        starting_equity=Fraction(100_000),
        spot_reference_price=Fraction(100),
        perp_reference_price=Fraction(100),
        spot_lot_step=Fraction(1, 1000),
        perp_lot_step=Fraction(1, 1000),
        cost_rate=Fraction(1, 1000),
    )
    with pytest.raises(InputError, match="positive prices"):
        risk_policy.carry_adverse_move(
            opening=opening, entry_price=Fraction(0), adverse_mark=Fraction(1)
        )
    with pytest.raises(InputError, match="adverse move"):
        risk_policy.carry_adverse_move(
            opening=opening, entry_price=Fraction(100), adverse_mark=Fraction(90)
        )
    assert opening.committed_capital == Fraction(115_000)
    assert opening.spot_position == opening.capital.matched_quantity
    assert opening.perp_position == -opening.capital.matched_quantity


# ----------------------------------------------------------------- delay / volume / untradeable
def test_delay_volume_and_untradeable(world: MarketWorld, parameters: Any) -> None:
    """The +1-bar delay, the halved-volume world and the untradeable hour."""
    decision = parse_instant("2026-08-30T00:00:00.000Z")
    assert risk_policy.fill_instant(decision) - decision == timedelta(hours=1)
    assert risk_policy.fill_instant(decision, extra_bars=2) - decision == timedelta(hours=3)
    with pytest.raises(InputError, match="extra delay"):
        risk_policy.fill_instant(decision, extra_bars=-1)
    ccc = next(i for i in world.instrument_ids() if world.instrument(i).symbol == "CCCUSDT")
    halved = risk_policy.volume_scaled_world(world, Fraction(1, 3))
    assert halved.bars_of(ccc)[0].volume == world.bars_of(ccc)[0].volume / 3
    assert halved.funding_rows_of(ccc) == world.funding_rows_of(ccc)
    assert halved.mark_bars_of(ccc) == world.mark_bars_of(ccc)
    with pytest.raises(InputError, match="volume factor"):
        risk_policy.volume_scaled_world(world, Fraction(-1))
    first = risk_policy.first_capacity_instant(
        world, ccc, after=parse_instant("2026-08-28T01:00:00.000Z")
    )
    assert first == parse_instant("2026-08-28T07:00:00.000Z")
    assert (
        risk_policy.first_capacity_instant(
            world, ccc, after=parse_instant("2026-09-30T00:00:00.000Z")
        )
        is None
    )
    outcome = risk_policy.untradeable_held_asset_outcome(
        world=world,
        instrument_id=ccc,
        held_quantity=Fraction(50),
        entry_price=Fraction(120),
        starting_wallet=Fraction(99_994),
        decision_instant_utc=parse_instant("2026-08-28T00:00:00.000Z"),
        fill_instant_utc=parse_instant("2026-08-28T01:00:00.000Z"),
        target_weight=Fraction(0),
    )
    assert outcome.reason.value == "no_trade"
    assert outcome.position == Fraction(50)
    assert outcome.fee == 0
    assert outcome.filled_quantity == 0
    assert outcome.equity == Fraction(99_994)
    assert outcome.stale_flag is True
    assert outcome.auto_retry is False
    assert outcome.first_capacity_instant_utc == parse_instant("2026-08-28T07:00:00.000Z")
    assert "stale flag" in outcome.detail
    # a tradeable hour is refused: this is not the untradeable case
    with pytest.raises(InputError, match="not the untradeable held asset case"):
        risk_policy.untradeable_held_asset_outcome(
            world=world,
            instrument_id=ccc,
            held_quantity=Fraction(50),
            entry_price=Fraction(120),
            starting_wallet=Fraction(99_994),
            decision_instant_utc=parse_instant("2026-08-27T00:00:00.000Z"),
            fill_instant_utc=parse_instant("2026-08-27T01:00:00.000Z"),
            target_weight=Fraction(0),
        )


def test_parameter_free_stress_scenarios(parameters: Any) -> None:
    """The five [G p.19] scenarios stay declared inputs (PB3's generic path) and refuse silently."""
    inputs = risk_policy.stress_scenarios(parameters={"depeg_factor": Fraction(19, 20)})
    assert set(inputs) == {
        "30_percent_overnight_move",
        "mark_trade_price_dislocation",
        "negative_funding_spike",
        "untradeable_held_asset",
        "collateral_depeg",
    }
    assert inputs["collateral_depeg"].value("depeg_factor") == Fraction(19, 20)
    with pytest.raises(InputError, match="was not declared"):
        inputs["collateral_depeg"].value("move_fraction")


# ----------------------------------------------------------------------------------- tolerance
def _events() -> list[ToleranceEvent]:
    return [
        ToleranceEvent(
            index=1,
            kind="fill",
            instrument_id="A",
            price=Fraction(31_000),
            equity=Fraction(100_000),
            lot_step=Fraction(1, 1000),
            rounding_event=True,
            time_utc=parse_instant("2026-08-30T00:00:00.000Z"),
        ),
        ToleranceEvent(
            index=2,
            kind="mark",
            instrument_id="B",
            price=Fraction(2),
            equity=Fraction(100_000),
            lot_step=Fraction(1),
            rounding_event=False,
            time_utc=parse_instant("2026-08-30T01:00:00.000Z"),
        ),
    ]


def test_tolerance_application_verdicts(parameters: Any) -> None:
    """PASS / FAIL (the materiality cap) / BLOCK (an unexplained residual) and the record."""
    tolerance = ParityTolerance.from_parameters(parameters)
    passing = apply_residual_stream(
        name="pass",
        events=_events(),
        residuals=[Fraction(1, 2), Fraction(0)],
        tolerance=tolerance,
    )
    assert passing.verdict is StreamVerdict.PASS
    assert passing.total_residual == Fraction(1, 2)
    assert passing.largest_single_event_index == 1
    assert passing.applied_total_tolerance == Fraction(10)  # 1 bp x 100,000 mean equity
    assert passing.sum_of_bounds == Fraction(62) + Fraction(4)  # 2 x lot x price per event
    assert passing.per_event_bounds_satisfied is True
    assert passing.cap_exceeded is False
    assert passing.blocks_promotion is False
    assert passing.as_mapping()["verdict"] == "PASS"
    assert passing.residuals == (Fraction(1, 2), Fraction(0))
    assert passing.largest_single_event_residual == Fraction(1, 2)
    assert passing.unexplained_events == ()
    assert passing.bound_exceeded_events == ()

    failing = apply_residual_stream(
        name="fail_cap",
        events=_events(),
        residuals=[Fraction(20), Fraction(0)],
        tolerance=tolerance,
    )
    assert failing.verdict is StreamVerdict.FAIL
    assert failing.cap_exceeded is True
    assert failing.per_event_bounds_satisfied is True

    blocked = apply_residual_stream(
        name="block",
        events=_events(),
        residuals=[Fraction(0), Fraction(1)],
        tolerance=tolerance,
    )
    assert blocked.verdict is StreamVerdict.BLOCK
    assert blocked.blocks_promotion is True
    assert blocked.unexplained_events == (2,)
    # a nonzero residual at a non-rounding event blocks even inside its bound (D85/D102 read as the
    # fixture applies it); the bound-level flags stay published for the record
    assert blocked.bound_exceeded_events == ()
    assert blocked.cap_exceeded is False

    with pytest.raises(InputError, match="no events"):
        apply_residual_stream(name="empty", events=[], residuals=[], tolerance=tolerance)
    with pytest.raises(InputError, match="residuals"):
        apply_residual_stream(
            name="mismatch", events=_events(), residuals=[Fraction(0)], tolerance=tolerance
        )
    with pytest.raises(InputError, match="negative residual"):
        apply_residual_stream(
            name="negative",
            events=_events(),
            residuals=[Fraction(-1), Fraction(0)],
            tolerance=tolerance,
        )
    with pytest.raises(InputError, match="repeats an event index"):
        apply_residual_stream(
            name="duplicate",
            events=[_events()[0], _events()[0]],
            residuals=[Fraction(0), Fraction(0)],
            tolerance=tolerance,
        )
    with pytest.raises(InputError, match="positive price"):
        ToleranceEvent(
            index=1,
            kind="fill",
            instrument_id="A",
            price=Fraction(0),
            equity=Fraction(1),
            lot_step=Fraction(1),
            rounding_event=True,
        )
    with pytest.raises(InputError, match="lot step"):
        ToleranceEvent(
            index=1,
            kind="fill",
            instrument_id="A",
            price=Fraction(1),
            equity=Fraction(1),
            lot_step=Fraction(0),
            rounding_event=True,
        )
