#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT self-check of the C1 hand fixtures (tests/fixtures/hand/c1/).

stdlib + PyYAML only; imports no project code. It carries its own canonical-JSON serializer (and
cross-checks it against json.dumps for every value it emits), its own sha256 calls, its own parse of the
[G p.26] transition chain, its own recount of the [G p.26] count taxonomy, its own rebuild of the
receipt manifest, and its own application of the migration mutations.

The [G p.26] strings the fixtures transcribe are carried here as constants, transcribed independently
from the PDF, and compared byte-for-byte with the fixture copies -- so a transcription drift fails.

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list = []
CHECKS = 0
SECTION = ""
FILE_CHECKS: dict = {}

# ----------------------------------------------------------------------------------------------------------------------
# [G p.26] constants, transcribed from the PDF page (printed footer "26 / 39") independently of the fixtures.
# ----------------------------------------------------------------------------------------------------------------------
G_CHAIN = ("Use proposed -> invalid/duplicate/queued -> running -> failed/completed -> screened/rejected -> "
           "frozen_for_validation -> rejected/frozen_for_holdout -> final_decision.")
G_CHAIN_BODY = G_CHAIN[len("Use "):-1]
G_GROUPS = [g.split("/") for g in G_CHAIN_BODY.split(" -> ")]
G_RECORD_GROUPS = [
    ("Identity and rationale",
     "Attempt/trial/hypothesis/campaign IDs, parent IDs, family, mechanism, expected sign, falsification condition"),
    ("Specification",
     "Original proposal, canonical DSL, parameters, portfolio rule, code commit, compiler version"),
    ("Data and timing",
     "Snapshot IDs, universe version, feature availability policy, discovery/validation/holdout IDs"),
    ("Search provenance",
     "Model/version, prompt hash, response, seed, feedback exposed, retrieval snapshot, elapsed time and cost"),
    ("Results",
     "Full daily gross/net returns, costs, funding, turnover, exposures, diagnostics, gate values and rejection reasons"),
    ("Governance",
     "Status transitions, approvals by role, exceptions, error logs, holdout-access receipt, final decision"),
]
# The adopted reading of the chain: the successor set of each state (dead ends have none).
SUCCESSORS = {
    "proposed": {"invalid", "duplicate", "queued"},
    "queued": {"running"},
    "running": {"failed", "completed"},
    "completed": {"screened", "rejected"},
    "screened": {"frozen_for_validation"},
    "frozen_for_validation": {"rejected", "frozen_for_holdout"},
    "frozen_for_holdout": {"final_decision"},
    "invalid": set(), "duplicate": set(), "failed": set(), "rejected": set(), "final_decision": set(),
}
TERMINALS = {"invalid", "duplicate", "failed", "rejected", "final_decision"}
REASON_CODES = ["pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"]


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    FILE_CHECKS[SECTION] = FILE_CHECKS.get(SECTION, 0) + 1
    if not cond:
        FAILURES.append(f"{SECTION}: {msg}")


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canon(value):
    """This oracle's own canonical JSON (sorted keys, no whitespace, no NaN)."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        out = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
        return '"' + out + '"'
    if isinstance(value, list):
        return "[" + ",".join(canon(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join('"%s":%s' % (k, canon(value[k])) for k in sorted(value)) + "}"
    raise TypeError(f"cannot canonicalize {type(value)!r}")


def canon_and_crosscheck(value):
    """Own serializer, cross-checked against json.dumps (two implementations must agree)."""
    mine = canon(value)
    theirs = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    check(mine == theirs, f"serializer disagreement for {value!r}: {mine!r} vs {theirs!r}")
    return mine


def no_floats(value, path="<root>"):
    if isinstance(value, float):
        check(False, f"YAML float at {path}: {value!r}")
    elif isinstance(value, dict):
        for k, v in value.items():
            no_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            no_floats(v, f"{path}[{i}]")


def derivation_keys(doc):
    found = []

    def walk(v):
        if isinstance(v, dict):
            for k, sub in v.items():
                if k == "derivation" or k.endswith("_derivation"):
                    found.append(k)
                walk(sub)
        elif isinstance(v, list):
            for sub in v:
                walk(sub)

    walk(doc)
    return found


def hex64_strings(doc):
    found = []

    def walk(v):
        if isinstance(v, str):
            if len(v) == 64 and all(c in "0123456789abcdef" for c in v):
                found.append(v)
        elif isinstance(v, dict):
            for sub in v.values():
                walk(sub)
        elif isinstance(v, list):
            for sub in v:
                walk(sub)

    walk(doc)
    return found


def null_paths(value, prefix=""):
    """Every dotted path of this oracle's own null walk (list indices as [i])."""
    out = []
    if value is None:
        out.append(prefix)
    elif isinstance(value, dict):
        for k, v in value.items():
            out.extend(null_paths(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.extend(null_paths(v, f"{prefix}[{i}]"))
    return out


# ----------------------------------------------------------------------------------------------------------------------
# 00_inputs.yaml
# ----------------------------------------------------------------------------------------------------------------------
def verify_inputs():
    doc = load("00_inputs.yaml")
    no_floats(doc, "00_inputs")
    micro = doc["digest_rules"]["micro_example"]
    built = {"b": 1, "a": [2, 3]}
    text = canon_and_crosscheck(built)
    check(text == micro["canonical_json"], "micro_example canonical_json != own serialization")
    check(len(text.encode("utf-8")) == micro["bytes"] == 17, "micro_example bytes != 17")
    check(sha(text) == micro["sha256"], "micro_example sha256 mismatch")
    check(micro["sha256"] == "2aae3bfa906be39530e7d7a4aa90a7e6d4f29c33e3ac80e1c3b05598c5953c04", "micro example digest drift")

    sv = doc["state_vocabulary"]
    check(sv["chain_verbatim"] == G_CHAIN_BODY, "chain_verbatim != the [G p.26] sentence carried by this oracle")
    check(sv["states"] == ["proposed", "invalid", "duplicate", "queued", "running", "failed", "completed",
                           "screened", "rejected", "frozen_for_validation", "frozen_for_holdout", "final_decision"],
          "state vocabulary drift")
    check(len(sv["states"]) == sv["count"] == len(set(sv["states"])) == 12, "state count != 12 distinct")
    parsed = []
    for group in G_GROUPS:
        for state in group:
            if state not in parsed:
                parsed.append(state)
    check(parsed == sv["states"], "own parse of the chain != the fixture state list")
    check(sv["initial_state"] == "proposed", "initial state != proposed")

    codes = doc["refusal_codes"]
    for code, text_ in codes.items():
        check(isinstance(text_, str) and text_.strip() != "", f"refusal code {code} has no meaning string")
    check(doc["null_reason_codes"]["guide_list"] == REASON_CODES, "[G p.7] reason list drift")
    for k in ("no_predecessor", "no_llm_in_0c", "final_decision_phase1_only", "real_holdout_not_used_in_0c",
              "no_validation_region_in_0c_campaign", "not_reached", "not_computed_in_c1",
              "no_tunable_parameters", "compilation_failed"):
        check(k in doc["null_reason_codes"]["registry_reasons"], f"registry reason {k} missing")

    specs = doc["spec_canonical_strings"]
    for name, spec in specs.items():
        text_ = canon_and_crosscheck(spec["object"])
        check(text_ == spec["canonical_json"], f"{name}: own serialization != canonical_json")
        check(len(text_.encode("utf-8")) == spec["bytes"], f"{name}: byte length mismatch")
        check(sha(text_) == spec["sha256"], f"{name}: sha256 mismatch")
    check(specs["S1"]["sha256"] == "837417f9c27f3fadab965b1427b23b047ecb68c95c5e58efe27c3c330b488e5d", "S1 digest drift")
    check(specs["S2"]["sha256"] == "8b5ea3dd04e2635bce2899e8ad8da9ce1beb757e3ec8428fdf755ce0d670f9b8", "S2 digest drift")
    check(specs["S3"]["sha256"] == "2af75a886672d347c0201afb296dd28a2e3f68f9ff919a889332682454118b06", "S3 digest drift")
    a, b = specs["S1"]["canonical_json"], specs["S2"]["canonical_json"]
    diffs = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    check(len(a) == len(b) == 148, "S1/S2 canonical strings are not both 148 bytes")
    check(diffs == [91], f"S1 vs S2 differ at {diffs}, expected exactly index 91")
    check(a != b and specs["S1"]["sha256"] != specs["S2"]["sha256"], "one-token change did not change the digest")
    check(doc["initial_transition"]["from_state"] is None and doc["initial_transition"]["to_state"] == "proposed",
          "initial transition drift")
    check(len(specs) == 3, "expected three pinned specification strings")
    check(len(doc["digest_rules"]) >= 3, "digest rules incomplete")


# ----------------------------------------------------------------------------------------------------------------------
# 01_state_machine.yaml
# ----------------------------------------------------------------------------------------------------------------------
def positions(groups):
    pos = {}
    for i, group in enumerate(groups):
        for state in group:
            pos.setdefault(state, []).append(i)
    return pos


def verify_state_machine():
    doc = load("01_state_machine.yaml")
    no_floats(doc, "01_state_machine")
    check(doc["chain_verbatim"] == G_CHAIN_BODY, "chain_verbatim != the [G p.26] sentence")
    fixture_groups = [row["states"] for row in doc["stages"]]
    check([row["index"] for row in doc["stages"]] == list(range(len(G_GROUPS))), "stage indices are not 0..7")
    check(fixture_groups == G_GROUPS, "stage groups != this oracle's parse of the chain")
    check(len(G_GROUPS) == 8, "chain does not parse into 8 groups")

    sv = doc["state_vocabulary"]
    states = sv["states"]
    first_appearance = []
    for group in G_GROUPS:
        for state in group:
            if state not in first_appearance:
                first_appearance.append(state)
    check(states == first_appearance, "state order != first-appearance order in the chain")
    pos = positions(G_GROUPS)
    first = {s: min(v) for s, v in pos.items()}
    check(sv["first_position"] == first, "first_position mapping mismatch")
    check(sv["all_positions"] == {"rejected": pos["rejected"]} == {"rejected": [4, 6]}, "rejected position set mismatch")
    check(sv["count"] == 12, "state count != 12")

    # allowed edges: this oracle's own SUCCESSORS table vs the fixture's allowed_edges and matrix.
    expected_allowed = {(a, b) for a, targets in SUCCESSORS.items() for b in targets}
    fixture_allowed = [(row["from_state"], row["to_state"]) for row in doc["allowed_edges"]]
    check(len(fixture_allowed) == len(set(fixture_allowed)), "allowed_edges has duplicates")
    check(set(fixture_allowed) == expected_allowed, "allowed_edges != the successor table of this oracle")
    check(doc["allowed_edges_count"] == len(expected_allowed) == 12, "allowed edge count != 12")
    for row in doc["allowed_edges"]:
        check("basis" in row and row["basis"], f"allowed edge {row} has no basis")

    matrix = doc["transition_matrix"]
    check(len(matrix) == 144, f"matrix has {len(matrix)} rows, expected 144")
    seen = set()
    allowed_rows = 0
    class_counts = {}
    for row in matrix:
        a, b = row["from_state"], row["to_state"]
        check((a, b) not in seen, f"duplicate matrix row {(a, b)}")
        seen.add((a, b))
        allowed = b in SUCCESSORS.get(a, set())
        check(row["verdict"] == ("allowed" if allowed else "refused"), f"verdict wrong for {(a, b)}")
        if allowed:
            allowed_rows += 1
            check(row["class"] is None, f"allowed row {(a, b)} carries a class")
            continue
        if a == b:
            cls = "self_transition"
        elif any(ga == gb for ga in pos[a] for gb in pos[b]):
            cls = "same_group"
        elif first[b] < first[a]:
            cls = "backward"
        else:
            cls = "skips_prerequisite"
        check(row["class"] == cls, f"class for {(a, b)} is {row['class']}, expected {cls}")
        class_counts[cls] = class_counts.get(cls, 0) + 1
    check(len(seen) == 144, "matrix does not cover all 144 ordered pairs")
    check(allowed_rows == 12, f"matrix allows {allowed_rows} rows, expected 12")
    by_class = {row["class"]: row for row in doc["refusal_classes"]}
    for cls, count in class_counts.items():
        check(by_class[cls]["count"] == count, f"refusal class {cls}: fixture {by_class[cls]['count']} != {count}")
    check(sum(by_class[c]["count"] for c in by_class) == 132, "refusal class counts do not sum to 132")
    totals = doc["totals"]
    check(totals["pairs"] == 144 and totals["allowed"] == 12 and totals["refused"] == 132,
          "totals block mismatch")
    check(totals["pairs"] == totals["allowed"] + totals["refused"] == 144, "totals do not add up")
    check(totals["derivation"].strip() != "", "totals carry no derivation")
    for cls, row in by_class.items():
        check("rule" in row and row["rule"], f"refusal class {cls} has no rule")
    check(set(doc["terminal_states"]) == TERMINALS, "terminal states != the dead ends of the reading")
    mesh = {(a, b) for i in range(len(G_GROUPS) - 1) for a in G_GROUPS[i] for b in G_GROUPS[i + 1]}
    extra = mesh - expected_allowed
    check(len(mesh) == 18 and len(extra) == 6, f"mesh reading has {len(mesh)} edges, {len(extra)} extra")
    listed = {(row["from_state"], row["to_state"]) for row in doc["reading"]["literal_alternative_extra_edges"]}
    check(listed == extra, "literal_alternative_extra_edges != the mesh minus the adopted reading")
    for row in doc["reading"]["literal_alternative_extra_edges"]:
        check(not (row["from_state"], row["to_state"]) in expected_allowed,
              f"mesh extra edge {row} is actually adopted")

    codes = set(load("00_inputs.yaml")["refusal_codes"])
    for probe in doc["unknown_state_probes"]:
        check(probe["code"] in codes, f"unknown-state probe code {probe['code']} undeclared")
        bad_from = probe["from_state"] not in states and probe["from_state"] is not None
        bad_to = probe["to_state"] not in states
        if probe["code"] == "STATE_UNKNOWN":
            check(bad_from or bad_to, f"probe {probe} declares STATE_UNKNOWN but both states are known")
        else:
            check(probe["code"] == "TRANSITION_INITIAL_INVALID" and probe["from_state"] is None
                  and probe["to_state"] != "proposed", f"probe {probe} is not a valid initial-transition refusal")
    for row in doc["retry_rules"]["rows"]:
        if row["code"] is not None:
            check(row["code"] in codes, f"retry code {row['code']} undeclared")
    for row in doc["append_only_rows"]:
        check(row["code"] in codes, f"append-only code {row['code']} undeclared")
    check(len(doc["retry_rules"]["rows"]) == 8, "expected 8 retry rows")
    check(doc["retry_rules"]["guide_verbatim"].startswith("Do not overwrite a failed run"),
          "retry guide_verbatim transcribed wrong")
    check(len(doc["acceptance_refs"]) == 3, "expected three acceptance references")


# ----------------------------------------------------------------------------------------------------------------------
# 02_record_groups.yaml
# ----------------------------------------------------------------------------------------------------------------------
def verify_record_groups():
    doc = load("02_record_groups.yaml")
    no_floats(doc, "02_record_groups")
    groups = doc["groups"]
    check(len(groups) == 6, f"{len(groups)} record groups, expected 6")
    reasons = load("00_inputs.yaml")["null_reason_codes"]
    vocabulary = set(reasons["guide_list"]) | set(reasons["registry_reasons"])
    for i, group in enumerate(groups, start=1):
        name, cell = G_RECORD_GROUPS[i - 1]
        check(group["group_index"] == i, f"group {i} index mismatch")
        check(group["guide_group_name"] == name, f"group {i} name {group['guide_group_name']!r} != {name!r}")
        check(group["guide_verbatim"] == cell, f"group {i} guide_verbatim != the [G p.26] cell")
        row = group["worked_row"]
        for field in group["required_fields"]:
            check(field in row, f"group {i} worked row misses required field {field}")
        nulls = sorted(null_paths(row))
        declared = sorted(group["null_reasons"])
        check(nulls == declared, f"group {i}: null paths {nulls} != declared {declared}")
        for path in declared:
            code = group["null_reasons"][path]
            check(code in vocabulary, f"group {i}: reason code {code} not in the vocabulary")
        cases = group["null_cases"]
        check(len(cases) >= 1, f"group {i} has no null case")
        for case in cases:
            check(case["value"] is None, f"group {i}: null case {case['field']} is not null")
            check(case["field"] in declared, f"group {i}: null case {case['field']} not in null_reasons")
            check(group["null_reasons"][case["field"]] == case["reason_code"],
                  f"group {i}: null case reason disagrees with null_reasons")
        check(group["null_cases"][0]["derivation"].strip() != "", f"group {i} null case has no derivation")
    case_counts = [len(g["null_cases"]) for g in groups]
    check(case_counts == [1, 1, 1, 3, 1, 3], f"null-case distribution {case_counts} != [1, 1, 1, 3, 1, 3]")
    check(sum(case_counts) == 10, "expected 10 null cases in total")
    declared = [len(g["null_reasons"]) for g in groups]
    check(declared == case_counts, "null reasons and null cases disagree per group")
    # group 5: the returns artefact, the mean and the gate row
    g5 = groups[4]["worked_row"]
    text = groups[4]["artefact_content_exact"]
    check(len(text.encode("utf-8")) == 118, "returns artefact not 118 bytes")
    check(sha(text) == g5["daily_gross_returns"]["sha256"],
          "returns artefact sha256 != the recomputed digest")
    check(g5["daily_gross_returns"]["sha256"] == g5["daily_net_returns"]["sha256"],
          "the two column pointers disagree on the artefact digest")
    lines = [ln for ln in text.split("\n") if ln]
    check(len(lines) - 1 == g5["daily_net_returns"]["row_count"] == 3, "returns artefact row count != 3")
    net = [F(ln.split(",")[2]) for ln in lines[1:]]
    gross = [F(ln.split(",")[1]) for ln in lines[1:]]
    check(sum(net) / 3 == F("799/3000000"), "net mean fraction is not 799/3000000")
    check(sum(gross) / 3 == F("1099/3000000"), "gross mean fraction is not 1099/3000000")
    diag = g5["diagnostics"]["net_mean_per_day"]
    check(F(diag["fraction"]) == sum(net) / 3, "diagnostics fraction != recomputed mean")
    check(diag["decimal"] == "0.000266333333333333" and diag["decimal_is_exact"] is False,
          "net mean display rounding drift")
    check(g5["costs"]["taker_bp_per_side"] == 5 + 2 + 3 == 10, "taker cost != 5 + 2 + 3")
    check(F(g5["exposures"]["instrument_max"]["fraction"]) == F(1, 10), "instrument cap != 1/10")
    check(F(g5["exposures"]["gross_max"]["fraction"]) == F(1), "gross cap != 1")
    check(F(g5["turnover"]["per_day"]["fraction"]) == F(3, 10), "turnover != 3/10")
    check(F(g5["funding"]["contribution_per_day"]["fraction"]) == F(0), "funding zero is not an exact 0")
    gates = g5["gate_values"]
    check([g["gate"] for g in gates] == ["feasibility", "cost", "neighborhood", "primary_test"],
          "gate order drift")
    check(gates[2]["verdict"] == "reject" and gates[3]["verdict"] is None,
          "gate verdicts drift (expected reject at the neighborhood screen, null at the primary test)")
    check(g5["rejection_reasons"][0]["code"] == "neighborhood_median_retains_less_than_half",
          "rejection reason code drift")
    # group 4: the response digest
    g4 = groups[3]["worked_row"]
    check(sha(g4["response"]) == g4["response_digest"], "response digest != recomputed sha256 of the response")
    check(len(g4["response"]) == 314, "response length != 314 characters")
    check(g4["elapsed_time_seconds"] == 42, "elapsed time != 42")
    # group 6: the transitions are allowed pairs; the empty lists are declared values
    g6 = groups[5]["worked_row"]
    prev = None
    for tr in g6["status_transitions"]:
        check(tr["from_state"] == prev or (prev is None and tr["from_state"] is None),
              f"governance transitions are not a chain at {tr}")
        if tr["from_state"] is None:
            check(tr["to_state"] == "proposed", "first governance transition is not null -> proposed")
        else:
            check(tr["to_state"] in SUCCESSORS[tr["from_state"]], f"governance transition {tr} not allowed")
        prev = tr["to_state"]
    check(len(g6["status_transitions"]) == 5, "expected 5 governance transitions")
    check(g6["exceptions"] == [] and g6["error_logs"] == [], "exceptions/error_logs must be declared empty lists")
    # result arrays: a torn or mismatched array is detected, never silently skipped
    integrity = doc["result_array_integrity"]
    pointer = g5["daily_net_returns"]
    for case in integrity["cases"]:
        check(case["code"] == "RESULTS_UNREADABLE" and case["trial_marker"] == "results_unreadable",
              f"array case {case['case']} is not a results_unreadable refusal")
        check(case["pointer"] == pointer["path"], f"array case {case['case']} points elsewhere")
        mismatch = (case["observed_sha256"] != case["recorded_sha256"]
                    or case["observed_bytes"] != 118
                    or case["recorded_row_count"] != pointer["row_count"])
        check(mismatch, f"array case {case['case']} is not actually a mismatch")
    torn = integrity["cases"][0]
    check(torn["observed_sha256"] == sha(text[:100]), "torn-array digest != the first 100 bytes of the artefact")
    check(torn["observed_sha256"] != sha(text), "the torn array must differ from the whole artefact")
    check(len(integrity["cases"]) == 3, "expected three result-array integrity cases")
    # the worked ids are disjoint from the counts example
    counts = load("04_counts_and_budget.yaml")
    ids_here = {groups[0]["worked_row"]["attempt_id"], groups[0]["worked_row"]["trial_id"]}
    ids_there = {a["attempt_id"] for a in counts["worked_registry_state"]["attempts"]}
    check(ids_here.isdisjoint(ids_there), "the two worked examples share attempt ids")


# ----------------------------------------------------------------------------------------------------------------------
# 03_receipt_and_seal.yaml
# ----------------------------------------------------------------------------------------------------------------------
def verify_receipt_and_seal():
    doc = load("03_receipt_and_seal.yaml")
    no_floats(doc, "03_receipt_and_seal")
    art = doc["sealed_artefact"]
    content = art["content_exact"]
    check(len(content.encode("utf-8")) == art["bytes"] == 179, "sealed artefact is not 179 bytes")
    check(sha(content) == art["sha256"], "sealed artefact sha256 mismatch")
    check(art["sha256"] == "662f1b5d3e32aa44b5ab26d9586eec88060e320c66fbd8aabb41e08b1e673b06", "artefact digest drift")
    data_lines = [ln for ln in content.split("\n") if ln][1:]
    check(len(data_lines) == art["row_count"] == 8, "sealed artefact row count != 8")
    for ln in data_lines:
        check(ln[:10] >= "2025-04-01", f"sealed row {ln} is before the holdout window")

    man = dict(doc["receipt_manifest"])
    derived = {k: man.pop(k) for k in ("canonical_json", "canonical_bytes", "manifest_sha256", "derivation")}
    text = canon_and_crosscheck(man)
    check(text == derived["canonical_json"], "receipt canonical JSON != own serialization of the manifest")
    check(len(text.encode("utf-8")) == derived["canonical_bytes"] == 410, "receipt canonical bytes != 410")
    check(sha(text) == derived["manifest_sha256"], "receipt manifest sha256 mismatch")
    check(derived["manifest_sha256"] == "e35908c34ec5248b2082a130623f409b5b0d011ebcc725d3ad7885b5665d5b20",
          "receipt manifest digest drift")
    check(man["artefact_sha256"] == art["sha256"], "receipt points at an artefact hash that is not the artefact")
    check(man["artefact_bytes"] == art["bytes"], "receipt artefact_bytes != artefact bytes")

    proto = doc["receipt_protocol"]
    uses = proto["uses_available_per_pair"]
    check(uses == 1, "uses per (holdout, freeze) pair != 1")
    check(uses - 1 == 0, "remaining uses after one access != 0")
    events = 0
    for row in proto["rows"]:
        if row.get("receipt_written"):
            events += 1
            check(row.get("holdout_access_events", events) == events,
                  f"step {row['step']}: holdout_access event count mismatch")
            check(row["expected"] == "allowed", f"step {row['step']}: a receipt was written for a refusal")
            check(row.get("uses_used_after") == 1 and row.get("uses_remaining_after") == 0,
                  f"step {row['step']}: use counters wrong")
        else:
            check(row["expected"] == "refused", f"step {row['step']}: no receipt but the access was allowed")
            check(row.get("read_returned") is False, f"step {row['step']}: a refused access returned a read")
            check(row.get("holdout_access_events", events) == events,
                  f"step {row['step']}: a refusal changed the event count")
    check(events == 2, f"{events} receipts written, expected 2")
    check(proto["counters"] == {"receipt_count_after_step_1": 1, "receipt_count_after_step_2": 1,
                                "receipt_count_after_step_3": 2,
                                "derivation": proto["counters"]["derivation"]}, "receipt counters drift")
    codes = set(load("00_inputs.yaml")["refusal_codes"])
    for row in proto["rows"]:
        if row["code"] is not None:
            check(row["code"] in codes, f"receipt row code {row['code']} undeclared")
    paths = doc["negative_access_paths"]
    check([p["path_name"] for p in paths] == ["search_queries", "report_generators", "caches"],
          "the three [G p.21] negative paths are not present exactly once each")
    for p in paths:
        check(p["expected"] == "refused" and p["code"] in codes and p.get("receipt_written") is False,
              f"negative path {p['path_name']} is not a clean refusal")
    stores = doc["per_store_region_tests"]
    check(len(stores) == 4 and len({s["store"] for s in stores}) == 4, "expected 4 distinct per-store tests")
    for s in stores:
        check(s["requested_date"] >= "2025-04-01" and s["expected"] == "refused" and s["code"] == "REGION_OUT_OF_SCOPE",
              f"per-store row {s['store']} is not a refusal of a holdout date")
    roles = {(r["role"], r["request"]): r for r in doc["role_visibility"]}
    check(roles[("proposer", "holdout_access_status")]["expected"] == "allowed", "proposer status must be allowed")
    check(roles[("proposer", "holdout_performance")]["code"] == "PROPOSER_HOLDOUT_PERFORMANCE_REFUSED",
          "proposer performance must be refused")
    check(doc["static_guard"]["code_on_violation"] in codes, "static guard code undeclared")
    check(doc["zero_c_scope"]["real_holdout_uses_in_0c"] == 0, "0C real holdout uses != 0")
    check(len(doc["threat_list"]) == 4, "threat list must carry the four [G p.26] threats")


# ----------------------------------------------------------------------------------------------------------------------
# 04_counts_and_budget.yaml
# ----------------------------------------------------------------------------------------------------------------------
def verify_counts_and_budget():
    doc = load("04_counts_and_budget.yaml")
    no_floats(doc, "04_counts_and_budget")
    inputs = load("00_inputs.yaml")["spec_canonical_strings"]
    for spec in doc["canonicalisation"]["specs"]:
        name = spec["spec"]
        check(spec["canonical_json"] == inputs[name]["canonical_json"], f"{name}: string differs from 00_inputs")
        check(spec["sha256"] == inputs[name]["sha256"] == sha(spec["canonical_json"]),
              f"{name}: sha256 differs from the digest recomputed here")
        check(len(spec["canonical_json"].encode("utf-8")) == spec["bytes"], f"{name}: byte length mismatch")
    assertion = doc["canonicalisation"]["one_token_change_assertion"]
    a, b = inputs["S1"]["canonical_json"], inputs["S2"]["canonical_json"]
    check(assertion["differing_char_index"] == 91, "differing char index != 91")
    check(sum(1 for i in range(len(a)) if a[i] != b[i]) == assertion["differing_char_count"] == 1,
          "the one-token change is not exactly one character")
    check(assertion["digest_changed"] is True, "one-token change must change the digest")
    prefix = 0
    ha, hb = inputs["S1"]["sha256"], inputs["S2"]["sha256"]
    while prefix < 64 and ha[prefix] == hb[prefix]:
        prefix += 1
    check(prefix == assertion["digest_common_prefix_chars"] == 1, f"digest common prefix {prefix} != 1")

    ways = doc["worked_registry_state"]
    attempts = ways["attempts"]
    check(len(attempts) == 7, f"{len(attempts)} attempts, expected 7")
    codes = set(load("00_inputs.yaml")["refusal_codes"])
    for row in attempts:
        if row["canonical_hash"] is not None:
            check(row["canonical_hash"] in {s["sha256"] for s in doc["canonicalisation"]["specs"]},
                  f"{row['attempt_id']}: hash is not one of the pinned specification digests")
        else:
            check(row.get("canonical_hash_reason_code") in set(load("00_inputs.yaml")["null_reason_codes"]["registry_reasons"]),
                  f"{row['attempt_id']}: null hash without a declared reason")
        prev = None
        for state in row["state_sequence"]:
            check(state in SUCCESSORS, f"{row['attempt_id']}: unknown state {state}")
            if prev is not None:
                check(state in SUCCESSORS.get(prev, set()), f"{row['attempt_id']}: illegal step {prev} -> {state}")
            elif state != "proposed":
                check(state == "duplicate" or state == "invalid",
                      f"{row['attempt_id']}: a first event must come from null -> proposed")
            prev = state
        if row.get("retry_of"):
            predecessor = next(x for x in attempts if x["attempt_id"] == row["retry_of"])
            check(predecessor["outcome"] == "failed", "retry predecessor is not failed")
            check(row["inputs_changed"] is (row["canonical_hash"] != predecessor["canonical_hash"]),
                  "retry inputs_changed declaration contradicts the hashes")
    # recounts, independent of the counts block
    n_attempts = len(attempts)
    evaluated = [a for a in attempts if a["canonical_hash"] and "running" in a["state_sequence"]]
    n_unique = len({a["canonical_hash"] for a in evaluated})
    n_analyzable = len([a for a in attempts if a["return_vector"] is True and "running" in a["state_sequence"]])
    n_runs = len([a for a in attempts if "running" in a["state_sequence"]])
    counts = doc["counts"]
    check(counts["attempts"] == n_attempts == 7, f"attempts: fixture {counts['attempts']} != recount {n_attempts}")
    check(counts["unique_evaluated_specifications"] == n_unique == 3,
          f"unique evaluations: fixture {counts['unique_evaluated_specifications']} != recount {n_unique}")
    check(counts["statistically_analyzable_trials"] == n_analyzable == 3,
          f"analyzable: fixture {counts['statistically_analyzable_trials']} != recount {n_analyzable}")
    check(counts["campaigns"] == 1, "campaign count != 1")
    check(counts["evaluation_runs_informational"] == n_runs == 4, "run count != recount")
    check(counts["published_separately"] == ["attempts", "unique_evaluated_specifications",
                                             "statistically_analyzable_trials", "campaigns"],
          "the published count list != the [G p.26]/plan taxonomy")
    check(counts["inequality_check"]["attempts_gte_unique_evaluations"] is (n_attempts >= n_unique),
          "inequality 1 wrong")
    check(counts["inequality_check"]["unique_evaluations_gte_analyzable"] is (n_unique >= n_analyzable),
          "inequality 2 wrong")
    # dedup rules
    dups = [a for a in attempts if a["outcome"] == "duplicate"]
    check(len(dups) == 2 and all(d["evaluation_reused"] for d in dups), "duplicate rows must reuse the cache")
    check(all(d["return_vector"] is False for d in dups), "a duplicate must not own a return vector")
    retries = [a for a in attempts if a.get("retry_of")]
    check(len(retries) == 1 and retries[0]["evaluation_reused"] is False,
          "the retry must re-run (its predecessor left no cached result)")
    for row in doc["dedup_rules"]:
        check("derivation" in row and row["derivation"].strip() != "", f"dedup row {row['case']} has no derivation")
    check(len(doc["dedup_rules"]) == 5, "expected 5 dedup rule rows")
    # budget
    budget = doc["budget"]
    ceiling = budget["ceiling"]
    check(ceiling == 1000, "budget ceiling != 1000")
    for row in budget["rows"]:
        projected = row["unique_evaluations_used"] + row["requested_unique_evaluations"]
        check(row["projected"] == projected, f"budget row {row['case']}: projected != used + requested")
        check(row["verdict"] == ("allowed" if projected <= ceiling else "refused"),
              f"budget row {row['case']}: verdict != the ceiling rule")
        if row["verdict"] == "refused":
            check(row["code"] == "BUDGET_CEILING_EXCEEDED" and row["code"] in codes,
                  f"budget row {row['case']}: wrong refusal code")
        else:
            check(row["code"] is None, f"budget row {row['case']}: allowed row carries a code")
    check(budget["budget_used_after_worked_state"] == n_unique, "budget used != the unique evaluation count")
    check(1000 - n_unique == 997, "remaining budget != 997")


# ----------------------------------------------------------------------------------------------------------------------
# 05_migration_invariant.yaml
# ----------------------------------------------------------------------------------------------------------------------
def table_digest(rows):
    return sha("\n".join(rows) + "\n")


def verify_migration():
    doc = load("05_migration_invariant.yaml")
    no_floats(doc, "05_migration_invariant")
    before = doc["before"]
    check(before["user_version"] == 2 and doc["after"]["user_version"] == 3, "version pair != 2 -> 3")
    digests = {}
    for table in before["tables"]:
        rows = table["rows"]
        check(len(rows) == table["row_count"], f"{table['table']}: row_count != number of rows")
        check(len("\n".join(rows).encode("utf-8")) + 1 == table["bytes"], f"{table['table']}: byte count wrong")
        computed = table_digest(rows)
        check(computed == table["sha256"], f"{table['table']}: digest mismatch")
        digests[table["table"]] = computed
        for row in rows:
            check(canon(json.loads(row)) == row, f"{table['table']}: a row is not canonical JSON")
    order = ["source_snapshot", "release", "release_input", "event"]
    check([t["table"] for t in before["tables"]] == order, "table order != the stated order")
    registry = sha("\n".join(digests[t] for t in order) + "\n")
    check(registry == before["registry_digest"], "registry digest mismatch")
    check(before["registry_digest"] == "c96b20e567485368ebb483241b71f2d940ce5c12f3d1691c361aadd8df01d90c",
          "registry digest drift")
    after = {t["table"]: t for t in doc["after"]["tables"]}
    for t in order:
        check(after[t]["sha256"] == digests[t], f"after.{t} digest != before digest (byte-identity violated)")
        check(after[t]["row_count"] == next(x for x in before["tables"] if x["table"] == t)["row_count"],
              f"after.{t} row count changed")
    check(doc["after"]["registry_digest"] == registry, "after registry digest != before")
    allowed_count = load("01_state_machine.yaml")["allowed_edges_count"]
    seeded = next(o for o in doc["after"]["new_objects"] if o["object"] == "table:trial_transition_allowed")
    check(seeded["row_count"] == allowed_count == 12, "seeded allowed-transition rows != the allowed edge count")
    new_tables = [o for o in doc["after"]["new_objects"] if o["kind"] == "table"]
    check(len(new_tables) == 7, f"{len(new_tables)} new tables, expected 7")
    check(len([o for o in new_tables if o["row_count"] == 0]) == 6, "expected 6 empty new tables")
    check(len(doc["after"]["new_objects"]) == doc["after"]["new_objects_count"] == 9,
          "new_objects_count != 9")
    check(len(doc["after"]["entity_types_added"]) == 5, "expected 5 new entity types")
    check(doc["after"]["migration_log_rows"] == 1, "the migration must be logged once")
    check(doc["after"]["pre_existing_rows_unchanged_count"] == sum(
        t["row_count"] for t in before["tables"]) == 7, "pre-existing row count != 7")

    mutations = {m["mutation"]: m for m in doc["mutations"]}
    rows = next(t for t in before["tables"] if t["table"] == "source_snapshot")["rows"]
    # re-encode row 1 with reversed key order
    m = mutations["re_encode_a_row_with_a_different_key_order"]
    r1 = json.loads(rows[0])
    reordered = "{" + ",".join('"%s":%s' % (k, canon(r1[k])) for k in sorted(r1, reverse=True)) + "}"
    check(reordered == m["mutated_row"], "the re-encoded row != this oracle's reversed-key encoding")
    mutated = table_digest([reordered, rows[1]])
    check(mutated == m["mutated_sha256"], "key-order mutation digest mismatch")
    check(mutated != digests["source_snapshot"], "a key-order change must change the digest")
    check(len(reordered.encode("utf-8")) == m["mutated_row_bytes"] == len(rows[0].encode("utf-8")),
          "the re-encoded row must keep the length")
    # change one value
    m = mutations["change_one_value"]
    changed = rows[0].replace('"row_count":128', '"row_count":129')
    check(changed == m["mutated_row"], "the value mutation string drift")
    check(table_digest([changed, rows[1]]) == m["mutated_sha256"], "value mutation digest mismatch")
    check(m["mutated_sha256"] != digests["source_snapshot"], "a value change must change the digest")
    # delete a row
    m = mutations["delete_a_pre_existing_row"]
    check(table_digest([rows[1]]) == m["mutated_sha256"], "deletion digest mismatch")
    check(set(m["mutated_rows"]) == {rows[1]}, "the deletion mutation keeps a different row")
    for name, m in mutations.items():
        check(m["expected"] in ("detected", "refused"), f"{name}: unexpected expectation")
        check(m["code"] in set(load("00_inputs.yaml")["refusal_codes"]), f"{name}: code undeclared")
    check(len(doc["mutations"]) == 8, "expected 8 mutation rows")

    # event payload determinism under an injected clock
    det = doc["event_payload_determinism"]
    payload = canon_and_crosscheck(det["payload_object"])
    check(payload == det["payload_canonical_json"], "payload canonical JSON != own serialization")
    check(len(payload.encode("utf-8")) == det["payload_bytes"] == 125, "payload bytes != 125")
    check(sha(payload) == det["payload_sha256"], "payload sha256 mismatch")
    row = canon_and_crosscheck(det["row_object"])
    check(len(row.encode("utf-8")) == det["row_bytes"] == 353, "event row bytes != 353")
    check(sha(row) == det["row_sha256"], "event row sha256 mismatch")
    check(det["row_object"]["payload_json"] == payload, "the event row does not embed the canonical payload")
    runs = det["rows"]
    check(len(runs) == 3, "expected three determinism runs")
    same = [r for r in runs if r["clock"] == det["injected_clock_utc"]]
    check(len(same) == 2 and {r["row_sha256"] for r in same} == {det["row_sha256"]},
          "the two identical-clock runs do not produce identical event payloads")
    other = [r for r in runs if r["clock"] != det["injected_clock_utc"]]
    check(len(other) == 1 and other[0]["row_sha256"] != det["row_sha256"],
          "the different-clock control run must differ (otherwise the check is vacuous)")
    check(other[0]["row_sha256"] == sha(canon({**det["row_object"], "created_at_utc": other[0]["clock"]})),
          "control-run digest != the row rebuilt with the other clock")


# ----------------------------------------------------------------------------------------------------------------------
# structural checks and the manifest
# ----------------------------------------------------------------------------------------------------------------------
FILES = ["00_inputs.yaml", "01_state_machine.yaml", "02_record_groups.yaml", "03_receipt_and_seal.yaml",
         "04_counts_and_budget.yaml", "05_migration_invariant.yaml"]


def verify_structure():
    for name in FILES:
        doc = load(name)
        check(isinstance(doc, dict), f"{name}: not a mapping")
        check(doc.get("schema_version") == 1, f"{name}: schema_version != 1")
        check(str(doc.get("fixture", "")).startswith("c1/"), f"{name}: fixture name does not start with c1/")
        derivations = derivation_keys(doc)
        digests = hex64_strings(doc)
        check(len(derivations) >= len(set(digests)),
              f"{name}: {len(derivations)} derivations for {len(set(digests))} distinct digests")


def verify_manifest():
    global SECTION
    SECTION = "MANIFEST.sha256"
    path = os.path.join(HERE, "MANIFEST.sha256")
    check(os.path.isfile(path), "MANIFEST.sha256 is missing")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    listed = {}
    for ln in lines:
        digest, _, name = ln.partition("  ")
        check(len(digest) == 64 and name and " " not in name, f"malformed manifest line: {ln!r}")
        listed[name] = digest
    on_disk = sorted(n for n in os.listdir(HERE)
                     if os.path.isfile(os.path.join(HERE, n)) and n != "MANIFEST.sha256")
    check(sorted(listed) == on_disk, f"manifest does not cover exactly the directory: {sorted(listed)} vs {on_disk}")
    for name, digest in listed.items():
        with open(os.path.join(HERE, name), "rb") as fh:
            check(hashlib.sha256(fh.read()).hexdigest() == digest, f"{name}: manifest digest mismatch")


def main() -> int:
    global SECTION
    sections = [("00_inputs.yaml", verify_inputs),
                ("01_state_machine.yaml", verify_state_machine),
                ("02_record_groups.yaml", verify_record_groups),
                ("03_receipt_and_seal.yaml", verify_receipt_and_seal),
                ("04_counts_and_budget.yaml", verify_counts_and_budget),
                ("05_migration_invariant.yaml", verify_migration),
                ("structure", verify_structure)]
    for name, fn in sections:
        SECTION = name
        try:
            fn()
        except Exception as exc:  # a crash on inconsistent input is itself a disagreement
            FAILURES.append(f"{name}: verifier aborted with {type(exc).__name__}: {exc}")
    verify_manifest()
    for name, _ in sections + [("MANIFEST.sha256", None)]:
        print(f"  {name}: {FILE_CHECKS.get(name, 0)} checks")
    print(f"checks run: {CHECKS}")
    if FAILURES:
        print(f"DIFFER: {len(FAILURES)} of {CHECKS} checks disagree")
        for m in FAILURES[:80]:
            print("  -", m)
        return 1
    print("ALL C1 ORACLE CHECKS AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
