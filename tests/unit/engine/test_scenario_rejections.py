"""Every rejection path of the scenario loader (plan section 2.1: negative tests per path)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aiquant.engine import scenario as scenario_module
from aiquant.engine.canonical import events_hash
from aiquant.engine.errors import (
    MISSING_REASONS,
    DoubleCountedDividendError,
    ScenarioError,
    ScenarioSchemaError,
    SchemaCode,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import (
    load_scenario,
    load_yaml_exact_text,
    parse_scenario,
    parse_scenario_text,
    result_labels,
)
from aiquant.storage.reasons import MissingReason

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"

Mutator = Callable[[dict[str, Any], SimpleNamespace], None]


def _inputs(doc: dict[str, Any]) -> dict[str, Any]:
    inputs: dict[str, Any] = doc["inputs"]
    return inputs


def _unresolved_doc(b: SimpleNamespace) -> dict[str, Any]:
    """Base doc with A terminated (unknown proceeds) from the last session on."""
    doc = b.base_doc()
    inputs = _inputs(doc)
    inputs["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    inputs["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": b.DATES[3],
            "proceeds_per_share": None,
            "recovery_scenarios": [b.num("0.0"), b.num("0.5")],
        }
    ]
    return doc


# ----------------------------------------------------------------------------- schema errors


def _set(path: list[str | int], value: Any) -> Mutator:
    def apply(doc: dict[str, Any], _b: SimpleNamespace) -> None:
        node: Any = doc
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return apply


def _drop(path: list[str | int]) -> Mutator:
    def apply(doc: dict[str, Any], _b: SimpleNamespace) -> None:
        node: Any = doc
        for key in path[:-1]:
            node = node[key]
        del node[path[-1]]

    return apply


def _dividend(b: SimpleNamespace, **changes: Any) -> dict[str, Any]:
    item = {"asset": "A", "ex_date": b.DATES[2], "amount_per_share": b.num("1")}
    item.update(changes)
    return item


SCHEMA_CASES: list[tuple[str, Mutator, SchemaCode]] = [
    ("schema_version", _set(["schema_version"], 2), SchemaCode.SCHEMA_VERSION),
    ("unknown_top_key", _set(["surprise"], 1), SchemaCode.UNKNOWN_KEY),
    ("missing_inputs", _drop(["inputs"]), SchemaCode.MISSING_KEY),
    ("unknown_input_key", _set(["inputs", "surprise"], 1), SchemaCode.UNKNOWN_KEY),
    ("missing_input_key", _drop(["inputs", "targets"]), SchemaCode.MISSING_KEY),
    ("inputs_not_mapping", _set(["inputs"], []), SchemaCode.WRONG_TYPE),
    ("currency", _set(["inputs", "currency"], "EUR"), SchemaCode.CURRENCY_NOT_USD),
    ("cash_zero", _set(["inputs", "starting_cash"], 0), SchemaCode.BAD_VALUE),
    ("float_cash", _set(["inputs", "starting_cash"], 1000.0), SchemaCode.FLOAT_NOT_ALLOWED),
    ("bool_cash", _set(["inputs", "starting_cash"], True), SchemaCode.WRONG_TYPE),
    ("str_cash", _set(["inputs", "starting_cash"], "1000"), SchemaCode.WRONG_TYPE),
    ("negative_borrow", _set(["inputs", "borrow_rate_daily"], -1), SchemaCode.BAD_VALUE),
    ("cost_total", _set(["inputs", "cost_rate", "total"], 5), SchemaCode.COST_RATE_INCONSISTENT),
    ("cost_negative", _set(["inputs", "cost_rate", "fee"], -1), SchemaCode.BAD_VALUE),
    ("bad_label", _set(["inputs", "portfolio_label"], "NOPE"), SchemaCode.BAD_VALUE),
    ("no_assets", _set(["inputs", "assets"], []), SchemaCode.BAD_VALUE),
    ("no_sessions", _set(["inputs", "sessions"], []), SchemaCode.BAD_VALUE),
    ("bad_basis", _set(["inputs", "assets", 0, "price_basis"], "mystery"), SchemaCode.BAD_VALUE),
    ("empty_id", _set(["inputs", "assets", 0, "id"], ""), SchemaCode.WRONG_TYPE),
    ("bad_date", _set(["inputs", "sessions", 1, "date"], "2024-1-5"), SchemaCode.BAD_DATE),
    ("impossible_date", _set(["inputs", "sessions", 1, "date"], "2024-02-30"), SchemaCode.BAD_DATE),
    ("date_type", _set(["inputs", "sessions", 1, "date"], 20240201), SchemaCode.WRONG_TYPE),
    (
        "dates_not_increasing",
        _set(["inputs", "sessions", 1, "date"], "2024-01-31"),
        SchemaCode.SESSIONS_NOT_INCREASING,
    ),
    (
        "quote_asset_mismatch",
        lambda d, b: _inputs(d)["sessions"][1]["quotes"].update({"Z": b.quote("1", "1")}),
        SchemaCode.QUOTE_ASSET_MISMATCH,
    ),
    (
        "non_positive_price",
        lambda d, b: _inputs(d)["sessions"][1]["quotes"].update({"A": b.quote("0", "1")}),
        SchemaCode.NON_POSITIVE_PRICE,
    ),
    (
        "null_without_reason",
        _set(["inputs", "sessions", 1, "quotes", "A"], {"open": None, "close": None}),
        SchemaCode.MISSING_REASON_REQUIRED,
    ),
    (
        "reason_on_present_quote",
        lambda d, b: _inputs(d)["sessions"][1]["quotes"]["A"].update(
            {"missing_reason": "no_trade"}
        ),
        SchemaCode.MISSING_REASON_UNEXPECTED,
    ),
    (
        "unknown_reason",
        lambda d, b: _inputs(d)["sessions"][1]["quotes"].update({"A": b.missing("holiday")}),
        SchemaCode.UNKNOWN_MISSING_REASON,
    ),
    (
        "dividend_unknown_asset",
        lambda d, b: _inputs(d)["dividends"].append(_dividend(b, asset="Z")),
        SchemaCode.UNKNOWN_ASSET,
    ),
    (
        "dividend_unlisted_date",
        lambda d, b: _inputs(d)["dividends"].append(_dividend(b, ex_date="2024-02-03")),
        SchemaCode.UNLISTED_DATE,
    ),
    (
        "dividend_not_positive",
        lambda d, b: _inputs(d)["dividends"].append(_dividend(b, amount_per_share=b.num("0"))),
        SchemaCode.BAD_VALUE,
    ),
    (
        "duplicate_dividend",
        lambda d, b: _inputs(d)["dividends"].extend([_dividend(b), _dividend(b)]),
        SchemaCode.DUPLICATE_CORPORATE_ACTION,
    ),
    (
        "decision_on_last_session",
        _set(["inputs", "targets", 0, "decision_date"], "2024-02-05"),
        SchemaCode.DECISION_WITHOUT_EXECUTION_SESSION,
    ),
    (
        "duplicate_decision",
        lambda d, b: _inputs(d)["targets"].append(copy_target(d)),
        SchemaCode.DUPLICATE_DECISION_DATE,
    ),
    (
        "weight_unknown_asset",
        lambda d, b: _inputs(d)["targets"][0]["weights"].update({"Z": b.num("0.1")}),
        SchemaCode.UNKNOWN_ASSET,
    ),
    (
        "override_not_execution_session",
        _set(
            ["inputs", "fill_overrides"],
            [
                {
                    "session": "2024-02-02",
                    "asset": "A",
                    "status": "unfilled",
                    "reason_code": "no_trade",
                }
            ],
        ),
        SchemaCode.OVERRIDE_NOT_APPLICABLE,
    ),
    (
        "override_bad_reason",
        _set(
            ["inputs", "fill_overrides"],
            [{"session": "2024-02-01", "asset": "A", "status": "unfilled", "reason_code": "x"}],
        ),
        SchemaCode.UNKNOWN_MISSING_REASON,
    ),
    (
        "split_ratio_not_positive",
        _set(
            ["inputs", "splits"],
            [{"asset": "A", "effective_date": "2024-02-02", "ratio_new_shares_per_old": 0}],
        ),
        SchemaCode.BAD_VALUE,
    ),
    (
        "duplicate_split",
        lambda d, b: _inputs(d)["splits"].extend([split(b), split(b)]),
        SchemaCode.DUPLICATE_CORPORATE_ACTION,
    ),
]


def copy_target(doc: dict[str, Any]) -> dict[str, Any]:
    first: dict[str, Any] = _inputs(doc)["targets"][0]
    return {"decision_date": first["decision_date"], "weights": dict(first["weights"])}


def split(b: SimpleNamespace, ratio: str = "2", day: str = "2024-02-02") -> dict[str, Any]:
    return {"asset": "A", "effective_date": day, "ratio_new_shares_per_old": b.num(ratio)}


@pytest.mark.parametrize(("name", "mutate", "code"), SCHEMA_CASES, ids=[c[0] for c in SCHEMA_CASES])
def test_schema_rejections_have_named_codes(
    builders: SimpleNamespace, name: str, mutate: Mutator, code: SchemaCode
) -> None:
    doc = builders.base_doc()
    mutate(doc, builders)
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == code.value, name
    assert excinfo.value.code in str(excinfo.value)


def test_document_must_be_a_mapping() -> None:
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario([1, 2])
    assert excinfo.value.code == SchemaCode.WRONG_TYPE


def test_scenario_name_must_match_the_expected_name(builders: SimpleNamespace) -> None:
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(builders.base_doc(), expected_name="other")
    assert excinfo.value.code == SchemaCode.SCENARIO_NAME_MISMATCH


def test_duplicate_asset_id_and_unlisted_split_and_terminal_and_recovery_rules(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = b.two_asset_doc()
    _inputs(doc)["assets"][1]["id"] = "A"
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.DUPLICATE_ID

    doc = b.base_doc()
    _inputs(doc)["splits"] = [split(b, day="2024-02-03")]
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.UNLISTED_DATE

    def terminal(proceeds: Any, scenarios: list[Any]) -> dict[str, Any]:
        d = b.base_doc()
        _inputs(d)["sessions"][3]["quotes"]["A"] = b.missing("terminated")
        _inputs(d)["terminal_events"] = [
            {
                "asset": "A",
                "effective_date": b.DATES[3],
                "proceeds_per_share": proceeds,
                "recovery_scenarios": scenarios,
            }
        ]
        return d

    cases = [
        (terminal(None, []), SchemaCode.RECOVERY_SCENARIOS_REQUIRED),
        (terminal(b.num("5"), [b.num("0.5")]), SchemaCode.RECOVERY_SCENARIOS_UNEXPECTED),
        (terminal(None, [b.num("1.5")]), SchemaCode.RECOVERY_FRACTION_RANGE),
        (terminal(None, [b.num("-0.1")]), SchemaCode.RECOVERY_FRACTION_RANGE),
        (terminal(None, [b.num("0.5"), b.num("0.50")]), SchemaCode.DUPLICATE_ID),
        (terminal(b.num("-1"), []), SchemaCode.BAD_VALUE),
    ]
    for bad_doc, code in cases:
        with pytest.raises(ScenarioSchemaError) as excinfo:
            parse_scenario(bad_doc)
        assert excinfo.value.code == code.value

    doc = terminal(b.num("5"), [])
    _inputs(doc)["terminal_events"].append(dict(_inputs(doc)["terminal_events"][0]))
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.DUPLICATE_CORPORATE_ACTION


def test_quote_after_termination_and_action_after_termination_rejected(
    builders: SimpleNamespace,
) -> None:
    b = builders
    doc = b.base_doc()
    _inputs(doc)["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": b.DATES[2],
            "proceeds_per_share": b.num("5"),
            "recovery_scenarios": [],
        }
    ]
    with pytest.raises(ScenarioSchemaError) as excinfo:  # sessions 2 and 3 still have quotes
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.QUOTE_AFTER_TERMINATION

    doc = b.base_doc()
    _inputs(doc)["sessions"][3]["quotes"]["A"] = b.missing("terminated")
    _inputs(doc)["terminal_events"] = [
        {
            "asset": "A",
            "effective_date": b.DATES[3],
            "proceeds_per_share": b.num("5"),
            "recovery_scenarios": [],
        }
    ]
    _inputs(doc)["dividends"] = [_dividend(b, ex_date=b.DATES[3])]
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.BAD_VALUE


def test_override_on_missing_quote_is_rejected(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    _inputs(doc)["sessions"][1]["quotes"]["A"] = builders.missing("no_trade")
    _inputs(doc)["fill_overrides"] = [
        {"session": "2024-02-01", "asset": "A", "status": "unfilled", "reason_code": "no_trade"}
    ]
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.OVERRIDE_NOT_APPLICABLE


def test_duplicate_override_rejected(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    override = {
        "session": "2024-02-01",
        "asset": "A",
        "status": "unfilled",
        "reason_code": "no_trade",
    }
    _inputs(doc)["fill_overrides"] = [override, dict(override)]
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.DUPLICATE_ID


# ----------------------------------------------------------------------------- U1-U12


def _half_missing(d: dict[str, Any], _b: SimpleNamespace) -> None:
    _inputs(d)["sessions"][1]["quotes"]["A"] = {"open": None, "close": _b.num("1")}


def _two_unresolved(d: dict[str, Any], b: SimpleNamespace) -> None:
    d["inputs"] = _unresolved_doc(b)["inputs"]
    _inputs(d)["assets"].append({"id": "B", "price_basis": "raw"})
    for session in _inputs(d)["sessions"]:
        session["quotes"]["B"] = b.quote("10", "10")
    _inputs(d)["sessions"][3]["quotes"]["B"] = b.missing("terminated")
    _inputs(d)["terminal_events"].append(
        {
            "asset": "B",
            "effective_date": b.DATES[3],
            "proceeds_per_share": None,
            "recovery_scenarios": [b.num("0.5")],
        }
    )


def _rebalance_after_unresolved(d: dict[str, Any], b: SimpleNamespace) -> None:
    d["inputs"] = _unresolved_doc(b)["inputs"]
    _inputs(d)["targets"].append({"decision_date": b.DATES[2], "weights": {"A": b.num("0.1")}})


def _action_after_unresolved(d: dict[str, Any], b: SimpleNamespace) -> None:
    d["inputs"] = _unresolved_doc(b)["inputs"]
    _inputs(d)["assets"].append({"id": "B", "price_basis": "raw"})
    sessions = _inputs(d)["sessions"]
    for session in sessions:
        session["quotes"]["B"] = b.quote("10", "10")
    sessions.append(
        {"date": "2024-02-06", "quotes": {"A": b.missing("terminated"), "B": b.quote("10", "10")}}
    )
    _inputs(d)["dividends"] = [
        {"asset": "B", "ex_date": "2024-02-06", "amount_per_share": b.num("1")}
    ]


UNSUPPORTED_CASES: list[tuple[str, Mutator, UnsupportedCode]] = [
    ("U2", _half_missing, UnsupportedCode.U2_HALF_MISSING_QUOTE),
    ("U3_age", _set(["inputs", "max_stale_sessions"], 5), UnsupportedCode.U3_STALE_AGE_RULE),
    (
        "U3_exit",
        _set(["inputs", "stale_forced_exit"], True),
        UnsupportedCode.U3_STALE_AGE_RULE,
    ),
    (
        "U4_proceeds_date",
        lambda d, b: _inputs(d)["terminal_events"].append(
            {
                "asset": "A",
                "effective_date": b.DATES[3],
                "proceeds_per_share": b.num("1"),
                "recovery_scenarios": [],
                "proceeds_date": b.DATES[3],
            }
        ),
        UnsupportedCode.U4_PROCEEDS_AFTER_TERMINAL_DATE,
    ),
    (
        "U4_partial",
        lambda d, b: _inputs(d)["terminal_events"].append(
            {
                "asset": "A",
                "effective_date": b.DATES[3],
                "proceeds_per_share": b.num("1"),
                "recovery_scenarios": [],
                "partial_proceeds": b.num("1"),
            }
        ),
        UnsupportedCode.U4_PARTIAL_OR_CONTINGENT_PROCEEDS,
    ),
    (
        "U4_rebalance",
        _rebalance_after_unresolved,
        UnsupportedCode.U4_REBALANCE_AFTER_UNRESOLVED_TERMINAL,
    ),
    ("U4_action", _action_after_unresolved, UnsupportedCode.U4_ACTION_AFTER_UNRESOLVED_TERMINAL),
    ("U4_multiple", _two_unresolved, UnsupportedCode.U4_MULTIPLE_UNRESOLVED_TERMINALS),
    # U5 same-day split+dividend is RESOLVED (D112, conventions v1.4) and computed by both engines;
    # the remaining U5 limbs still raise. See test_u5_same_day_split_and_dividend.py for the
    # positive order/entitlement test and the combination that still raises.
    (
        "U5_pay_date",
        lambda d, b: _inputs(d)["dividends"].append(_dividend(b, pay_date="2024-02-05")),
        UnsupportedCode.U5_DIVIDEND_VARIANT,
    ),
    ("U5_withholding", _set(["inputs", "withholding_tax"], 1), UnsupportedCode.U5_DIVIDEND_VARIANT),
    (
        "U6",
        _set(["inputs", "assets", 0, "price_basis"], "dividend_adjusted"),
        UnsupportedCode.U6_NON_RAW_PRICE_BASIS,
    ),
    ("U7_cash", _set(["inputs", "cash_rate_daily"], 1), UnsupportedCode.U7_CASH_INTEREST),
    ("U7_rebate", _set(["inputs", "short_rebate_rate"], 1), UnsupportedCode.U7_BORROW_VARIANT),
    ("U7_htb", _set(["inputs", "hard_to_borrow_fee"], 1), UnsupportedCode.U7_BORROW_VARIANT),
    (
        "U8_partial",
        _set(
            ["inputs", "fill_overrides"],
            [
                {
                    "session": "2024-02-01",
                    "asset": "A",
                    "status": "partial",
                    "reason_code": "no_trade",
                }
            ],
        ),
        UnsupportedCode.U8_PARTIAL_FILL,
    ),
    ("U8_liquidity", _set(["inputs", "liquidity_cap"], 1), UnsupportedCode.U8_LIQUIDITY_OR_RETRY),
    (
        "U9_reverse",
        lambda d, b: _inputs(d)["splits"].append(split(b, ratio="0.5")),
        UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
    ),
    (
        "U9_fractional",
        lambda d, b: _inputs(d)["splits"].append(split(b, ratio="2.5")),
        UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
    ),
    (
        "U9_cash_in_lieu",
        lambda d, b: _inputs(d)["splits"].append(dict(split(b), cash_in_lieu=True)),
        UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
    ),
    ("U10", _set(["inputs", "deposits"], []), UnsupportedCode.U10_EXTERNAL_FLOWS),
    ("U11", _set(["inputs", "cost_scenarios"], []), UnsupportedCode.U11_COST_SCENARIO),
    ("U12", _set(["inputs", "max_gross_exposure"], 1), UnsupportedCode.U12_LEVERAGE_CAP),
]


@pytest.mark.parametrize(
    ("name", "mutate", "code"), UNSUPPORTED_CASES, ids=[c[0] for c in UNSUPPORTED_CASES]
)
def test_unsupported_cases_are_rejected_with_named_codes(
    builders: SimpleNamespace, name: str, mutate: Mutator, code: UnsupportedCode
) -> None:
    doc = builders.base_doc()
    mutate(doc, builders)
    with pytest.raises(UnsupportedScenarioError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == code.value, name
    assert isinstance(excinfo.value, ScenarioError)


def test_u1_and_u4_runtime_codes_exist_in_the_enum() -> None:
    codes = {c.value for c in UnsupportedCode}
    assert {"U1_NEGATIVE_CASH", "U1_NON_POSITIVE_EQUITY", "U4_UNRESOLVED_SHORT_POSITION"} <= codes


# ----------------------------------------------------------------------------- double counting


def test_double_counted_dividend_is_rejected_for_every_non_raw_basis(
    builders: SimpleNamespace,
) -> None:
    for basis in ("dividend_adjusted", "total_return", "vendor_total_return", "split_adjusted"):
        doc = builders.base_doc()
        _inputs(doc)["assets"][0]["price_basis"] = basis
        _inputs(doc)["dividends"] = [_dividend(builders)]
        with pytest.raises(DoubleCountedDividendError) as excinfo:
            parse_scenario(doc)
        assert excinfo.value.code == "DOUBLE_COUNTED_DIVIDEND"
        assert "dividend" in str(excinfo.value).lower()
        assert "A" in str(excinfo.value)
        assert excinfo.value.asset == "A"
        assert excinfo.value.price_basis == basis


def test_raw_prices_with_explicit_dividend_are_accepted(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    _inputs(doc)["dividends"] = [_dividend(builders)]
    scenario = parse_scenario(doc)
    assert len(scenario.dividends) == 1


# ----------------------------------------------------------------------------- derived data


def test_labels_are_not_a_property_of_the_inputs(builders: SimpleNamespace) -> None:
    """v1.1 (C17, D19): ``cost_scenario`` depends on the realised holdings, so the loader cannot
    know it; each engine computes it. The old input-only ``labels`` property is gone."""
    doc = builders.base_doc()
    _inputs(doc)["borrow_rate_daily"] = builders.num("0.0004")
    scenario = parse_scenario(doc)
    assert not hasattr(scenario, "labels")
    # a long-only run with a non-zero borrow rate and no provenance is NOT a cost scenario
    assert simulate(scenario).labels == ()
    # the rule itself, on the realised-holdings flag
    assert result_labels(scenario, short_held_at_close=True) == ("cost_scenario",)
    assert result_labels(scenario, short_held_at_close=False) == ()


def test_execution_targets_use_the_next_listed_session(builders: SimpleNamespace) -> None:
    scenario = parse_scenario(builders.base_doc())
    assert list(scenario.execution_targets()) == ["2024-02-01"]
    assert scenario.decision_date_of("2024-02-01") == "2024-01-31"
    assert scenario.unfilled_override("2024-02-01", "A") is None
    assert scenario.session_dates == builders.DATES
    assert scenario.asset_ids == ("A",)


def test_split_ratio_one_is_accepted(builders: SimpleNamespace) -> None:
    doc = builders.base_doc()
    _inputs(doc)["splits"] = [split(builders, ratio="1")]
    assert parse_scenario(doc).splits[0].ratio == 1


def test_missing_reasons_mirror_the_storage_vocabulary() -> None:
    assert frozenset(r.value for r in MissingReason) == MISSING_REASONS


# ----------------------------------------------------------------------------- YAML strictness

BASE_YAML = """
schema_version: 1
scenario: "s"
inputs:
  currency: "USD"
  starting_cash: 1000
  cost_rate: {fee: 0, half_spread: 0, slippage: 0, total: 0}
  borrow_rate_daily: 0
  cash_rate_daily: 0
  assets:
    - {id: "A", price_basis: "raw"}
  sessions:
    - date: "2024-01-31"
      quotes: {A: {open: 100, close: 100.5}}
    - date: "2024-02-01"
      quotes: {A: {open: 101, close: 102}}
  dividends: []
  splits: []
  terminal_events: []
  targets:
    - decision_date: "2024-01-31"
      weights: {A: 0.5}
  fill_overrides: []
"""


def test_valid_yaml_text_parses_exactly() -> None:
    scenario = parse_scenario_text(BASE_YAML, expected_name="s")
    quote = scenario.sessions[0].quotes["A"]
    assert quote.close is not None
    assert quote.close.numerator == 201
    assert quote.close.denominator == 2
    weight = scenario.targets[0].weights["A"]
    assert (weight.numerator, weight.denominator) == (1, 2)


@pytest.mark.parametrize(
    ("replacement", "code"),
    [
        ("starting_cash: &x 1000", SchemaCode.YAML_FEATURE_NOT_ALLOWED),
        ("starting_cash: !!int 1000", SchemaCode.YAML_FEATURE_NOT_ALLOWED),
        ("starting_cash: 1.0e+3", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: 1e3", SchemaCode.WRONG_TYPE),
        ("starting_cash: 1_000", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: 0x10", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: 0100", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: .5", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: .inf", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: .nan", SchemaCode.NOT_A_NUMBER),
        ("starting_cash: 1000\n  starting_cash: 2000", SchemaCode.DUPLICATE_KEY),
        ("<<: {x: 1}", SchemaCode.YAML_FEATURE_NOT_ALLOWED),
        ("1: 2", SchemaCode.WRONG_TYPE),
        ("starting_cash: [1", SchemaCode.YAML_SYNTAX),
    ],
)
def test_yaml_subset_is_enforced(replacement: str, code: SchemaCode) -> None:
    text = BASE_YAML.replace("starting_cash: 1000", replacement)
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario_text(text)
    assert excinfo.value.code == code.value


def test_alias_and_unquoted_date_are_rejected() -> None:
    aliased = BASE_YAML.replace("quotes: {A: {open: 101, close: 102}}", "quotes: *x").replace(
        '- date: "2024-01-31"', '- date: &x "2024-01-31"'
    )
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario_text(aliased)
    assert excinfo.value.code == SchemaCode.YAML_FEATURE_NOT_ALLOWED
    unquoted = BASE_YAML.replace('date: "2024-02-01"', "date: 2024-02-01")
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario_text(unquoted)
    assert excinfo.value.code == SchemaCode.UNQUOTED_DATE
    with pytest.raises(ScenarioSchemaError):
        load_yaml_exact_text("a: {")


def test_file_loading_limits_and_encoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = tmp_path / "s.yaml"
    good.write_text(BASE_YAML, encoding="utf-8")
    assert load_scenario(good).name == "s"
    wrong_name = tmp_path / "other.yaml"
    wrong_name.write_text(BASE_YAML, encoding="utf-8")
    with pytest.raises(ScenarioSchemaError) as excinfo:
        load_scenario(wrong_name)
    assert excinfo.value.code == SchemaCode.SCENARIO_NAME_MISMATCH
    binary = tmp_path / "b.yaml"
    binary.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ScenarioSchemaError) as excinfo:
        load_scenario(binary)
    assert excinfo.value.code == SchemaCode.YAML_SYNTAX
    monkeypatch.setattr(scenario_module, "MAX_SCENARIO_BYTES", 10)
    with pytest.raises(ScenarioSchemaError) as excinfo:
        load_scenario(good)
    assert excinfo.value.code == SchemaCode.BAD_VALUE


def test_expected_block_is_never_read() -> None:
    """Replacing ``expected`` by garbage changes neither the scenario nor the engine output."""
    path = FIXTURE_DIR / "03_two_assets_rebalance.yaml"
    text = path.read_text(encoding="utf-8")
    head, _sep, _tail = text.partition("\nexpected:")
    garbage = head + "\nexpected: [not, a, mapping, 1.5, null]\n"
    original = load_scenario(path)
    replaced = parse_scenario_text(garbage, expected_name=path.stem)
    assert replaced == original
    assert events_hash(simulate(replaced).events) == events_hash(simulate(original).events)
