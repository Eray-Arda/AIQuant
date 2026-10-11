"""Loader hardening: deeply nested YAML, optional NYSE session validation (review MINORs)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aiquant.engine.errors import ScenarioError, ScenarioSchemaError, SchemaCode
from aiquant.engine.scenario import (
    load_scenario,
    load_yaml_exact_text,
    parse_scenario,
    parse_scenario_text,
)

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"
#: Fixtures 02, 03 and 08 deliberately list sparse sessions (C21) to keep the hand arithmetic small.
SPARSE_FIXTURES = ("02_one_asset", "03_two_assets_rebalance", "08_drifted_weight_rebalance")


# ----------------------------------------------------------------------------- deep YAML


@pytest.mark.parametrize("depth", [5_000, 100_000])
@pytest.mark.parametrize(
    "shape",
    ["flow_sequence", "flow_mapping", "block_sequence"],
)
def test_deeply_nested_yaml_is_a_scenario_error_not_a_recursion_error(
    shape: str, depth: int
) -> None:
    if shape == "flow_sequence":
        text = "a: " + "[" * depth + "]" * depth
    elif shape == "flow_mapping":
        text = "a: " + "{k: " * depth + "1" + "}" * depth
    else:
        text = "a:\n" + "".join(" " * i + "- \n" for i in range(min(depth, 4_000)))
    with pytest.raises(ScenarioSchemaError) as excinfo:
        load_yaml_exact_text(text)
    assert excinfo.value.code == SchemaCode.YAML_TOO_DEEP.value
    assert isinstance(excinfo.value, ScenarioError)
    with pytest.raises(ScenarioSchemaError) as via_parse:
        parse_scenario_text(text)
    assert via_parse.value.code == SchemaCode.YAML_TOO_DEEP.value


def test_moderately_nested_yaml_is_still_parsed_normally() -> None:
    # 100 levels is not "too deep": it reaches the schema check and fails there, by name
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario_text("a: " + "[" * 100 + "]" * 100)
    assert excinfo.value.code != SchemaCode.YAML_TOO_DEEP.value


# ----------------------------------------------------------------------------- NYSE sessions


def test_default_is_no_session_check_and_sparse_fixtures_load() -> None:
    for name in SPARSE_FIXTURES:
        assert load_scenario(FIXTURE_DIR / f"{name}.yaml").session_dates  # documented default


def test_nyse_validation_accepts_contiguous_lists_and_rejects_the_sparse_fixtures() -> None:
    contiguous = [
        p
        for p in sorted(FIXTURE_DIR.glob("*.yaml"))
        if p.stem not in SPARSE_FIXTURES
        # rejected for other reasons at load: 13 (C08), 14b (C23), 16a-16c (C25, v1.3)
        and not p.stem.startswith(("13_", "14b_", "16a_", "16b_", "16c_"))
    ]
    assert len(contiguous) == 18  # 13 before v1.3, plus 15, 15b, 17, 18 and 19 (U5/D112)
    for path in contiguous:
        assert load_scenario(path, validate_sessions="nyse").session_dates
    for name in SPARSE_FIXTURES:
        with pytest.raises(ScenarioSchemaError) as excinfo:
            load_scenario(FIXTURE_DIR / f"{name}.yaml", validate_sessions="nyse")
        assert excinfo.value.code == SchemaCode.SESSION_GAP.value
        assert "skips NYSE session" in str(excinfo.value)
        assert "C21" in str(excinfo.value)


def test_nyse_validation_names_non_sessions_and_out_of_bounds_dates(
    builders: SimpleNamespace,
) -> None:
    def with_date(index: int, day: str) -> dict[str, Any]:
        doc = builders.base_doc()
        doc["inputs"]["sessions"][index]["date"] = day
        return doc

    assert parse_scenario(builders.base_doc(), validate_sessions="nyse").session_dates
    # Saturday inside the range
    with pytest.raises(ScenarioSchemaError) as weekend:
        parse_scenario(with_date(2, "2024-02-03"), validate_sessions="nyse")
    assert weekend.value.code == SchemaCode.SESSION_NOT_NYSE.value
    assert "2024-02-03" in str(weekend.value)
    assert weekend.value.location == "inputs.sessions[2].date"
    # a holiday (Presidents Day) at the end
    with pytest.raises(ScenarioSchemaError) as holiday:
        parse_scenario(with_date(3, "2024-02-19"), validate_sessions="nyse")
    assert holiday.value.code == SchemaCode.SESSION_NOT_NYSE.value
    # beyond the calendar bounds: never extrapolated
    with pytest.raises(ScenarioSchemaError) as far:
        parse_scenario(with_date(3, "2031-02-05"), validate_sessions="nyse")
    assert far.value.code == SchemaCode.SESSION_NOT_NYSE.value
    assert "bounds" in str(far.value)
    # without the option none of these is checked
    assert parse_scenario(with_date(2, "2024-02-03")).session_dates[2] == "2024-02-03"


def test_unknown_validation_mode_is_a_value_error(builders: SimpleNamespace) -> None:
    for call in (
        lambda: parse_scenario(builders.base_doc(), validate_sessions="calendar"),
        lambda: load_scenario(FIXTURE_DIR / "01_cash_only.yaml", validate_sessions="x"),
        lambda: parse_scenario_text("a: 1", validate_sessions=""),
    ):
        with pytest.raises(ValueError, match="validate_sessions"):
            call()
    path = FIXTURE_DIR / "01_cash_only.yaml"
    assert parse_scenario_text(path.read_text(encoding="utf-8"), validate_sessions="nyse")
