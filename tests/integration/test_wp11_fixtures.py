"""WP11 (value / profitability / investment) against the hand fixtures and the PRODUCTION API.

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. The fixture world (``tests/fixtures/hand/wp11/``) is written into RELEASE-SHAPED Parquet files
   and loaded with ``aiquant.factors.wp11_panel.load_release_panel`` — the same entry point the
   real-data driver uses. The implementation reads no expected value; only this test reads
   ``01``-``05``.
3. The WP11 cascade (:func:`aiquant.factors.wp11_common.select_concept`) is pinned, for every
   ``(company, concept, decision, offset)``, to the FROZEN WP7 join
   (``aiquant.pit.statement_versions.june_formation_join``) over a real published release of the
   same rows (``pit_store``): the driver's primary selection IS that join, and its labelled
   publish-basis counterfactual is the cascade.
4. Every value of the fixture YAMLs is asserted: the June formation per entity per concept and its
   exclusion cascade, the OP proxy with the ``-value`` sign normalization and the zero-substitution
   mutation that is NOT emitted, the optional gross-profitability benchmark with its distinct label,
   asset growth with its two offsets, the transition exclusion and the review-only extreme list, the
   Value = UNRESOLVED refusal with the D97 wording and the numerator leg, the exploratory flags, the
   D59 financial exclusions, the alias-to-kept-id reconciliation, the two sealed [G p.11] strings
   and the per-decision counts including the publish-basis counterfactual.
5. The real-data driver (``aiquant.runs.wp11.build_report``) is run on this fixture world and its
   report is checked against the same counts, so the driver's behaviour is verified WITHOUT touching
   the real release.

Two fixture lists cannot be compared element by element: the ``direction_check`` orders and the
``review_extremes`` ranking break ties by the entity NAME, and the release names a company
``simfin:<SimFinId>`` while the fixture uses keys (``OP01``). They are compared on their
magnitudes, their labels, their membership and the strict order between DISTINCT magnitudes; the
fixture's derivation string ("ties broken by entity key ascending") also disagrees with its own
encoded list, which reverses the key on ties (its oracle sorts a ``reverse=True`` tuple). Reported
as a fixture-documentation discrepancy, not silently accommodated.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.factors.investment import (
    DIRECTION_RULE,
    DurationCheck,
    duration_check,
    investment_direction,
    investment_result,
    review_extremes,
    transition_entity_years,
)
from aiquant.factors.profitability import (
    GP_NEVER_LABEL,
    OP_PROXY_LABEL,
    gross_profitability_result,
    op_proxy_result,
)
from aiquant.factors.value import (
    VALUE_REASON_CODE,
    VALUE_REFUSAL_WORDING,
    VALUE_UNRESOLVED_STATUS,
    book_equity_result,
    refuse_value_ratio,
    value_refusal,
)
from aiquant.factors.wp11_common import (
    ALL_CONCEPTS,
    CONCEPT_PATH,
    FREE_DATA_RESULT_STRINGS,
    FUNDAMENTAL_DATA_STATUS,
    GP_CONCEPTS,
    LIMITED_LABEL,
    OP_CONCEPTS,
    AvailabilityClock,
    DecisionContext,
    RecipeName,
    RecipeResult,
    SelectionStatus,
    Wp11Error,
    Wp11ErrorCode,
    concept_failure,
    exclusion_counts,
    select_concept,
)
from aiquant.factors.wp11_panel import availability_counts, visible_period_ends_by_entity
from aiquant.pit import Panel, Query, june_formation_join
from aiquant.pit.periods import is_stale
from aiquant.runs.numbers import decimal_text, fraction_text
from aiquant.runs.real import ReleaseSet
from aiquant.runs.report import canonical_json
from aiquant.runs.wp11 import build_report, render_markdown, write_outputs


def render_json(report: Mapping[str, Any]) -> str:
    return canonical_json(report)


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "wp11"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
#: Every fixture file except the manifest itself (which lists the others, as in the sibling WPs).
EXPECTED_FILES = (
    "00_inputs.yaml",
    "01_op_proxy.yaml",
    "02_investment.yaml",
    "03_formation.yaml",
    "04_value_refusal.yaml",
    "05_panels_and_labels.yaml",
    "SCHEMA.md",
    "bars.csv",
    "build_fixture.py",
    "statements.csv",
    "verify_oracle.py",
)
#: The fixture declares D1 = 2024-06-28 and D2 = 2025-06-30; the loader also derives the June
#: sessions of 2022 and 2023 from the world's period-end span, so the driver is pinned to these two.
FIXTURE_DECISION_YEARS = (2024, 2025)
DECISION_IDS = ("D1", "D2")
CONCEPT_NAMES = tuple(sorted(CONCEPT_PATH))
#: Every mapping-sheet concept path, in the fixture's own reporting order.
ALL_CONCEPT_NAMES = tuple(
    name
    for name in (
        "revenue",
        "cost_of_revenue",
        "selling_general_administrative",
        "interest_expense_net",
        "total_equity",
        "total_assets",
    )
)
assert {CONCEPT_PATH[name] for name in ALL_CONCEPT_NAMES} == set(ALL_CONCEPTS)


# --------------------------------------------------------------------------- manifest guard
def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    return entries


def _manifest_problems() -> list[str]:
    """Equivalent of ``shasum -a 256 -c MANIFEST.sha256`` plus a check that no file is unlisted."""
    entries = _manifest_entries()
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    on_disk = {p.name for p in FIXTURE_DIR.iterdir() if p.name != MANIFEST.name}
    problems.extend(
        f"{name}: file not listed in MANIFEST.sha256" for name in sorted(on_disk - set(entries))
    )
    return problems


def test_manifest_intact() -> None:
    assert sorted(_manifest_entries()) == sorted(EXPECTED_FILES)
    assert _manifest_problems() == []


# --------------------------------------------------------------------------------- world
def _load_world_module() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "unit" / "factors" / "wp11_world.py"
    spec = importlib.util.spec_from_file_location("wp11_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp11_world"] = module
    spec.loader.exec_module(module)
    return module


wp11_world = _load_world_module()


def _load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _decision_block(document: Mapping[str, Any], decision_id: str) -> Mapping[str, Any]:
    """The block of one decision in a fixture document that is keyed by decision id."""
    return next(entry for entry in document["decisions"] if entry["decision"] == decision_id)


def frac(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def check_number(node: Mapping[str, Any], value: Fraction) -> None:
    """Exact fraction plus the display decimal of the same value (fixture SCHEMA.md section 1)."""
    assert frac(node) == value, f"{node} != {value}"
    text, exact = decimal_text(value)
    assert node["decimal"] == text, f"{node}: decimal display"
    assert node["decimal_is_exact"] is exact, f"{node}: decimal_is_exact"


class DecisionResults:
    """Every production result of one fixture decision, in the fixture's own vocabulary."""

    def __init__(self, world: Any, decision_id: str) -> None:
        self.world = world
        self.decision_id = decision_id
        self.decision = world.decisions[decision_id]
        self.context = self.decision.context()
        ends = visible_period_ends_by_entity(world.ledger, self.context)
        self.value: dict[str, RecipeResult] = {}
        self.op: dict[str, RecipeResult] = {}
        self.gp: dict[str, RecipeResult] = {}
        self.investment: dict[str, RecipeResult] = {}
        for key in world.general:
            company = world.company(key)
            years = transition_entity_years(
                ends.get(company.entity, ()),
                calendar_years=(self.context.calendar_year, self.context.comparison_year),
            )
            self.value[key] = book_equity_result(company, self.context)
            self.op[key] = op_proxy_result(company, self.context)
            self.gp[key] = gross_profitability_result(company, self.context)
            self.investment[key] = investment_result(company, self.context, transition_years=years)
        self.availability = availability_counts(world.ledger, self.context)

    @property
    def value_list(self) -> tuple[RecipeResult, ...]:
        return tuple(self.value[key] for key in sorted(self.value))

    @property
    def op_list(self) -> tuple[RecipeResult, ...]:
        return tuple(self.op[key] for key in sorted(self.op))

    @property
    def gp_list(self) -> tuple[RecipeResult, ...]:
        return tuple(self.gp[key] for key in sorted(self.gp))

    @property
    def investment_list(self) -> tuple[RecipeResult, ...]:
        return tuple(self.investment[key] for key in sorted(self.investment))

    def selected(self, family: Mapping[str, RecipeResult]) -> dict[str, RecipeResult]:
        return {key: r for key, r in family.items() if r.status.value == "selected"}

    def excluded(self, family: Mapping[str, RecipeResult]) -> dict[str, RecipeResult]:
        return {key: r for key, r in family.items() if r.status.value != "selected"}


def _exclusion_table(results: Sequence[RecipeResult]) -> list[dict[str, Any]]:
    return [
        {
            "reason_code": bucket.reason_code,
            "detail": bucket.detail,
            "stage": bucket.stage,
            "count": bucket.count,
        }
        for bucket in exclusion_counts(results)
    ]


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return wp11_world.build_world(tmp_path_factory.mktemp("wp11_fixture_release"))


@pytest.fixture(scope="module")
def results(world: Any) -> dict[str, DecisionResults]:
    return {decision_id: DecisionResults(world, decision_id) for decision_id in DECISION_IDS}


@pytest.fixture(scope="module")
def inputs() -> dict[str, Any]:
    return _load("00_inputs.yaml")


# --------------------------------------------------------------------------- 00: the world
def test_inputs_world(world: Any, inputs: dict[str, Any]) -> None:
    """The fixture's decisions, world summary and the production loader's facts agree."""
    assert {d.id for d in world.decisions.values()} == set(DECISION_IDS)
    for entry in inputs["decisions"]:
        decision = world.decisions[entry["id"]]
        assert decision.date.isoformat() == entry["decision_date"]
        assert decision.instant == datetime.fromisoformat(
            entry["decision_instant"].replace("Z", "+00:00")
        )
        assert decision.y == entry["y"]
        assert decision.staleness_cutoff.isoformat() == entry["staleness_cutoff"]
        assert decision.context().calendar_year == entry["formation_year"]
        assert decision.context().comparison_year == entry["comparison_year"]
    summary = inputs["statement_rows_summary"]
    assert world.facts.statement_rows == summary["total_rows"] == 203
    assert world.facts.statement_entities == summary["entities_with_rows"] == 17
    assert world.facts.vintage_status_counts == summary["by_vintage_status"]
    assert world.facts.availability_basis_counts == summary["by_availability_basis"]
    assert len(world.panel.general) == 15
    assert {world.key_of[c.entity] for c in world.panel.financial} == {"BANK", "INSU"}
    # 17 statement holders -> 17 panel companies; the 18th declared entity (ALKD) holds no row
    # of its own and exists only through the alias resolution of its group's holder.
    assert world.facts.statement_entities == len(world.panel.companies) == 17
    assert len(inputs["entities"]) == 18
    assert world.holder_of["ALKD"] != world.entity_of["ALKD"]


def test_statement_values_are_exact(world: Any) -> None:
    """The loader keeps the fixture's integer statement values exactly (D53, no float step)."""
    checked = 0
    for company in world.panel.companies:
        for name in CONCEPT_PATH:
            for row in company.rows_for(CONCEPT_PATH[name]):
                assert isinstance(row.value, Fraction)
                assert row.value.denominator == 1
                checked += 1
    assert checked == world.facts.recipe_rows == 203
    assert sum(len(world.rows(key, name)) for key in world.general for name in CONCEPT_PATH) == 191


# --------------------------------------------------------------------------- 03: formation
def test_formation_selection_per_entity(world: Any) -> None:
    """Every per-entity formation record: the per-concept selection and its detail."""
    published = _load("03_formation.yaml")
    for decision_id in DECISION_IDS:
        context = world.decisions[decision_id].context()
        for key in world.general:
            record = _decision_block(published, decision_id)
            entity_record = next(e for e in record["entities"] if e["entity"] == key)
            assert entity_record["kept_simfin_id"] == int(world.entity_of[key].split(":")[1])
            assert entity_record["statements_holder_simfin_id"] == int(
                world.holder_of[key].split(":")[1]
            )
            company = world.company(key)
            selections = {
                name: select_concept(company, CONCEPT_PATH[name], context) for name in CONCEPT_NAMES
            }
            selected = {name: s for name, s in selections.items() if s.status.value == "selected"}
            missing = {name: s for name, s in selections.items() if s.status.value == "missing"}
            resolved = [selections[name] for name in ALL_CONCEPT_NAMES if name in selected]
            assert [CONCEPT_PATH[name] for name in entity_record["concepts_selected"]] == [
                s.concept for s in resolved
            ], f"{decision_id} {key}: concepts_selected"
            assert {
                name: concept_failure(company, missing[name], resolved)[:2]
                for name in ALL_CONCEPT_NAMES
                if name in missing
            } == {
                entry["concept"]: (entry["reason_code"], entry["detail"])
                for entry in entity_record["concepts_missing"]
            }, f"{decision_id} {key}: concepts_missing"
            assert (entity_record["status"] == "selected") is bool(selected)
            if entity_record["status"] == "selected":
                assert {s.period_end for s in resolved} == {
                    date.fromisoformat(entity_record["selected_period"])
                }


def test_formation_visible_windows_and_transition_years(world: Any) -> None:
    """The visible annual periods and the transition entity-years per company per decision."""
    published = _load("03_formation.yaml")
    for decision_id in DECISION_IDS:
        context = world.decisions[decision_id].context()
        ends = visible_period_ends_by_entity(world.ledger, context)
        decision = _decision_block(published, decision_id)
        for entity_record in decision["entities"]:
            key = entity_record["entity"]
            company = world.company(key) if key in {*world.general, *world.financial} else None
            if company is None:  # pragma: no cover - the fixture lists only panel companies
                continue
            visible = ends.get(company.entity, ())
            assert [day.isoformat() for day in visible] == entity_record[
                "visible_annual_periods_at_decision"
            ], f"{decision_id} {key}: visible annual periods"
            years = transition_entity_years(
                visible,
                calendar_years=(context.calendar_year, context.comparison_year),
            )
            assert [str(year) for year in years] == entity_record["transition_entity_years"]
            latest_visible = max(visible) if visible else None
            if entity_record["status"] == "selected":
                assert entity_record["selected_period"] is not None
                assert latest_visible is not None
            elif entity_record["status"] == "excluded":
                assert entity_record["selected_period"] is None
            if entity_record.get("latest_visible_annual_period") is not None:
                assert latest_visible is not None
                assert latest_visible.isoformat() == entity_record["latest_visible_annual_period"]


def test_formation_cascade_details(world: Any) -> None:
    """The exclusion cascade details of the boundary, stale, delayed and transition companies."""
    cases = {
        ("D1", "STALE"): "STALE_OVER_MAX_AGE",
        ("D1", "BND0"): "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
        ("D1", "BND1"): "STALE_OVER_MAX_AGE",
        ("D1", "DLAY"): "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
        ("D1", "RSTD"): "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
        ("D1", "TRANS"): "NO_VISIBLE_ROWS",
        ("D2", "BND0"): "STALE_OVER_MAX_AGE",
        ("D2", "DLAY"): "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
        ("D2", "TRANS"): "NO_VISIBLE_ROWS",
    }
    for (decision_id, key), detail in cases.items():
        context = world.decisions[decision_id].context()
        for name in CONCEPT_PATH:
            selection = select_concept(world.company(key), CONCEPT_PATH[name], context)
            if name == "total_assets" and key == "TRANS":
                assert selection.status is SelectionStatus.SELECTED
                continue
            assert selection.detail == detail, f"{decision_id} {key} {name}"
            assert selection.reason_code is not None
            assert selection.reason_code.value == "unknown"


def test_staleness_probes(world: Any) -> None:
    """The 18-month boundary: the cutoff itself is not stale, one day older is (WP7 P7, H16)."""
    published = _load("03_formation.yaml")
    for decision_id in DECISION_IDS:
        decision = _decision_block(published, decision_id)
        context = world.decisions[decision_id].context()
        assert (
            decision["staleness_cutoff"]
            == world.decisions[decision_id].staleness_cutoff.isoformat()
        )
        for probe in decision["staleness_probes"]["probes"]:
            period_end = date.fromisoformat(probe["period_end"])
            stale = is_stale(period_end, context.decision_utc, context.max_age_months)
            assert stale is probe["stale"], f"{decision_id} {probe['period_end']}"
        assert decision["staleness_probes"]["cutoff"] == decision["staleness_cutoff"]


def test_formation_counts_and_availability(
    world: Any, results: Mapping[str, DecisionResults]
) -> None:
    """The per-decision counts of file 03 and the four availability numbers."""
    published = _load("03_formation.yaml")
    for decision_id in DECISION_IDS:
        counts = _decision_block(published, decision_id)["counts"]
        ours = results[decision_id]
        assert counts["panel_entities"] == 15
        assert {
            "value_book_equity_leg": len(ours.selected(ours.value)),
            "op_proxy": len(ours.selected(ours.op)),
            "gross_profitability_optional": len(ours.selected(ours.gp)),
            "investment": len(ours.selected(ours.investment)),
        } == {
            name: counts["per_recipe"][name]["eligible"]
            for name in (
                "value_book_equity_leg",
                "op_proxy",
                "gross_profitability_optional",
                "investment",
            )
        }, f"{decision_id}: eligible counts"
        assert rounds_match(counts, ours) is True
        assert (
            ours.availability.entities_with_formation_period_available
            == counts["entities_with_any_y_minus_1_period_available"]
        )
        assert (
            ours.availability.entities_with_formation_period_available_all_families
            == counts["entities_with_any_y_minus_1_period_available_all_families"]
        )
        assert (
            ours.availability.original_publish_available_after_decision
            == counts["original_publish_available_after_decision"]
        )
        assert (
            ours.availability.restated_available_after_decision
            == counts["restated_available_after_decision"]
        )


def rounds_match(counts: Mapping[str, Any], ours: DecisionResults) -> bool:
    """``eligible + excluded == panel_count`` for every recipe, as the fixture states."""
    families = {
        "value_book_equity_leg": ours.value,
        "op_proxy": ours.op,
        "gross_profitability_optional": ours.gp,
        "investment": ours.investment,
    }
    for name, family in families.items():
        block = counts["per_recipe"][name]
        assert len(ours.selected(family)) == block["eligible"]
        assert len(ours.excluded(family)) == block["excluded"]
        assert len(family) == block["panel_count"] == 15
        check_number(block["fraction_excluded"], Fraction(block["excluded"], 15))
    return True


def test_publish_basis_counterfactual(world: Any) -> None:
    """The labelled publish-basis sensitivity of every recipe per decision (D97/U11-3)."""
    published = _load("03_formation.yaml")
    for decision_id in DECISION_IDS:
        counts = _decision_block(published, decision_id)["counts"]
        context = world.decisions[decision_id].context(clock=AvailabilityClock.PUBLISH)
        assert context.is_publish_counterfactual is True
        ends = visible_period_ends_by_entity(world.ledger, context)
        totals = {
            "value_book_equity_leg": 0,
            "op_proxy": 0,
            "gross_profitability_optional": 0,
            "investment": 0,
        }
        for key in world.general:
            company = world.company(key)
            years = transition_entity_years(
                ends.get(company.entity, ()),
                calendar_years=(context.calendar_year, context.comparison_year),
            )
            outcomes = {
                "value_book_equity_leg": book_equity_result(company, context),
                "op_proxy": op_proxy_result(company, context),
                "gross_profitability_optional": gross_profitability_result(company, context),
                "investment": investment_result(company, context, transition_years=years),
            }
            for name, outcome in outcomes.items():
                if outcome.status.value == "selected":
                    totals[name] += 1
        assert totals == {
            name: counts["per_recipe"][name]["publish_basis_counterfactual_eligible"]
            for name in totals
        }, f"{decision_id}: publish-basis counterfactual"


# --------------------------------------------------------------------------- 01: profitability
def test_op_proxy_signals_windows_and_normalization(results: Mapping[str, DecisionResults]) -> None:
    """Every selected OP-proxy record: the lines, the ``-value`` normalization, the signal."""
    published = _load("01_op_proxy.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)["op_proxy"]
        assert block["label"] == OP_PROXY_LABEL
        selected = ours.selected(ours.op)
        assert len(selected) == block["eligible_count"]
        for record in block["selected"]:
            result = selected[record["entity"]]
            assert result.signal is not None
            check_number(record["signal"], result.signal)
            assert result.label == record["label"] == OP_PROXY_LABEL
            assert result.serialized_label == OP_PROXY_LABEL
            assert result.limited_label == record["limited_label"] == LIMITED_LABEL
            assert result.exclude_from_pit_claim is record["exclude_from_PIT_claim"] is True
            assert result.period_end is not None
            assert result.period_end.isoformat() == record["period"]
            components = result.component_map
            for name in (
                "revenue",
                "cost_of_revenue",
                "selling_general_administrative",
                "interest_expense_net",
            ):
                check_number(record[name], components[name])
            check_number(record["numerator"], components["numerator"])
            check_number(record["book_equity"], components["book_equity"])
            for name in (
                "cost_of_revenue",
                "selling_general_administrative",
                "interest_expense_net",
            ):
                sign = record["sign_normalization"][name]
                check_number(sign["vendor_value"], components[name])
                check_number(sign["normalized_value"], -components[name])
                assert sign["direction_as_usual_expense"] is (-components[name] > 0)
                assert sign["normalization_changed_direction"] is (
                    sign["direction_as_usual_expense"] is False
                )
            assert (
                result.signal
                == (
                    components["revenue"]
                    - (-components["cost_of_revenue"])
                    - (-components["selling_general_administrative"])
                    - (-components["interest_expense_net"])
                )
                / components["book_equity"]
            )


def test_op_proxy_exclusions_and_the_not_emitted_mutation(
    results: Mapping[str, DecisionResults],
) -> None:
    """Every OP-proxy exclusion, plus the zero-substitution mutation that is never emitted."""
    published = _load("01_op_proxy.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)["op_proxy"]
        excluded = ours.excluded(ours.op)
        assert len(excluded) == block["excluded_count"]
        for record in block["excluded"]:
            result = excluded[record["entity"]]
            assert result.reason_code is not None
            assert result.reason_code.value == record["reason_code"]
            assert result.detail == record["detail"], record["entity"]
            assert result.stage is not None
            assert result.stage.value == record["stage"]
            assert result.signal is None
            if "missing_concept" in record:
                assert result.missing_concept == CONCEPT_PATH[record["missing_concept"]]
        nosga_records = [r for r in block["excluded"] if r["entity"] == "NOSGA"]
        assert len(nosga_records) == (1 if decision_id == "D1" else 0)
        if not nosga_records:
            assert ours.op["NOSGA"].status.value == "selected"
            continue
        nosga = nosga_records[0]
        mutation = nosga["mutation_zero_substitution"]
        check_number(mutation["wrong_signal"], Fraction(9, 20))
        assert "NOT an emitted value" in mutation["note"]
        assert all(
            result.signal != Fraction(9, 20)
            for result in [*ours.op_list, *ours.gp_list, *ours.investment_list]
        )


def test_op_proxy_counts_and_exclusion_table(results: Mapping[str, DecisionResults]) -> None:
    """The OP-proxy counts, the fraction excluded and the exclusion table, per decision."""
    published = _load("01_op_proxy.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)["op_proxy"]
        check_number(
            block["fraction_excluded"], Fraction(block["excluded_count"], block["panel_count"])
        )
        assert _exclusion_table(ours.op_list) == block["exclusions_by_reason"]
        changed = {
            name: sum(
                1
                for record in block["selected"]
                if record["sign_normalization"][name]["normalization_changed_direction"]
            )
            for name in (
                "cost_of_revenue",
                "selling_general_administrative",
                "interest_expense_net",
            )
        }
        assert changed == block["sign_normalization_changed_direction_counts"]


def test_gross_profitability_benchmark(results: Mapping[str, DecisionResults]) -> None:
    """The optional benchmark: its own label and value, never the OP-proxy signal."""
    published = _load("01_op_proxy.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)["gross_profitability_optional"]
        assert block["label"] == "gross_profitability_optional"
        assert block["never_label"] == GP_NEVER_LABEL
        selected = ours.selected(ours.gp)
        assert len(selected) == block["eligible_count"]
        for record in block["selected"]:
            key = record["entity"]
            result = selected[key]
            assert result.signal is not None
            assert result.label == record["label"] == "gross_profitability_optional"
            assert result.label != OP_PROXY_LABEL
            assert result.period_end is not None
            assert result.period_end.isoformat() == record["period"]
            check_number(record["signal"], result.signal)
            components = result.component_map
            check_number(record["revenue"], components["revenue"])
            check_number(record["cost_of_revenue"], components["cost_of_revenue"])
            check_number(record["numerator"], components["numerator"])
            check_number(record["total_assets"], components["total_assets"])
            assert components["numerator"] == components["revenue"] + components["cost_of_revenue"]
            assert result.signal == components["numerator"] / components["total_assets"]
            # a SEPARATE record: different recipe, different label, its own concept set (S4.4)
            assert result.recipe is not ours.op[key].recipe
            assert len(result.per_concept) == len(GP_CONCEPTS) == 3
            assert len(ours.op[key].per_concept) == len(OP_CONCEPTS) == 5
        excluded = ours.excluded(ours.gp)
        assert len(excluded) == block["excluded_count"]
        for record in block["excluded"]:
            result = excluded[record["entity"]]
            assert result.detail == record["detail"]
            assert result.stage is not None
            assert result.stage.value == record["stage"]
        check_number(block["fraction_excluded"], Fraction(block["excluded_count"], 15))
        assert _exclusion_table(ours.gp_list) == block["exclusions_by_reason"]


def test_gp_is_not_merged_with_the_op_proxy(results: Mapping[str, DecisionResults]) -> None:
    """NEGE is excluded from the OP denominator and still has its own GP benchmark (S4.4)."""
    ours = results["D1"]
    assert ours.op["NEGE"].status.value == "excluded"
    assert ours.op["NEGE"].detail == "NON_POSITIVE_BOOK_EQUITY"
    assert ours.gp["NEGE"].signal == Fraction(1, 4)
    op_entities = {result.entity for result in ours.op_list}
    gp_entities = {result.entity for result in ours.gp_list}
    assert op_entities == gp_entities  # the same panel, separate results
    for key in ours.op:
        if ours.op[key].status.value == "selected" and ours.gp[key].status.value == "selected":
            # the two numerators differ by SG&A and interest: never one merged signal
            assert (
                ours.gp[key].component_map["numerator"] != ours.op[key].component_map["numerator"]
            )


# --------------------------------------------------------------------------- 02: investment
def test_investment_selected_pairs(results: Mapping[str, DecisionResults]) -> None:
    """Both eligible periods, the exact values, the durations and the growth signal."""
    published = _load("02_investment.yaml")
    documented = published
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)
        selected = ours.selected(ours.investment)
        assert len(selected) == block["eligible_count"]
        assert documented["sign"]["investment_sign"] == DIRECTION_RULE
        for record in block["selected"]:
            result = selected[record["entity"]]
            assert result.signal is not None
            check_number(record["signal"], result.signal)
            assert result.label == record["label"] == "investment"
            assert result.period_end is not None
            assert result.period_end.isoformat() == record["assets_y_minus_1"]["period"]
            components = result.component_map
            check_number(record["assets_y_minus_1"]["value"], components["assets_y_minus_1"])
            check_number(record["assets_y_minus_2"]["value"], components["assets_y_minus_2"])
            assert (
                result.signal
                == (components["assets_y_minus_1"] / components["assets_y_minus_2"]) - 1
            )
            check = duration_check(result.per_concept[0], result.per_concept[1])
            assert isinstance(check, DurationCheck)
            for side, period in (
                ("_y1", record["assets_y_minus_1"]),
                ("_y2", record["assets_y_minus_2"]),
            ):
                assert getattr(check, f"period_start{side}").isoformat() == period["period_start"]
                assert getattr(check, f"period_start_basis{side}") == period["period_start_basis"]
                assert getattr(check, f"duration_months{side}") == period["duration_months"]
            assert check.durations_comparable is record["durations_comparable"] is True
            assert result.exclude_from_pit_claim is record["exclude_from_PIT_claim"] is True
            assert result.limited_label == record["limited_label"] == LIMITED_LABEL


def test_investment_exclusions_and_transition(results: Mapping[str, DecisionResults]) -> None:
    """The offset details, the transition exclusion, its review flag and the not-emitted growth."""
    published = _load("02_investment.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)
        excluded = ours.excluded(ours.investment)
        assert len(excluded) == block["excluded_count"]
        for record in block["excluded"]:
            result = excluded[record["entity"]]
            assert result.reason_code is not None
            assert result.reason_code.value == record["reason_code"]
            assert result.detail == record["detail"], record["entity"]
            assert result.stage is not None
            assert result.stage.value == record["stage"]
            assert result.signal is None
            if record["detail"] == "NOT_COMPARABLE_FISCAL_DURATION":
                assert [str(year) for year in result.transition_entity_years] == record[
                    "transition_entity_years"
                ]
                assert result.flagged_for_review is record["flagged_for_review"] is True
                components = result.component_map
                check_number(
                    record["would_be_pair"]["assets_y_minus_1"]["value"],
                    components["assets_y_minus_1"],
                )
                check_number(
                    record["would_be_pair"]["assets_y_minus_2"]["value"],
                    components["assets_y_minus_2"],
                )
                assert "would_be_growth" not in components
        check_number(block["fraction_excluded"], Fraction(block["excluded_count"], 15))
        assert _exclusion_table(ours.investment_list) == block["exclusions_by_reason"]


def test_investment_direction_and_review_extremes(results: Mapping[str, DecisionResults]) -> None:
    """Low growth long; the review list carries every magnitude, label and transition year."""
    published = _load("02_investment.yaml")
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)
        direction = investment_direction(ours.investment_list)
        assert "low growth is the long leg" in block["direction_check"]["rule"]
        assert published["sign"]["investment_sign"] == direction.rule == DIRECTION_RULE
        selected = ours.selected(ours.investment)
        assert {world_key(ours, entity) for entity in direction.ascending} == set(selected)
        signals = [selected[world_key(ours, entity)].signal for entity in direction.ascending]
        assert signals == sorted(signals), f"{decision_id}: ascending order"
        assert len(direction.ascending) == block["eligible_count"]
        assert tuple(reversed(direction.ascending)) == direction.descending
        assert [selected[world_key(ours, entity)].signal for entity in direction.descending] == (
            sorted(signals, reverse=True)
        )
        # the lowest and the highest growth are unique in this world: comparable by identity
        check_key(
            block, "long_candidate_lowest_growth", direction.long_candidate_lowest_growth, ours
        )
        check_key(
            block, "short_candidate_highest_growth", direction.short_candidate_highest_growth, ours
        )
        expected = block["review_extremes"]["ranking"]
        extremes = review_extremes(ours.investment_list)
        # The magnitudes are in the fixture's exact order; the entity identity of EQUAL magnitudes
        # is a property of the naming (see the module docstring), so it is compared as content.
        assert [pair.abs_growth for pair in extremes] == [
            frac(record["abs_growth"]) for record in expected
        ]
        assert [pair.abs_growth for pair in extremes] == sorted(
            (pair.abs_growth for pair in extremes), reverse=True
        )
        assert {
            (world_key(ours, pair.entity), pair.label, pair.abs_growth): [
                str(year) for year in pair.transition_entity_years
            ]
            for pair in extremes
        } == {
            (record["entity"], record["label"], frac(record["abs_growth"])): [
                str(year) for year in record.get("transition_entity_years", ())
            ]
            for record in expected
        }


def world_key(ours: DecisionResults, entity: str) -> str:
    """The fixture key of a release entity name."""
    return str(ours.world.key_of[entity])


def check_key(
    block: Mapping[str, Any], field: str, entity: str | None, ours: DecisionResults
) -> None:
    """The direction candidates are unique in this world, so their identity is comparable."""
    assert entity is not None
    assert world_key(ours, entity) == block["direction_check"][field]


# --------------------------------------------------------------------------- 04: value refusal
def test_value_refusal_contract(results: Mapping[str, DecisionResults]) -> None:
    """The E3 refusal: status, reason, the exact D97 wording and the numerator leg only."""
    published = _load("04_value_refusal.yaml")
    contract = published["refusal_contract"]
    refusal = value_refusal()
    assert refusal.status == VALUE_UNRESOLVED_STATUS == contract["status"]
    assert refusal.reason_code == VALUE_REASON_CODE == contract["reason_code"]
    assert refusal.refusal_wording == VALUE_REFUSAL_WORDING == contract["refusal_wording"]
    assert refusal.limited_label == LIMITED_LABEL == contract["limited_label"]
    assert refusal.ratio_emitted is contract["ratio_emitted"] is False
    assert contract["free_data_boundary_result_strings"] == list(FREE_DATA_RESULT_STRINGS)
    assert contract["serialization_of_a_value_ratio_raises"] == "VALUE_UNRESOLVED_E3"
    for decision_id in DECISION_IDS:
        ours = results[decision_id]
        block = _decision_block(published, decision_id)["value"]
        assert block["status"] == refusal.status
        assert block["reason_code"] == refusal.reason_code
        assert block["refusal_wording"] == refusal.refusal_wording
        assert block["limited_label"] == refusal.limited_label
        assert block["ratio_emitted"] is False
        leg = ours.selected(ours.value)
        assert len(leg) == block["numerator_leg"]["count"] == block["numerator_leg_count"]
        assert len(ours.value_list) == block["panel_count"] == 15
        for record in block["numerator_leg"]["entities"]:
            result = leg[record["entity"]]
            assert result.period_end is not None
            assert result.period_end.isoformat() == record["period"]
            components = result.component_map
            check_number(record["total_equity"], components["total_equity"])
            assert components["total_equity"] > 0
            assert record["positive_book_equity"] is True
            assert result.signal is None
            assert result.label is None
        for record in block["excluded_from_numerator_leg"]:
            result = ours.excluded(ours.value)[record["entity"]]
            assert result.reason_code is not None
            assert result.reason_code.value == record["reason_code"]
            assert result.detail == record["detail"]
            assert result.stage is not None
            assert result.stage.value == record["stage"]
            assert result.signal is None


def test_value_ratio_is_refused() -> None:
    """Any attempt to emit a value ratio raises VALUE_UNRESOLVED_E3 (D97/U11-4/U11-5)."""
    with pytest.raises(Wp11Error) as excinfo:
        refuse_value_ratio(Fraction(800), Fraction(10))
    assert excinfo.value.code is Wp11ErrorCode.VALUE_UNRESOLVED_E3
    assert VALUE_REFUSAL_WORDING in str(excinfo.value)


def test_december_candidate_row_is_raw_and_unused(world: Any) -> None:
    """The one raw December row exists in the fixture world and enters no signal (E3)."""
    published = _load("04_value_refusal.yaml")
    bars = (FIXTURE_DIR / "bars.csv").read_text(encoding="utf-8").splitlines()
    candidates = [line for line in bars if "december_market_equity_candidate_raw_only" in line]
    assert len(candidates) == 1
    assert candidates[0].split(",")[:2] == ["OPA1", "2023-12-29"]
    record = published["december_market_equity_raw_candidates"][0]
    assert record["close"] == "40.00"
    assert record["shares_outstanding"] == 10000000
    assert record["used_in_any_signal"] is False
    assert record["status"] == "raw_input_only_not_market_equity"
    assert world.company("OP01").entity == f"simfin:{record['simfin_id']}"


# --------------------------------------------------------------------------- 05: panels, labels
def test_exploratory_panel_flags(world: Any) -> None:
    """Every row is restated_unknown_vintage and flagged exclude_from_PIT_claim (E1/D39)."""
    published = _load("05_panels_and_labels.yaml")
    panel = published["exploratory_panel"]
    assert world.facts.vintage_status_counts == {
        "restated_unknown_vintage": panel["row_flags"]["total_statement_rows"]
    }
    assert panel["row_flags"]["exclude_from_PIT_claim_on_selected_rows"] is True
    assert world.facts.availability_basis_counts == panel["row_flags"]["availability_basis_mix"]
    assert panel["pit_claim_refused"] is True
    for company in world.panel.companies:
        assert company.rows
        for row in company.rows:
            assert row.vintage_status.value == "restated_unknown_vintage"
            assert row.exclude_from_pit_claim is True
    representative = panel["representative_restated_only_row"]
    restated = world.company(representative["entity"])
    assert restated.entity == f"simfin:{representative['kept_simfin_id']}"
    assert representative["decision"] == "D2"
    row = next(
        row
        for row in restated.rows
        if row.concept == CONCEPT_PATH[representative["concept"]]
        and row.period_end.isoformat() == representative["period_end"]
    )
    assert row.availability_basis == representative["availability_basis"] == "restated_date"
    # published_at is New York midnight of the date-only filing day (P2); the UTC date is the
    # filing day itself because New York midnight lies after 04:00Z.
    assert row.published_at.date().isoformat() == representative["publish_date"]
    assert _iso(row.publish_available_at) == representative["publish_available_at"]
    assert row.restated_available_at is not None
    assert _iso(row.restated_available_at) == representative["restated_available_at"]
    assert _iso(row.available_at) == representative["available_at"]
    assert representative["label"] == LIMITED_LABEL


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def test_financial_exclusions(world: Any, results: Mapping[str, DecisionResults]) -> None:
    """D59: the bank and the insurer are excluded from every recipe and counted separately."""
    published = _load("05_panels_and_labels.yaml")
    entries = {entry["entity"]: entry for entry in published["financial_exclusions"]["entities"]}
    assert set(entries) == {"BANK", "INSU"}
    for key, entry in entries.items():
        company = world.company(key)
        assert company.financial_class is not None
        assert company.exclusion_code == entry["exclusion_code"]
        assert world.entity_of[key] == f"simfin:{entry['simfin_id']}"
        assert set(entry["statement_families"]) <= {
            basis.split(":", 1)[1]
            for basis in company.financial_basis
            if basis.startswith("statement_family:")
        }
        assert f"industry_id:{entry['simfin_industry_id']}" in company.financial_basis
    for decision_id in DECISION_IDS:
        counts = published["financial_exclusions"]["per_decision"][decision_id]
        assert counts["bank"] == 1
        assert counts["insurer"] == 1
        assert world.panel.financial_counts() == {"bank": 1, "insurer": 1}
        assert set(results[decision_id].op) == set(world.general)


def test_alias_reconciliation(world: Any) -> None:
    """D44 MINOR-1: the excluded alias member's statements belong to the kept id, exactly once."""
    published = _load("05_panels_and_labels.yaml")
    group = published["identifier_reconciliation"]["alias_group"]
    kept, excluded = group["kept"], group["excluded"]
    company = world.company("ALKD")
    assert company.entity == f"simfin:{kept['simfin_id']}"
    assert company.statements_holder == f"simfin:{excluded['simfin_id']}"
    assert excluded["alias_of"] == kept["simfin_id"]
    assert kept["included"] is True
    assert excluded["included"] is False
    assert world.facts.alias_holders_attributed == 1
    assert world.facts.unresolved_alias_holders == ()
    assert "ALEX" not in world.entity_of
    assert len(world.panel.general) == 15
    assert group["resolution"].startswith("all statement rows of 760017 are attributed to 760018")


def test_labels_and_the_sealed_strings(results: Mapping[str, DecisionResults]) -> None:
    """The label rules and the two sealed [G p.11] result strings, exactly as written."""
    published = _load("01_op_proxy.yaml")
    rules = published["label_rules"]
    assert rules["op_proxy_label"] == OP_PROXY_LABEL
    assert rules["op_proxy_label_mandatory"] is True
    assert rules["serialization_without_label_raises"] == "OP_PROXY_LABEL_REQUIRED"
    assert rules["gross_profitability_optional_label"] == "gross_profitability_optional"
    assert rules["gross_profitability_never_labelled"] == GP_NEVER_LABEL
    for result in [*results["D1"].op_list, *results["D2"].op_list]:
        assert result.serialized_label == OP_PROXY_LABEL
    with pytest.raises(Wp11Error) as excinfo:
        replace(results["D1"].op["OP01"], label=None)
    assert excinfo.value.code is Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED
    with pytest.raises(Wp11Error):
        replace(results["D1"].gp["OP01"], label=GP_NEVER_LABEL)
    with pytest.raises(Wp11Error):
        replace(results["D1"].gp["OP01"], label=OP_PROXY_LABEL)
    with pytest.raises(Wp11Error) as excinfo:
        replace(results["D1"].investment["OP01"], label=OP_PROXY_LABEL)
    assert excinfo.value.code is Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED
    labels = _load("05_panels_and_labels.yaml")["labels"]
    assert labels["calibration_fundamental_data_status"] == FUNDAMENTAL_DATA_STATUS == "LIMITED"
    assert labels["accounting_evidence_label"] == LIMITED_LABEL
    assert labels["free_data_boundary_result_strings"] == list(FREE_DATA_RESULT_STRINGS)


def test_a_pit_claim_is_refused(results: Mapping[str, DecisionResults]) -> None:
    """E1/D39: a result that would drop the exploratory flags raises instead of serialize."""
    with pytest.raises(Wp11Error) as excinfo:
        replace(results["D1"].op["OP01"], exclude_from_pit_claim=False)
    assert excinfo.value.code is Wp11ErrorCode.PIT_CLAIM_REFUSED
    with pytest.raises(Wp11Error) as excinfo:
        replace(results["D1"].op["OP01"], limited_label="")
    assert excinfo.value.code is Wp11ErrorCode.PIT_CLAIM_REFUSED


# ------------------------------------------------------- pin: cascade versus the FROZEN join
def test_cascade_matches_the_frozen_wp7_join(world: Any, pit_store: Any) -> None:
    """The cascade equals ``june_formation_join`` for EVERY (company, concept, decision, offset)."""
    source = pit_store.source(world.versions)
    compared = 0
    for decision_id, decision in sorted(world.decisions.items()):
        del decision_id
        for offset in (1, 2):
            queries = [
                Query(company.statements_holder, concept)
                for company in world.panel.companies
                for concept in CONCEPT_PATH.values()
            ]
            joined = june_formation_join(
                source,
                decision.instant,
                offset=offset,
                queries=queries,
                panel=Panel.EXPLORATORY,
            )
            context = DecisionContext(
                decision_utc=decision.instant,
                calendar_year=decision.y - 1,
                comparison_year=decision.y - 2,
            )
            for company in world.panel.companies:
                for concept in CONCEPT_PATH.values():
                    reference = next(
                        record
                        for record in joined
                        if record.entity == company.statements_holder and record.concept == concept
                    )
                    ours = select_concept(company, concept, context, offset)
                    compared += 1
                    if reference.status.value == "selected":
                        assert ours.status is SelectionStatus.SELECTED
                        assert reference.period is not None
                        assert ours.period_end is not None
                        assert ours.period_end.isoformat() == reference.period.split(":", 1)[1]
                        assert ours.value == Fraction(reference.value)
                        assert ours.units == reference.units
                    else:
                        assert ours.status is SelectionStatus.MISSING
                        assert reference.detail is not None
                        assert ours.detail == reference.detail.value
                        assert ours.reason_code == reference.reason_code
    assert compared == len(world.decisions) * 2 * len(world.panel.companies) * len(CONCEPT_PATH)


def test_published_release_carries_the_panel_rows(world: Any, pit_store: Any) -> None:
    """The published rows and the panel rows are the same data (the pin is not vacuous)."""
    source = pit_store.source(world.versions)
    record = pit_store.registry.get_release(source.release_id)
    assert record is not None
    assert sum(entry.row_count for entry in record.files) == len(world.versions) == 203
    for company in world.panel.companies:
        for row in company.rows:
            version = next(v for v in world.versions if v.row_id == row.row_id)
            assert version.available_at == row.available_at
            assert version.value == Fraction(row.value)
            assert version.entity == row.holder


# --------------------------------------------------------------------------- the real driver
@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


def _release_set(world: Any, pit_store: Any) -> ReleaseSet:
    source = pit_store.source(world.versions)
    return ReleaseSet(
        version=source.release_id.split("@", 1)[1],
        release_ids={"simfin_statement_version": source.release_id},
        paths={},
        sha256={},
        input_snapshot_ids={},
        run_manifest_data_version="fixture",
    )


@pytest.fixture(scope="module")
def driver_report(world: Any, spec: CalibrationSpec, pit_store: Any) -> Mapping[str, Any]:
    """The stage-3 driver run on the FIXTURE world (no real release is touched)."""
    return build_report(
        world.release,
        spec,
        _release_set(world, pit_store),
        "0" * 40,
        registry=pit_store.registry,
        normalized_root=pit_store.normalized_root,
        wp8_report=FIXTURE_DIR / "no_such_wp8_report.json",
        years=FIXTURE_DECISION_YEARS,
    )


def test_driver_report_counts(
    driver_report: Mapping[str, Any], results: Mapping[str, DecisionResults], inputs: Any
) -> None:
    """The driver publishes the fixture's per-decision counts, exclusions and counterfactual."""
    published = _load("03_formation.yaml")
    assert driver_report["schema"] == "wp11_accounting_factors_v1"
    assert [d["decision_date"] for d in driver_report["decisions"]] == [
        "2024-06-28",
        "2025-06-30",
    ]
    for index, decision in enumerate(driver_report["decisions"]):
        decision_id = DECISION_IDS[index]
        entry = inputs["decisions"][index]
        counts = _decision_block(published, decision_id)["counts"]
        assert decision["decision_date"] == entry["decision_date"]
        assert decision["decision_instant"] == entry["decision_instant"]
        assert decision["y"] == entry["y"]
        assert decision["formation_year"] == entry["formation_year"]
        assert decision["comparison_year"] == entry["comparison_year"]
        assert decision["staleness_cutoff"] == entry["staleness_cutoff"]
        assert decision["panel_count"] == counts["panel_entities"] == 15
        assert decision["financial_companies"] == {"bank": 1, "insurer": 1}
        availability = decision["availability"]
        assert (
            availability["entities_with_formation_period_available"]
            == counts["entities_with_any_y_minus_1_period_available"]
        )
        assert (
            availability["entities_with_formation_period_available_all_families"]
            == counts["entities_with_any_y_minus_1_period_available_all_families"]
        )
        assert (
            availability["original_publish_available_after_decision"]
            == counts["original_publish_available_after_decision"]
        )
        assert (
            availability["restated_available_after_decision"]
            == counts["restated_available_after_decision"]
        )
        expected = {
            RecipeName.VALUE.value: ("value_book_equity_leg", results[decision_id].value_list),
            RecipeName.OP_PROXY.value: ("op_proxy", results[decision_id].op_list),
            RecipeName.GROSS_PROFITABILITY_OPTIONAL.value: (
                "gross_profitability_optional",
                results[decision_id].gp_list,
            ),
            RecipeName.INVESTMENT.value: ("investment", results[decision_id].investment_list),
        }
        for name, (recipe_key, outcomes) in expected.items():
            block = counts["per_recipe"][recipe_key]
            payload = decision["recipes"][name]
            assert len(outcomes) == 15
            assert payload["eligible_count"] == block["eligible"]
            assert payload["excluded_count"] == block["excluded"]
            assert payload["panel_count"] == block["panel_count"] == 15
            assert (
                payload["publish_basis_counterfactual_eligible_count"]
                == block["publish_basis_counterfactual_eligible"]
            )
            assert (
                payload["fraction_excluded"]["fraction"] == block["fraction_excluded"]["fraction"]
            )
            assert payload["fraction_excluded"]["decimal"] == block["fraction_excluded"]["decimal"]
            assert payload["exclusions_by_reason"] == [
                {
                    "reason_code": bucket["reason_code"],
                    "detail": bucket["detail"],
                    "stage": bucket["stage"],
                    "count": bucket["count"],
                }
                for bucket in block["exclusions_by_reason"]
            ]
            assert "signal" not in payload


def test_driver_report_refusal_and_labels(driver_report: Mapping[str, Any], world: Any) -> None:
    """The refusal line, the labels and the two sealed strings are in the committed artefacts."""
    refusal = driver_report["value_refusal"]
    assert refusal["status"] == VALUE_UNRESOLVED_STATUS
    assert refusal["reason_code"] == VALUE_REASON_CODE
    assert refusal["refusal_wording"] == VALUE_REFUSAL_WORDING
    assert refusal["limited_label"] == LIMITED_LABEL
    assert refusal["ratio_emitted"] is False
    assert driver_report["labels"]["free_data_boundary_result_strings"] == list(
        FREE_DATA_RESULT_STRINGS
    )
    assert driver_report["labels"]["accounting_evidence_label"] == LIMITED_LABEL
    assert driver_report["labels"]["fundamental_data_status"] == FUNDAMENTAL_DATA_STATUS
    assert driver_report["labels"]["exclude_from_PIT_claim"] is True
    assert driver_report["labels"]["pit_claim_refused"] is True
    assert driver_report["labels"]["op_proxy_label"] == OP_PROXY_LABEL
    assert driver_report["inputs"]["recipe_concepts_missing"] == []
    assert driver_report["inputs"]["general_companies"] == 15
    assert driver_report["parameters"]["max_age_months"] == 18
    for index, decision in enumerate(driver_report["decisions"]):
        decision_id = DECISION_IDS[index]
        assert decision["value"]["refusal_wording"] == VALUE_REFUSAL_WORDING
        assert decision["value"]["ratio_emitted"] is False
        assert decision["value"]["status"] == VALUE_UNRESOLVED_STATUS
        assert decision["equivalence_join_vs_cascade"]["status"] == "matched"
        assert decision["equivalence_join_vs_cascade"]["mismatches"] == 0
        assert decision["price_only_universe_context"]["status"] == "unavailable"
        assert decision["investment_review"]["direction_matches_the_frozen_sign"] is True
        assert (
            decision["investment_review"]["durations"]["exclusion_from_the_comparison_itself"]
            is False
        )
        expected_extremes = _decision_block(_load("02_investment.yaml"), decision_id)[
            "review_extremes"
        ]["ranking"]
        published_extremes = decision["investment_review"]["review_extremes"]
        # The magnitude sequence is exact; equal magnitudes may order differently because the
        # tie-break is the entity NAME (see the module docstring), so label and transition years
        # are checked as content below.
        assert [record["abs_growth"]["fraction"] for record in published_extremes] == [
            record["abs_growth"]["fraction"] for record in expected_extremes
        ]
        assert {
            (world.key_of[record["entity"]], record["label"]): record["abs_growth"]["fraction"]
            for record in published_extremes
        } == {
            (record["entity"], record["label"]): record["abs_growth"]["fraction"]
            for record in expected_extremes
        }


def test_driver_report_is_deterministic(driver_report: Mapping[str, Any], tmp_path: Path) -> None:
    """Two renders are byte-identical and both artifacts carry a stable SHA-256."""
    first = render_markdown(driver_report)
    assert first == render_markdown(driver_report)
    assert "fundamental-panel evidence LIMITED" in first
    assert VALUE_REFUSAL_WORDING in first
    hashes = write_outputs(driver_report, tmp_path)
    assert hashes == write_outputs(driver_report, tmp_path)
    json_text = (tmp_path / "accounting_factors.json").read_text(encoding="utf-8")
    document = json.loads(json_text)
    assert document["schema"] == "wp11_accounting_factors_v1"
    assert document["value_refusal"]["refusal_wording"] == VALUE_REFUSAL_WORDING
    assert json_text == render_json(driver_report)
    assert hashes["json"] == hashlib.sha256(json_text.encode("utf-8")).hexdigest()


def test_driver_refuses_a_spec_that_is_not_frozen(
    world: Any, spec: CalibrationSpec, pit_store: Any
) -> None:
    """D97/U11-8: a spec whose status is not FROZEN_v2 is refused before anything is written."""
    metadata = dict(spec.tree["metadata"])
    metadata["status"] = {"value": "DRAFT", "source": "[G p.9]"}
    draft = replace(spec, tree={**spec.tree, "metadata": metadata})
    with pytest.raises(Wp11Error) as excinfo:
        build_report(
            world.release,
            draft,
            _release_set(world, pit_store),
            "0" * 40,
            registry=pit_store.registry,
            normalized_root=pit_store.normalized_root,
            wp8_report=FIXTURE_DIR / "no_such_wp8_report.json",
            years=FIXTURE_DECISION_YEARS,
        )
    assert excinfo.value.code is Wp11ErrorCode.SPEC_STATUS_NOT_FROZEN


def test_fraction_helpers_agree_with_the_fixture() -> None:
    """The exact-number conventions of the fixture and of ``aiquant.runs.numbers`` agree."""
    assert wp11_world.fraction_of({"fraction": "13/64"}) == Fraction(13, 64)
    assert fraction_text(Fraction(13, 64)) == "13/64"
    check_number(
        {"fraction": "7/15", "decimal": "0.466666666666667", "decimal_is_exact": False},
        Fraction(7, 15),
    )
