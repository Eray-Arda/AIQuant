"""C6 acceptance: the Gate C record - its schema, its content assertions and its exceptions rule.

The record is built from the fixture ``03``'s own declared counts (four designs, 0/1/0/0 failures,
the ten power cells, the certified budget), validated against the **amended**
``reports/gate_c/record_schema.json``, and then its twelve content assertions (A1-A12) are attacked
one by one: for each, a single-field mutation must make the assertion fail. Bit-identical
regeneration alone does not satisfy the acceptance (plan C6), so the assertions are the test.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Mapping
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import REPO, frozen_fixture_spec

from aiquant.campaigns.bound import decide_per_design, pooled_row
from aiquant.campaigns.calibration import calibration_margin
from aiquant.campaigns.gate_c import (
    CONTROLLER_MARKER,
    GATE_C1_IF_MISSING,
    GATE_C1_REQUIRED,
    GATE_C2_IF_MISSING,
    GATE_C2_REQUIRED,
    S_ITEM_POINTERS,
    GateCInputs,
    build_record,
    content_assertions,
    default_sign_offs,
    open_exceptions,
    render_markdown,
    validate_sign_offs,
    write_record,
)
from aiquant.campaigns.phases import (
    CALIBRATION_PHASE,
    CERTIFICATION_PHASE,
    POWER_PHASE,
    PhaseResult,
)
from aiquant.campaigns.power import power_grid_from_spec
from aiquant.campaigns.runtime import (
    SliceMeasurement,
    extrapolate,
)
from aiquant.campaigns.seeds import ManifestShape, draw_manifest
from aiquant.gates.jsonschema_lite import load_schema, validate
from aiquant.nulls.manifest import runtime_sizing
from aiquant.search.stats.spec import C4Parameters

SCHEMA = REPO / "reports" / "gate_c" / "record_schema.json"
REGISTER = REPO / "docs" / "exceptions.md"


def _manifest() -> Any:
    spec = frozen_fixture_spec()
    return draw_manifest(
        spec,
        ManifestShape(
            designs=("zero_edge", "broken_link", "cross_sectional", "funding"),
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-GATEC-0001",
    )


def _exemplar_inputs() -> GateCInputs:
    """The fixture ``03`` record as declared inputs (the four designs, no design above 5 %)."""
    spec = frozen_fixture_spec()
    parameters = C4Parameters.from_search_spec(spec)
    failures = {"zero_edge": 0, "broken_link": 1, "cross_sectional": 0, "funding": 0}
    decision = decide_per_design(failures, 100, parameters=parameters)
    recovery = {
        ("0", 1): 0,
        ("0", 5): 1,
        ("0.5", 1): 3,
        ("0.5", 5): 41,
        ("1", 1): 84,
        ("1", 5): 93,
        ("2", 1): 97,
        ("2", 5): 99,
        ("4", 1): 100,
        ("4", 5): 100,
    }
    power = power_grid_from_spec(spec, recovery)
    margin = calibration_margin(
        designs=("zero_edge", "broken_link", "cross_sectional", "funding"),
        calibration_campaigns_per_design=20,
        promotions_observed=0,
        declared_size=100,
        parameters=parameters,
        pooled_calibration_size=80,
    )
    extrapolation = extrapolate(
        runtime_sizing(spec, wze_cells=32, wpe_cells=30),
        SliceMeasurement(1, 16, Decimal(48)),
        unique_evaluations_max=1000,
    )
    certification = PhaseResult(
        phase=CERTIFICATION_PHASE,
        scale="frozen",
        records=(),
        campaigns_per_design=100,
        failures_per_design=failures,
        campaigns_reaching_primary_test=137,
        promotions=1,
        campaign_events=1,
        decision=decision,
        margin=None,
        power=None,
        extrapolation=extrapolation,
        workers=1,
    )
    calibration = PhaseResult(
        phase=CALIBRATION_PHASE,
        scale="frozen",
        records=(),
        campaigns_per_design=20,
        failures_per_design=dict.fromkeys(failures, 0),
        campaigns_reaching_primary_test=0,
        promotions=0,
        campaign_events=0,
        decision=None,
        margin=margin,
        power=None,
        extrapolation=extrapolation,
        workers=1,
    )
    power_phase = PhaseResult(
        phase=POWER_PHASE,
        scale="frozen",
        records=(),
        campaigns_per_design=100,
        failures_per_design={"planted_edge": 0},
        campaigns_reaching_primary_test=1000,
        promotions=0,
        campaign_events=0,
        decision=None,
        margin=None,
        power=power,
        extrapolation=extrapolation,
        workers=1,
    )
    return GateCInputs(
        spec=spec,
        spec_path="specs/search_spec.yaml",
        code_commit="0" * 40,
        code_commit_note=None,
        seed_manifest=_manifest(),
        calibration=calibration,
        certification=certification,
        power=power_phase,
        accounting_fixtures_verdict="pass",
        structural_traps_verdict="pass",
        runtime_and_cost={
            "runtime_hours": float(extrapolation.total_hours),
            "cost_note": extrapolation.cost_note(),
        },
        certified_budget={
            "unique_evaluations_max": 16,
            "hypothesis_family_count": 4,
            "neighborhood_size": 6,
            "phase_1_relation": "real_search_budget_must_match_null",
        },
        exceptions=open_exceptions(REGISTER),
        partition_lock={
            "discovery_end": "2023-12-31",
            "validation_start": "2024-01-01",
            "validation_end": "2025-03-31",
            "holdout_start": "2025-04-01",
            "holdout_end": "2026-09-30",
            "market_data_cutoff": "2026-09-30",
            "first_discovery_date": "2020-01-01",
            "coverage_evidence_digest": "a" * 64,
        },
        manifest={
            "calendar_version": "synthetic-world-calendar-0c",
            "release_ids": [],
            "schema_map_version": "m2-contract-0c",
            "snapshot_ids": [],
            "uv_lock_sha256": "c" * 64,
        },
    )


# ------------------------------------------------------------------------------- the record
def test_the_record_validates_against_the_amended_schema() -> None:
    """The 21 required properties, the const strings and the C6-A5 sign-off fields all validate."""
    record = build_record(_exemplar_inputs())
    schema = load_schema(SCHEMA)
    assert validate(record, schema) == []
    assert record["status"] == "proceed_to_phase_1_at_certified_budget"
    assert record["determinism"]["content_assertions_passed"] is True
    assert set(record) == set(schema["required"])
    assert len(record["s_item_evidence"]) == 33
    assert set(record["s_item_evidence"]) == set(S_ITEM_POINTERS)
    rows = {row["role"]: row for row in record["sign_offs"]}
    assert all(row["signature_status"] == CONTROLLER_MARKER for row in rows.values())
    assert all(row["name"] is None and row["date"] is None for row in rows.values())
    assert validate_sign_offs(record) == ()


def test_the_revised_schema_accepts_a_realized_zero_neighborhood_budget(tmp_path: Path) -> None:
    """C6-A8: a null certification's realized 0 is published, not floored to the old minimum.

    The 2026-10-15 ``FROZEN_v4`` certification realized ``neighborhood_evaluations = 0`` on every
    record (no candidate passed the cost screen on the four principal null designs), so
    ``cli._certified_budget`` returns 0 for the field; the record the real builder path produces
    must validate and write. The revision lowers the floor - it does not remove it: a negative
    value stays refused.
    """
    inputs = dataclasses.replace(
        _exemplar_inputs(),
        certified_budget={
            "unique_evaluations_max": 9,
            "hypothesis_family_count": 4,
            "neighborhood_size": 0,
            "phase_1_relation": "real_search_budget_must_match_null",
        },
    )
    record = build_record(inputs)
    schema = load_schema(SCHEMA)
    assert record["certified_budget"]["neighborhood_size"] == 0
    assert validate(record, schema) == []
    assert content_assertions(record, spec=frozen_fixture_spec()) == ()
    write_record(record, inputs, directory=tmp_path / "gate_c", schema=schema)
    written = json.loads((tmp_path / "gate_c" / "gate_c.json").read_text(encoding="utf-8"))
    assert written["certified_budget"]["neighborhood_size"] == 0
    negative = deepcopy(record)
    negative["certified_budget"]["neighborhood_size"] = -1
    assert validate(negative, schema) == ["$.certified_budget.neighborhood_size: -1 < minimum 0"]
    # the negative control: the pre-revision floor is exactly the refusal the 18:01 run hit, so
    # this test is about the revision and not about the record having changed otherwise
    old_floor = deepcopy(schema)
    old_floor["properties"]["certified_budget"]["properties"]["neighborhood_size"]["minimum"] = 1
    assert validate(record, old_floor) == ["$.certified_budget.neighborhood_size: 0 < minimum 1"]


def test_the_certification_block_is_the_fixtures_own_numbers() -> None:
    """The bound sits beside the counts; the pooled row is present and informational (PD38)."""
    record = build_record(_exemplar_inputs())
    designs = {row["design"]: row for row in record["certification"]["designs"]}
    assert designs["zero_edge"]["bound_upper_95"] == "0.0295130496070399"
    assert designs["broken_link"]["bound_upper_95"] == "0.0465598114535389"
    assert all(row["passes"] for row in designs.values())
    assert record["certification"]["pooled"]["failures"] == 1
    assert record["certification"]["pooled"]["bound_upper_95"] == "0.0118043044539870"
    assert record["campaigns_reaching_primary_test"] == 137
    assert record["power"]["pass_at_1x_merne"] is True
    cells = {
        (cell["planted_multiple_of_merne"], cell["horizon_days"]): cell
        for cell in record["power"]["cells"]
    }
    assert cells[("1", 1)]["recovery"] == "0.84"
    assert cells[("1", 1)]["ci_lower"] == "0.7671841649934807"
    assert cells[("0", 1)]["recovery"] == "0.00"
    assert cells[("0", 1)]["ci_upper"] == "0.0295130496070399"
    assert cells[("4", 5)]["ci_upper"] == "1.00"
    assert cells[("0.5", 1)]["pass_rule_applies"] is False


def test_the_gate_rows_and_the_verbatim_statements() -> None:
    """A1/A9: the [G p.34] rows and the [G p.21]/[G p.36] statements, verbatim."""
    record = build_record(_exemplar_inputs())
    assert record["gates"]["c1"]["required_evidence"] == GATE_C1_REQUIRED
    assert record["gates"]["c1"]["decision_if_missing"] == GATE_C1_IF_MISSING
    assert record["gates"]["c2"]["required_evidence"] == GATE_C2_REQUIRED
    assert record["gates"]["c2"]["decision_if_missing"] == GATE_C2_IF_MISSING
    assert record["limitations"]["sealed_historical_test_statement"].startswith(
        "a sealed historical test controls project access"
    )
    assert record["limitations"]["independent_review_claimed"] is False
    assert record["enduring_rule"].startswith("every reported return must connect")
    assert record["runtime_and_cost"]["runtime_hours"] == pytest.approx(19.7333333333)


def test_the_record_labels_its_runtime_as_a_declared_estimate() -> None:
    """The record's ``runtime_hours`` is the [G p.33] declared estimate, and its note says so.

    A measured wall cannot enter a byte-reproducible record (S28), so the number must not read as
    one: the note names the estimate, points at the measured wall's published home
    (``docs/verification_log.md``, the 2026-10-15 certification row) and states the exclusion. The
    markdown twin carries the same line, so a reader of either artefact sees the label.
    """
    record = build_record(_exemplar_inputs())
    note = record["runtime_and_cost"]["cost_note"]
    assert "the [G p.33] Days-9-10 declared estimate" in note
    assert "not a measured wall" in note
    assert "docs/verification_log.md" in note
    assert "4 m 36 s" in note
    assert "deliberately excluded from this byte-reproducible record" in note
    assert record["runtime_and_cost"]["runtime_hours"] == pytest.approx(19.7333333333)
    assert note in render_markdown(record)


def test_every_open_exception_is_on_page_one_and_in_the_appendix() -> None:
    """C6-A7: the register's open rows (today E1-E5) are carried and rendered twice."""
    exceptions = open_exceptions(REGISTER)
    identifiers = [row["id"] for row in exceptions]
    assert identifiers[:5] == ["E1", "E2", "E3", "E4", "E5"]
    for row in exceptions:
        assert set(row) == {
            "id",
            "missing_evidence",
            "claim_prevented",
            "work_still_permitted",
            "fallback",
            "closure_condition",
            "on_page_one",
        }
        assert row["on_page_one"] is True
        assert row["missing_evidence"]
        assert row["closure_condition"]
    record = build_record(_exemplar_inputs())
    assert [row["id"] for row in record["exceptions"]] == identifiers
    markdown = render_markdown(record)
    page_one, _, appendix = markdown.partition("## Appendix")
    for identifier in identifiers:
        assert identifier in page_one
        assert identifier in appendix
    assert "CONTROLLER-SIGNOFF-REQUIRED" in markdown
    assert "No exception is open" not in page_one


def test_a_missing_register_refuses(tmp_path: Path) -> None:
    """The record is never written without the exception register it must carry."""
    with pytest.raises(FileNotFoundError):
        open_exceptions(tmp_path / "absent.md")


# -------------------------------------------------------------- the assertions have teeth
def _mutations(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """One single-field mutation per A1-A12 assertion (each must be caught)."""
    mutated: dict[str, dict[str, Any]] = {}

    def clone() -> dict[str, Any]:
        return deepcopy(record)

    item = clone()
    item["gates"]["c1"]["decision_if_missing"] = "maybe block"
    mutated["A1"] = item
    item = clone()
    item["certification"]["decided_per_design"] = False
    mutated["A2"] = item
    item = clone()
    item["certification"]["designs"][0]["bound_upper_95"] = "0.02"
    item["certification"]["designs"][0]["passes"] = True
    item["certification"]["designs"][0]["failures"] = 2
    mutated["A2b"] = item
    item = clone()
    assert record["certification"]["designs"][0]["campaigns"] == 100
    item["certification"]["designs"][0]["bound_upper_95"] = "0.0500000000000000"
    mutated["A2c"] = item
    item = clone()
    del item["campaigns_reaching_primary_test"]
    mutated["A3"] = item
    item = clone()
    item["power"]["ci_method"] = "normal"
    mutated["A4"] = item
    item = clone()
    item["power"]["cells"] = []
    mutated["A4b"] = item
    item = clone()
    item["accounting_fixtures_verdict"] = "unclear"
    mutated["A5"] = item
    item = clone()
    item["certified_budget"]["phase_1_relation"] = "search_may_exceed"
    mutated["A6"] = item
    item = clone()
    item["exceptions"][0]["on_page_one"] = False
    mutated["A7"] = item
    item = clone()
    item["sign_offs"][0]["name"] = "someone"
    mutated["A8"] = item
    item = clone()
    item["sign_offs"][0]["signature_status"] = "SIGNED"
    mutated["A8b"] = item
    item = clone()
    item["limitations"]["independent_review_claimed"] = True
    mutated["A9"] = item
    item = clone()
    del item["s_item_evidence"]["S33"]
    mutated["A10"] = item
    item = clone()
    item["runtime_and_cost"]["cost_note"] = ""
    mutated["A11"] = item
    item = clone()
    item["enduring_rule"] = "no rule"
    mutated["A9b"] = item
    return mutated


def test_the_content_assertions_have_teeth() -> None:
    """A bit-identical regeneration alone must not satisfy the acceptance (plan C6)."""
    spec = frozen_fixture_spec()
    record = build_record(_exemplar_inputs())
    assert content_assertions(record, spec=spec) == ()
    for name, mutated in _mutations(record).items():
        failures = content_assertions(mutated, spec=spec)
        assert failures, f"{name} was not detected"
    # the mutation's own status flips to repair_and_recertify when it is rebuilt
    item = deepcopy(record)
    item["certification"]["designs"][0]["failures"] = 2
    item["certification"]["designs"][0]["passes"] = False
    inputs = _exemplar_inputs()
    broken = decide_per_design(
        {"zero_edge": 2, "broken_link": 1, "cross_sectional": 0, "funding": 0},
        100,
        parameters=C4Parameters.from_search_spec(spec),
    )
    rebuilt = build_record(
        dataclasses.replace(inputs, certification=_with_decision(inputs, broken))
    )
    assert rebuilt["status"] == "repair_and_recertify"
    assert rebuilt["determinism"]["content_assertions_passed"] is True


def _certification_at_scale(
    inputs: GateCInputs, campaigns_per_design: int, failures: Mapping[str, int]
) -> PhaseResult:
    """The exemplar certification phase at a declared fixture scale (the CLI's derivation)."""
    parameters = C4Parameters.from_search_spec(inputs.spec)
    decision = decide_per_design(failures, campaigns_per_design, parameters=parameters)
    certification = inputs.certification
    return PhaseResult(
        phase=certification.phase,
        scale="fixture_scale",
        records=certification.records,
        campaigns_per_design=campaigns_per_design,
        failures_per_design=dict(failures),
        campaigns_reaching_primary_test=certification.campaigns_reaching_primary_test,
        promotions=certification.promotions,
        campaign_events=certification.campaign_events,
        decision=decision,
        margin=None,
        power=None,
        extrapolation=certification.extrapolation,
        workers=1,
    )


def test_the_pooled_row_is_the_sum_of_the_per_design_rows_at_every_scale() -> None:
    """A2 at every scale: the pooled row is the same campaigns, never an invented total.

    The fixture-scale run relaxes the schema's two count constants (a declared substitution), so
    the pooled-vs-sum identity must stay live in the content assertions and in the derived schema
    itself: a drifted pooled block is caught at n = 100 and at n = 1.
    """
    spec = frozen_fixture_spec()
    parameters = C4Parameters.from_search_spec(spec)
    record = build_record(_exemplar_inputs())
    assert content_assertions(record, spec=spec) == ()
    drifted = deepcopy(record)
    drifted["certification"]["pooled"] = pooled_row(0, 401, parameters=parameters)
    violations = content_assertions(drifted, spec=spec)
    assert any("not the sum" in failure for failure in violations), violations

    inputs = _exemplar_inputs()
    zero_failures = dict.fromkeys(inputs.certification.failures_per_design, 0)
    fixture_inputs = dataclasses.replace(
        inputs, certification=_certification_at_scale(inputs, 1, zero_failures)
    )
    fixture_record = build_record(fixture_inputs)
    assert fixture_record["certification"]["pooled"]["campaigns"] == 4
    assert fixture_record["certification"]["pooled"]["failures"] == 0
    assert content_assertions(fixture_record, spec=spec) == ()
    fixture_drift = deepcopy(fixture_record)
    fixture_drift["certification"]["pooled"] = pooled_row(0, 5, parameters=parameters)
    violations = content_assertions(fixture_drift, spec=spec)
    assert any("not the sum" in failure for failure in violations), violations
    # the derived schema keeps the counts pinned to the declared scale, not to anything
    from aiquant.campaigns.cli import _fixture_scale_schema

    derived = _fixture_scale_schema(dict(load_schema(SCHEMA)), 1, design_count=4)
    certification = derived["properties"]["certification"]["properties"]
    assert certification["designs"]["items"]["properties"]["campaigns"] == {
        "const": 1,
        "type": "integer",
    }
    assert certification["pooled"]["properties"]["campaigns"] == {"const": 4, "type": "integer"}
    assert validate(fixture_record, derived) == []
    assert validate(fixture_drift, derived)  # the drifted pooled count violates the derived schema


def _with_decision(inputs: GateCInputs, decision: Any) -> PhaseResult:
    """The certification phase with a failing per-design decision (the on-failure case)."""
    certification = inputs.certification
    return PhaseResult(
        phase=certification.phase,
        scale=certification.scale,
        records=certification.records,
        campaigns_per_design=certification.campaigns_per_design,
        failures_per_design=dict.fromkeys(("zero_edge", "broken_link"), 0),
        campaigns_reaching_primary_test=certification.campaigns_reaching_primary_test,
        promotions=certification.promotions,
        campaign_events=certification.campaign_events,
        decision=decision,
        margin=None,
        power=None,
        extrapolation=certification.extrapolation,
        workers=1,
    )


def test_the_written_record_is_the_schema_validated_artefact(tmp_path: Path) -> None:
    """``write_record`` writes gate_c.json, manifest.json, gate_c.md and evidence/S1..S33."""
    inputs = _exemplar_inputs()
    record = build_record(inputs)
    written = write_record(
        record, inputs, directory=tmp_path, schema=load_schema(SCHEMA), schema_note=None
    )
    names = {path.name for path in written}
    assert {"gate_c.json", "manifest.json", "gate_c.md"} <= names
    assert {f"S{index}.json" for index in range(1, 34)} <= names
    assert len(written) == 3 + 33
    written_record = json.loads((tmp_path / "gate_c.json").read_text(encoding="utf-8"))
    assert written_record == record
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed_manifest_sha256"] == inputs.seed_manifest.sha256()
    assert manifest["open_exceptions"] == [row["id"] for row in inputs.exceptions]
    evidence = json.loads((tmp_path / "evidence" / "S21.json").read_text(encoding="utf-8"))
    assert evidence["power_floor_context"]["ci_lower_bound_min_is_the_test"] is False
    assert (tmp_path / "gate_c.md").read_text(encoding="utf-8").startswith("# Gate C record")


def test_two_builds_of_the_same_inputs_are_byte_identical() -> None:
    """Determinism: the record is a pure function of its inputs (the manifest digest included)."""
    first = build_record(_exemplar_inputs())
    second = build_record(_exemplar_inputs())
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first["determinism"]["bit_identical"] is True
    assert first["determinism"]["manifest_sha256"] == second["determinism"]["manifest_sha256"]
    assert first["determinism"]["regeneration_hash"] == second["determinism"]["regeneration_hash"]


def test_a_default_sign_off_row_is_unsigned() -> None:
    """G13-4: the builder never signs; every row carries the marker with null name and date."""
    rows = default_sign_offs()
    assert [row["role"] for row in rows] == [
        "data_reviewer",
        "implementation_reviewer",
        "statistical_reviewer",
        "final_reviewer",
    ]
    record = build_record(_exemplar_inputs())
    record["sign_offs"][0]["date"] = None
    assert validate_sign_offs(record) == ()
    assert Fraction(Decimal("0.05")) == Fraction(1, 20)
