"""calibration_spec v2: format rules, every numeric leaf has a source, the hash is stable."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from aiquant.audit import universe_counts
from aiquant.equity.calibration import (
    DEFAULT_SPEC_PATH,
    FROZEN_STATUS,
    CalibrationSpecError,
    CalibrationSpecNotFrozenError,
    canonical_json,
    iter_parameters,
    load_calibration_spec,
    load_frozen_calibration_spec,
    parse_calibration_spec,
    require_frozen,
    spec_hash,
)
from aiquant.equity.universe import (
    DOLLAR_VOLUME_MINIMUM_USD,
    PRICE_BAND_HALF_WIDTH_USD,
    PRICE_MINIMUM_USD,
)

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / DEFAULT_SPEC_PATH
MINIMAL = """
metadata:
  a: {value: 1, source: "[G p.9]"}
universe: {a: {value: "x", source: D54}}
screen: {a: {value: true, source: D47}}
history: {a: {value: 11, source: D31}}
dates: {a: {value: "x", source: "[G p.8]"}}
signals: {a: {value: "x", source: "[G p.10]"}}
ranking_and_legs: {a: {value: 100, source: "[G p.9]"}}
portfolios: {a: {value: "0.5", source: "[G p.9]"}}
holding_and_returns: {a: {value: "x", source: "[G p.8]"}}
costs: {a: {value: 10, source: D49}}
tolerance: {a: {value: "0.0000000001", source: D51}}
availability: {a: {value: "x", source: D50}}
terminal_events: {a: {value: ["1.0", "0.7"], source: D55}}
labels: {a: {value: true, source: D52}}
missing_data: {a: {value: "x", source: "[G p.7]"}}
unresolved: {a: {unresolved: true, source: D56, note: n}}
"""


def test_the_real_spec_loads_and_every_leaf_has_a_source() -> None:
    spec = load_calibration_spec(SPEC)
    leaves = list(iter_parameters(spec.tree))
    assert len(leaves) > 150
    for path, node in leaves:
        assert isinstance(node["source"], str), path
        assert node["source"].strip(), path
        assert re.search(r"\[G p\.\d+|\bD\d+\b|\bE\d+\b", node["source"]), path
        # a frozen parameter always carries a value; an unresolved item never does
        assert ("value" in node) != ("unresolved" in node), path


def test_every_numeric_leaf_is_inside_a_value_source_pair() -> None:
    """Walk the raw tree: no int/decimal-string exists outside a node that has a source."""
    spec = load_calibration_spec(SPEC)

    def walk(node: object, under_source: bool, path: str) -> int:
        count = 0
        if isinstance(node, dict):
            has_source = "source" in node
            for key, child in node.items():
                count += walk(child, under_source or has_source, f"{path}.{key}")
        elif isinstance(node, list):
            for i, child in enumerate(node):
                count += walk(child, under_source, f"{path}[{i}]")
        else:
            is_number = isinstance(node, int) and not isinstance(node, bool)
            is_decimal_text = isinstance(node, str) and re.fullmatch(r"-?\d+(\.\d+)?", node)
            if is_number or is_decimal_text:
                assert under_source, f"numeric leaf without a source: {path}"
                count = 1
        return count

    assert walk(spec.tree, False, "") > 40


def test_frozen_values_match_the_guide_and_the_code_constants() -> None:
    spec = load_calibration_spec(SPEC)
    from fractions import Fraction

    assert Fraction(spec.value("screen.price_minimum_usd")) == PRICE_MINIMUM_USD
    assert (
        Fraction(spec.value("screen.band_half_width_usd_per_unit_factor"))
        == PRICE_BAND_HALF_WIDTH_USD
    )
    assert Fraction(spec.value("screen.dollar_volume_minimum_usd")) == DOLLAR_VOLUME_MINIMUM_USD
    assert spec.value("screen.dollar_volume_window_sessions") == 60
    assert spec.value("screen.dollar_volume_required_usable_sessions") == 60
    assert spec.value("history.lowvol_max_gap_sessions") == 5  # D37
    assert spec.value("history.lowvol_window_return_slots") == 252  # D38
    assert spec.value("history.lowvol_min_valid_observations") == 240  # [G p.10]
    assert spec.value("history.momentum_valid_monthly_returns") == 11  # D31
    assert spec.value("ranking_and_legs.min_total_names") == 100
    assert spec.value("ranking_and_legs.min_names_per_leg") == 20
    assert spec.value("costs.execution_cost_bp_per_side") == 10  # D49
    assert spec.value("costs.cost_scenario_multipliers") == [1, 2, 3]
    assert Fraction(spec.value("costs.borrow_rate_per_year")) == Fraction(25, 10000)
    assert spec.value("terminal_events.recovery_scenarios_fraction_of_last_valid_close") == [
        "1.0",
        "0.7",
        "0.0",
    ]
    assert spec.value("tolerance.production_return_abs") == "0.0000000001"  # 1e-10, D51
    assert spec.value("dates.accounting_max_age_months") == 18
    assert spec.value("portfolios.economic_factor_spread_gross_exposure") == 2
    assert spec.value("portfolios.funded_gross_exposure") == 1


def test_unresolved_items_have_no_value() -> None:
    spec = load_calibration_spec(SPEC)
    with pytest.raises(KeyError):
        spec.value("unresolved.reverse_split_raw_close_recovery")
    with pytest.raises(KeyError):
        spec.value("screen.no_such_parameter")
    with pytest.raises(KeyError):
        spec.value("screen")


def test_hash_is_stable_and_independent_of_presentation() -> None:
    first = load_calibration_spec(SPEC)
    second = load_calibration_spec(SPEC)
    assert first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(canonical_json(first.tree).encode("ascii")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", first.sha256)
    text = SPEC.read_text(encoding="utf-8")
    # comments, CRLF line endings and trailing blank lines do not change the hash
    noisy = "# another comment\n" + text.replace("\n", "\r\n") + "\n\n# tail\n"
    assert parse_calibration_spec(noisy).sha256 == first.sha256


def test_hash_does_not_depend_on_key_order_or_quoting() -> None:
    a = parse_calibration_spec(MINIMAL)
    reordered = MINIMAL.replace(
        'metadata:\n  a: {value: 1, source: "[G p.9]"}',
        'metadata:\n  a: {source: "[G p.9]", value: 1}',
    ).replace("source: D54", 'source: "D54"')
    assert parse_calibration_spec(reordered).sha256 == a.sha256
    assert spec_hash(a.tree) == a.sha256


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t.replace("value: 1,", "value: 2,"),
        lambda t: t.replace('source: "[G p.9]"}\nuniverse', 'source: "[G p.10]"}\nuniverse'),
        lambda t: t.replace("note: n", "note: m"),
        lambda t: t.replace("  a: {value: 1", "  b: {value: 1"),
    ],
)
def test_hash_changes_with_any_value_source_note_or_key_change(edit) -> None:  # type: ignore[no-untyped-def]
    assert parse_calibration_spec(edit(MINIMAL)).sha256 != parse_calibration_spec(MINIMAL).sha256


def test_real_spec_value_change_changes_the_hash() -> None:
    text = SPEC.read_text(encoding="utf-8")
    changed = text.replace(
        "lowvol_max_gap_sessions:\n    value: 5", "lowvol_max_gap_sessions:\n    value: 6"
    )
    assert changed != text
    assert parse_calibration_spec(changed).sha256 != load_calibration_spec(SPEC).sha256


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace("value: 1,", "value: 1.5,"), "float"),
        (lambda t: t.replace('{value: 1, source: "[G p.9]"}', "7"), "bare"),
        (lambda t: t.replace('{value: 1, source: "[G p.9]"}', "{value: 1}"), "source"),
        (lambda t: t.replace('source: "[G p.9]"}\nuniverse', 'source: "   "}\nuniverse'), "source"),
        (
            lambda t: t.replace('source: "[G p.9]"}\nuniverse', 'source: "my own idea"}\nuniverse'),
            "cite",
        ),
        (
            lambda t: t.replace(
                '{value: 1, source: "[G p.9]"}', "{value: 1, source: D31, extra: 1}"
            ),
            "unexpected",
        ),
        (
            lambda t: t.replace('{value: 1, source: "[G p.9]"}', "{value: {x: 1}, source: D31}"),
            "unsupported",
        ),
        (
            lambda t: t.replace('{value: 1, source: "[G p.9]"}', "{value: [], source: D31}"),
            "empty list",
        ),
        (
            lambda t: t.replace('{value: 1, source: "[G p.9]"}', "{value: [1.5], source: D31}"),
            "float",
        ),
        (
            lambda t: t.replace("unresolved: true, source: D56", "unresolved: false, source: D56"),
            "true",
        ),
        (
            lambda t: t.replace(
                "unresolved: true, source: D56", "unresolved: true, value: 1, source: D56"
            ),
            "unexpected",
        ),
        (lambda t: t.replace("note: n", "note: 5"), "note"),
        (lambda t: t.replace("unresolved: {a:", "unknown_section: {a:"), "missing sections"),
        (lambda t: t + "\nextra_section: {a: {value: 1, source: D1}}\n", "unknown sections"),
        (
            lambda t: t.replace("metadata:\n  a:", "metadata:\n  a: {value: 1, source: D1}\n  a:"),
            "duplicate",
        ),
        (lambda t: t.replace("history: {a: {value: 11, source: D31}}", "history: {}"), "empty"),
        (lambda t: "- a\n- b\n", "mapping"),
        (lambda t: "a: [unclosed", "YAML"),
        (
            lambda t: t.replace("metadata:", "metadata:\n  1: {value: 1, source: D1}\n  x_:"),
            "string",
        ),
        (
            lambda t: t.replace("metadata:", "metadata_not_a_section:").replace(
                "universe:", "metadata:\n  value: 1\nuniverse:"
            ),
            "section",
        ),
    ],
)
def test_format_violations_are_rejected(edit, message: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(CalibrationSpecError, match=message):
        parse_calibration_spec(edit(MINIMAL))


def test_minimal_document_is_valid() -> None:
    assert parse_calibration_spec(MINIMAL).value("terminal_events.a") == ["1.0", "0.7"]


# ------------------------------------------------------------------------------ D66/D79 freeze
#: Canonical SHA-256 of the frozen v2 spec. Any change to the spec changes it: that needs a NEW
#: spec version and a written reason (D66), never an edit of this constant to make a test pass.
#: v1 was frozen by D66; D79/D81 added the price-discontinuity ratio 10 and its readings (v2).
FROZEN_V2_SHA256 = "edd299110667d446383824bbe3f6aa76f94522e9d549cc14f583ccfbab43cfba"


def test_the_real_spec_is_frozen_v2_and_its_hash_is_pinned() -> None:
    spec = load_calibration_spec(SPEC)
    assert spec.value("metadata.status") == FROZEN_STATUS == "FROZEN_v2"
    status_node = spec.tree["metadata"]["status"]
    assert "D66" in status_node["source"]
    assert spec.value("metadata.spec_version") == 2
    assert spec.sha256 == FROZEN_V2_SHA256


def test_load_frozen_accepts_the_real_spec() -> None:
    spec = load_frozen_calibration_spec(SPEC)
    assert spec.sha256 == load_calibration_spec(SPEC).sha256
    assert require_frozen(spec) is spec


def draft_spec(tmp_path: Path, status: str | None) -> Path:
    text = SPEC.read_text(encoding="utf-8")
    if status is None:
        edited = text.replace("  status:\n", "  status_renamed:\n")
    else:
        edited = text.replace('value: "FROZEN_v2"', f"value: {status}")
    assert edited != text
    path = tmp_path / "draft.yaml"
    path.write_text(edited, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "status",
    [
        '"v1_candidate_pending_user_signoff"',
        '"FROZEN_v1"',
        '"frozen_v2"',
        '"FROZEN_v2 "',
        "2",
        "true",
    ],
)
def test_a_spec_that_is_not_frozen_v2_is_refused_for_real_data(tmp_path: Path, status: str) -> None:
    path = draft_spec(tmp_path, status)
    assert load_calibration_spec(path).sha256  # a draft still loads (tests, drafting)
    with pytest.raises(CalibrationSpecNotFrozenError, match="FROZEN_v2"):
        load_frozen_calibration_spec(path)
    with pytest.raises(CalibrationSpecNotFrozenError):
        require_frozen(load_calibration_spec(path))


def test_a_spec_without_a_status_is_refused(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, None)
    with pytest.raises(CalibrationSpecNotFrozenError, match="missing"):
        load_frozen_calibration_spec(path)


def test_not_frozen_error_is_a_calibration_spec_error() -> None:
    assert issubclass(CalibrationSpecNotFrozenError, CalibrationSpecError)


def test_the_universe_pipeline_refuses_a_draft_spec_before_touching_data(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, '"v1_candidate_pending_user_signoff"')
    argv = [
        "--spec",
        str(path),
        "--normalized-root",
        str(tmp_path / "does_not_exist"),
        "--out-dir",
        str(tmp_path / "out"),
        "--detail-dir",
        str(tmp_path / "detail"),
    ]
    with pytest.raises(CalibrationSpecNotFrozenError):
        universe_counts.main(argv)
    assert not (tmp_path / "out").exists()  # nothing was written


def test_decisions_d62_to_d65_are_recorded_with_sources() -> None:
    spec = load_calibration_spec(SPEC)

    def source(path: str) -> str:
        node: object = spec.tree
        for part in path.split("."):
            assert isinstance(node, dict)
            node = node[part]
        assert isinstance(node, dict)
        return str(node["source"])

    # D62 security-type fallback
    assert spec.value("universe.security_type_us_district_and_territory_codes") == [
        "DC",
        "PR",
        "GU",
        "VI",
        "AS",
        "MP",
    ]
    assert source("universe.security_type_us_district_and_territory_codes") == "D62"
    assert "business_address" in spec.value(
        "universe.security_type_fallback_when_state_of_incorporation_missing"
    )
    assert source("universe.security_type_fallback_when_state_of_incorporation_missing") == "D62"
    assert spec.value("universe.security_type_classification_basis_values") == [
        "state_of_incorporation",
        "business_address_fallback",
    ]
    # D63 unavailable rebalance
    assert source("missing_data.unavailable_rebalance_academic_path") == "D63"
    assert "never_zero_never_carried" in spec.value(
        "missing_data.unavailable_rebalance_academic_path"
    )
    assert "next_session_open" in spec.value("missing_data.unavailable_rebalance_account_path")
    assert spec.value("missing_data.unavailable_rebalance_account_period_label") == (
        "flat (unavailable)"
    )
    # D64 stale rule
    assert source("missing_data.stale_bar_rule") == "D64"
    assert spec.value("missing_data.stale_bar_reason") == "no_trade"
    assert spec.value("missing_data.stale_bar_evidence") == "vendor_volume_not_price_equality"
    assert "D64" in source("screen.zero_volume_usable_quote_counts_as_zero")
    # D65 U8 and special closures
    assert spec.value("screen.split_date_uncertain_code") == "price_split_date_uncertain"
    assert "price_split_date_uncertain" in spec.value("screen.codes")
    assert source("screen.split_date_uncertain_decision_session_is_excluded") == "D65"
    assert "2025-01-09" in spec.value("dates.nyse_special_closures_in_calendar")


def test_resolved_items_left_the_unresolved_list() -> None:
    spec = load_calibration_spec(SPEC)
    unresolved = {p for p, node in iter_parameters(spec.tree) if "unresolved" in node}
    assert unresolved == {
        "unresolved.reverse_split_raw_close_recovery",  # E2
        "unresolved.historical_market_equity",  # E3
        "unresolved.per_factor_eligible_counts",  # WP9/WP10
        "unresolved.resolved_terminal_event_proceeds_inside_window",  # U-L2 (D65)
    }
    # D63, D64 and D65 resolved these
    for gone in (
        "carried_positions_when_rebalance_unavailable",
        "split_date_uncertainty_window_at_decision",
        "lowvol_stale_flag_derivation",
        "nyse_special_closures_after_scheduled_holidays",
    ):
        assert f"unresolved.{gone}" not in unresolved
