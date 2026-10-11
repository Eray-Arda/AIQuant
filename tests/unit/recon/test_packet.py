"""The reconciliation packet's claims, labels and refusals (plan WP12; [G p.9, 12], D117/D118).

These tests build the packet from the COMMITTED runner reports and assert what it may and may not
claim: both conventions labelled separately, the triage flags as investigation triggers, the U-R8
scenarios side by side with no headline, every unavailable member refused with a reason, every
member COMPUTED when a benchmark series is loaded, and no alpha anywhere.

The benchmark cases use synthetic in-memory :class:`BenchmarkLoad` values (the same objects the
CLI's loader produces; the loader itself is tested on real-shaped ZIPs in
``test_benchmarks.py``), so no test needs the gitignored ``data/``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.recon import compare
from aiquant.recon import packet as pk
from aiquant.recon.benchmarks import BENCHMARK_SPECS, BenchmarkLoad, BenchmarkSeries

REPO_ROOT = Path(__file__).resolve().parents[3]
PERFORMANCE = REPO_ROOT / "reports" / "runner" / "performance.json"
ACCOUNT = REPO_ROOT / "reports" / "runner" / "account_performance.json"
ACCOUNTING = REPO_ROOT / "reports" / "wp11" / "accounting_factors.json"


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _build(*, benchmarks: Mapping[str, BenchmarkLoad] | None = None) -> dict[str, Any]:
    return pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "test", "run_kind": "test"},
        benchmarks=benchmarks,
    )


@pytest.fixture(scope="module")
def built() -> dict[str, Any]:
    """The packet built from the committed inputs, with the benchmark treated as absent."""
    return _build()


# --- synthetic comparator series (the same objects benchmarks.load_benchmark returns) ---------
#: The candidate's defined months are the report's HOLDING months, 2021-12..2025-09 (46 of them);
#: the synthetic series cover a subset and two months outside that calendar (2021-11, 2025-10) so
#: the slicing to our defined months is visible.
MOMENTUM_VALUES: Mapping[str, str] = {
    "2021-11": "0.012",
    "2022-01": "0.021",
    "2022-04": "-0.014",
    "2022-07": "0.033",
    "2022-10": "0.008",
    "2023-04": "-0.026",
    "2023-10": "0.041",
    "2024-04": "0.019",
    "2025-09": "-0.007",
    "2025-10": "0.004",
}
LOWVOL_VALUES: Mapping[str, str] = {
    "2021-11": "-0.005",
    "2022-01": "0.013",
    "2022-04": "0.022",
    "2022-07": "-0.031",
    "2022-10": "0.044",
    "2023-04": "0.017",
    "2023-10": "-0.023",
    "2024-04": "0.029",
    "2025-09": "0.011",
    "2025-10": "-0.008",
}
#: A published month the release itself marks missing, inside the candidate's own month range.
MOMENTUM_MISSING: Mapping[str, str] = {"2024-10": "no_trade"}
LOWVOL_MISSING: Mapping[str, str] = {"2024-10": "outage"}
#: The months of our report both synthetic series cover with a value (the comparison overlap).
OVERLAP_MONTHS: tuple[str, ...] = (
    "2022-01",
    "2022-04",
    "2022-07",
    "2022-10",
    "2023-04",
    "2023-10",
    "2024-04",
    "2025-09",
)


def synthetic_load(
    factor: str, values: Mapping[str, str], missing: Mapping[str, str]
) -> BenchmarkLoad:
    """A loaded benchmark series over the given months (no file involved: the CLI passes loads)."""
    spec = BENCHMARK_SPECS[factor]
    months = tuple(sorted({*values, *missing}))
    series = BenchmarkSeries(
        spec=spec,
        archive_path=f"synthetic/{spec.archive_name}",
        archive_sha256="0" * 64,
        first_month=months[0],
        last_month=months[-1],
        months=months,
        values={month: Fraction(text) for month, text in values.items()},
        missing=dict(missing),
    )
    return BenchmarkLoad(
        factor=factor,
        status="loaded",
        code=None,
        reason=f"synthetic comparator for {factor}",
        searched_root=spec.root,
        candidate_archives=(series.archive_path,),
        series=series,
    )


def failed_load(factor: str) -> BenchmarkLoad:
    """A present-but-unreadable snapshot, as benchmarks.load_benchmark reports one."""
    spec = BENCHMARK_SPECS[factor]
    return BenchmarkLoad(
        factor=factor,
        status="failed",
        code=pk.BENCHMARK_READ_FAILED,
        reason=f"{spec.root}/snap-1/{spec.archive_name} exists but cannot be read: "
        "ParseError: synthetic corruption",
        searched_root=spec.root,
        candidate_archives=(f"{spec.root}/snap-1/{spec.archive_name}",),
        series=None,
    )


def synthetic_loads() -> dict[str, BenchmarkLoad]:
    return {
        "momentum": synthetic_load("momentum", MOMENTUM_VALUES, MOMENTUM_MISSING),
        "lowvol": synthetic_load("lowvol", LOWVOL_VALUES, LOWVOL_MISSING),
    }


@pytest.fixture(scope="module")
def benchmarked() -> dict[str, Any]:
    """The packet built with BOTH synthetic comparators loaded (a 7-month overlap each)."""
    return _build(benchmarks=synthetic_loads())


def test_the_packet_is_the_reconciliation_report_not_an_alpha_claim(built: dict[str, Any]) -> None:
    """No key claims alpha; no headline is selected and no account-level statistic is combined.

    The net panel republishes the account report, so a ``sharpe`` node exists only INSIDE a
    published segment, where it is a [G p.20] fact of that segment: the account level carries the
    arithmetic facts of the continuous ledger only, never a combined Sharpe, drawdown or turnover
    (U21 withheld, D73).
    """
    text = json.dumps(built)
    for forbidden in ('"alpha": "', "alpha_claim", "headline_best"):
        assert forbidden not in text
    assert built["schema"] == pk.SCHEMA == "wp12_reconciliation_packet_v1"
    assert "not a claim of equity alpha" in built["scope"]
    assert built["u_r8_terminal_exposure"]["no_headline_selected"] is True
    for panel in built["panels"].values():
        for convention in panel.values():
            assert convention["no_headline_selected"] is True
    net = built["net_panel"]
    assert net["no_headline_selected"] is True
    assert net["combination"]["status"] == "withheld"
    assert net["combination"]["unresolved"] == "U21"
    for row in net["accounts"]:
        identity = (row["factor"], row["portfolio_label"], row["cost_scenario"]["key"])
        for combined in ("sharpe", "maximum_drawdown", "turnover"):
            assert combined not in row["account"], (identity, combined)
        for segment in row["segments"]:
            assert "sharpe" in segment
            assert "maximum_drawdown" in segment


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


def test_the_net_panel_mirrors_the_complete_phase_2b_account_report(built: dict[str, Any]) -> None:
    """[G p.12]: the net panel is the ACCOUNT path, mirrored row by row, per segment, no headline.

    The committed report (D131) publishes 36/36 accounts complete with their per-segment [G p.20]
    packets and the arithmetic facts of the continuous ledger. The panel republishes exactly those
    rows; this test proves the mirror is exact, the availability join counts, the D55/D76
    discipline (three recovery variants side by side, ``is_headline`` false everywhere, nothing
    selected) and a sample of the per-segment values, read from the report's own decimals.
    """
    net = built["net_panel"]
    report = _read(ACCOUNT)
    assert net["status"] == "computed"
    assert net["summary"] == report["summary"]
    assert net["accounts"] == report["accounts"], "mirror the report, never curate it"
    assert net["summary"]["runs"] == net["summary"]["complete_runs"] == 36
    assert net["summary"]["unavailable_runs"] == 0
    assert net["summary"]["engine_raises"]["total"] == 0
    assert net["availability"]["account_runs"] == {"rows": 36, "complete": 36, "unavailable": 0}
    assert net["availability"]["factor_months"]["rows"] == 236
    assert net["availability"]["factor_months"]["available"] == 188
    assert net["availability"]["factor_months"]["unavailable"] == 48
    assert net["availability"]["factor_months"]["by_factor"] == {
        "lowvol": {"available": 94, "unavailable": 24},
        "momentum": {"available": 94, "unavailable": 24},
    }
    groups: dict[tuple[str, str, str], list[str]] = {}
    for row in net["accounts"]:
        assert row["status"] == "complete"
        assert row["recovery_variant"]["is_headline"] is False
        groups.setdefault(
            (row["factor"], row["portfolio_label"], row["cost_scenario"]["key"]), []
        ).append(row["recovery_variant"]["fraction"])
    assert len(groups) == 12, "2 factors x 2 portfolio labels x 3 cost scenarios"
    for key, fractions in groups.items():
        assert sorted(fractions, key=Fraction, reverse=True) == ["1", "7/10", "0"], key
    sample = next(
        row
        for row in net["accounts"]
        if (
            row["factor"],
            row["portfolio_label"],
            row["cost_scenario"]["key"],
            row["recovery_variant"]["fraction"],
        )
        == ("momentum", "ECONOMIC_FACTOR_SPREAD", "1x", "1")
    )
    flat, labelled = sample["segments"]
    assert flat["tag"] == "FLAT_UNAVAILABLE"
    assert flat["closed_at_open_of_session"] == "2021-12-01"
    assert labelled["tag"] == "ECONOMIC_FACTOR_SPREAD"
    assert labelled["return"]["decimal"] == "0.4912972101464685137319212735"
    assert labelled["close_sessions"] == 972
    assert labelled["maximum_drawdown"]["amount_usd"]["decimal"] == "347438.1228576400737450776135"
    assert labelled["sharpe"]["annualised"]["decimal"] == "0.5821784994077674244391847"
    assert labelled["daily"]["worst_day"]["decimal"] == "-0.07082323442977289948366197667"
    assert sample["account"]["final_equity"]["decimal"] == "1491297.210146468513731921273"
    assert sample["account"]["continuity"]["agrees"] is True
    assert (
        sample["account"]["continuity"]["account_return_from_equities"]
        == sample["account"]["continuity"]["account_return_from_segment_chain"]
        == labelled["return"]
    )
    # the availability join is status-driven: every account run is complete, so the attribution's
    # data-availability step abstains and the review months are claimed by their terminal exposure.
    assert {item["dominant_cause"] for item in built["review_months"]["months"]} == {
        "CORPORATE_ACTION_OR_TERMINAL_RETURN"
    }


def test_the_net_panel_refuses_when_no_account_run_is_complete() -> None:
    """The recorded all-unavailable state: the refusal speaks, with the raise, never an empty panel.

    The constructed report keeps the D114-era semantics (every row ``unavailable`` with its
    recorded raise): the panel must refuse with ``ACCOUNT_PATH_UNAVAILABLE`` and name the raise
    code from the data, exactly as it did before the re-acceptance — and never publish an empty
    net panel.
    """
    report = _read(ACCOUNT)
    report["summary"] = {
        **report["summary"],
        "complete_runs": 0,
        "unavailable_runs": report["summary"]["runs"],
        "engine_raises": {
            "total": report["summary"]["runs"],
            "by_code": {"U23_CORPORATE_ACTION_IN_FLAT_SEGMENT": report["summary"]["runs"]},
            "recorded_not_swallowed": True,
            "policy": report["summary"]["engine_raises"]["policy"],
        },
    }
    report["accounts"] = [
        {
            **row,
            "status": "unavailable",
            "segments": [],
            "engine_raises": [{"code": "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT"}],
        }
        for row in report["accounts"]
    ]
    packet = pk.build_packet(
        _read(PERFORMANCE),
        report,
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "test", "run_kind": "test"},
    )
    net = packet["net_panel"]
    assert net["status"] == "not_computable"
    assert net["code"] == pk.ACCOUNT_PATH_UNAVAILABLE
    assert "none of the 36 phase-2b account runs is complete" in net["derivation"]
    assert "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT" in net["derivation"]
    assert "never swallowed" in net["derivation"]
    # the status-driven join in action: with no complete run the attribution's step 1 claims the
    # months the complete report claims at the terminal-return step.
    assert {item["dominant_cause"] for item in packet["review_months"]["months"]} == {
        "DATA_AVAILABILITY"
    }
    assert all(
        item["steps"][0]["evidence"].get("account_run_status") == "unavailable"
        for item in packet["review_months"]["months"]
    )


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


# --- presence-conditional comparison ([G p.12]; the D122 gap (i)) -----------------------------
def _exact(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a published number node (fraction when present, else the decimal)."""
    if "fraction" in node:
        return Fraction(node["fraction"])
    return Fraction(node["decimal"])


def _as_square(node: Mapping[str, Any]) -> compare.SignedSquare:
    """A published root node back as the exact square the fixture-pinned functions compare on."""
    if "exact_square" in node:
        return compare.SignedSquare(
            Fraction(node["exact_square"]), negative=node.get("sign") == "negative"
        )
    value = _exact(node)
    return compare.SignedSquare(value * value, negative=value < 0)


def _series(
    comparison: Mapping[str, Any], member: str, factor: str, track: str, convention: str
) -> Mapping[str, Any]:
    """One series' node of one member (the packet nests member -> factor -> track -> convention)."""
    return comparison["members"][member]["by_factor"][factor]["tracks"][track][convention]


def test_the_comparison_refusal_reason_can_never_join_an_empty_absent_list(
    built: dict[str, Any],
) -> None:
    """Regression (D122 gap (i)): the reason joins only factors that ARE absent, with paths."""
    comparison = built["comparison"]
    assert comparison["benchmark_present"] == {"lowvol": False, "momentum": False}
    reason = comparison["reason"]
    for factor in ("momentum", "lowvol"):
        assert BENCHMARK_SPECS[factor].root in reason
        assert BENCHMARK_SPECS[factor].archive_name in reason
    dump = json.dumps(comparison, sort_keys=True)
    assert "gitignored ;" not in dump
    assert "; ; " not in reason


def test_a_present_benchmark_is_never_refused_as_unavailable(benchmarked: dict[str, Any]) -> None:
    """The historical defect: both flags true yet every member refused with an empty-list join."""
    comparison = benchmarked["comparison"]
    assert comparison["benchmark_present"] == {"lowvol": True, "momentum": True}
    assert comparison["status"] == "computed"
    assert comparison["code"] is None
    assert "loaded" in comparison["reason"]
    dump = json.dumps(comparison, sort_keys=True)
    assert pk.BENCHMARK_SERIES_UNAVAILABLE not in dump
    assert "gitignored ;" not in dump
    for member, node in comparison["members"].items():
        if member == "constituent_overlap":
            continue
        assert node["status"] == "computed", member


def test_a_present_but_unreadable_benchmark_is_a_distinct_code_never_absence() -> None:
    """Present-but-unreadable refuses BENCHMARK_READ_FAILED with the path, never as absence."""
    loads = {factor: failed_load(factor) for factor in sorted(BENCHMARK_SPECS)}
    packet = _build(benchmarks=loads)
    comparison = packet["comparison"]
    assert comparison["status"] == "not_computable"
    assert comparison["code"] == pk.BENCHMARK_READ_FAILED
    assert comparison["benchmark_present"] == {"lowvol": True, "momentum": True}
    dump = json.dumps(comparison, sort_keys=True)
    assert pk.BENCHMARK_SERIES_UNAVAILABLE not in dump
    assert "synthetic corruption" in dump
    for member, node in comparison["members"].items():
        assert node["status"] == "not_computable", member
        assert node["code"], member
        if member != "constituent_overlap":
            assert node["code"] == pk.BENCHMARK_READ_FAILED, member
            assert "synthetic corruption" in node["derivation"], member
    for factor in sorted(BENCHMARK_SPECS):
        item = comparison["benchmark_inputs"][factor]
        assert item["status"] == "failed"
        assert item["code"] == pk.BENCHMARK_READ_FAILED
        assert item["archive"] is None
        assert item["candidate_archives"] == [
            f"{BENCHMARK_SPECS[factor].root}/snap-1/{BENCHMARK_SPECS[factor].archive_name}"
        ]
    triage = packet["triage"]
    assert triage["flag_status"] == "not_computable"
    assert triage["per_series"] == {}
    assert triage["alerts"] == []


def test_every_computable_member_matches_the_pinned_compare_functions(
    benchmarked: dict[str, Any],
) -> None:
    """Every member equals the fixture-pinned compare function on the packet's own pairs."""
    comparison = benchmarked["comparison"]
    for factor in ("momentum", "lowvol"):
        factor_node = comparison["members"]["scatter"]["by_factor"][factor]
        assert factor_node["status"] == "computed"
        for track in ("1", "7/10", "0"):
            for convention in (
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            ):
                scatter = _series(comparison, "scatter", factor, track, convention)
                months = tuple(pair["month"] for pair in scatter["pairs"])
                candidate = tuple(_exact(pair["candidate"]) for pair in scatter["pairs"])
                benchmark = tuple(_exact(pair["benchmark"]) for pair in scatter["pairs"])
                assert months == OVERLAP_MONTHS
                ratios = _series(
                    comparison, "mean_and_volatility_ratios", factor, track, convention
                )
                assert _exact(ratios["mean_candidate"]) == compare.mean(candidate)
                assert _exact(ratios["mean_benchmark"]) == compare.mean(benchmark)
                assert _exact(ratios["mean_ratio"]) == compare.mean_ratio(candidate, benchmark)
                assert _as_square(ratios["vol_ratio"]) == compare.vol_ratio(candidate, benchmark)
                rolling = _series(comparison, "rolling_correlation", factor, track, convention)
                points, short = compare.rolling_correlations(months, candidate, benchmark)
                assert points == ()
                assert rolling["window_obs"] == compare.ROLLING_WINDOW_OBS
                assert rolling["n_points"] == 0
                assert rolling["n_no_point_records"] == len(short) == len(months)
                assert _as_square(rolling["full_sample_correlation"]) == compare.correlation(
                    candidate, benchmark
                )
                regression = _series(
                    comparison,
                    "regression_beta_alpha_with_uncertainty",
                    factor,
                    track,
                    convention,
                )
                estimate = compare.ols(candidate, benchmark)
                assert isinstance(estimate, compare.Ols)
                assert _exact(regression["point_estimate"]["beta"]) == estimate.beta
                assert _exact(regression["point_estimate"]["alpha"]) == estimate.alpha
                uncertainty = regression["uncertainty"]
                assert uncertainty["status"] == "computed"
                assert uncertainty["seed"] == compare.BOOTSTRAP_SEED
                assert uncertainty["block_length_months"] == compare.BOOTSTRAP_BLOCK_LENGTH
                assert uncertainty["n_resamples"] == compare.BOOTSTRAP_RESAMPLES
                assert (
                    uncertainty["n_valid"] + uncertainty["n_degenerate"]
                    == uncertainty["n_resamples"]
                )
                below = _exact(uncertainty["ci_beta"]["lower"])
                median = _exact(uncertainty["median_beta"])
                above = _exact(uncertainty["ci_beta"]["upper"])
                assert below <= median <= above
                spread = _series(
                    comparison, "cumulative_spread_difference", factor, track, convention
                )
                differences = tuple(c - b for c, b in zip(candidate, benchmark, strict=True))
                running = compare.running_sum(differences)
                assert _exact(spread["total"]) == running[-1]
                assert [entry["month"] for entry in spread["series"]] == list(months)
                assert [_exact(entry["cumulative"]) for entry in spread["series"]] == list(running)
                alignment = compare.align(
                    {
                        month: compare.Observation(month=month, value=value)
                        for month, value in zip(months, candidate, strict=True)
                    },
                    {
                        month: compare.Observation(month=month, value=value)
                        for month, value in zip(months, benchmark, strict=True)
                    },
                )
                top = _series(comparison, "top10_disagreement_months", factor, track, convention)
                assert [
                    (entry["month"], _exact(entry["difference"])) for entry in top["months"]
                ] == list(compare.top_disagreements(alignment))


def test_the_loaded_benchmark_is_sliced_to_our_defined_months(
    benchmarked: dict[str, Any],
) -> None:
    """The overlap is our 46 defined months intersected with the release; the rest is skipped."""
    comparison = benchmarked["comparison"]
    for factor, missing in (
        ("momentum", MOMENTUM_MISSING),
        ("lowvol", LOWVOL_MISSING),
    ):
        item = comparison["benchmark_inputs"][factor]
        assert item["status"] == "loaded"
        assert item["code"] is None
        assert item["series"]["first_month"] == "2021-11"
        assert item["series"]["last_month"] == "2025-10"
        assert item["series"]["published_unit"] == (
            "percent" if factor == "momentum" else "decimal"
        )
        assert item["series"]["percent_to_decimal_conversions"] == (
            1 if factor == "momentum" else 0
        )
        alignment = comparison["alignment"][factor]["1"][compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]
        assert alignment["n_candidate_defined_months"] == 46
        assert alignment["n_overlap"] == len(OVERLAP_MONTHS)
        assert tuple(alignment["overlapping_months"]) == OVERLAP_MONTHS
        assert alignment["n_skipped"] == 46 - len(OVERLAP_MONTHS)
        skipped = {
            (entry["month"], entry["series"], entry["reason"])
            for entry in alignment["skipped_months"]
        }
        assert all(side == "benchmark" for _month, side, _reason in skipped)
        assert ("2024-10", "benchmark", missing["2024-10"]) in skipped
        assert ("2021-12", "benchmark", "unknown") in skipped
        # months the release covers but our calendar does not define never enter the comparison
        for month in ("2021-11", "2025-10"):
            assert month not in alignment["overlapping_months"]
            assert month not in {entry["month"] for entry in alignment["skipped_months"]}
        # both conventions share the month partition (the same tracks, different values)
        funded = comparison["alignment"][factor]["1"][compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO]
        assert funded["overlapping_months"] == alignment["overlapping_months"]
        assert funded["skipped_months"] == alignment["skipped_months"]


def test_the_triage_flags_are_published_per_series_never_as_a_single_number(
    benchmarked: dict[str, Any],
) -> None:
    """FR10: no headline means no single flag; every series carries its own triggers."""
    triage = benchmarked["triage"]
    assert triage["is_acceptance_gate"] is False
    assert triage["flag_status"] == "per_series"
    assert triage["corr_below_0.7"] is None
    assert triage["vol_ratio_outside_0.5_2.0"] is None
    assert set(triage["per_series"]) == {"momentum", "lowvol"}
    alert_keys = {
        (alert["factor"], alert["track"], alert["convention"]) for alert in triage["alerts"]
    }
    for factor, tracks in triage["per_series"].items():
        assert set(tracks) == {"1", "7/10", "0"}
        for track, conventions in tracks.items():
            assert set(conventions) == {
                compare.CONVENTION_ECONOMIC_FACTOR_SPREAD,
                compare.CONVENTION_FUNDED_RESEARCH_PORTFOLIO,
            }
            for convention, node in conventions.items():
                assert node["flag_status"] == "computed"
                assert isinstance(node["corr_below_0.7"], bool)
                assert isinstance(node["vol_ratio_outside_0.5_2.0"], bool)
                firing = node["corr_below_0.7"] or node["vol_ratio_outside_0.5_2.0"]
                assert ((factor, track, convention) in alert_keys) == firing
    assert "investigation triggers" in triage["derivation"]


def test_constituent_overlap_stays_refused_even_with_a_benchmark(
    benchmarked: dict[str, Any],
) -> None:
    """FR9: a published factor series carries no held-name sets; a missing side is never 0."""
    node = benchmarked["comparison"]["members"]["constituent_overlap"]
    assert node["status"] == "not_computable"
    assert node["code"] == pk.CONSTITUENT_SERIES_UNAVAILABLE
    assert "held-name sets" in node["derivation"]
    assert "never 0" in node["derivation"]


def test_the_benchmarked_packet_is_deterministic(benchmarked: dict[str, Any]) -> None:
    """The same loads give byte-identical documents (no clock, no unseeded randomness)."""
    again = _build(benchmarks=synthetic_loads())
    assert pk.canonical_json(again) == pk.canonical_json(benchmarked)
    assert _floats(again) == []


def test_the_benchmarked_markdown_renders_the_series(benchmarked: dict[str, Any]) -> None:
    """The markdown carries the bridge: the loaded inputs, the unit convention and the rows."""
    markdown = pk.render_markdown(benchmarked)
    assert "## Comparison ([G p.12]) — the benchmark bridge" in markdown
    assert "percent->decimal conversions: 1" in markdown
    assert "percent->decimal conversions: 0" in markdown
    assert "| momentum | 1 |" in markdown
    assert "| lowvol | 0 |" in markdown


def test_an_empty_overlap_refuses_every_member_with_no_overlapping_months() -> None:
    """A loaded benchmark with no month in common refuses every member, never a sentinel number."""
    out_of_range = {"2020-01": "0.010", "2030-01": "-0.020"}
    loads = {
        "momentum": synthetic_load("momentum", out_of_range, {}),
        "lowvol": synthetic_load("lowvol", out_of_range, {}),
    }
    packet = _build(benchmarks=loads)
    comparison = packet["comparison"]
    assert comparison["status"] == "computed"
    for member in (
        "scatter",
        "rolling_correlation",
        "mean_and_volatility_ratios",
        "regression_beta_alpha_with_uncertainty",
        "cumulative_spread_difference",
        "top10_disagreement_months",
    ):
        node = comparison["members"][member]["by_factor"]["momentum"]
        assert node["status"] == "not_computable", member
        assert node["code"] == compare.NO_OVERLAPPING_MONTHS, member
        for track in node["tracks"].values():
            for series_node in track.values():
                assert series_node["status"] == "not_computable", member
                assert series_node["code"] == compare.NO_OVERLAPPING_MONTHS, member
    alignment = comparison["alignment"]["momentum"]["1"][compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]
    assert alignment["n_overlap"] == 0
    assert alignment["n_candidate_defined_months"] == 46
    assert alignment["n_skipped"] == 46
    triage = packet["triage"]
    assert triage["flag_status"] == "per_series"
    assert triage["alerts"] == []
    for tracks in triage["per_series"]["momentum"].values():
        for node in tracks.values():
            assert node["flag_status"] == "not_computable"
            assert node["corr_below_0.7"] is None
            assert node["vol_ratio_outside_0.5_2.0"] is None


def test_an_overlap_shorter_than_the_bootstrap_block_refuses_the_uncertainty() -> None:
    """A short overlap still computes the point estimate; the bootstrap refuses, never fills."""
    short = {"2022-01": "0.010", "2022-04": "-0.020", "2022-07": "0.030"}
    loads = {"momentum": synthetic_load("momentum", short, {})}
    packet = _build(benchmarks=loads)
    node = packet["comparison"]["members"]["regression_beta_alpha_with_uncertainty"]["by_factor"][
        "momentum"
    ]["tracks"]["1"][compare.CONVENTION_ECONOMIC_FACTOR_SPREAD]
    assert node["status"] == "partially_computed"
    assert node["point_estimate"]["beta"]["decimal"]
    uncertainty = node["uncertainty"]
    assert uncertainty["status"] == "not_computable"
    assert uncertainty["code"] == pk.BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS
    assert "n = 3" in uncertainty["derivation"]
