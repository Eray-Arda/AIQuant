"""Remaining edge paths: diagnostics shape errors, internal guards, rare runtime stops."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import aiquant.engine.ref_simulator as ref_module
from aiquant.engine.diagnostics import DIAGNOSTICS
from aiquant.engine.errors import (
    LedgerIdentityError,
    ScenarioSchemaError,
    SchemaCode,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import FIXTURE_TOLERANCE, ToleranceSpec
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import load_scenario, parse_scenario
from aiquant.engine.vector_engine import run_vector

#: Fixture-scale tolerance (1e-10, [G p.12]); the engine has no default (decision D20).
_vector = partial(run_vector, tolerance=FIXTURE_TOLERANCE)

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"


def _fixture(name: str) -> Any:
    scenario = load_scenario(FIXTURE_DIR / f"{name}.yaml")
    return scenario, list(simulate(scenario).events)


def _index(events: list[dict[str, Any]], kind: str, nth: int = 0) -> int:
    return [i for i, e in enumerate(events) if e["type"] == kind][nth]


# ----------------------------------------------------------------------------- diagnostics shape


def test_diagnostics_reject_the_wrong_event_type_or_scenario() -> None:
    scenario, events = _fixture("05_cash_dividend")
    close_i, exec_i = _index(events, "close"), _index(events, "execution")
    for name in ("exposure", "drift_formula_check", "target_unchanged_since_previous_decision"):
        with pytest.raises(ValueError, match="execution"):
            DIAGNOSTICS[name](scenario, events, close_i)
    with pytest.raises(ValueError, match="close event"):
        DIAGNOSTICS["dividend_total_return_check"](scenario, events, exec_i)
    # a close with no dividend carrying entitled shares
    with pytest.raises(ValueError, match="exactly one dividend"):
        DIAGNOSTICS["dividend_total_return_check"](scenario, events, close_i)
    for name in ("research_identity", "economic_spread_identity"):
        with pytest.raises(ValueError, match="portfolio_label"):
            DIAGNOSTICS[name](scenario, events, close_i + 1)
    # first execution has no previous close -> only a close can precede later executions
    first_exec = _index(events, "execution", 0)
    assert (
        DIAGNOSTICS["target_unchanged_since_previous_decision"](scenario, events, first_exec)
        is False
    )


def test_diagnostics_need_the_shape_they_presume() -> None:
    scenario, events = _fixture("09_funded_long_short")
    close_after_exec = _index(events, "execution") + 1
    with pytest.raises(ValueError, match="directly after"):
        DIAGNOSTICS["research_identity"](scenario, events, close_after_exec + 1)
    # one long only: drop the short from the orders
    tampered = [dict(e) for e in events]
    execution = dict(tampered[close_after_exec - 1])
    execution["orders"] = {
        a: dict(o, target_weight=abs(o["target_weight"])) for a, o in execution["orders"].items()
    }
    tampered[close_after_exec - 1] = execution
    with pytest.raises(ValueError, match="one long and one short"):
        DIAGNOSTICS["research_identity"](scenario, tampered, close_after_exec)
    with pytest.raises(ValueError, match="no earlier close"):
        DIAGNOSTICS["drift_formula_check"](scenario, [events[_index(events, "execution")]], 0)


def test_drift_check_requires_quotes_and_prior_prices() -> None:
    scenario, events = _fixture("06_missing_quote")
    stale_exec = _index(events, "execution", 1)  # SEC_B has no quote at that open
    with pytest.raises(ValueError, match="no open or no previous close"):
        DIAGNOSTICS["drift_formula_check"](scenario, events, stale_exec)


def test_target_unchanged_flag_is_false_when_the_target_changed() -> None:
    scenario, events = _fixture("03_two_assets_rebalance")
    second_exec = _index(events, "execution", 1)
    assert (
        DIAGNOSTICS["target_unchanged_since_previous_decision"](scenario, events, second_exec)
        is False
    )


# ----------------------------------------------------------------------------- internal guards


def test_internal_invariant_guards_raise_runtime_errors() -> None:
    with pytest.raises(RuntimeError, match="valuation price"):
        ref_module._market_value(Fraction(1), None)
    with pytest.raises(RuntimeError, match="missing"):
        ref_module._required(None, "thing")
    with pytest.raises(RuntimeError, match="no valuation price for A"):
        ref_module._require_price(None, "A")
    assert ref_module._market_value(Fraction(0), None) == 0


# ----------------------------------------------------------------------------- rare runtime stops


def _terminal_doc(b: SimpleNamespace, proceeds: str | None) -> dict[str, Any]:
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    inputs["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": b.DATES[3],
            "proceeds_per_share": None if proceeds is None else b.num(proceeds),
            "recovery_scenarios": [] if proceeds is not None else [b.num("0.5")],
        }
    ]
    return doc


def test_short_terminal_with_large_proceeds_makes_cash_negative_in_both_engines(
    builders: SimpleNamespace,
) -> None:
    doc = _terminal_doc(builders, "5000")
    doc["inputs"]["targets"][0]["weights"] = {"A": builders.num("-0.5")}
    scenario = parse_scenario(doc)
    for run in (simulate, _vector):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run(scenario)
        assert excinfo.value.code == UnsupportedCode.U1_NEGATIVE_CASH.value


def test_borrow_accrual_can_exhaust_cash(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    doc["inputs"]["starting_cash"] = builders.num("1")
    doc["inputs"]["borrow_rate_daily"] = builders.num("5")  # absurd rate: accrual exceeds cash
    doc["inputs"]["targets"][0]["weights"] = {"A": builders.num("-0.5")}
    scenario = parse_scenario(doc)
    for run in (simulate, _vector):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run(scenario)
        assert excinfo.value.code == UnsupportedCode.U1_NEGATIVE_CASH.value


def test_unresolved_terminal_of_an_unheld_asset_reports_zero_exposure(
    builders: SimpleNamespace,
) -> None:
    doc = _terminal_doc(builders, None)
    doc["inputs"]["targets"] = []  # nothing is ever bought
    scenario = parse_scenario(doc)
    event = next(e for e in simulate(scenario).events if e.get("subtype") == "terminal_unresolved")
    assert event["shares_retained"] == 0
    assert event["unresolved_exposure_at_last_valid_price"] == 0
    vec = _vector(scenario)
    assert vec.scenario_equity[0, 3] == pytest.approx(1000.0)


def test_scenario_equity_stays_defined_when_the_recovery_is_total_loss(
    builders: SimpleNamespace,
) -> None:
    scenario = parse_scenario(_terminal_doc(builders, None))
    closes = [e for e in simulate(scenario).events if e["type"] == "close"]
    block = closes[3]["scenarios"]["recovery_0.5"]
    assert block["equity"] == block["previous_equity"] * (1 + block["period_return"])


# ----------------------------------------------------------------------------- loader odds and ends


def test_number_and_list_type_errors(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    doc["inputs"]["starting_cash"] = Decimal("NaN")
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.NOT_A_NUMBER
    doc = builders.base_doc()
    doc["inputs"]["dividends"] = {}
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.WRONG_TYPE
    doc = builders.base_doc()
    doc["inputs"]["starting_cash"] = 1000  # plain ints are accepted (exact)
    assert parse_scenario(doc).starting_cash == 1000


def test_recovery_key_for_integer_inputs(builders: SimpleNamespace) -> None:
    doc = _terminal_doc(builders, None)
    doc["inputs"]["terminal_events"][0]["recovery_scenarios"] = [0, 1]
    scenario = parse_scenario(doc)
    assert [r.key for r in scenario.terminal_events[0].recovery_scenarios] == [
        "recovery_0",
        "recovery_1",
    ]


def test_pre_trade_row_after_resolved_terminal_matches_fixture_shape() -> None:
    scenario, events = _fixture("07_terminal_event")
    execution = events[_index(events, "execution", 1)]
    row = execution["pre_trade"]["positions"]["SEC_B"]
    assert row["valuation_price"] is None
    assert row["stale"] is False
    assert scenario.asset_ids == ("SEC_A", "SEC_B")


def test_non_positive_scenario_equity_stops_both_engines_at_the_next_close(
    builders: SimpleNamespace,
) -> None:
    """After an unresolved terminal event a recovery scenario can have negative equity (a short
    squeezed in the event session); the next close has no defined return for it (U1)."""
    b = builders
    doc = b.two_asset_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("0.9"), "B": b.num("-0.5")}
    inputs["sessions"][2]["quotes"]["A"] = b.missing("terminated")
    inputs["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    inputs["sessions"][2]["quotes"]["B"] = b.quote("20", "400")  # the short loses 25 x 380
    inputs["sessions"][3]["quotes"]["B"] = b.quote("400", "400")
    inputs["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": b.DATES[2],
            "proceeds_per_share": None,
            "recovery_scenarios": [b.num("0.0"), b.num("0.5")],
        }
    ]
    scenario = parse_scenario(doc)
    for run in (simulate, _vector):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run(scenario)
        assert excinfo.value.code == UnsupportedCode.U1_NON_POSITIVE_EQUITY.value
        assert excinfo.value.location == b.DATES[3]


def test_vector_scenario_residual_is_also_bounded_in_return_terms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The return-scale tolerance applies to the recovery-scenario ledgers as well."""
    import aiquant.engine.vector_engine as vector_module

    real = vector_module.check_ledger_identity

    def noisy(**kwargs: Any) -> float:
        residual = real(**kwargs)
        return 1e-9 if "recovery_" in kwargs["context"] else float(residual)

    monkeypatch.setattr(vector_module, "check_ledger_identity", noisy)
    scenario = load_scenario(FIXTURE_DIR / "07b_terminal_event_unresolved.yaml")
    generous_cash = ToleranceSpec(return_abs=1e-15, cash_abs=1.0)
    with pytest.raises(LedgerIdentityError, match=r"scenario recovery_0\.0 ledger residual"):
        run_vector(scenario, tolerance=generous_cash)
    run_vector(scenario, tolerance=ToleranceSpec(return_abs=1.0, cash_abs=1.0))  # same noise passes
