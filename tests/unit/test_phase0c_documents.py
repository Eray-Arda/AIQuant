"""C0a document completeness: charter, protocol, spec and the Gate C record schema.

The plan's C0 acceptance requires the charter, the protocol and the spec to exist with specific
[G]-cited content, and the Gate C record's layout/schema to be fixed before C6 fills it. These
checks pin the required anchors so a later edit cannot silently drop a provision; the exact [G]
quotations were diffed against the PDF once during C0a (see the report). Quote assertions run on
whitespace-normalized text with markdown block-quote markers removed, so line wrapping is free.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from aiquant.search.spec import DRAFT_STATUS, load_search_spec

REPO = Path(__file__).resolve().parents[2]
CHARTER = REPO / "docs/charter_phase0c.md"
PROTOCOL = REPO / "docs/search_protocol.md"
SPEC = REPO / "specs/search_spec.yaml"
GATE_C_README = REPO / "reports/gate_c/README.md"
GATE_C_SCHEMA = REPO / "reports/gate_c/record_schema.json"


def flat(text: str) -> str:
    """Whitespace-normalized text with markdown block-quote and emphasis markers removed."""
    without_quotes = re.sub(r"(?m)^\s*> ?", "", text)
    without_emphasis = re.sub(r"\*+", "", without_quotes)
    return " ".join(without_emphasis.split())


@pytest.fixture(scope="module")
def charter() -> str:
    return flat(CHARTER.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def protocol() -> str:
    return flat(PROTOCOL.read_text(encoding="utf-8"))


def test_the_charter_carries_the_p2_question_and_product(charter: str) -> None:
    assert "Does the entire search process reject false discoveries?" in charter
    assert "Repeated null campaigns, power curve, leakage tests" in charter
    assert "without exposing it to real discovery performance" in charter


def test_the_charter_carries_the_p34_gate_texts_verbatim(charter: str) -> None:
    assert "Forbidden operators and sealed-path access fail safely" in charter
    assert "Block all real search." in charter
    assert "Fresh-seed campaign bounds, planted-signal recovery" in charter
    assert "Repair or retain a smaller certified budget." in charter


def test_the_charter_carries_the_p3_label_rule_the_p21_prospective_statement_and_roles(
    charter: str,
) -> None:
    assert "proposed project defaults. Freeze them before viewing candidate results." in charter
    assert "prospective paper evaluation remains distinct evidence" in charter
    assert "Insufficient independent evidence must not be converted" in charter
    # the [G p.34] sign-off roles
    for role in (
        "data reviewer",
        "implementation reviewer",
        "statistical reviewer",
        "final reviewer",
    ):
        assert role in charter
    assert "no independent review is claimed" in charter
    # out of scope (plan section 11)
    assert "The LLM proposer and any real discovery search: Phase 1" in charter


def test_the_draft_status_refuses_campaign_use(charter: str, protocol: str) -> None:
    for text in (charter, protocol):
        assert "C0B-MEASURED" in text
        assert "DRAFT" in text
        assert "campaign use" in text.lower()
    assert "require_frozen" in protocol


def test_the_protocol_carries_the_lettered_items_a_to_h(protocol: str) -> None:
    for letter in "abcdefgh":
        assert f"## ({letter}) " in protocol, letter


def test_the_protocol_carries_the_worked_promotion_example_and_the_p28_contract(
    protocol: str,
) -> None:
    assert "Worked promotion example" in protocol
    assert "R_b" in protocol
    assert "I_b" in protocol
    # the [G p.28] process contract
    assert "what is predicted, over what horizon" in protocol
    assert "mechanism coherence" in protocol
    for marker in ("TODO", "FIXME", "TBD"):
        assert marker not in protocol  # no placeholder text crept in
    assert "reopening a family is a new campaign carrying its selection history" in protocol
    assert "shortlist_cap_held" in protocol
    assert "that validation region becomes development data" in protocol
    # the frozen decision function is a stage table
    assert "| 5 | Freeze rule" in protocol
    assert "frozen_for_validation" in protocol


def test_the_protocol_names_the_three_access_control_negative_paths(protocol: str) -> None:
    assert "search queries, report generators and caches" in protocol
    assert "sealed-results store" in protocol


def test_the_spec_is_draft_with_the_two_measured_blocks_unfilled() -> None:
    spec = load_search_spec(SPEC)
    assert spec.value("metadata.status") == DRAFT_STATUS
    text = SPEC.read_text(encoding="utf-8")
    assert "C0B-MEASURED" in text


def test_the_spec_and_the_protocol_agree_on_the_frozen_family(protocol: str) -> None:
    """The Holm family is preregistered in both documents (specs/c0_design.md ambiguity 8)."""
    spec = load_search_spec(SPEC)
    value = spec.value("primary_test.family_definition_0c")
    assert "unique_evaluated_candidates_that_reach_the_primary_test" in value
    assert "recorded_before_correction" in value
    assert (
        "the registered set of the campaign's unique evaluated candidates that reach the primary "
        "test under the frozen procedure" in protocol
    )
    assert "recorded before the correction is applied" in protocol


def test_the_gate_c_schema_requires_the_c6_content() -> None:
    schema = json.loads(GATE_C_SCHEMA.read_text(encoding="utf-8"))
    required = set(schema["required"])
    assert {
        "gates",
        "certification",
        "campaigns_reaching_primary_test",
        "power",
        "accounting_fixtures_verdict",
        "structural_traps_verdict",
        "runtime_and_cost",
        "certified_budget",
        "exceptions",
        "sign_offs",
        "limitations",
        "s_item_evidence",
        "determinism",
        "enduring_rule",
    } <= required
    gates = schema["properties"]["gates"]["properties"]
    assert gates["c1"]["properties"]["decision_if_missing"]["const"] == "Block all real search."
    assert (
        gates["c2"]["properties"]["decision_if_missing"]["const"]
        == "Repair or retain a smaller certified budget."
    )
    assert (
        schema["properties"]["enduring_rule"]["const"]
        == "every reported return must connect to a known data version, a permitted decision, an "
        "actual simulated holding and a recorded selection history"
    )
    assert (
        schema["properties"]["certification"]["properties"]["decided_per_design"]["const"] is True
    )
    assert (
        schema["properties"]["determinism"]["properties"]["content_assertions_passed"]["const"]
        is True
    )


def test_the_gate_c_schema_is_internally_consistent() -> None:
    """Closed objects must require every property (else C6 can drop a field silently)."""
    schema = json.loads(GATE_C_SCHEMA.read_text(encoding="utf-8"))
    assert schema["$schema"].endswith("draft/2020-12/schema")
    assert schema["additionalProperties"] is False
    closed_objects: list[str] = []

    def walk(node: object, path: str) -> None:
        if not isinstance(node, dict):
            return
        properties = node.get("properties")
        if node.get("additionalProperties") is False and isinstance(properties, dict):
            closed_objects.append(path)
            missing = sorted(set(properties) - set(node.get("required", [])))
            assert not missing, f"{path}: properties not required: {missing}"
        if isinstance(properties, dict):
            for name, sub in properties.items():
                walk(sub, f"{path}.{name}")
        items = node.get("items")
        if isinstance(items, dict):
            walk(items, f"{path}[]")
        if isinstance(node.get("additionalProperties"), dict):
            walk(node["additionalProperties"], f"{path}.*")
        for keyword in ("$defs", "definitions"):
            for name, sub in (node.get(keyword) or {}).items():
                walk(sub, f"{path}#{name}")
        for keyword in ("oneOf", "anyOf", "allOf"):
            for index, sub in enumerate(node.get(keyword) or []):
                walk(sub, f"{path}/{keyword}[{index}]")

    walk(schema, "gate_c")
    # every object in the record is closed and fully required: the top level plus each nested one
    assert len(closed_objects) >= 15, closed_objects


def test_the_gate_c_readme_fixes_the_layout() -> None:
    readme = GATE_C_README.read_text(encoding="utf-8")
    for name in ("gate_c.json", "manifest.json", "gate_c.md", "evidence/", "record_schema.json"):
        assert name in readme
    assert "No record exists yet" in readme
