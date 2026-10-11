"""C1 acceptance: every ``tests/fixtures/hand/c1/`` file is reproduced.

One module that walks all six fixture files and re-derives, from **their own stated inputs**, every
value the WP depends on: the canonical-JSON digest rule, the two closed vocabularies, the chain
totals, the null-case distribution, the sealed artefact, the receipt manifest, the taxonomy and the
migration digests. The behavioural suites (``test_c1_state_machine``, ``test_c1_record_groups``,
``test_c1_counts_budget``, ``test_c1_migration``, ``test_c1_seal``) drive the same rows through the
real code; this module pins the pure arithmetic and the manifest guard.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from aiquant.registry.codes import NULL_REASONS, RefusalCode, RegistryReason
from aiquant.registry.sqlite_events import (
    ENTITY_TYPES,
    TRIAL_ALLOWED_EDGES,
    TRIAL_CHAIN_STAGES,
    TRIAL_STATES,
    classify_transition,
    digest_registry,
    digest_rows,
)

C1_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "c1"


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_fixture_directory_is_intact(c1: dict[str, dict[str, Any]]) -> None:
    """``MANIFEST.sha256`` covers exactly the directory's files, excluding itself."""
    entries = [line for line in (C1_DIR / "MANIFEST.sha256").read_text().splitlines() if line]
    listed = {line.split(None, 1)[1].strip() for line in entries}
    present = {path.name for path in C1_DIR.iterdir() if path.is_file()} - {"MANIFEST.sha256"}
    assert listed == present
    for line in entries:
        digest, name = line.split(None, 1)
        data = (C1_DIR / name.strip()).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, name


def test_00_inputs_digest_rule_and_vocabularies(c1: dict[str, dict[str, Any]]) -> None:
    """The micro example, the state vocabulary and both closed vocabularies."""
    doc = c1["00_inputs"]
    micro = doc["digest_rules"]["micro_example"]
    text = _canonical(micro["input_object"])
    assert text == micro["canonical_json"] == '{"a":[2,3],"b":1}'
    assert len(text.encode()) == micro["bytes"] == 17
    assert _sha256(text) == micro["sha256"]
    assert doc["state_vocabulary"]["states"] == list(TRIAL_STATES)
    assert doc["state_vocabulary"]["count"] == 12
    assert doc["initial_transition"]["from_state"] is None
    assert doc["initial_transition"]["to_state"] == "proposed"
    assert set(doc["refusal_codes"]) == {member.value for member in RefusalCode}
    assert len(doc["refusal_codes"]) == 27
    registry_reasons = set(doc["null_reason_codes"]["registry_reasons"])
    assert registry_reasons == {member.value for member in RegistryReason}
    assert set(doc["null_reason_codes"]["guide_list"]) <= NULL_REASONS
    assert registry_reasons | set(doc["null_reason_codes"]["guide_list"]) == NULL_REASONS
    for name, spec in doc["spec_canonical_strings"].items():
        text = _canonical(spec["object"])
        assert text == spec["canonical_json"], name
        assert len(text.encode()) == spec["bytes"], name
        assert _sha256(text) == spec["sha256"], name
    assert doc["tiny_world"]["campaign_id"] == "CAMP-C1EX"
    assert doc["tiny_world"]["partition"]["holdout_id"] == "HOLD-SYN-1"
    assert doc["tiny_world"]["partition"]["validation_id"] is None
    assert doc["tiny_world"]["partition"]["validation_reason_code"] in NULL_REASONS


def test_01_state_machine_totals_and_classes(c1: dict[str, dict[str, Any]]) -> None:
    """12 allowed / 132 refused, the four class counts, and the six mesh edges refused."""
    doc = c1["01_state_machine"]
    assert [row["states"] for row in doc["stages"]] == [list(g) for g in TRIAL_CHAIN_STAGES]
    assert (
        doc["totals"]
        == {"pairs": 144, "allowed": 12, "refused": 132, "derivation": doc["totals"]["derivation"]}
        or doc["totals"]["refused"] == 132
    )
    assert doc["totals"]["pairs"] == len(TRIAL_STATES) ** 2 == 144
    assert doc["totals"]["allowed"] == len(TRIAL_ALLOWED_EDGES) == 12
    assert doc["totals"]["refused"] == 132
    assert sum(row["count"] for row in doc["refusal_classes"]) == 132
    assert {row["class"]: row["count"] for row in doc["refusal_classes"]} == {
        "self_transition": 12,
        "same_group": 12,
        "backward": 59,
        "skips_prerequisite": 49,
    }
    assert doc["terminal_successor_count"] == {
        "states_with_outgoing_edges": 7,
        "terminal_states": 5,
        "total_states": 12,
        "derivation": doc["terminal_successor_count"]["derivation"],
    }
    extras = [
        (row["from_state"], row["to_state"])
        for row in doc["reading"]["literal_alternative_extra_edges"]
    ]
    assert len(extras) == 6
    for pair in extras:
        assert classify_transition(*pair) is not None, pair
    assert doc["reading"]["literal_alternative_derivation"].startswith("mesh edges counted")
    assert doc["state_vocabulary"]["all_positions"] == {"rejected": [4, 6]}


def test_02_record_groups_shape_and_artefact(c1: dict[str, dict[str, Any]]) -> None:
    """Six groups, 10 null cases and the 118-byte illustrative returns artefact."""
    doc = c1["02_record_groups"]
    groups = doc["groups"]
    assert [group["group_index"] for group in groups] == [1, 2, 3, 4, 5, 6]
    assert [group["planned_table"] for group in groups] == [
        "hypothesis",
        "trial_specification",
        "trial_data_timing",
        "search_provenance",
        "trial_results",
        "governance",
    ]
    assert [len(group["null_reasons"]) for group in groups] == [1, 1, 1, 3, 1, 3]
    assert sum(len(group["null_cases"]) for group in groups) == 10
    for group in groups:
        for field in group["required_fields"]:
            assert field in group["worked_row"], (group["group_index"], field)
        for path, code in group["null_reasons"].items():
            assert code in NULL_REASONS, (path, code)
    text = groups[4]["artefact_content_exact"]
    assert len(text.encode()) == 118
    assert _sha256(text) == groups[4]["worked_row"]["daily_gross_returns"]["sha256"]
    torn = doc["result_array_integrity"]["cases"][0]
    assert _sha256(text[:100]) == torn["observed_sha256"]
    assert doc["worked_example"]["attempt_id"] == "ATT-001"
    assert doc["worked_example"]["trial_id"] == "TR-001"
    # The two worked examples share no ids (the fixture's own disjointness claim).
    counts_doc = c1["04_counts_and_budget"]["worked_registry_state"]
    assert {doc["worked_example"]["attempt_id"]}.isdisjoint(
        {attempt["attempt_id"] for attempt in counts_doc["attempts"]}
    )


def test_03_receipt_and_seal_values(c1: dict[str, dict[str, Any]]) -> None:
    """The sealed artefact, the receipt manifest digest and the one-use arithmetic."""
    doc = c1["03_receipt_and_seal"]
    artefact = doc["sealed_artefact"]
    content = artefact["content_exact"]
    assert len(content.encode()) == artefact["bytes"] == 179
    assert _sha256(content) == artefact["sha256"]
    assert len([line for line in content.split("\n") if line]) - 1 == artefact["row_count"] == 8
    raw = dict(doc["receipt_manifest"])
    derived = {
        key: raw.pop(key)
        for key in ("canonical_json", "canonical_bytes", "manifest_sha256", "derivation")
    }
    assert _canonical(raw) == derived["canonical_json"]
    assert len(derived["canonical_json"].encode()) == derived["canonical_bytes"] == 410
    assert _sha256(derived["canonical_json"]) == derived["manifest_sha256"]
    assert raw["artefact_sha256"] == artefact["sha256"]
    assert raw["schema_version"] == 1
    assert len(doc["threat_list"]) == 4
    assert doc["zero_c_scope"]["real_holdout_uses_in_0c"] == 0
    assert doc["receipt_protocol"]["uses_available_per_pair"] == 1
    assert [row["step"] for row in doc["receipt_protocol"]["rows"]] == [1, 2, 3, 4]
    assert [path["path_name"] for path in doc["negative_access_paths"]] == [
        "search_queries",
        "report_generators",
        "caches",
    ]
    assert len({row["store"] for row in doc["per_store_region_tests"]}) == 4
    assert doc["static_guard"]["code_on_violation"] == RefusalCode.SEALED_ROOT_REFERENCE


def test_04_counts_and_budget_arithmetic(c1: dict[str, dict[str, Any]]) -> None:
    """The taxonomy recount, the four counts' subset chain and the ceiling arithmetic."""
    doc = c1["04_counts_and_budget"]
    attempts = doc["worked_registry_state"]["attempts"]
    assert len(attempts) == 7
    evaluated = [
        row for row in attempts if row["canonical_hash"] and "running" in row["state_sequence"]
    ]
    assert len({row["canonical_hash"] for row in evaluated}) == 3
    analyzable = [
        row for row in attempts if row["return_vector"] and "running" in row["state_sequence"]
    ]
    assert len(analyzable) == 3
    assert len([row for row in attempts if "running" in row["state_sequence"]]) == 4
    declared = doc["counts"]
    assert declared["attempts"] == 7
    assert declared["unique_evaluated_specifications"] == 3
    assert declared["statistically_analyzable_trials"] == 3
    assert declared["campaigns"] == 1
    assert declared["evaluation_runs_informational"] == 4
    assert declared["published_separately"] == [
        "attempts",
        "unique_evaluated_specifications",
        "statistically_analyzable_trials",
        "campaigns",
    ]
    assert declared["attempts"] >= declared["unique_evaluated_specifications"]
    assert (
        declared["unique_evaluated_specifications"] >= declared["statistically_analyzable_trials"]
    )
    budget = doc["budget"]
    assert budget["ceiling"] == 1000
    for row in budget["rows"]:
        projected = row["unique_evaluations_used"] + row["requested_unique_evaluations"]
        assert row["projected"] == projected
        expected = "allowed" if projected <= budget["ceiling"] else "refused"
        assert row["verdict"] == expected, row["case"]
        assert (row["code"] is None) == (row["verdict"] == "allowed")
    assert budget["budget_used_after_worked_state"] == 3
    assert len(doc["dedup_rules"]) == 5
    assert doc["canonicalisation"]["one_token_change_assertion"]["differing_char_index"] == 91


def test_05_migration_digests_and_determinism(c1: dict[str, dict[str, Any]]) -> None:
    """The four table digests, the registry digest, the eight mutations and the three runs."""
    doc = c1["05_migration_invariant"]
    assert [row["table"] for row in doc["before"]["tables"]] == [
        "source_snapshot",
        "release",
        "release_input",
        "event",
    ]
    digests = [digest_rows(row["rows"]) for row in doc["before"]["tables"]]
    for computed, table in zip(digests, doc["before"]["tables"], strict=True):
        assert computed == table["sha256"], table["table"]
    assert digest_registry(digests) == doc["before"]["registry_digest"]
    assert doc["after"]["registry_digest"] == doc["before"]["registry_digest"]
    assert [row["sha256"] for row in doc["after"]["tables"]] == digests
    assert doc["before"]["user_version"] == 2
    assert doc["after"]["user_version"] == 3
    assert len(doc["mutations"]) == 8
    for mutation in doc["mutations"]:
        assert mutation["expected"] in ("detected", "refused")
        assert mutation["code"] in set(c1["00_inputs"]["refusal_codes"])
    assert len(doc["invariant_rows"]) == 4
    block = doc["event_payload_determinism"]
    assert block["payload_canonical_json"] == _canonical(block["payload_object"])
    assert len(block["payload_canonical_json"].encode()) == block["payload_bytes"] == 125
    assert _sha256(block["payload_canonical_json"]) == block["payload_sha256"]
    assert _sha256(_canonical(block["row_object"])) == block["row_sha256"]
    runs = block["rows"]
    assert len(runs) == 3
    same = [row for row in runs if row["clock"] == block["injected_clock_utc"]]
    assert len(same) == 2
    assert {row["row_sha256"] for row in same} == {block["row_sha256"]}
    control = [row for row in runs if row["clock"] != block["injected_clock_utc"]]
    assert len(control) == 1
    assert control[0]["row_sha256"] != block["row_sha256"]
    assert doc["after"]["entity_types_added"] == [
        "attempt",
        "trial",
        "hypothesis",
        "campaign",
        "holdout_access",
    ]
    assert set(doc["after"]["entity_types_added"]) <= ENTITY_TYPES
    assert doc["after"]["migration_log_rows"] == 1
