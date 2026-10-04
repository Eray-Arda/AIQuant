"""Behavioural tests of both engines on small custom scenarios (beyond the hand fixtures)."""

from __future__ import annotations

import ast
import math
from fractions import Fraction
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import aiquant.engine.ref_simulator as ref_module
import aiquant.engine.vector_engine as vector_module
from aiquant.engine.errors import LedgerIdentityError, UnsupportedCode, UnsupportedScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE, ToleranceSpec
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, load_scenario, parse_scenario
from aiquant.engine.vector_engine import run_vector

#: Fixture-scale tolerance (1e-10, [G p.12]); the engine has no default (decision D20).
_vector = partial(run_vector, tolerance=FIXTURE_TOLERANCE)

F = Fraction
FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"


def _events(scenario: Scenario, kind: str) -> list[dict[str, Any]]:
    return [e for e in simulate(scenario).events if e["type"] == kind]


def _closes(scenario: Scenario) -> list[dict[str, Any]]:
    return _events(scenario, "close")


def _both_raise(doc: dict[str, Any], code: UnsupportedCode) -> None:
    scenario = parse_scenario(doc)
    with pytest.raises(UnsupportedScenarioError) as ref_error:
        simulate(scenario)
    with pytest.raises(UnsupportedScenarioError) as vec_error:
        _vector(scenario)
    assert ref_error.value.code == vec_error.value.code == code.value


# ----------------------------------------------------------------------------- splits


def test_split_changes_shares_not_equity_for_a_short_and_a_two_asset_book(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = b.two_asset_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("0.4"), "B": b.num("-0.3")}
    # 2-for-1 split of B effective 2024-02-02: raw B prices from then on are halved.
    inputs["splits"] = [
        {"asset": "B", "effective_date": "2024-02-02", "ratio_new_shares_per_old": b.num("2")}
    ]
    for session, (o, c) in zip(
        inputs["sessions"][2:], [("9.5", "12"), ("12.5", "13")], strict=True
    ):
        session["quotes"]["B"] = b.quote(o, c)
    scenario = parse_scenario(doc)
    split_event = next(e for e in _events(scenario, "corporate_action") if e["subtype"] == "split")
    assert split_event["shares_before"] == -15
    assert split_event["shares_after"] == -30
    assert split_event["equity_change_vs_prior_close"] == 0
    assert split_event["valuation_price_after"] == F(9)  # 18 / 2
    assert split_event["positions"]["A"]["shares"] == split_event["positions"]["A"]["shares"]
    # the true B move 18 -> 12 raw (= 24 split-equivalent) is booked as a price move, not -33%
    close = _closes(scenario)[2]
    assert close["ledger_identity"]["residual"] == 0
    assert close["ledger_identity"]["price_pnl_by_asset"]["B"] == -30 * (12 - 9)


# ----------------------------------------------------------------------------- execution rules


def test_first_session_never_executes_and_sparse_sessions_are_respected(
    builders: SimpleNamespace,
) -> None:
    scenario = parse_scenario(builders.base_doc())
    kinds = [e["type"] for e in simulate(scenario).events]
    assert kinds == ["initial", "close", "execution", "close", "close", "close"]
    assert _events(scenario, "execution")[0]["session"] == "2024-02-01"


def test_costs_are_not_part_of_sizing_and_cash_absorbs_them(builders: SimpleNamespace) -> None:
    scenario = parse_scenario(builders.base_doc())
    execution = _events(scenario, "execution")[0]
    assert execution["pre_trade"]["equity"] == 1000
    assert execution["orders"]["A"]["target_notional"] == 500  # 0.5 x E_pre, before costs
    assert execution["costs"] == F(1, 2)
    assert execution["post_trade"]["cash"] == F(4995, 10)
    assert (
        execution["post_trade"]["equity"] == execution["pre_trade"]["equity"] - execution["costs"]
    )


def test_blocked_no_order_and_unfilled_semantics(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.two_asset_doc()
    inputs = doc["inputs"]
    inputs["sessions"][0]["quotes"]["B"] = b.missing("pre_listing")  # B never priced so far
    inputs["sessions"][1]["quotes"]["B"] = b.missing("no_trade")  # and missing at the exec session
    inputs["targets"][0]["weights"] = {"A": b.num("0.4"), "B": b.num("0.3")}
    scenario = parse_scenario(doc)
    orders = _events(scenario, "execution")[0]["orders"]
    assert orders["B"]["fill_status"] == "blocked"
    assert orders["B"]["reason_code"] == "no_trade"
    assert orders["B"]["target_shares"] is None
    assert orders["B"]["fill_price"] is None
    assert orders["A"]["fill_status"] == "filled"
    # B never priced: valued at null, not 0; stale false because no shares are held
    pre_b = _events(scenario, "execution")[0]["pre_trade"]["positions"]["B"]
    assert pre_b["valuation_price"] is None
    assert pre_b["stale"] is False
    assert pre_b["price_source"] == "last_valid_close_stale"

    # zero target with zero shares and no quote is simply no_order
    inputs["targets"][0]["weights"] = {"A": b.num("0.4")}
    orders = _events(parse_scenario(doc), "execution")[0]["orders"]
    assert orders["B"]["fill_status"] == "no_order"
    assert orders["B"]["reason_code"] is None

    # an override on an order that is not needed leaves no_order
    doc2 = b.base_doc()
    doc2["inputs"]["targets"][0]["weights"] = {"A": b.num("0")}
    doc2["inputs"]["fill_overrides"] = [
        {"session": "2024-02-01", "asset": "A", "status": "unfilled", "reason_code": "no_trade"}
    ]
    assert _events(parse_scenario(doc2), "execution")[0]["orders"]["A"]["fill_status"] == "no_order"


def test_unfilled_order_leaves_cash_and_does_not_renormalise(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.two_asset_doc()
    doc["inputs"]["fill_overrides"] = [
        {"session": "2024-02-01", "asset": "B", "status": "unfilled", "reason_code": "no_trade"}
    ]
    scenario = parse_scenario(doc)
    execution = _events(scenario, "execution")[0]
    assert execution["orders"]["B"]["fill_status"] == "unfilled"
    assert execution["orders"]["A"]["filled_shares_delta"] == F(400, 100)  # sized from E_pre only
    assert execution["post_trade"]["positions"]["B"]["shares"] == 0
    assert execution["turnover_intended"] > execution["turnover_realized"]
    vec = _vector(scenario)
    assert vec.shares[1, 1] == 0.0
    assert vec.shares[1, 0] == pytest.approx(4.0)


# ----------------------------------------------------------------------------- stale / terminal


def test_stale_position_is_carried_never_zero_in_both_engines(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.base_doc()
    doc["inputs"]["sessions"][2]["quotes"]["A"] = b.missing("outage")
    scenario = parse_scenario(doc)
    close = _closes(scenario)[2]
    position = close["positions"]["A"]
    assert position["stale"] is True
    assert position["price_used"] == 110
    assert position["missing_reason"] == "outage"
    assert position["last_valid_session"] == "2024-02-01"
    assert close["ledger_identity"]["price_pnl"] == 0
    vec = _vector(scenario)
    assert vec.price_used[2, 0] == 110.0
    assert bool(vec.stale[2, 0])


def test_known_terminal_on_a_short_position_debits_cash_and_balances(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("-0.5")}
    inputs["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    inputs["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": "2024-02-05",
            "proceeds_per_share": b.num("40"),
            "recovery_scenarios": [],
        }
    ]
    scenario = parse_scenario(doc)
    event = next(e for e in _events(scenario, "corporate_action"))
    assert event["subtype"] == "terminal_resolved"
    assert event["shares_before"] == -5
    assert event["proceeds"] == -200
    assert event["realized_pnl_vs_last_valid_price"] == -5 * (40 - 105)
    assert _closes(scenario)[3]["ledger_identity"]["residual"] == 0
    assert _vector(scenario).ledger_residual[3] == pytest.approx(0.0, abs=1e-10)


def test_unresolved_terminal_has_no_headline_equity_and_vector_uses_nan(
    builders: SimpleNamespace,
) -> None:
    doc = load_scenario(FIXTURE_DIR / "07b_terminal_event_unresolved.yaml")
    vec = _vector(doc)
    assert math.isnan(vec.equity[3])
    assert math.isnan(vec.equity[4])
    assert not np.isnan(vec.scenario_equity[:, 3:]).any()
    assert vec.scenario_keys == ("recovery_0.0", "recovery_0.5")
    assert math.isnan(vec.market_value[3, 1])  # the unresolved position's headline value


# ----------------------------------------------------------------------------- U1 / U4 runtime


def test_u1_negative_cash_when_weights_leave_no_room_for_costs(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    doc["inputs"]["targets"][0]["weights"] = {"A": builders.num("1")}
    _both_raise(doc, UnsupportedCode.U1_NEGATIVE_CASH)


def test_u1_negative_cash_message_names_the_cause_and_the_remedy(
    builders: SimpleNamespace,
) -> None:
    """Review item M5 (D22): sizing excludes costs (C03); the remedy is a declared cash buffer."""
    doc = builders.base_doc()
    doc["inputs"]["targets"][0]["weights"] = {"A": builders.num("1")}
    scenario = parse_scenario(doc)
    for run in (simulate, _vector):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run(scenario)
        message = str(excinfo.value)
        assert excinfo.value.code == "U1_NEGATIVE_CASH"
        assert "without the costs (C03)" in message
        assert "cash buffer" in message
        assert "less than 1" in message


def test_u1_negative_cash_from_a_short_dividend_debit(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("-0.1")}  # cash 1000 + 100 proceeds
    inputs["dividends"] = [
        {"asset": "A", "ex_date": "2024-02-02", "amount_per_share": b.num("1500")}
    ]
    _both_raise(doc, UnsupportedCode.U1_NEGATIVE_CASH)


def test_u1_non_positive_equity(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("-1")}
    inputs["sessions"][2]["quotes"]["A"] = b.quote("110", "400")  # short loses more than equity
    _both_raise(doc, UnsupportedCode.U1_NON_POSITIVE_EQUITY)


def test_u1_non_positive_pre_trade_equity(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("-1")}
    inputs["targets"].append({"decision_date": "2024-02-01", "weights": {"A": b.num("0")}})
    inputs["sessions"][2]["quotes"]["A"] = b.quote("400", "400")  # open already past equity
    _both_raise(doc, UnsupportedCode.U1_NON_POSITIVE_EQUITY)


def test_unresolved_short_position_is_rejected_at_run_time(builders: SimpleNamespace) -> None:
    b = builders
    doc = b.base_doc()
    inputs = doc["inputs"]
    inputs["targets"][0]["weights"] = {"A": b.num("-0.5")}
    inputs["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    inputs["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": "2024-02-05",
            "proceeds_per_share": None,
            "recovery_scenarios": [b.num("0.5")],
        }
    ]
    _both_raise(doc, UnsupportedCode.U4_UNRESOLVED_SHORT_POSITION)


# ----------------------------------------------------------------------------- defect detection


def test_a_broken_equity_computation_is_caught_by_the_exact_ledger(
    monkeypatch: pytest.MonkeyPatch, builders: SimpleNamespace
) -> None:
    scenario = parse_scenario(builders.base_doc())
    real = ref_module._market_value

    def inflated(shares: Fraction, price: Fraction | None) -> Fraction:
        return real(shares, price) + (1 if shares != 0 else 0)

    monkeypatch.setattr(ref_module, "_market_value", inflated)
    with pytest.raises(LedgerIdentityError):
        simulate(scenario)


def test_vector_ledger_tolerance_is_enforced() -> None:
    scenario = load_scenario(FIXTURE_DIR / "03_two_assets_rebalance.yaml")
    _vector(scenario)  # the fixture-scale 1e-10 passes
    with pytest.raises(LedgerIdentityError):
        # float rounding noise is not exactly zero here
        run_vector(scenario, tolerance=ToleranceSpec(return_abs=0.0, cash_abs=0.0))


# ----------------------------------------------------------------------------- independence


def test_vector_engine_does_not_import_the_reference_simulator() -> None:
    tree = ast.parse(Path(vector_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    assert not any("ref_simulator" in name for name in imported)
    assert "aiquant.engine.ledger" in imported
    assert "aiquant.engine.scenario" in imported
