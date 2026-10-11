"""Unit tests of the PB3/PB4 policy layer: costs, risk, the margin hook, stresses and parity.

Sources: [G p.18] (costs, capacity, the turnover example), [G p.19] (fixed limits, the volatility
target, margin realism, the five stress scenarios), PD10/PD11/PD16/PD21/PD27 and the D102 readings
(the caps order, the sqrt(365) population scalar, the 1/80 maintenance margin, the rounding-event
definition). The PB4 hand fixtures (``tests/fixtures/hand/pb4``, that layer's consumers) are read
where they pin the same arithmetic, so a divergence between this layer and its consumer surfaces
here rather than in PB4's work package.
"""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto import ledger_cli
from aiquant.crypto.ledger import funding as funding_math
from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.costs import (
    CostModel,
    FillPriceBasis,
    execution_cost,
    impact_estimate,
    impact_scenario_coefficients,
    turnover,
    turnover_cost,
)
from aiquant.crypto.ledger.errors import InputError, MissingObservationError, ParityBlockedError
from aiquant.crypto.ledger.fixture_world import (
    load_fixture_world,
    load_ledger_parameters,
    manifest_problems,
)
from aiquant.crypto.ledger.inputs import (
    LedgerParameters,
    MarketWorld,
    SettlementMarkConvention,
    parse_instant,
)
from aiquant.crypto.ledger.parity import (
    ParitySample,
    ParityTolerance,
    difference_decomposition,
    evaluate_parity,
    parity_sample,
    residual_by_field,
    summarize_largest,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PB3_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb3"
PB4_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb4"
PB5_CARRY_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb5" / "03_carry_condition.yaml"


def parameters() -> LedgerParameters:
    """The frozen crypto spec's ledger parameters."""
    return load_ledger_parameters(SPEC_PATH)


def number(value: Any) -> Fraction:
    """The exact fraction of a fixture number node."""
    if isinstance(value, dict):
        return Fraction(str(value["fraction"]))
    return Fraction(str(value))


def pb4_document(name: str) -> dict[str, Any]:
    """One PB4 fixture YAML file (that layer's frozen readings, D102)."""
    loaded = yaml.safe_load((PB4_FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


# ------------------------------------------------------------------------------------------ costs
def test_cost_model_from_the_frozen_spec() -> None:
    """The 10 bp scenario is read from the spec, never re-chosen here (PD10)."""
    model = CostModel.from_parameters(parameters())
    assert model.total_bp_per_side == Fraction(10)
    assert model.rate_per_side(1) == Fraction(1, 1000)
    assert model.rate_per_side(2) == Fraction(2, 1000)
    assert model.rate_per_side(3) == Fraction(3, 1000)
    assert dict(model.cost_scenarios()).keys() == {"1x", "2x", "3x"}
    assert model.maker_rebate.startswith("none")
    with pytest.raises(InputError):
        model.rate_per_side(4)
    with pytest.raises(InputError):
        model.fill_cost(instrument_id="x", fill_notional=Fraction(-1))


def test_fill_cost_components_and_no_double_charge() -> None:
    """[G p.18]: fee + half-spread + impact of fill notional; never twice when in the price."""
    model = CostModel.from_parameters(parameters())
    charged = model.fill_cost(instrument_id="AAA", fill_notional=Fraction(10_000))
    assert charged.fee == Fraction(5)
    assert charged.half_spread == Fraction(2)
    assert charged.slippage_impact == Fraction(3)
    assert charged.total == Fraction(10)
    assert charged.rate_per_side == Fraction(1, 1000)
    assert charged.spread_impact_charged is True
    in_price = execution_cost(
        model=model,
        instrument_id="AAA",
        fill_notional=Fraction(10_000),
        basis=FillPriceBasis.FILL_PRICE_ALREADY_INCLUDES_SPREAD_IMPACT,
    )
    assert in_price.total == Fraction(5)
    assert in_price.spread_impact_charged is False
    assert in_price.rate_per_side == Fraction(5, 10_000)
    zero = model.fill_cost(instrument_id="AAA", fill_notional=Fraction(0))
    assert zero.total == 0
    assert zero.rate_per_side == 0


def test_turnover_definition_and_cost() -> None:
    """[G p.18]: +10 % -> -10 % trades 20 % of equity; entrants and exits count."""
    pretrade = {"AAA": Fraction(1, 10), "BBB": Fraction(-1, 10)}
    target = {"AAA": Fraction(-1, 10), "BBB": Fraction(1, 10)}
    assert turnover(pretrade_weights=pretrade, target_weights=target) == Fraction(2, 5)
    # an exit (12 % -> 0) and an entrant (0 -> -2 %) trade 14 % of equity
    entrant = {"AAA": Fraction(12, 100)}
    flat = {"AAA": Fraction(0), "BBB": Fraction(-2, 100)}
    assert turnover(pretrade_weights=entrant, target_weights=flat) == Fraction(14, 100)
    assert turnover(pretrade_weights={}, target_weights={"AAA": Fraction(1, 10)}) == (
        Fraction(1, 10)
    )
    model = CostModel.from_parameters(parameters())
    cost = turnover_cost(
        model=model,
        pretrade_weights=pretrade,
        target_weights=target,
        equity=Fraction(100_000),
    )
    assert cost.turnover == Fraction(2, 5)
    assert cost.cost_usd == Fraction(40)
    assert cost.rate_per_side == Fraction(1, 1000)
    assert sum(cost.per_asset.values()) == Fraction(40)
    stress = turnover_cost(
        model=model,
        pretrade_weights=pretrade,
        target_weights=target,
        equity=Fraction(100_000),
        multiplier=3,
    )
    assert stress.cost_usd == Fraction(120)
    with pytest.raises(InputError):
        turnover_cost(
            model=model,
            pretrade_weights=pretrade,
            target_weights=target,
            equity=Fraction(-1),
        )


def test_impact_estimate_is_exact_up_to_one_root() -> None:
    """[G p.18]'s impact sensitivity: scenario coefficients, exact radicand, one square root."""
    estimate = impact_estimate(
        coefficient_y=Fraction(1),
        daily_volatility=Fraction(3, 100),
        order_notional=Fraction(8_000_000),
        daily_volume=Fraction(1_000_000_000),
    )
    assert estimate.radicand == Fraction(8, 1000)
    assert estimate.exact_square == Fraction(9, 10_000) * Fraction(8, 1000)
    # the published 25-digit decimals of sqrt(0.0072) and its bp form
    assert estimate.decimal.startswith("0.002683281572999747635691008")
    assert estimate.bp_decimal().startswith("26.832815729997476356910")
    assert estimate.significant_digits == 25
    half = impact_estimate(
        coefficient_y=Fraction(1, 2),
        daily_volatility=Fraction(3, 100),
        order_notional=Fraction(8_000_000),
        daily_volume=Fraction(1_000_000_000),
    )
    assert half.exact_square == estimate.exact_square / 4
    with pytest.raises(InputError):
        impact_estimate(
            coefficient_y=Fraction(1),
            daily_volatility=Fraction(1),
            order_notional=Fraction(1),
            daily_volume=Fraction(0),
        )
    with pytest.raises(InputError):
        impact_estimate(
            coefficient_y=Fraction(1),
            daily_volatility=Fraction(1),
            order_notional=Fraction(-1),
            daily_volume=Fraction(1),
        )
    assert impact_scenario_coefficients(parameters()) == (
        Fraction(1, 2),
        Fraction(1),
        Fraction(2),
    )


def test_pb4_turnover_fixture_arithmetic() -> None:
    """The PB4 turnover fixture's four cases (A) reproduce through this layer."""
    doc = pb4_document("01_turnover.yaml")
    model = CostModel.from_parameters(parameters())
    equity = number(doc["equity"])
    for key, section in doc["sections"].items():
        pretrade = {name: number(row) for name, row in section["pretrade"].items()}
        target = {name: number(row) for name, row in section["target"].items()}
        assert turnover(pretrade_weights=pretrade, target_weights=target) == number(
            section["turnover"]
        ), key
        cost = turnover_cost(
            model=model, pretrade_weights=pretrade, target_weights=target, equity=equity
        )
        assert cost.cost_usd == number(section["cost_penalty_usd"]["1x"]), key
        for multiplier, label in ((2, "2x"), (3, "3x")):
            scaled = turnover_cost(
                model=model,
                pretrade_weights=pretrade,
                target_weights=target,
                equity=equity,
                multiplier=multiplier,
            )
            assert scaled.cost_usd == number(section["cost_penalty_usd"][label]), (key, label)


# ------------------------------------------------------------------------------------------- risk
def test_risk_limits_per_book() -> None:
    """[G p.19]/PD21: each book's gross target, the hard cap and its leg rule; unknown refuses."""
    params = parameters()
    xsmom = risk_policy.RiskLimits.for_book("xsmom", params)
    assert xsmom.gross_target == Fraction(1)
    assert xsmom.instrument_weight_max == Fraction(1, 10)
    assert xsmom.leg_weight_max == Fraction(1, 2)  # the cross-sectional "0.5 per side" rule
    trend = risk_policy.RiskLimits.for_book("trend", params)
    assert trend.gross_target == Fraction(98, 100)
    assert trend.cash_buffer_fraction == Fraction(2, 100)
    assert trend.leg_weight_max is None  # directional: instrument cap + gross target only
    carry = risk_policy.RiskLimits.for_book("carry", params)
    assert carry.gross_target == Fraction(1)
    assert carry.leg_weight_max is None  # PD16 v2's matched legs, not a caps-pipeline rule
    with pytest.raises(InputError):
        risk_policy.RiskLimits.for_book("nope", params)


def test_scale_to_gross_and_book_arithmetic() -> None:
    """A proportional gross scale keeps the shape; a flat book cannot be scaled."""
    book = risk_policy.book_of({"AAA": Fraction(12, 100), "BBB": Fraction(-8, 100)})
    assert book.gross == Fraction(1, 5)
    assert book.net == Fraction(1, 25)
    assert book.unallocated == Fraction(4, 5)
    scaled = risk_policy.scale_to_gross({"AAA": Fraction(12, 100)}, Fraction(98, 100))
    assert scaled.gross == Fraction(98, 100)
    with pytest.raises(InputError):
        risk_policy.scale_to_gross({"AAA": Fraction(0)}, Fraction(1))
    with pytest.raises(InputError):
        risk_policy.scale_to_gross({"AAA": Fraction(1)}, Fraction(-1))
    assert risk_policy.book_fields(book)["gross"] == Fraction(1, 5)


def test_caps_order_and_excess_to_cash() -> None:
    """D102's frozen order: instrument -> leg -> gross, no redistribution, excess to cash."""
    params = parameters()
    limits = risk_policy.RiskLimits.for_book("xsmom", params)
    # (i) the instrument cap runs first (D102): 0.60 -> 0.10, the excess stays cash
    first = risk_policy.apply_caps({"AAA": Fraction(6, 10), "BBB": Fraction(-5, 10)}, limits)
    assert first.after_instrument_cap.weights["AAA"] == Fraction(1, 10)
    assert first.after_instrument_cap.weights["BBB"] == Fraction(-1, 10)
    # the instrument excess is (0.60 - 0.10) + (0.50 - 0.10) = 0.90, kept in cash
    assert first.instrument_excess == Fraction(9, 10)
    assert first.final.gross == Fraction(1, 5)
    # (ii) the trend book's instrument -> leg -> gross pipeline: the instrument cap is inert on this
    # book, the leg stage is a no-op ([G p.19]'s "±0.5 per side" is the cross-sectional rule), and
    # the gross stage scales the 1.10 book to the PD21 target 0.98 with the excess to cash
    trend = risk_policy.RiskLimits.for_book("trend", params)
    book = {f"I{i}": Fraction(1, 10) for i in range(6)}
    book.update({f"J{i}": Fraction(-1, 10) for i in range(5)})
    pipeline = risk_policy.apply_caps(book, trend)
    assert pipeline.after_instrument_cap.gross == Fraction(11, 10)
    assert pipeline.after_leg_cap.gross == Fraction(11, 10)
    assert pipeline.after_leg_cap.weights["I0"] == Fraction(1, 10)
    assert pipeline.leg_excess == 0
    assert pipeline.scale_factors["leg"] == 1
    assert pipeline.final.gross == Fraction(98, 100)
    assert pipeline.final.weights["I0"] == Fraction(49, 550)
    assert pipeline.scale_factors["gross"] == Fraction(49, 55)
    assert pipeline.realized_gross == Fraction(98, 100)
    assert pipeline.excess_to_cash == Fraction(3, 25)
    assert pipeline.as_mapping()["final_gross"].startswith("0.98")
    # (ii) an instrument above 10 % is capped and the excess stays cash (no redistribution)
    capped = risk_policy.apply_caps(
        {"AAA": Fraction(12, 100), "BBB": Fraction(-8, 100), "CCC": Fraction(-10, 100)}, limits
    )
    assert capped.after_instrument_cap.weights["AAA"] == Fraction(1, 10)
    assert capped.instrument_excess == Fraction(2, 100)
    assert capped.after_instrument_cap.gross == Fraction(28, 100)
    assert capped.final.gross == Fraction(28, 100)
    # (iii) a leg above 0.5 is scaled to the leg cap when the instrument cap does not bind first
    leg_limits = dataclasses.replace(
        limits, instrument_weight_max=Fraction(1), gross_target=Fraction(1)
    )
    leg = risk_policy.apply_caps(
        {"AAA": Fraction(35, 100), "CCC": Fraction(25, 100), "BBB": Fraction(-1, 2)}, leg_limits
    )
    assert leg.after_leg_cap.weights["AAA"] == Fraction(7, 24)
    assert leg.after_leg_cap.weights["CCC"] == Fraction(5, 24)
    assert leg.leg_excess == Fraction(1, 10)
    assert leg.after_leg_cap.gross == Fraction(1)
    assert risk_policy.CAPS_ORDER == ("instrument", "leg", "gross")
    with pytest.raises(InputError):
        risk_policy.apply_caps({"AAA": Fraction(1)}, limits, vol_scalar=Fraction(-1))


def test_trend_book_is_not_leg_capped() -> None:
    """PB5 escalation 6: a trend target above 0.5 is instrument-capped (0.10) and gross-scaled.

    [G p.19]'s "±0.5 per side" governs the cross-sectional long-short baseline; the trend book is
    directional and obeys the instrument cap, the PD21 buffered gross target and the vol scalar.
    """
    params = parameters()
    limits = risk_policy.RiskLimits.for_book("trend", params)
    assert limits.leg_weight_max is None
    # one instrument's target sits above 0.5 (0.55); nine more sit at the 0.10 instrument cap
    book = {"AAA": Fraction(55, 100)}
    book.update({f"I{index}": Fraction(1, 10) for index in range(9)})
    pipeline = risk_policy.apply_caps(book, limits)
    # the instrument cap pulls 0.55 to 0.10 (excess to cash); the other weights are already at 0.10
    assert pipeline.after_instrument_cap.weights["AAA"] == Fraction(1, 10)
    assert pipeline.instrument_excess == Fraction(45, 100)
    # no leg cap: the 1.00 long leg is NOT scaled to 0.5, the leg stage is a no-op
    assert pipeline.after_leg_cap.gross == Fraction(1)
    assert pipeline.after_leg_cap.weights["AAA"] == Fraction(1, 10)
    assert pipeline.leg_excess == 0
    assert pipeline.scale_factors["leg"] == 1
    # the gross stage scales the 1.00 book to the PD21 target: every weight becomes 0.10 x 0.98
    assert pipeline.scale_factors["gross"] == Fraction(98, 100)
    assert pipeline.final.gross == Fraction(98, 100)
    assert pipeline.final.weights["AAA"] == Fraction(49, 500)
    # the same book under the cross-sectional limits IS leg-capped to 0.5 per side
    cross_sectional = risk_policy.apply_caps(book, risk_policy.RiskLimits.for_book("xsmom", params))
    assert cross_sectional.after_leg_cap.gross == Fraction(1, 2)
    assert cross_sectional.leg_excess == Fraction(1, 2)


def test_covariance_and_vol_target_scalar() -> None:
    """D102: the population (n) covariance and the sqrt(365) annualized scalar, exactly."""
    returns = {
        "AAA": [Fraction(2, 100)] * 15 + [Fraction(-2, 100)] * 15,
        "BBB": [Fraction(1, 100)] * 10 + [Fraction(-1, 100)] * 15 + [Fraction(1, 100)] * 5,
    }
    names, covariance = risk_policy.population_covariance(returns, window=30)
    assert names == ("AAA", "BBB")
    assert covariance[0][0] == Fraction(1, 2500)
    assert covariance[1][1] == Fraction(1, 10_000)
    assert covariance[0][1] == Fraction(1, 15_000)
    assert covariance[1][0] == covariance[0][1]
    weights = {"AAA": Fraction(3, 10), "BBB": Fraction(-3, 10)}
    variance = risk_policy.portfolio_daily_variance(weights, names, covariance)
    exact = (
        Fraction(9, 100) * covariance[0][0]
        + Fraction(9, 100) * covariance[1][1]
        + 2 * Fraction(3, 10) * Fraction(-3, 10) * covariance[0][1]
    )
    assert variance == exact
    scalar = risk_policy.vol_target_scalar(
        daily_variance=variance, target_annualized=Fraction(1, 10)
    )
    assert scalar.exact_square == Fraction(1, 100) / (365 * variance)
    assert scalar.as_fraction is None
    assert scalar.annualized_volatility_decimal.startswith("0.1097497152615896311")
    assert scalar.significant_digits == 25
    perfect = risk_policy.vol_target_scalar(
        daily_variance=Fraction(1, 100) / (365 * 4), target_annualized=Fraction(1, 10)
    )
    assert perfect.as_fraction == Fraction(2)
    zero_variance = risk_policy.vol_target_scalar(
        daily_variance=Fraction(0), target_annualized=Fraction(1, 10)
    )
    with pytest.raises(InputError, match="zero portfolio variance"):
        assert zero_variance.exact_square
    with pytest.raises(InputError, match="variance"):
        risk_policy.vol_target_scalar(daily_variance=Fraction(-1), target_annualized=Fraction(1))
    with pytest.raises(InputError):
        risk_policy.vol_target_scalar(
            daily_variance=Fraction(1),
            target_annualized=Fraction(1),
            annualization_years=Fraction(0),
        )
    with pytest.raises(InputError, match="at least two instruments"):
        risk_policy.population_covariance({"AAA": [Fraction(1)] * 5}, window=5)
    with pytest.raises(InputError):
        risk_policy.population_covariance(returns, window=31)
    with pytest.raises(InputError):
        risk_policy.portfolio_daily_variance({"CCC": Fraction(1)}, names, covariance)


def test_inverse_vol_weights_and_realized_exposure() -> None:
    """PD22's trend raw weights and the realized exposure report ([G p.19])."""
    signs = {"AAA": Fraction(1), "BBB": Fraction(-1), "CCC": Fraction(0)}
    vols = {"AAA": Fraction(2, 100), "BBB": Fraction(1, 100), "CCC": Fraction(1, 100)}
    weights = risk_policy.inverse_vol_weights(signs=signs, daily_vols=vols)
    assert weights == {"AAA": Fraction(50), "BBB": Fraction(-100), "CCC": Fraction(0)}
    with pytest.raises(InputError):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(2)}, daily_vols={"AAA": Fraction(1)})
    with pytest.raises(InputError):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(1)}, daily_vols={})
    with pytest.raises(InputError):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(1)}, daily_vols={"AAA": Fraction(0)})
    exposure = risk_policy.realized_exposure(
        positions={"AAA": Fraction(10)},
        marks={"AAA": Fraction(5)},
        equity=Fraction(100),
    )
    assert exposure == {"AAA": Fraction(1, 2)}
    with pytest.raises(InputError):
        risk_policy.realized_exposure(positions={}, marks={}, equity=Fraction(0))
    with pytest.raises(InputError):
        risk_policy.realized_exposure(
            positions={"AAA": Fraction(1)}, marks={}, equity=Fraction(100)
        )


def test_pb4_risk_fixture_arithmetic() -> None:
    """The PB4 risk fixture's gross/leg/instrument cases (B) reproduce through this layer."""
    doc = pb4_document("02_risk_limits.yaml")
    params = parameters()
    limits = risk_policy.RiskLimits.for_book("xsmom", params)

    def weights(section: dict[str, Any], key: str) -> dict[str, Fraction]:
        return {name: number(row) for name, row in section[key].items()}

    b0 = doc["sections"]["b0_starting_book"]
    starting = risk_policy.book_of(weights(b0, "weights"))
    assert starting.gross == number(b0["gross"])
    assert starting.net == number(b0["net"])
    assert starting.unallocated == number(b0["unallocated_weight"])

    # each PB4 case exercises ONE rule; the pipeline order itself is D102's (tested above).
    # (i) the proportional gross scaling: scale = 0.98 / 1.10
    b1 = doc["sections"]["b1_gross_breach"]
    scaled = risk_policy.scale_to_gross(
        weights(b1["candidate"], "weights"), number(b1["scaled"]["gross"])
    )
    assert scaled.gross == number(b1["scaled"]["gross"])
    assert scaled.unallocated == number(b1["scaled"]["unallocated_weight"])
    for name, want in b1["scaled"]["weights"].items():
        assert scaled.weights[name] == number(want)
    scale = number(b1["scale_factor"])
    assert scale == number(b1["scaled"]["gross"]) / number(b1["candidate"]["gross"])
    for name, want in b1["candidate"]["weights"].items():
        assert scaled.weights[name] == number(want) * scale

    b2 = doc["sections"]["b2_instrument_cap"]
    capped = risk_policy.apply_caps(weights(b2["candidate"], "weights"), limits)
    assert capped.instrument_excess == number(b2["excess_to_cash"])
    for name, want in b2["capped"]["weights"].items():
        assert capped.after_instrument_cap.weights[name] == number(want)
    assert capped.after_instrument_cap.gross == number(b2["capped"]["gross"])

    # (iii) the leg rule in isolation (no instrument cap in the way): 0.60 -> 0.50 then the
    # final gross scale of the PD21 target
    b3 = doc["sections"]["b3_leg_cap"]
    leg_limits = dataclasses.replace(
        limits, instrument_weight_max=Fraction(1), gross_target=Fraction(1)
    )
    leg = risk_policy.apply_caps(weights(b3["candidate"], "weights"), leg_limits)
    assert leg.scale_factors["leg"] == number(b3["leg_scale"])
    for name, want in b3["after_leg_cap"]["weights"].items():
        assert leg.after_leg_cap.weights[name] == number(want)
    assert leg.after_leg_cap.gross == number(b3["after_leg_cap"]["gross"])


def test_margin_model_and_forced_close() -> None:
    """D102: maintenance 1/80 of notional, liquidation at the mark, the flat-close cost charged."""
    model = risk_policy.MarginModel()
    assert model.maintenance_fraction == Fraction(1, 80)
    assert model.label == "liquidation realism limited"
    assert (
        model.maintenance_margin(quantity=Fraction(-2), mark_price=Fraction(100))
        == Fraction(2, 1) * 100 / 80
    )
    assert model.liquidation_required(
        equity=Fraction(2), quantity=Fraction(2), mark_price=Fraction(100)
    )
    assert not model.liquidation_required(
        equity=Fraction(3), quantity=Fraction(2), mark_price=Fraction(100)
    )
    assert model.forced_close_cost(
        quantity=Fraction(2), mark_price=Fraction(100), cost_rate=Fraction(1, 1000)
    ) == Fraction(1, 5)
    with pytest.raises(InputError):
        risk_policy.MarginModel(maintenance_fraction=Fraction(0))
    with pytest.raises(InputError):
        model.maintenance_margin(quantity=Fraction(1), mark_price=Fraction(0))


def test_stress_scenarios_are_inputs() -> None:
    """[G p.19]: the five scenarios are declared inputs; an undeclared parameter refuses."""
    positions = {"AAA": Fraction(-2)}
    marks = {"AAA": Fraction(100)}
    wallet = Fraction(10_000)
    inputs = risk_policy.StressScenarioInput(
        scenario=risk_policy.StressScenario.OVERNIGHT_MOVE_30_PCT,
        parameters={"move_fraction": Fraction(3, 10)},
    )
    outcome = risk_policy.apply_stress(
        scenario_input=inputs, positions=positions, marks=marks, wallet=wallet
    )
    assert outcome.pnl == Fraction(-60)
    assert outcome.equity_after == Fraction(9940)
    assert outcome.survives is True
    assert outcome.label.startswith("project stress scenario")
    with pytest.raises(InputError):
        risk_policy.apply_stress(
            scenario_input=risk_policy.StressScenarioInput(
                scenario=risk_policy.StressScenario.OVERNIGHT_MOVE_30_PCT, parameters={}
            ),
            positions=positions,
            marks=marks,
            wallet=wallet,
        )
    dislocation = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.MARK_TRADE_DISLOCATION,
            parameters={"mark_price": Fraction(110), "trade_price": Fraction(90)},
        ),
        positions=positions,
        marks=marks,
        wallet=wallet,
    )
    # a short at q = -2 loses 20 when the mark rises to 110 and gains 20 at the trade price 90
    assert dislocation.pnl == Fraction(-20)
    assert dislocation.components["marked_at_the_trade_price"] == Fraction(20)
    spike = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.NEGATIVE_FUNDING_SPIKE,
            parameters={"funding_rate": Fraction(-3, 1000), "mark_price": Fraction(100)},
        ),
        positions=positions,
        marks=marks,
        wallet=wallet,
    )
    # the adverse rate is negative for a short: q = -2 at -0.003 pays 0.6 ([G p.18]'s
    # "separately adverse funding scenario that increases payments")
    assert spike.pnl == Fraction(-3, 5)
    assert spike.components["funding_charged"] == Fraction(3, 5)
    untradeable = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.UNTRADEABLE_HELD_ASSET,
            parameters={"reason_code": Fraction(0)},
        ),
        positions=positions,
        marks=marks,
        wallet=wallet,
    )
    assert untradeable.pnl == 0
    assert untradeable.components["retained_exposure"] == Fraction(-2)
    assert "retained" in untradeable.detail
    depeg = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.COLLATERAL_DEPEG,
            parameters={"depeg_factor": Fraction(95, 100)},
        ),
        positions=positions,
        marks=marks,
        wallet=wallet,
    )
    assert depeg.components["at_par"] == wallet
    assert depeg.components["marked_down"] == Fraction(9500)
    assert depeg.survives is True
    with pytest.raises(InputError):
        risk_policy.apply_stress(
            scenario_input=risk_policy.StressScenarioInput(
                scenario=risk_policy.StressScenario.COLLATERAL_DEPEG, parameters={}
            ),
            positions=positions,
            marks=marks,
            wallet=wallet,
        )
    shifted = risk_policy.shift_scenario(
        base=inputs, parameter="move_fraction", value=Fraction(-3, 10)
    )
    assert shifted.parameters["move_fraction"] == Fraction(-3, 10)
    assert "sensitivity" in shifted.label
    with pytest.raises(InputError):
        risk_policy.shift_scenario(base=inputs, parameter="nope", value=Fraction(0))
    assert len(risk_policy.stress_scenarios(parameters={"move_fraction": Fraction(1)})) == 5


def test_carry_capital_and_adverse_move() -> None:
    """PD16 v2/D84/D99: the matched lot-rounded legs, the 1.15E budget and the surviving short."""
    capital = risk_policy.carry_capital(
        starting_equity=Fraction(100_000),
        spot_reference_price=Fraction(100),
        perp_reference_price=Fraction(100),
        spot_lot_step=Fraction(1, 1000),
        perp_lot_step=Fraction(1, 1000),
        cost_rate=Fraction(1, 1000),
    )
    # PB3 SCHEMA R-5, frozen by D119: 0.5E/((1+c).P) with the 10 bp cost reserve, lot-rounded toward
    # zero -> min(50,000/1.001/100, 50,000/1.001/100) = 499.500 lots and matched at 499.5.
    assert capital.matched_quantity == Fraction("499.5")
    assert capital.budget_total == Fraction(115_000)
    assert capital.collateral_budget == Fraction(65_000)
    assert capital.deployed_spot_notional == Fraction(49_950)
    assert capital.return_on_committed_capital_denominator == Fraction(115_000)
    outcome = risk_policy.adverse_move(
        matched_quantity=capital.matched_quantity,
        entry_price=Fraction(100),
        move_fraction=Fraction(3, 10),
        collateral=Fraction(65_000),
    )
    assert outcome.price_move == Fraction(30)
    assert outcome.short_leg_pnl == Fraction("-14985")
    assert outcome.collateral_after == Fraction(50_015)
    assert outcome.survives is True
    with pytest.raises(InputError):
        risk_policy.carry_capital(
            starting_equity=Fraction(0),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )
    with pytest.raises(InputError):
        risk_policy.carry_capital(
            starting_equity=Fraction(1000),
            spot_reference_price=Fraction(0),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )
    with pytest.raises(InputError):
        risk_policy.carry_capital(
            starting_equity=Fraction(1),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )


def test_carry_sizing_is_the_r5_cost_reserve() -> None:
    """D119/R-5: each carry leg is sized at 0.5E/((1+c).P) with the 10 bp cost reserve.

    The two accepted fixtures pin the reading: pb3 ``05_carry.yaml`` 1189/1000 at E = 100,000 and
    P = 42,000 (``floor_to_lot(50,000/1.001/42,000)``) and pb4 ``04_stress.yaml`` s1 333/200 at
    P = 30,000 (``floor_to_lot(50,000/1.001/30,000)``). D99 E-2's shorthand dropped the ``(1+c)``
    factor; D119 (2026-10-11) corrects it back to this reading.
    """
    for price, expected in (
        (Fraction(42_000), Fraction(1189, 1000)),
        (Fraction(30_000), Fraction(333, 200)),
    ):
        capital = risk_policy.carry_capital(
            starting_equity=Fraction(100_000),
            spot_reference_price=price,
            perp_reference_price=price,
            spot_lot_step=Fraction(1, 1000),
            perp_lot_step=Fraction(1, 1000),
            cost_rate=Fraction(1, 1000),
        )
        assert capital.matched_quantity == expected
        assert (
            Fraction(50_000)
            / (1 + Fraction(1, 1000))
            / price
            // Fraction(1, 1000)
            * Fraction(1, 1000)
            == expected
        )
    # THE ONE OUTSTANDING DIVERGENCE (single marker, controller-owned): the pb5 fixture still
    # publishes the no-reserve reading 151/125 in its own file; the R-5 reserve reading at that
    # fixture's own fill-bar opens is 1207/1000. Its author is re-deriving it to 1207/1000, so this
    # marker fails loudly when the re-derived fixture lands and must then be updated (or removed).
    carry = yaml.safe_load(PB5_CARRY_FIXTURE.read_text())
    assert Fraction(str(carry["open_and_close"]["matched_qty"]["fraction"])) == Fraction(151, 125)
    fill_price = Fraction(str(carry["open_and_close"]["spot_fill_price"]["fraction"]))
    assert Fraction(50_000) / (1 + Fraction(1, 1000)) / fill_price // Fraction(1, 1000) == 1207
    pb5 = risk_policy.carry_capital(
        starting_equity=Fraction(100_000),
        spot_reference_price=fill_price,
        perp_reference_price=fill_price,
        spot_lot_step=Fraction(1, 1000),
        perp_lot_step=Fraction(1, 1000),
        cost_rate=Fraction(1, 1000),
    )
    assert pb5.matched_quantity == Fraction(1207, 1000)


# ----------------------------------------------------------------------------------------- funding
def test_funding_math_and_missing_rows() -> None:
    """The signed cash flow, both settlement-mark readings and the reason-coded missing row."""
    assert funding_math.funding_cash_flow(
        quantity=Fraction(2), settlement_mark_price=Fraction(100), rate=Fraction(1, 100)
    ) == Fraction(-2)
    assert funding_math.funding_charged(
        quantity=Fraction(-2), settlement_mark_price=Fraction(100), rate=Fraction(1, 100)
    ) == Fraction(-2)
    world = load_fixture_world(PB3_FIXTURE_DIR).world
    settlement = parse_instant("2026-08-08T00:00:00.000Z")
    venue = funding_math.settlement_mark(
        world,
        "binance_usdm:AAAUSDT",
        settlement,
        SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR,
    )
    alternative = funding_math.settlement_mark(
        world,
        "binance_usdm:AAAUSDT",
        settlement,
        SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
    )
    assert venue == Fraction(42500)
    assert alternative == Fraction(42000)
    readings = funding_math.settlement_marks(world, "binance_usdm:AAAUSDT", settlement)
    assert readings.venue == venue
    assert readings.readings_agree is False
    with pytest.raises(MissingObservationError) as error:
        funding_math.funding_rows_due(
            world=world,
            instrument_id="binance_usdm:AAAUSDT",
            settlement_instant=parse_instant("2026-08-08T03:00:00.000Z"),
        )
    assert error.value.reason.value == "late_publication"
    with pytest.raises(MissingObservationError):
        funding_math.settlement_mark(
            world,
            "binance_usdm:AAAUSDT",
            parse_instant("2026-09-30T00:00:00.000Z"),
            SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR,
        )


# ------------------------------------------------------------------------------------------ parity
def test_parity_sample_alignment_and_bounds() -> None:
    """Samples compare field by field; an unaligned or mismatched pair is refused."""
    tolerance = ParityTolerance(
        small_fixture_cash_abs_usd=Fraction(1, 100), total_cap_bp=Fraction(1)
    )
    lot_steps = {"binance_usdm:AAAUSDT": Fraction(1, 1000)}
    reference = parity_sample(
        index=0,
        time_utc=parse_instant("2026-08-01T00:00:00.000Z"),
        kind="fill",
        instrument_id="binance_usdm:AAAUSDT",
        fields={"equity": Fraction(1000), "fees_cum": Fraction(1)},
        rounding_applied=True,
        held={"binance_usdm:AAAUSDT": Fraction(1)},
        marks={"binance_usdm:AAAUSDT": Fraction(100)},
        lot_steps=lot_steps,
    )
    assert reference.lot_step_notional_2x == Fraction(1, 5)
    assert tolerance.per_event_bound(
        lot_step_notional_2x=reference.lot_step_notional_2x, small_fixture=False
    ) == Fraction(1, 5)
    assert tolerance.per_event_bound(lot_step_notional_2x=Fraction(0), small_fixture=False) == (
        Fraction(1, 100)
    )
    fast = dataclasses.replace(
        reference, fields={"equity": Fraction(1000), "fees_cum": Fraction(1)}
    )
    assert residual_by_field(reference, fast) == {
        "equity": Fraction(0),
        "fees_cum": Fraction(0),
    }
    with pytest.raises(ValueError, match="field sets differ"):
        residual_by_field(reference, dataclasses.replace(fast, fields={"equity": Fraction(1)}))
    report = evaluate_parity([reference], [fast], tolerance=tolerance, small_fixture=True)
    assert report.passed
    assert summarize_largest(report).startswith(
        "parity small_fixture: largest single-event residual 0"
    )
    assert report.as_mapping()["events"] == 1
    with pytest.raises(ParityBlockedError, match="same sequence"):
        evaluate_parity([reference], [], tolerance=tolerance, small_fixture=True)
    shifted = dataclasses.replace(reference, time_utc=parse_instant("2026-08-01T01:00:00.000Z"))
    with pytest.raises(ParityBlockedError, match="not aligned"):
        evaluate_parity([reference], [shifted], tolerance=tolerance, small_fixture=True)
    with pytest.raises(TypeError, match="must be an exact Fraction"):
        ParitySample(
            index=0,
            time_utc=reference.time_utc,
            kind="fill",
            instrument_id=None,
            fields={"equity": 1.0},  # type: ignore[dict-item]
            rounding_applied=False,
            lot_step_notional_2x=Fraction(0),
        )
    with pytest.raises(ValueError, match="must not be negative"):
        ParitySample(
            index=0,
            time_utc=reference.time_utc,
            kind="fill",
            instrument_id=None,
            fields={},
            rounding_applied=False,
            lot_step_notional_2x=Fraction(-1),
        )


def test_difference_decomposition_components() -> None:
    """[G p.19]: the decomposition names timing, fills, rounding, costs, margin events."""
    reference = parity_sample(
        index=0,
        time_utc=parse_instant("2026-08-01T00:00:00.000Z"),
        kind="mark",
        instrument_id=None,
        fields={
            "equity": Fraction(1000),
            "fees_cum": Fraction(0),
            "traded_notional_cum": Fraction(0),
        },
        rounding_applied=False,
        held={},
        marks={},
        lot_steps={},
    )
    fast = dataclasses.replace(
        reference,
        fields={
            "equity": Fraction(1001),
            "fees_cum": Fraction(1),
            "traded_notional_cum": Fraction(0),
        },
    )
    decomposition = difference_decomposition([fast], [reference])
    assert decomposition.total == Fraction(1)
    assert decomposition.costs == Fraction(1)
    assert decomposition.unexplained == Fraction(0)
    assert set(decomposition.as_mapping()) == {
        "timing",
        "fills",
        "rounding",
        "costs",
        "margin_events",
        "unexplained",
        "total",
    }
    with_ordering = difference_decomposition([fast], [reference], ordering_sensitivity=Fraction(2))
    assert with_ordering.timing == Fraction(2)
    assert with_ordering.unexplained == Fraction(-2)
    with pytest.raises(ParityBlockedError, match="no decomposition possible"):
        difference_decomposition([fast], [])
    with pytest.raises(ParityBlockedError, match="not aligned"):
        difference_decomposition([fast], [dataclasses.replace(reference, index=1)])


# ----------------------------------------------------------------------------- fixtures and the CLI
def test_manifest_guard_detects_a_modified_fixture(tmp_path: Path) -> None:
    """A modified fixture, a missing file and an unlisted file are all reported."""
    target = tmp_path / "pb3"
    shutil.copytree(PB3_FIXTURE_DIR, target)
    assert manifest_problems(target) == []
    bars = target / "bars.csv"
    bars.write_text(bars.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    problems = manifest_problems(target)
    assert any("bars.csv" in problem and "differs" in problem for problem in problems)
    (target / "bars.csv").write_bytes((PB3_FIXTURE_DIR / "bars.csv").read_bytes())
    (target / "extra.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    assert any("extra.yaml" in problem for problem in manifest_problems(target))
    (target / "extra.yaml").unlink()
    (target / "SCHEMA.md").unlink()
    assert any(
        "SCHEMA.md" in problem and "missing" in problem for problem in manifest_problems(target)
    )
    assert manifest_problems(tmp_path / "absent") != []


def test_cli_program_filter_and_spec_refusal(tmp_path: Path) -> None:
    """The CLI replays one program on demand and refuses a non-frozen spec or a broken fixture."""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    def run_cli(arguments: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = ledger_cli.main(arguments)
        return status, out.getvalue(), err.getvalue()

    status, output, _ = run_cli(
        [
            "--fixture",
            "pb3",
            "--fixture-dir",
            str(PB3_FIXTURE_DIR),
            "--spec",
            str(SPEC_PATH),
            "--program",
            "s1_long",
        ]
    )
    assert status == 0
    assert output.startswith("s1_long  ")
    assert "OVERALL" in output
    assert "parity small_fixture" in output
    empty = tmp_path / "empty"
    empty.mkdir()
    status, _, error = run_cli(["--fixture", "pb3", "--fixture-dir", str(empty)])
    assert status == 1
    assert "FIXTURE MANIFEST VIOLATED" in error
    draft_spec = tmp_path / "spec.yaml"
    draft_spec.write_text(
        (SPEC_PATH).read_text(encoding="utf-8").replace("FROZEN_v2", "DRAFT_v9"),
        encoding="utf-8",
    )
    status, _, error = run_cli(
        [
            "--fixture",
            "pb3",
            "--fixture-dir",
            str(PB3_FIXTURE_DIR),
            "--spec",
            str(draft_spec),
        ]
    )
    assert status == 2
    assert "REFUSED" in error
    assert "is not frozen" in error


def test_fixture_world_loader_shape() -> None:
    """The loader builds the declared programs, the world and the cost rate from inputs only."""
    fixture_world = load_fixture_world(PB3_FIXTURE_DIR)
    assert fixture_world.cost_rate == Fraction(1, 1000)
    assert "s1_long" in fixture_world.programs
    assert "s5_carry_perp_B" in fixture_world.programs
    assert "s6_boundary_prefix" not in fixture_world.programs  # a read probe, not a program
    assert isinstance(fixture_world.world, MarketWorld)
    assert fixture_world.program("s5_carry_perp_B").fills[1].blocked_reason is not None
    assert fixture_world.program("s5_carry_perp_C").fills[0].blocked_reason is not None
    assert len(fixture_world.program("s5_carry_perp_C").fills) == 1
    with pytest.raises(Exception, match="no program"):
        fixture_world.program("nope")
    assert "scenario_programs" in fixture_world.anchors()
    assert hashlib.sha256((PB3_FIXTURE_DIR / "bars.csv").read_bytes()).hexdigest() == (
        "8193560d324c6058f8cd998d73fa0d10cd1a02684d5fb81e32797d01cd1c15ef"
    )
