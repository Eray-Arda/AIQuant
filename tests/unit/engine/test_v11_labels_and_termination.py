"""Conventions v1.1: the C17 label rule (D19) and the C23 rejection (D18), in both engines.

Labels are computed by each engine from its realised holdings, never echoed from the input:
``cost_scenario`` iff a short is held at some close and ``borrow_data_provenance`` is absent or
null; the result list is sorted in code-point order. A declared ``portfolio_label`` must match the
exposure of every target (D52: funded gross 1 / net 0, spread gross 2 / net 0, exact arithmetic, no
flat exit target). A terminated quote with no terminal event rejects a held (run time) or a
targeted (load time) asset.
"""

from __future__ import annotations

from fractions import Fraction
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aiquant.engine.errors import (
    ScenarioSchemaError,
    SchemaCode,
    TerminatedWithoutEventError,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import load_scenario, parse_scenario
from aiquant.engine.vector_engine import run_vector

_vector = partial(run_vector, tolerance=FIXTURE_TOLERANCE)
FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"


def _inputs(doc: dict[str, Any]) -> dict[str, Any]:
    inputs: dict[str, Any] = doc["inputs"]
    return inputs


def _labels(doc: dict[str, Any]) -> tuple[str, ...]:
    """Labels from both engines; they must agree."""
    scenario = parse_scenario(doc)
    ref = simulate(scenario).labels
    vec = _vector(scenario).labels
    assert ref == vec
    return ref


def _short_doc(b: SimpleNamespace) -> dict[str, Any]:
    doc = b.base_doc()
    _inputs(doc)["targets"][0]["weights"] = {"A": b.num("-0.5")}
    return doc


# ----------------------------------------------------------------------------- C17 label rule


def test_long_only_is_never_a_cost_scenario_whatever_the_borrow_rate(
    builders: SimpleNamespace,
) -> None:
    doc = builders.base_doc()
    assert _labels(doc) == ()
    _inputs(doc)["borrow_rate_daily"] = builders.num("0.0004")
    assert _labels(doc) == ()


def test_short_at_a_close_without_provenance_is_a_cost_scenario(builders: SimpleNamespace) -> None:
    doc = _short_doc(builders)
    assert _labels(doc) == ("cost_scenario",)
    _inputs(doc)["borrow_data_provenance"] = None  # explicit null means the same as absent
    assert _labels(doc) == ("cost_scenario",)


def test_label_is_independent_of_the_rate_value(builders: SimpleNamespace) -> None:
    for rate in ("0", "0.0004"):
        doc = _short_doc(builders)
        _inputs(doc)["borrow_rate_daily"] = builders.num(rate)
        assert _labels(doc) == ("cost_scenario",), rate


@pytest.mark.parametrize("rate", ["0", "0.0004"])
def test_declared_provenance_removes_the_label(builders: SimpleNamespace, rate: str) -> None:
    doc = _short_doc(builders)
    _inputs(doc)["borrow_rate_daily"] = builders.num(rate)
    _inputs(doc)["borrow_data_provenance"] = "DECLARED_FEED"
    assert _labels(doc) == ()
    _inputs(doc)["borrow_data_provenance"] = "  padded  "  # content is opaque, only non-blank
    assert _labels(doc) == ()


def test_a_negative_target_that_never_fills_gives_no_short_and_no_label(
    builders: SimpleNamespace,
) -> None:
    unfilled = _short_doc(builders)
    _inputs(unfilled)["fill_overrides"] = [
        {"session": "2024-02-01", "asset": "A", "status": "unfilled", "reason_code": "no_trade"}
    ]
    assert _labels(unfilled) == ()
    blocked = _short_doc(builders)  # no quote at the execution open: the order is blocked
    _inputs(blocked)["sessions"][1]["quotes"]["A"] = builders.missing("no_trade")
    assert _labels(blocked) == ()


def test_a_short_covered_before_the_run_ends_still_counts(builders: SimpleNamespace) -> None:
    doc = _short_doc(builders)
    _inputs(doc)["targets"].append({"decision_date": "2024-02-01", "weights": {}})
    scenario = parse_scenario(doc)
    closes = [e for e in simulate(scenario).events if e["type"] == "close"]
    assert closes[1]["positions"]["A"]["shares"] < 0  # held short at the first close
    assert closes[2]["positions"]["A"]["shares"] == 0  # covered at the next open
    assert _labels(doc) == ("cost_scenario",)


def test_a_stale_short_is_still_a_short_at_the_close(builders: SimpleNamespace) -> None:
    doc = _short_doc(builders)
    for session in _inputs(doc)["sessions"][2:]:
        session["quotes"]["A"] = builders.missing("no_trade")
    scenario = parse_scenario(doc)
    closes = [e for e in simulate(scenario).events if e["type"] == "close"]
    stale = closes[2]["positions"]["A"]
    assert stale["stale"] is True
    assert stale["shares"] < 0  # carried at the last valid close, still short
    assert _labels(doc) == ("cost_scenario",)


def test_labels_are_sorted_in_code_point_order(builders: SimpleNamespace) -> None:
    b = builders
    funded = b.two_asset_doc()
    _inputs(funded)["targets"][0]["weights"] = {"A": b.num("0.5"), "B": b.num("-0.5")}
    _inputs(funded)["portfolio_label"] = "FUNDED_RESEARCH_PORTFOLIO"
    assert _labels(funded) == ("FUNDED_RESEARCH_PORTFOLIO", "cost_scenario")
    spread = b.two_asset_doc()
    _inputs(spread)["targets"][0]["weights"] = {"A": b.num("1"), "B": b.num("-1")}
    _inputs(spread)["portfolio_label"] = "ECONOMIC_FACTOR_SPREAD"
    spread_labels = _labels(spread)
    assert spread_labels == ("ECONOMIC_FACTOR_SPREAD", "cost_scenario")
    assert list(spread_labels) == sorted(spread_labels)  # upper case sorts before lower case
    _inputs(spread)["borrow_data_provenance"] = "DECLARED_FEED"
    assert _labels(spread) == ("ECONOMIC_FACTOR_SPREAD",)


# ----------------------------------------------------------------------------- U13 provenance


@pytest.mark.parametrize(
    "bad", [5, True, False, "", " ", "\t\n", ["feed"], {"source": "x"}], ids=repr
)
def test_invalid_borrow_provenance_is_rejected_with_a_named_error(
    builders: SimpleNamespace, bad: object
) -> None:
    doc = builders.base_doc()
    _inputs(doc)["borrow_data_provenance"] = builders.num("5") if bad == 5 else bad
    with pytest.raises(UnsupportedScenarioError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == "U13_INVALID_BORROW_PROVENANCE"
    assert excinfo.value.location == "inputs.borrow_data_provenance"
    assert "U13" in str(excinfo.value)


# ----------------------------------------------------------------------------- portfolio labels


def _labelled(b: SimpleNamespace, label: str, weights: dict[str, str]) -> dict[str, Any]:
    doc = b.two_asset_doc()
    _inputs(doc)["portfolio_label"] = label
    _inputs(doc)["targets"][0]["weights"] = {a: b.num(w) for a, w in weights.items()}
    return doc


@pytest.mark.parametrize(
    ("label", "weights"),
    [
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "-0.5"}),
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.25", "B": "0.25", "C": "-0.5"}),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1", "B": "-1"}),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "0.6", "B": "0.4", "C": "-1"}),  # gross 2, net 0 (D52)
    ],
)
def test_portfolio_label_with_matching_exposure_is_accepted(
    builders: SimpleNamespace, label: str, weights: dict[str, str]
) -> None:
    b = builders
    if "C" in weights:
        doc = b.two_asset_doc()
        _inputs(doc)["assets"].append({"id": "C", "price_basis": "raw"})
        for session in _inputs(doc)["sessions"]:
            session["quotes"]["C"] = b.quote("10", "10")
        _inputs(doc)["portfolio_label"] = label
        _inputs(doc)["targets"][0]["weights"] = {a: b.num(w) for a, w in weights.items()}
    else:
        doc = _labelled(b, label, weights)
    assert parse_scenario(doc).portfolio_label == label


@pytest.mark.parametrize(
    ("label", "weights", "needle"),
    [
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "-0.4"}, "gross exposure is 9/10"),
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "0.5"}, "net exposure is 1"),
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.6", "B": "-0.4"}, "net exposure is 1/5"),
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "1", "B": "-1"}, "gross exposure is 2"),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "0.5", "B": "-0.5"}, "gross exposure is 1"),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1", "B": "-0.9"}, "gross exposure is 19/10"),
        ("ECONOMIC_FACTOR_SPREAD", {}, "gross exposure is 0"),
        # D52: the spread needs net exactly 0 as well; gross 2 alone is no longer enough
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1.5", "B": "-0.5"}, "net exposure is 1"),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1", "B": "1"}, "net exposure is 2"),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "-1", "B": "-1"}, "net exposure is -2"),
        # exact arithmetic: a net of one part in 10^12 is not zero (no tolerance)
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1.000000000001", "B": "-1"}, "gross exposure is"),
        (
            "ECONOMIC_FACTOR_SPREAD",
            {"A": "1.0000000000005", "B": "-0.9999999999995"},
            "net exposure is 1/",
        ),
        (
            "FUNDED_RESEARCH_PORTFOLIO",
            {"A": "0.5000000000005", "B": "-0.4999999999995"},
            "net exposure is 1/",
        ),
        # D52: a flat (all-zero) target is rejected in each label
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0", "B": "0"}, "flat target"),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "0", "B": "0"}, "flat target"),
    ],
)
def test_portfolio_label_with_mismatching_exposure_is_rejected(
    builders: SimpleNamespace, label: str, weights: dict[str, str], needle: str
) -> None:
    doc = _labelled(builders, label, weights)
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH.value
    assert needle in str(excinfo.value)
    assert excinfo.value.location == "inputs.targets[0]"


@pytest.mark.parametrize(
    ("label", "entry"),
    [
        ("FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "-0.5"}),
        ("ECONOMIC_FACTOR_SPREAD", {"A": "1", "B": "-1"}),
    ],
)
def test_flat_exit_target_inside_a_labelled_scenario_is_rejected(
    builders: SimpleNamespace, label: str, entry: dict[str, str]
) -> None:
    """D52 (closes O2): entry then exit-to-flat is not a labelled scenario; the exit is rejected.

    An end-of-sample liquidation is reported separately, never relabelled.
    """
    b = builders
    doc = _labelled(b, label, entry)
    parse_scenario(doc)  # the entry target alone is a valid labelled scenario
    for flat in ({"A": b.num("0"), "B": b.num("0")}, {}):
        exit_doc = _labelled(b, label, entry)
        _inputs(exit_doc)["targets"].append({"decision_date": "2024-02-01", "weights": flat})
        with pytest.raises(ScenarioSchemaError) as excinfo:
            parse_scenario(exit_doc)
        assert excinfo.value.code == SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH.value
        assert excinfo.value.location == "inputs.targets[1]"
        assert "flat target" in str(excinfo.value)
        assert "D52" in str(excinfo.value)


def test_economic_spread_second_target_with_nonzero_net_is_rejected(
    builders: SimpleNamespace,
) -> None:
    """D52: net 0 is checked at EVERY target of a spread, not only the first."""
    b = builders
    doc = _labelled(b, "ECONOMIC_FACTOR_SPREAD", {"A": "1", "B": "-1"})
    _inputs(doc)["targets"].append(
        {"decision_date": "2024-02-01", "weights": {"A": b.num("1.5"), "B": b.num("-0.5")}}
    )
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH.value
    assert excinfo.value.location == "inputs.targets[1]"
    assert "net exposure is 1" in str(excinfo.value)


@pytest.mark.parametrize(
    ("fixture", "label"),
    [
        ("09_funded_long_short", "FUNDED_RESEARCH_PORTFOLIO"),
        ("10_economic_spread", "ECONOMIC_FACTOR_SPREAD"),
    ],
)
def test_labelled_hand_fixtures_satisfy_the_strict_rule(fixture: str, label: str) -> None:
    """D52: the existing labelled fixtures (gross 1/2, net 0, one entry target) still load."""
    scenario = load_scenario(FIXTURE_DIR / f"{fixture}.yaml")
    assert scenario.portfolio_label == label
    for target in scenario.targets:
        weights = target.weights.values()
        gross = sum((abs(w) for w in weights), Fraction(0))
        assert gross == (1 if label == "FUNDED_RESEARCH_PORTFOLIO" else 2)
        assert sum(weights, Fraction(0)) == 0


def test_portfolio_label_is_checked_for_every_target_and_needs_a_target(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = _labelled(b, "FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "-0.5"})
    _inputs(doc)["targets"].append(
        {"decision_date": "2024-02-01", "weights": {"A": b.num("0.5"), "B": b.num("-0.25")}}
    )
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.location == "inputs.targets[1]"
    none = _labelled(b, "FUNDED_RESEARCH_PORTFOLIO", {"A": "0.5", "B": "-0.5"})
    _inputs(none)["targets"] = []
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(none)
    assert excinfo.value.code == SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH.value
    assert "no target" in str(excinfo.value)


# ----------------------------------------------------------------------------- C23 (D18)


def _terminated_held_doc(b: SimpleNamespace) -> dict[str, Any]:
    """A is bought at the 2024-02-01 open, then quoted as terminated from 2024-02-02 on."""
    doc = b.base_doc()
    for session in _inputs(doc)["sessions"][2:]:
        session["quotes"]["A"] = b.missing("terminated")
    return doc


def test_held_asset_with_terminated_quote_and_no_event_is_rejected_by_both_engines(
    builders: SimpleNamespace,
) -> None:
    scenario = parse_scenario(_terminated_held_doc(builders))  # loads: decided at run time
    for run in (simulate, _vector, partial(simulate, precision="decimal34")):
        with pytest.raises(TerminatedWithoutEventError) as excinfo:
            run(scenario)
        error = excinfo.value
        assert error.code == "TERMINATED_WITHOUT_EVENT"
        assert (error.asset, error.session, error.kind) == ("A", "2024-02-02", "held")
        assert "terminated" in str(error)
        assert "A" in str(error)


def test_a_terminal_event_dated_later_than_the_quote_does_not_match(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = _terminated_held_doc(b)
    _inputs(doc)["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": "2024-02-05",  # after the first terminated quote (2024-02-02)
            "proceeds_per_share": b.num("100"),
            "recovery_scenarios": [],
        }
    ]
    scenario = parse_scenario(doc)
    for run in (simulate, _vector):
        with pytest.raises(TerminatedWithoutEventError) as excinfo:
            run(scenario)
        assert excinfo.value.session == "2024-02-02"


def test_a_matching_terminal_event_makes_the_same_data_acceptable(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = _terminated_held_doc(b)
    _inputs(doc)["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": "2024-02-02",  # on the first terminated session: evidence
            "proceeds_per_share": b.num("100"),
            "recovery_scenarios": [],
        }
    ]
    scenario = parse_scenario(doc)
    assert simulate(scenario).events
    assert _vector(scenario).cash.shape == (4,)


def test_targeted_asset_with_terminated_quote_and_no_event_is_rejected_at_load(
    builders: SimpleNamespace,
) -> None:
    doc = builders.base_doc()
    _inputs(doc)["sessions"][1]["quotes"]["A"] = builders.missing("terminated")
    _inputs(doc)["sessions"][2]["quotes"]["A"] = builders.missing("terminated")
    _inputs(doc)["sessions"][3]["quotes"]["A"] = builders.missing("terminated")
    with pytest.raises(TerminatedWithoutEventError) as excinfo:
        parse_scenario(doc)
    error = excinfo.value
    assert (error.asset, error.session, error.kind) == ("A", "2024-02-01", "targeted")
    assert error.code == "TERMINATED_WITHOUT_EVENT"


def test_neither_held_nor_targeted_is_not_rejected(builders: SimpleNamespace) -> None:
    """U14: a terminated quote for an asset that is neither held nor targeted is not C23."""
    b = builders
    doc = b.base_doc()
    _inputs(doc)["targets"][0]["weights"] = {"A": b.num("0")}  # explicit zero target
    for session in _inputs(doc)["sessions"][1:]:
        session["quotes"]["A"] = b.missing("terminated")
    scenario = parse_scenario(doc)
    assert simulate(scenario).events
    assert _vector(scenario).cash[-1] == 1000.0


def test_targeted_with_evidence_dated_on_the_execution_session_is_not_c23(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = b.base_doc()
    for session in _inputs(doc)["sessions"][1:]:
        session["quotes"]["A"] = b.missing("terminated")
    _inputs(doc)["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": "2024-02-01",
            "proceeds_per_share": b.num("100"),
            "recovery_scenarios": [],
        }
    ]
    parse_scenario(doc)  # evidence exists, so C23 does not apply (the order is simply blocked)
