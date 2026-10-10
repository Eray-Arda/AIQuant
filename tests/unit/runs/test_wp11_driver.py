"""WP11 stage-3 driver: decision derivation, the join adapter, the report shape and the CLI.

The driver runs on the hand fixture world (``tests/fixtures/hand/wp11`` written as a
release-shaped directory) so the whole wiring is exercised without the real data: the June
decisions from the release span, the frozen-join adapter and its equivalence check, the
report/JSON/Markdown builders, the WP8 context block and ``main`` end to end.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from aiquant.factors.investment import ExtremePair
from aiquant.factors.wp11_common import (
    ALL_CONCEPTS,
    CONCEPT_REVENUE,
    CONCEPT_TOTAL_ASSETS,
    AvailabilityClock,
    CompanyPanel,
    SelectionStatus,
    Wp11Error,
    Wp11ErrorCode,
    select_concept,
)
from aiquant.factors.wp11_panel import (
    ReleasePanel,
    ReleasePanelFacts,
    visible_period_ends_by_entity,
)
from aiquant.runs.real import ReleaseSet
from aiquant.runs.wp11 import (
    _duration_summary,
    _extreme_json,
    _wp8_context,
    build_report,
    decision_context,
    decision_years,
    equivalence_report,
    june_decisions,
    main,
    panel_query_plan,
    render_markdown,
    selection_selector,
    write_outputs,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
JSON_NAME = "accounting_factors.json"
MD_NAME = "accounting_factors.md"


def _load_world() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "factors" / "wp11_world.py"
    spec = importlib.util.spec_from_file_location("wp11_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp11_world"] = module
    spec.loader.exec_module(module)
    return module


world = _load_world()


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return world.build_world(tmp_path_factory.mktemp("wp11_driver_world"))


def _release_set(built: Any, pit_store: Any) -> ReleaseSet:
    source = pit_store.source(built.versions)
    return ReleaseSet(
        version=source.release_id.split("@", 1)[1],
        release_ids={"simfin_statement_version": source.release_id},
        paths={},
        sha256={},
        input_snapshot_ids={},
        run_manifest_data_version="fixture",
    )


def _spec() -> Any:
    from aiquant.equity.calibration import load_frozen_calibration_spec

    return load_frozen_calibration_spec(SPEC_PATH)


# --------------------------------------------------------------------------------- decisions
def test_june_decisions_are_the_last_sessions_of_june() -> None:
    dates = june_decisions((2024, 2025, 2030))
    assert [day.isoformat() for day in dates] == ["2024-06-28", "2025-06-30"]
    assert june_decisions(()) == ()


def test_decision_context_carries_the_frozen_parameters() -> None:
    context = decision_context(date(2025, 6, 30))
    assert context.calendar_year == 2024
    assert context.comparison_year == 2023
    assert context.max_age_months == 18
    assert context.clock is AvailabilityClock.RESTATED
    assert context.decision_utc.isoformat() == "2025-06-30T20:00:00+00:00"
    assert context.is_publish_counterfactual is False


def test_decision_years_follow_the_release_span(built: Any) -> None:
    assert decision_years(built.release) == (2023, 2024, 2025, 2026)
    empty = ReleasePanel(panel=CompanyPanel(companies=()), facts=_empty_facts(), ledger=())
    assert decision_years(empty) == ()


def _empty_facts() -> ReleasePanelFacts:
    return ReleasePanelFacts(
        statement_rows=0,
        recipe_rows=0,
        vintage_status_counts={},
        availability_basis_counts={},
        source_family_counts={},
        recipe_concept_rows={},
        recipe_concepts_missing=(),
        statement_entities=0,
        panel_companies=0,
        general_companies=0,
        financial_companies={},
        alias_holders_attributed=0,
        unresolved_alias_holders=(),
        multi_class_unresolved_statements=(),
        holders_absent_from_identifier_map=(),
    )


# --------------------------------------------------------------------------------- selections
def test_panel_query_plan_covers_every_recipe_concept(built: Any) -> None:
    plan = panel_query_plan(built.panel)
    entries = {(entry[1], entry[2]) for entry in plan}
    concepts = {concept for concept, _ in entries}
    assert concepts == set(ALL_CONCEPTS)
    assert (CONCEPT_REVENUE, 2) not in entries
    assert (CONCEPT_TOTAL_ASSETS, 1) in entries
    assert (CONCEPT_TOTAL_ASSETS, 2) in entries
    assert len(plan) == 7 * len(built.panel.general)


def test_selection_selector_reads_the_precomputed_selections(built: Any) -> None:
    company = built.company("OP01")
    context = built.decisions["D1"].context()
    key = (company.entity, CONCEPT_REVENUE, 1)
    selection = select_concept(company, CONCEPT_REVENUE, context, 1)
    selector = selection_selector({key: selection})
    assert selector(company, CONCEPT_REVENUE, context) is selection
    assert selector(company, CONCEPT_REVENUE, context, 1) is selection
    with pytest.raises(Wp11Error) as excinfo:
        selector(company, CONCEPT_REVENUE, context, 2)
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW


def test_equivalence_report_matches_and_detects_a_divergence(built: Any) -> None:
    company = built.company("OP01")
    context = built.decisions["D1"].context()
    plan = [(company, CONCEPT_REVENUE, 1), (company, CONCEPT_TOTAL_ASSETS, 2)]
    matched = {
        (key[0].entity, key[1], key[2]): select_concept(company, key[1], context, key[2])
        for key in plan
    }
    assert equivalence_report(plan, matched, dict(matched)) == {
        "queries_compared": 1,
        "mismatches": 0,
        "status": "matched",
    }
    drifted = dict(matched)
    drifted[(company.entity, CONCEPT_REVENUE, 1)] = dataclasses.replace(
        drifted[(company.entity, CONCEPT_REVENUE, 1)], period_end=date(2019, 12, 31)
    )
    with pytest.raises(Wp11Error) as excinfo:
        equivalence_report(plan, matched, drifted)
    assert excinfo.value.code is Wp11ErrorCode.SELECTION_ENGINE_DIVERGENCE


def test_concept_selection_from_join_adapts_a_selected_record(built: Any, pit_store: Any) -> None:
    from aiquant.pit import Panel, Query, june_formation_join

    source = pit_store.source(built.versions)
    decision = built.decisions["D1"]
    company = built.company("OP01")
    (joined,) = june_formation_join(
        source,
        decision.instant,
        offset=1,
        queries=[Query(company.statements_holder, CONCEPT_REVENUE)],
        panel=Panel.EXPLORATORY,
    )
    context = decision.context()
    ours = select_concept(company, CONCEPT_REVENUE, context, 1)
    assert ours.status is SelectionStatus.SELECTED
    assert joined.period is not None
    assert ours.value == Fraction(joined.value)
    assert ours.period_end is not None
    assert ours.period_end.isoformat() == joined.period.split(":", 1)[1]


# --------------------------------------------------------------------------------- report
@pytest.fixture(scope="module")
def report(built: Any, pit_store: Any) -> Any:
    return build_report(
        built.release,
        _spec(),
        _release_set(built, pit_store),
        "0" * 40,
        registry=pit_store.registry,
        normalized_root=pit_store.normalized_root,
        wp8_report=REPO_ROOT / "tests" / "fixtures" / "hand" / "wp11" / "absent_wp8.json",
        years=(2024, 2025),
    )


def test_write_outputs_is_atomic_and_stable(report: Any, tmp_path: Path) -> None:
    first = write_outputs(report, tmp_path)
    second = write_outputs(report, tmp_path)
    assert first == second
    assert (tmp_path / JSON_NAME).is_file()
    assert (tmp_path / MD_NAME).is_file()
    document = json.loads((tmp_path / JSON_NAME).read_text("utf-8"))
    assert document["schema"] == "wp11_accounting_factors_v1"
    assert document["value_refusal"]["ratio_emitted"] is False


def test_render_markdown_shows_the_decisions_and_the_limitations(report: Any) -> None:
    markdown = render_markdown(report)
    assert markdown.startswith("# WP11 accounting factors")
    assert "## Limitations" in markdown
    assert "2024-06-28" in markdown
    assert "2025-06-30" in markdown
    assert "review |growth|" in markdown
    assert "fundamental-panel evidence LIMITED" in markdown


def test_render_markdown_of_a_minimal_report() -> None:
    minimal = {
        "schema": "wp11_accounting_factors_v1",
        "labels": {"exploratory_panel_vintage_status": "restated_unknown_vintage"},
        "value_refusal": {
            "refusal_wording": "UNRESOLVED / LIMITED — market equity unavailable (E3)"
        },
        "inputs": {
            "release_ids": {},
            "release_file_sha256": {},
            "general_companies": 0,
            "statement_rows": 0,
            "calibration_spec": {"sha256": "0" * 64, "status": "FROZEN_v2"},
            "code_commit": "0" * 40,
            "code_source_sha256": "0" * 64,
        },
        "decisions": [],
    }
    markdown = render_markdown(minimal)
    assert "(not recorded)" in markdown
    assert "market equity unavailable (E3)" in markdown


def test_wp8_context_states(built: Any, pit_store: Any) -> None:
    releases = _release_set(built, pit_store)
    absent = _wp8_context(REPO_ROOT / "does_not_exist.json", releases, date(2024, 6, 28))
    assert absent["status"] == "unavailable"
    other = REPO_ROOT / "tests" / "unit" / "runs" / "_wp11_other_release.json"
    other.write_text(
        json.dumps(
            {
                "inputs": {"release_simfin_statement_version": "simfin_statement_version@other"},
                "months": [],
            }
        ),
        encoding="utf-8",
    )
    try:
        assert _wp8_context(other, releases, date(2024, 6, 28))["status"] == "not_comparable"
    finally:
        other.unlink()
    matching = REPO_ROOT / "tests" / "unit" / "runs" / "_wp11_matching.json"
    matching.write_text(
        json.dumps(
            {
                "inputs": {
                    "release_simfin_statement_version": releases.release_ids[
                        "simfin_statement_version"
                    ]
                },
                "months": [
                    {
                        "decision_date": "2024-06-28",
                        "U_base_universe_count": 120,
                        "N_post_screen_count": 100,
                        "financial_flags_in_N": 2,
                        "financial_flags_in_U": 3,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    try:
        matched = _wp8_context(matching, releases, date(2024, 6, 28))
        assert matched["status"] == "matched"
        assert matched["N_post_screen_count"] == 100
        assert _wp8_context(matching, releases, date(2025, 6, 30))["status"] == "unavailable"
    finally:
        matching.unlink()


def test_extreme_json_and_duration_summary_helpers() -> None:
    pair = ExtremePair(
        entity="simfin:1",
        label="excluded_pair_review_only",
        abs_growth=Fraction(2, 9),
        transition_entity_years=(2023,),
    )
    payload = _extreme_json(pair)
    assert payload["abs_growth"]["fraction"] == "2/9"
    assert payload["abs_growth"]["decimal"] == "0.222222222222222"
    assert payload["abs_growth"]["decimal_is_exact"] is False
    assert payload["transition_entity_years"] == [2023]
    summary = _duration_summary([])
    assert summary["pairs_with_both_periods"] == 0
    assert summary["duration_difference_months_counts"] == {}
    assert summary["exclusion_from_the_comparison_itself"] is False


def test_duration_summary_counts_the_pairs(built: Any) -> None:
    from aiquant.factors.investment import investment_result, transition_entity_years

    context = built.decisions["D1"].context()
    ends = visible_period_ends_by_entity(built.ledger, context)
    results = []
    for key in built.general:
        company = built.company(key)
        years = transition_entity_years(
            ends.get(company.entity, ()),
            calendar_years=(context.calendar_year, context.comparison_year),
        )
        results.append(investment_result(company, context, transition_years=years))
    summary = _duration_summary(results)
    assert summary["pairs_with_both_periods"] == 9
    assert summary["duration_difference_months_counts"] == {"0": 9}


# --------------------------------------------------------------------------- the CLI (main)
def test_main_runs_on_the_fixture_release(
    built: Any, tmp_path: Path, pit_store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``main`` end to end on the fixture world: release layout, one run, two artifacts."""
    normalized = tmp_path / "normalized"
    version = _release_set(built, pit_store).version
    source = pit_store.source(built.versions)
    published = pit_store.release_dir(source)
    for entry in published.iterdir():
        target = normalized / published.parent.name / version
        target.mkdir(parents=True, exist_ok=True)
        (target / entry.name).write_bytes(entry.read_bytes())
    for name in (
        "simfin_statement_version.parquet",
        "simfin_statement_missing.parquet",
        "simfin_identifier_map.parquet",
        "simfin_company.parquet",
    ):
        target = normalized / name.split(".")[0] / version
        target.mkdir(parents=True)
        (target / name).write_bytes((built.release_dir / name).read_bytes())
    releases = _release_set(built, pit_store)
    monkeypatch.setattr("aiquant.runs.wp11.resolve_releases", lambda *args, **kwargs: releases)
    monkeypatch.setattr("aiquant.runs.wp11.code_commit", lambda *args, **kwargs: "0" * 40)
    out_dir = tmp_path / "out"
    assert (
        main(
            [
                "--normalized-root",
                str(normalized),
                "--spec",
                str(SPEC_PATH),
                "--wp8-report",
                str(tmp_path / "absent.json"),
                "--out-dir",
                str(out_dir),
                "--registry",
                str(pit_store.root / "registry" / "registry.sqlite3"),
                "--version",
                version,
            ]
        )
        == 0
    )
    document = json.loads((out_dir / JSON_NAME).read_text("utf-8"))
    dates = [entry["decision_date"] for entry in document["decisions"]]
    assert dates == ["2023-06-30", "2024-06-28", "2025-06-30", "2026-06-30"]
    assert document["inputs"]["code_commit"] == "0" * 40
    assert document["value_refusal"]["ratio_emitted"] is False
    assert (out_dir / MD_NAME).is_file()


def test_main_rejects_an_unknown_option() -> None:
    with pytest.raises(SystemExit):
        main(["--not-an-option"])


def _join_result(**kwargs: Any) -> Any:
    """A frozen WP7 :class:`JoinResult` for the adapter tests (permissive defaults)."""
    from aiquant.pit import JoinResult, Panel
    from aiquant.pit.periods import PeriodRule

    defaults: dict[str, Any] = {
        "snapshot_id": "simfin_statement_version@fixture",
        "decision_utc": world.instant("2024-06-28T20:00:00Z"),
        "panel": Panel.EXPLORATORY,
        "period_rule": PeriodRule(calendar_year=2023, max_age_months=18),
    }
    defaults.update(kwargs)
    return JoinResult(**defaults)


def test_concept_selection_from_join_fails_loudly_on_a_rejected_and_on_a_mismatched_value(
    built: Any,
) -> None:
    from aiquant.pit.model import JoinStatus, RejectionCode
    from aiquant.runs.wp11 import concept_selection_from_join

    rejected = _join_result(
        status=JoinStatus.REJECTED,
        entity="simfin:1",
        concept=CONCEPT_REVENUE,
        error_code=RejectionCode.AMBIGUOUS_VERSION_ORDER,
        message="two versions tie",
    )
    with pytest.raises(Wp11Error) as excinfo:
        concept_selection_from_join(
            rejected,
            entity="simfin:1",
            holder="simfin:1",
            row_index={},
            calendar_year=2023,
        )
    assert excinfo.value.code is Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH
    assert "AMBIGUOUS_VERSION_ORDER" in str(excinfo.value)

    from aiquant.pit.model import PublishedAtPrecision, VintageStatus

    company = built.company("OP01")
    row = next(
        row
        for row in company.rows
        if row.concept == CONCEPT_REVENUE and row.period_end == date(2023, 12, 31)
    )
    mismatched = _join_result(
        status=JoinStatus.SELECTED,
        entity=company.statements_holder,
        concept=CONCEPT_REVENUE,
        step2=(("FY:2023-12-31", 1),),
        period="FY:2023-12-31",
        version=1,
        value=row.value + 1,
        units="USD",
        row_id=row.row_id,
        published_at_precision=PublishedAtPrecision.DATE,
        exclude_from_pit_claim=True,
    )
    with pytest.raises(Wp11Error) as excinfo:
        concept_selection_from_join(
            mismatched,
            entity=company.entity,
            holder=company.statements_holder,
            row_index={(row.holder, row.concept, row.period_end): row},
            calendar_year=2023,
        )
    assert excinfo.value.code is Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH
    assert PublishedAtPrecision.DATE is not None
    assert VintageStatus.RESTATED_UNKNOWN_VINTAGE is not None
