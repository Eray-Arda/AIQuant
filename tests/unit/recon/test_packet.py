"""The reconciliation packet's claims, labels and refusals (plan WP12; [G p.9, 12], D117/D118).

These tests build the packet from the COMMITTED runner reports and assert what it may and may not
claim: both conventions labelled separately, the triage flags as investigation triggers, the U-R8
scenarios side by side with no headline, every unavailable member refused with a reason, and no
alpha anywhere.
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.recon import compare
from aiquant.recon import packet as pk

REPO_ROOT = Path(__file__).resolve().parents[3]
PERFORMANCE = REPO_ROOT / "reports" / "runner" / "performance.json"
ACCOUNT = REPO_ROOT / "reports" / "runner" / "account_performance.json"
ACCOUNTING = REPO_ROOT / "reports" / "wp11" / "accounting_factors.json"


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def built() -> dict[str, Any]:
    """The packet built from the committed inputs, with the benchmark treated as absent."""
    return pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "test", "run_kind": "test"},
    )


def test_the_packet_is_the_reconciliation_report_not_an_alpha_claim(built: dict[str, Any]) -> None:
    """No key claims alpha, and no headline is selected among the D55 scenarios."""
    text = json.dumps(built)
    for forbidden in ('"alpha": "', "alpha_claim", "sharpe", "headline_best"):
        assert forbidden not in text
    assert built["schema"] == pk.SCHEMA == "wp12_reconciliation_packet_v1"
    assert "not a claim of equity alpha" in built["scope"]
    assert built["u_r8_terminal_exposure"]["no_headline_selected"] is True
    for panel in built["panels"].values():
        for convention in panel.values():
            assert convention["no_headline_selected"] is True


def test_both_conventions_are_labelled_separately_in_every_panel(built: dict[str, Any]) -> None:
    """FR12: the gross-2 and gross-1 conventions both appear, labelled, per factor."""
    assert set(built["panels"]) == {"momentum", "lowvol"}
    for factor, panel in built["panels"].items():
        assert set(panel) == {
            compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
            compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
        }, factor
        assert panel[compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]["gross_exposure"] == 2
        assert panel[compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO]["gross_exposure"] == 1
        assert (
            panel[compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]["definition"]
            != panel[compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO]["definition"]
        )
        # Funding is pure leverage: every funded track is half the economic track of the same
        # recovery fraction. The reports publish 15-significant-digit decimals of the exact
        # fractions and each side is rounded independently, so on the REAL inputs the relation holds
        # to that publication precision only. The fixture proves the exact identity on hand values
        # and test_compare_conventions.py asserts it there.
        for track, economic_track in panel[compare.CONVENTION_ECONOMIC_FACTOR_SPREAD][
            "tracks"
        ].items():
            funded_track = panel[compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO]["tracks"][track]
            economic = Fraction(economic_track["mean"]["fraction"])
            funded = Fraction(funded_track["mean"]["fraction"])
            tolerance = abs(economic) / 10**14 + Fraction(1, 10**20)
            assert abs(2 * funded - economic) <= tolerance, track
            assert economic != 0
            assert funded != 0


def test_every_panel_carries_the_three_d55_tracks(built: dict[str, Any]) -> None:
    """U-R8: the three recovery fractions appear side by side, and the headline is withheld."""
    for panel in built["panels"].values():
        for convention in panel.values():
            assert set(convention["tracks"]) == {"1", "7/10", "0"}
            for track in convention["tracks"].values():
                assert track["months_defined"] > 0
                assert (
                    track["months_defined"] + track["months_undefined"] == track["months_calendar"]
                )


def test_the_comparison_refuses_every_member_with_a_reason(built: dict[str, Any]) -> None:
    """No benchmark series in this worktree: every member of the [G p.12] block is refused."""
    comparison = built["comparison"]
    assert comparison["status"] == "not_computable"
    assert comparison["code"] == pk.BENCHMARK_SERIES_UNAVAILABLE
    assert comparison["benchmark_present"] == {"lowvol": False, "momentum": False}
    for member, node in comparison["members"].items():
        assert node["status"] == "not_computable", member
        assert node["code"], member
        assert node["derivation"], member
    assert comparison["members"]["constituent_overlap"]["code"] == pk.CONSTITUENT_SERIES_UNAVAILABLE
    assert comparison["members"]["top10_disagreement_months"]["months"] == []
    assert comparison["method"]["newey_west_in_point_estimate"] is False
    assert comparison["method"]["uncertainty"]["seed"] == compare.BOOTSTRAP_SEED
    assert comparison["method"]["uncertainty"]["level"] == "0.95"


def test_the_triage_flags_are_triggers_never_gates(built: dict[str, Any]) -> None:
    """FR10: a refused input yields a null flag with the status recorded, and it is not a gate."""
    triage = built["triage"]
    assert triage["is_acceptance_gate"] is False
    assert triage["flag_status"] == "not_computable"
    assert triage["corr_below_0.7"] is None
    assert triage["vol_ratio_outside_0.5_2.0"] is None
    assert "investigation triggers, never acceptance gates" in triage["derivation"]


def test_missing_months_are_preserved_and_never_filled(built: dict[str, Any]) -> None:
    """The alignment block records every skipped and flat month, and the sets are disjoint."""
    for factor, block in built["alignment"].items():
        assert block["disjoint"] is True, factor
        total = (
            block["n_defined_months"]
            + block["n_skipped_months"]
            + block["n_flat_or_unlabelled_months"]
        )
        assert total == block["calendar_months"], factor
        for item in block["skipped_months"] + block["flat_or_unlabelled_months"]:
            assert item["month"] not in block["defined_months"]
        assert block["n_skipped_months"] > 0
        assert block["n_flat_or_unlabelled_months"] > 0


def test_the_u_r8_block_publishes_three_scenarios_per_month(built: dict[str, Any]) -> None:
    """Every terminal-exposure month carries the three tracks, no headline, both conventions."""
    block = built["u_r8_terminal_exposure"]
    assert block["month_count"] == len(block["months"]) > 0
    assert block["no_headline_selected"] is True
    for entry in block["months"]:
        assert entry["terminal_event_count"] > 0
        assert set(entry["tracks"]) == {"1", "7/10", "0"}
        for tracks in entry["tracks"].values():
            assert set(tracks) == {
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            }


def test_the_review_months_are_attributed_in_the_fixed_order(built: dict[str, Any]) -> None:
    """The ten outliers are attributed by the enforced order, with pipeline evidence."""
    review = built["review_months"]
    assert review["count"] == 10 == len(review["months"])
    assert review["order"] == [
        "DATA_AVAILABILITY",
        "UNIVERSE_MEMBERSHIP",
        "CORPORATE_ACTION_OR_TERMINAL_RETURN",
        "SIGNAL",
        "RANK_OR_BREAKPOINT",
        "WEIGHT",
        "EXECUTION_DATE",
        "COST",
    ]
    positions = {step: index for index, step in enumerate(review["order"])}
    for item in review["months"]:
        assert item["dominant_cause"] is not None
        assert item["steps"][-1]["step"] == item["dominant_cause"]
        assert item["steps_evaluated"] == len(item["steps"])
        claimed = positions[item["dominant_cause"]]
        for outcome in item["steps"]:
            assert positions[outcome["step"]] <= claimed
        assert item["steps"][-1]["evidence"], "the claiming step must publish its evidence"
    assert "NOT the benchmark-disagreement ranking" in review["basis"]


def test_the_net_panel_is_refused_with_the_recorded_account_raise(built: dict[str, Any]) -> None:
    """Phase 2b publishes no return number: the net panel is refused, never a fabricated value."""
    net = built["net_panel"]
    assert net["status"] == "not_computable"
    assert net["code"] == pk.ACCOUNT_PATH_UNAVAILABLE
    assert "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT" in net["derivation"]


def test_the_definition_table_reads_the_frozen_spec(built: dict[str, Any]) -> None:
    """One row per reference factor, plus the accounting diagnostic rows (E1, E3)."""
    table = built["definition_table"]
    factors = {row["factor"] for row in table["reference_factors"]}
    assert factors == {"momentum", "lowvol"}
    for row in table["reference_factors"]:
        for key in (
            "sample_dates",
            "universe",
            "exclusions",
            "weighting",
            "breakpoints",
            "formation_calendar",
            "currency",
            "sign",
            "normalization",
        ):
            assert key in row, key
        assert row["normalization"]["percent_to_decimal_conversions"] == 1
        assert row["normalization"]["rf_subtracted_from_published_long_short_factor"] is False
    diagnostics = {row["factor"]: row for row in table["diagnostic_rows"]}
    assert set(diagnostics) == {"profitability", "investment", "value"}
    for factor in ("profitability", "investment"):
        row = diagnostics[factor]
        assert row["status"] == "LIMITED"
        assert row["evidence_label"] == "fundamental-panel evidence LIMITED"
        assert row["exclude_from_PIT_claim"] is True
    value = diagnostics["value"]
    assert value["status"] == "UNRESOLVED"
    assert value["reason_code"] == "market_equity_unvalidated"
    assert value["ratio_emitted"] is False
    assert value["evidence_label"] == "fundamental-panel evidence LIMITED"


def test_the_matched_input_diagnostic_is_refused_without_inputs(built: dict[str, Any]) -> None:
    """[G p.12]'s re-run is a diagnostic: without matched inputs it refuses."""
    diagnostic = built["matched_input_diagnostic"]
    assert diagnostic["status"] == "not_computable"
    assert diagnostic["code"] == "MATCHED_INPUTS_UNAVAILABLE"
    assert "never a tuning loop" in diagnostic["note"]


def test_the_packet_is_deterministic_and_free_of_wall_clock_and_floats(
    built: dict[str, Any],
) -> None:
    """The document is a pure function: two builds are byte-identical, no float, no clock."""
    again = pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "test", "run_kind": "test"},
    )
    assert pk.canonical_json(built) == pk.canonical_json(again)
    floats = _floats(built)
    assert floats == [], f"a float reached the packet: {floats[:3]}"


def _floats(node: Any, path: str = "") -> list[str]:
    """Paths of every float in a document (exact numbers are never floats)."""
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            found.extend(_floats(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_floats(value, f"{path}[{index}]"))
    elif isinstance(node, float):
        found.append(path)
    return found


def test_the_cli_writes_both_files_and_prints_their_digests(tmp_path: Path) -> None:
    """``render_markdown`` and ``write_packet_outputs`` write the two committed artifacts."""
    packet = pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "test", "run_kind": "test"},
    )
    hashes = pk.write_packet_outputs(packet, tmp_path)
    assert set(hashes) == {"json", "md"}
    written = (tmp_path / "packet.json").read_text(encoding="utf-8")
    assert written == pk.canonical_json(packet)
    markdown = (tmp_path / "packet.md").read_text(encoding="utf-8")
    assert markdown.startswith("# WP12 reconciliation packet (Gate A3)")
    assert "not computable" in markdown
