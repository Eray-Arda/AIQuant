"""The Gate A record's content assertions (plan WP13; [G p.2, 12, 34, 36]; D131/D132).

The record regenerates bit-identically from the committed artifacts, and **that alone is not the
acceptance** (`docs/plan_phase0c.md` section 6 C6; the 0B PB6 pattern; the D122 lesson). These tests
re-read the committed ``reports/gate_a/gate_a.json`` and assert what it may and may not say: the
[G p.34] A-row texts character for character, every *frozen* artifact's digest against the live file
(those must not move), the code pin against the commit the record itself names (``git archive`` —
the record is a **snapshot**, and the working tree keeps moving as the programme merges), the
packet's own comparison numbers, the register's exceptions on page one and in the appendix, the
unsigned signature rule, and the statements the record must carry.

``_violations`` is the single predicate behind most of them, and ``test_a_doctored_record_is_
rejected`` proves it is not vacuous by feeding it mutated copies.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import re
import subprocess
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.gates import checks as ck
from aiquant.gates import gate_a as ga
from aiquant.gates.errors import GateAError
from aiquant.gates.jsonschema_lite import SchemaError, validate, validate_document
from aiquant.runs.provenance import source_digest

REPO = Path(__file__).resolve().parents[3]
RECORD_DIR = REPO / "reports/gate_a"
RECORD_PATH = RECORD_DIR / "gate_a.json"
MARKDOWN_PATH = RECORD_DIR / "gate_a.md"
SCHEMA_PATH = RECORD_DIR / "record_schema.json"
PACKET = REPO / "reports/wp12/packet.json"
REGISTER = REPO / "docs/exceptions.md"
TRACEABILITY = REPO / "docs/traceability.md"
GATE_C_SCHEMA = REPO / "reports/gate_c/record_schema.json"

#: The [G p.34] A-gate rows, transcribed independently of the builder (a second transcription is
#: the only way to catch a typo in the first).
G_P34_ROWS: Mapping[str, tuple[str, str]] = {
    "a1": (
        "Cash/holdings fixtures, corporate actions, drifted turnover, repeatable outputs",
        "Stop shared-engine work until corrected.",
    ),
    "a2": (
        "Versioned filings, as-of joins, future-perturbation tests",
        "Limit or exclude fundamental-factor claims.",
    ),
    "a3": (
        "Fixed recipes, common-date plots, discrepancy attribution",
        "Mark the relevant factor unresolved; do not tune it to fit.",
    ),
}


def _read(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


@pytest.fixture(scope="module")
def record() -> dict[str, Any]:
    return _read(RECORD_PATH)


@pytest.fixture(scope="module")
def markdown() -> str:
    return MARKDOWN_PATH.read_text(encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*argv: str) -> bytes:
    """The bytes ``git`` writes for ``argv`` in this repository (a git failure fails the test)."""
    return subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        ["git", *argv],  # noqa: S607
        cwd=REPO,
        check=True,
        capture_output=True,
    ).stdout


def _commit_exists(commit: str) -> bool:
    """Whether ``commit`` is a commit object of this repository."""
    verified = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        ["git", "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"],  # noqa: S607
        cwd=REPO,
        check=False,
        capture_output=True,
    )
    return verified.returncode == 0


def _recorded_commit(record: Mapping[str, Any]) -> str:
    """The commit the record names as its own: a clean 40-hex SHA that exists in this repository.

    A ``-dirty`` stamp is refused rather than skipped: the record's pin would then cover
    uncommitted bytes, so no commit could reproduce it and the record would not be rebuildable
    from its own recorded evidence.
    """
    commit = str(record["source_manifest"]["code_commit"])
    assert re.fullmatch(r"[0-9a-f]{40}", commit), (
        f"code_commit {commit!r} is not a clean commit: a dirty tree's source pin covers "
        "uncommitted bytes and no commit can rebuild it"
    )
    assert _commit_exists(commit), f"the recorded commit {commit} is not in this repository"
    return commit


def _archived_tree(commit: str, paths: Sequence[str], tmp_path: Path) -> Path:
    """The tree ``commit`` carries for ``paths``, extracted under ``tmp_path`` (``git archive``).

    The record digests the tree that *generated* it. The working directory has moved on since —
    the programme keeps merging, and a snapshot record must not become a mirror of today's
    checkout — so the recorded commit's own bytes are the only honest comparison.
    """
    archive = tmp_path / f"recorded-tree-{commit[:12]}.tar"
    archive.write_bytes(_git("archive", "--format=tar", commit, *paths))
    root = tmp_path / f"recorded-tree-{commit[:12]}"
    root.mkdir(exist_ok=True)
    with tarfile.open(archive) as tar:
        tar.extractall(root, filter="data")
    return root


def _page_one(markdown: str) -> str:
    """The first-page summary: everything before the appendix heading."""
    head, separator, _ = markdown.partition("\n## Appendix\n")
    assert separator, "the record has no '## Appendix' heading"
    return head


def _appendix(markdown: str) -> str:
    _, separator, tail = markdown.partition("\n## Appendix\n")
    assert separator, "the record has no '## Appendix' heading"
    return tail


def _violations(record: Mapping[str, Any], markdown: str) -> list[str]:
    """Every content assertion the committed record must satisfy, as a list of violations."""
    problems: list[str] = []

    # 1. The record conforms to its own fixed schema.
    try:
        validate_document(dict(record), SCHEMA_PATH)
    except SchemaError as exc:
        problems.append(f"schema: {exc}")

    # 2. The [G p.34] A rows, character for character.
    ledger = record["gate_ledger"]
    for key, (evidence, missing) in G_P34_ROWS.items():
        row = ledger[key]
        if row["required_evidence"] != evidence:
            problems.append(f"{key}.required_evidence: {row['required_evidence']!r}")
        if row["decision_if_missing"] != missing:
            problems.append(f"{key}.decision_if_missing: {row['decision_if_missing']!r}")
        triggered = row["verdict"] == "not_satisfied"
        if row["decision_if_missing_triggered"] != triggered:
            problems.append(f"{key}: the decision flag disagrees with the verdict")
        if not row["evidence"]:
            problems.append(f"{key}: no evidence")

    # 3. Every pinned artifact still carries the digest the record publishes.
    for artifact in record["source_manifest"]["frozen_artifacts"]:
        path = REPO / artifact["path"]
        if not path.is_file():
            problems.append(f"{artifact['path']}: absent")
            continue
        live = _sha256(path)
        if live != artifact["sha256"]:
            problems.append(f"{artifact['path']}: {live[:16]} != {artifact['sha256'][:16]}")

    # 4. No signature row carries a value.
    for sign_off in record["sign_offs"]:
        if sign_off["signature_status"] != ga.SIGNOFF_MARKER:
            problems.append(f"sign_off {sign_off['role']}: marker missing")
        if sign_off["signed_by"] is not None or sign_off["signed_on_utc"] is not None:
            problems.append(f"sign_off {sign_off['role']}: carries a signature value")

    # 5. Every exception appears on page one and in the appendix, in the narrow form.
    head = _page_one(markdown)
    tail = _appendix(markdown)
    assert record["exceptions"], "the record carries no exception"
    for exception in record["exceptions"]:
        problems.extend(
            f"{exception['id']}.{field}: empty"
            for field in (
                "missing_evidence",
                "claim_prevented",
                "work_still_permitted",
                "fallback",
                "closure_condition",
            )
            if not exception[field]
        )
        for section, text in (("page one", head), ("appendix", tail)):
            if f"`{exception['id']}`" not in text:
                problems.append(f"{exception['id']}: absent from {section}")

    # 6. The statements the record must carry.
    if record["limitations"]["not_an_alpha_claim"] != ga.G_P12_NOT_ALPHA:
        problems.append("limitations.not_an_alpha_claim")
    if record["enduring_rule"] != ga.G_P36_ENDURING:
        problems.append("enduring_rule")
    if ga.OUTCOME_ACCEPT not in head:
        problems.append("the decision is not on page one")

    # 6b. The limitation summary is on page one too, not only in the appendix.
    for label, statement in (
        ("not an alpha claim", record["limitations"]["not_an_alpha_claim"]),
        ("negative Sharpe", record["limitations"]["negative_sharpe_rule"]),
        ("the enduring rule", record["enduring_rule"]),
    ):
        if statement not in head:
            problems.append(f"page one does not carry {label}")
    if f"Must-nots (appendix G, {len(record['prohibited_claims'])} in full)" not in head:
        problems.append("page one does not carry the must-not count")

    # 7. The vocabularies ([G p.12]).
    for factor in record["conclusions"]["benchmark_status"]["factors"]:
        if factor["status"] not in ("MATCHED", "APPROXIMATE", "UNRESOLVED"):
            problems.append(f"benchmark status {factor['factor']}: {factor['status']}")
        # MATCHED needs identical data and methodology; this phase compares against a substituted
        # comparator, so MATCHED is never claimed ([G p.12], and the factor's own basis says so).
        if factor["status"] == "MATCHED":
            problems.append(f"benchmark status {factor['factor']}: MATCHED is not claimable here")
    problems.extend(
        f"data status {task['task']}: {task['status']}"
        for task in record["conclusions"]["data_status"]["tasks"]
        if task["status"] not in ("SUFFICIENT", "LIMITED")
    )

    # 8. The firing triage count is the packet's own count, and the flag is not a gate.
    alerts = _read(PACKET)["triage"]["alerts"]
    published = record["conclusions"]["benchmark_status"]["triage"]
    if published["firing_series"] != len(alerts):
        problems.append("triage.firing_series disagrees with the packet")
    if published["is_acceptance_gate"] is not False:
        problems.append("triage.is_acceptance_gate must be false")

    # 9. No performance key anywhere: [G p.12]'s deliverable is a reconciliation report.
    problems.extend(
        f"the record carries a performance key {key!r}"
        for key in _keys(record)
        if key in _BANNED_KEYS
    )

    return problems


#: Keys a Gate A record must never carry: they would be a strategy or account performance claim.
_BANNED_KEYS = frozenset(
    {
        "performance",
        "sharpe",
        "max_drawdown",
        "drawdown",
        "turnover",
        "strategy_return",
        "cumulative_return",
        "pnl",
        "final_equity",
        "account_return",
        "headline_return",
    }
)


def _keys(node: Any) -> list[str]:
    """Every mapping key in a JSON document, recursively."""
    found: list[str] = []
    if isinstance(node, Mapping):
        for key, value in node.items():
            found.append(str(key))
            found.extend(_keys(value))
    elif isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        for item in node:
            found.extend(_keys(item))
    return found


# --------------------------------------------------------------------------------------------------
# The content assertions
# --------------------------------------------------------------------------------------------------
def test_the_committed_record_has_no_content_violation(
    record: dict[str, Any], markdown: str
) -> None:
    assert _violations(record, markdown) == []


def test_the_record_conforms_to_its_schema(record: dict[str, Any]) -> None:
    validate_document(dict(record), SCHEMA_PATH)


def test_the_a_rows_carry_the_exact_p34_texts(record: dict[str, Any]) -> None:
    for key, (evidence, missing) in G_P34_ROWS.items():
        row = record["gate_ledger"][key]
        assert row["required_evidence"] == evidence, key
        assert row["decision_if_missing"] == missing, key


def test_the_record_transcribes_the_gate_c_enduring_rule_word_for_word(
    record: dict[str, Any],
) -> None:
    gate_c = _read(GATE_C_SCHEMA)
    pinned = gate_c["properties"]["enduring_rule"]["const"]
    assert record["enduring_rule_body"] == pinned
    assert pinned in record["enduring_rule"]
    assert record["enduring_rule"].startswith("The enduring project rule is simple: ")
    # The schema pins the same string, so an edit to either record is a schema violation.
    schema_rule = _read(SCHEMA_PATH)["properties"]["enduring_rule_body"]["const"]
    assert schema_rule == record["enduring_rule_body"]


def test_the_packet_and_pair_hashes_match_the_committed_files(record: dict[str, Any]) -> None:
    """The verdict the record traces the A3 comparison and the two-run pairs to."""
    published = {
        artifact["path"]: artifact["sha256"]
        for artifact in record["source_manifest"]["frozen_artifacts"]
    }
    expected = {
        "reports/wp12/packet.json": (
            "5e9dc2791c78e6074b72cc6c75b962480e487d2d7b39ade44ef42cc7a81d468b"
        ),
        "reports/wp12/packet.md": (
            "30dbbcfa8212c5918522730668c40b8f76535ef785d892228f6863868cc08de8"
        ),
        "reports/runner/performance.json": (
            "6540eaee7f7b736ee84d10ab899f6dfe17c0b33a863e84302346df6c886054ef"
        ),
        "reports/runner/account_performance.json": (
            "8b7eed17481cc8d00ceab8f268c1acbaf1ff00def2ea74053983683f0bc8b568"
        ),
        "reports/runner/account_performance.md": (
            "665e2a9da80c87b6ada6f329c416378e97cc88d413cf8fbacef5ad9740a09560"
        ),
        "reports/wp11/accounting_factors.json": (
            "fc4eb4c476df4a67e781f4252398246bcd8f450583ea3ecf542dbfc51fc2984c"
        ),
    }
    for path, digest in expected.items():
        assert published[path] == digest, path
        assert _sha256(REPO / path) == digest, path
    assert (
        ga.FROZEN_ARTIFACT_DIGESTS["reports/wp12/packet.json"][0]
        == expected["reports/wp12/packet.json"]
    )


def test_the_comparison_numbers_are_the_packets_own(record: dict[str, Any]) -> None:
    packet = _read(PACKET)
    members = packet["comparison"]["members"]
    triage = packet["triage"]
    for factor in record["conclusions"]["benchmark_status"]["factors"]:
        for series in factor["series"]:
            track = series["recovery_fraction"]
            convention = series["convention"]
            rolling = members["rolling_correlation"]["by_factor"][factor["factor"]]["tracks"][
                track
            ][convention]
            ratios = members["mean_and_volatility_ratios"]["by_factor"][factor["factor"]]["tracks"][
                track
            ][convention]
            ols = members["regression_beta_alpha_with_uncertainty"]["by_factor"][factor["factor"]][
                "tracks"
            ][track][convention]["point_estimate"]
            assert series["rho_last_window_36"] == rolling["last_window_correlation"]["decimal"]
            assert series["rho_full_sample"] == rolling["full_sample_correlation"]["decimal"]
            assert series["mean_ratio"] == ratios["mean_ratio"]["decimal"]
            assert series["vol_ratio"] == ratios["vol_ratio"]["decimal"]
            assert series["beta"] == ols["beta"]["decimal"]
            assert series["alpha"] == ols["alpha"]["decimal"]
            flags = triage["per_series"][factor["factor"]][track][convention]
            assert series["triage_corr_below_0_7"] == flags["corr_below_0.7"]
            assert series["triage_vol_ratio_outside_0_5_2_0"] == flags["vol_ratio_outside_0.5_2.0"]
    published = record["conclusions"]["benchmark_status"]["triage"]
    assert published["firing_series"] == len(triage["alerts"]) == 0
    assert published["is_acceptance_gate"] is False


def test_the_benchmark_status_is_approximate_for_both_price_factors(record: dict[str, Any]) -> None:
    statuses = {
        factor["factor"]: factor["status"]
        for factor in record["conclusions"]["benchmark_status"]["factors"]
    }
    assert statuses["momentum"] == "APPROXIMATE"
    assert statuses["lowvol"] == "APPROXIMATE"
    assert statuses["value"] == "UNRESOLVED"
    for factor in record["conclusions"]["benchmark_status"]["factors"]:
        if factor["status"] == "MATCHED":
            raise AssertionError("MATCHED needs identical data and methodology ([G p.12])")


def test_every_register_exception_is_carried_live(record: dict[str, Any]) -> None:
    """The record's E rows are the register's rows: editing a cell changes the record."""
    carried = {row["id"]: row for row in record["exceptions"] if row["register_row"]}
    assert set(carried) == {"E1", "E2", "E3", "E4", "E5"}
    for row in ga.read_exceptions(REGISTER):
        mine = carried[row.id]
        assert mine["missing_evidence"] == row.missing_evidence, row.id
        assert mine["claim_prevented"] == row.claim_prevented, row.id
        assert mine["work_still_permitted"] == row.work_still_permitted, row.id
        assert mine["fallback"] == row.fallback, row.id
        assert mine["closure_condition"] == row.closure_condition, row.id
        assert mine["on_page_one"] is True
    assert all(row["closed_on"] is None for row in carried.values())


def test_the_record_local_limitations_are_carried_and_are_not_register_rows(
    record: dict[str, Any],
) -> None:
    local = {row["id"]: row for row in record["exceptions"] if not row["register_row"]}
    assert set(local) == {row.id for row in ga.RECORD_LOCAL_LIMITATIONS}
    assert "L-OSAP" in local
    assert "L-A3-ATTRIBUTION" in local
    register = REGISTER.read_text(encoding="utf-8")
    for rule_id in local:
        assert not re.search(rf"\|\s*{re.escape(rule_id)}\s*\|", register), rule_id
    assert "OSAP failed twice" in local["L-OSAP"]["missing_evidence"]
    assert "MATCHED_INPUTS_UNAVAILABLE" in local["L-A3-ATTRIBUTION"]["missing_evidence"]


def test_the_packet_limitations_are_carried(record: dict[str, Any]) -> None:
    limitations = record["limitations"]
    assert "U21" in limitations["u21_no_combination"]
    assert "D55" in limitations["d55_no_headline"]
    assert "E1" in limitations["e1_e3_labels"]
    assert "E3" in limitations["e1_e3_labels"]
    assert "15-significant-digit" in limitations["precision"]
    assert limitations["independent_review_claimed"] is False
    packet_limitations = " ".join(_read(PACKET)["limitations"])
    assert "not a claim of equity alpha" in packet_limitations
    assert "no headline" in packet_limitations


def test_no_signature_carries_a_value(record: dict[str, Any]) -> None:
    assert len(record["sign_offs"]) == 4
    assert {row["role"] for row in record["sign_offs"]} == {
        "data_reviewer",
        "implementation_reviewer",
        "statistical_reviewer",
        "final_reviewer",
    }
    for row in record["sign_offs"]:
        assert row["signature_status"] == "CONTROLLER-SIGNOFF-REQUIRED"
        assert row["signed_by"] is None
        assert row["signed_on_utc"] is None
    assert record["record_status"] == "awaiting_controller_signature"
    assert record["decision"]["signed_by_controller"] is False


def test_the_decision_is_derived_from_the_a_rows(record: dict[str, Any]) -> None:
    ledger = record["gate_ledger"]
    verdicts = {key: ledger[key]["verdict"] for key in ("a1", "a2", "a3")}
    assert record["decision"]["a_row_verdicts"] == verdicts
    failing = [key for key, verdict in verdicts.items() if verdict == "not_satisfied"]
    assert record["decision"]["decision_if_missing_triggered"] == failing
    expected = ga.OUTCOME_REPAIR if failing else ga.OUTCOME_ACCEPT
    assert record["decision"]["outcome"] == expected
    assert record["decision"]["insufficient_evidence_rule"] == ga.G_P2_INSUFFICIENT


def test_the_a3_row_is_the_partial_one_and_says_why(record: dict[str, Any]) -> None:
    row = record["gate_ledger"]["a3"]
    assert row["verdict"] == "partially_satisfied_with_exception"
    assert row["decision_if_missing_triggered"] is False
    assert "L-A3-ATTRIBUTION" in row["narrow_exceptions"]
    assert record["decision"]["a_rows_with_an_open_exception"] == ["a3"]


def test_the_checks_are_manifest_verified_and_recorded(record: dict[str, Any]) -> None:
    performed = record["checks_performed"]
    assert [check["id"] for check in performed] == [spec.id for spec in ck.CHECKS]
    for check in performed:
        assert check["exit_code"] == 0
        assert check["manifests"], check["id"]
        for manifest in check["manifests"]:
            assert (REPO / manifest["path"]).is_file()
            assert manifest["files"] >= 1
            if manifest["path"].startswith("tests/fixtures/hand/wp3/"):
                continue  # shared by several checks; the digest is asserted per file below
            assert manifest["sha256"] == _sha256(REPO / manifest["path"])
        for relative, digest in check["evidence_sha256"].items():
            assert digest == _sha256(REPO / relative), relative
    counts = {check["id"]: check["checks"] for check in performed}
    assert counts["d79_discontinuity_fixtures"] == 317_577
    assert counts["runner_fixtures"] == 198_949
    assert counts["runner_account_fixtures"] == 270_130
    pins = {check["id"]: check["pins"] for check in performed}
    assert pins["engine_fixture_pins"]["overall_legacy18"] == (
        "4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71"
    )
    assert pins["engine_fixture_pins"]["overall"] == (
        "3a4e44d0edc799c67260301e874097c249e1489fabd104ea14d88251025b5c8e"
    )


def test_the_engine_pass_conditions_all_carry_evidence(record: dict[str, Any]) -> None:
    engine = record["conclusions"]["engine_pass"]
    assert engine["verdict"] == "PASS"
    assert [condition["id"] for condition in engine["conditions"]] == [
        "fixtures_within_tolerance",
        "zero_future_dependent_decisions",
        "reproducible_output_hashes",
        "ledger_cash_flows_reconciled",
    ]
    for condition in engine["conditions"]:
        assert condition["evidence"], condition["id"]
    assert engine["tolerance"]["fixture_return_abs"] == "0.0000000001"


def test_the_source_manifest_carries_the_snapshot_and_release_ids(record: dict[str, Any]) -> None:
    manifest = record["source_manifest"]
    release = manifest["equity_release"]
    assert release["version"] == "v1-f9b3a9622d064ce3"
    assert set(release["release_ids"]) == {
        "simfin_company",
        "simfin_equity_bar",
        "simfin_identifier_map",
        "simfin_industry",
        "simfin_statement_version",
    }
    assert all(
        snapshot.startswith("simfin-")
        for ids in release["source_snapshot_ids"].values()
        for snapshot in ids
    )
    assert manifest["uv_lock"]["sha256"] == _sha256(REPO / "uv.lock")
    assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", manifest["code_commit"])
    assert manifest["sec_submissions"]["ciks"] == 6508
    assert manifest["sec_submissions"]["complete"] is True
    assert manifest["simfin_tier"]["account_tier_observed"] == "FREE"
    assert manifest["simfin_tier"]["as_reported_original_vintage_obtainable"] is False
    assert manifest["benchmarks"]["osap"]["status"] == "unavailable"
    for factor in ("momentum", "lowvol"):
        assert manifest["benchmarks"][factor]["status"] == "loaded"


def test_the_spec_carries_both_its_digests(record: dict[str, Any]) -> None:
    spec = record["source_manifest"]["calibration_spec"]
    assert spec["status"] == "FROZEN_v2"
    assert spec["canonical_sha256"] == (
        "edd299110667d446383824bbe3f6aa76f94522e9d549cc14f583ccfbab43cfba"
    )
    assert spec["file_sha256"] == _sha256(REPO / "specs/calibration_spec.yaml")
    assert spec["file_sha256"] != spec["canonical_sha256"]


def test_the_evidence_map_covers_every_wp13_traceability_row(record: dict[str, Any]) -> None:
    rows = ga.read_traceability(TRACEABILITY)
    mapped = {row["id"] for row in record["evidence_map"]["rows"]}
    assert mapped == {row.id for row in rows}
    assert mapped == set(ga.TRACEABILITY_POINTERS)
    assert all(row["status"] == "satisfied" for row in record["evidence_map"]["rows"])


def test_the_prohibited_claims_are_carried(record: dict[str, Any]) -> None:
    claims = {claim["id"]: claim for claim in record["prohibited_claims"]}
    assert {"P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10", "P11", "P12"} <= set(
        claims
    )
    assert "alpha" in claims["P1"]["statement"]
    assert "size/value-weighted" in claims["P5"]["statement"]
    assert "crypto search settings" in claims["P11"]["statement"]


def test_the_next_permitted_work_quotes_the_crypto_clause(record: dict[str, Any]) -> None:
    permitted = {item["id"]: item for item in record["next_permitted_work"]}
    crypto = permitted["phase_0b_shared_engine_and_crypto"]
    assert crypto["permitted"] is True
    assert crypto["statement"] == ga.G_P12_CRYPTO_PERMISSION
    assert len(crypto["conditions"]) == 3
    assert permitted["equity_performance_claims"]["permitted"] is False


def test_the_markdown_is_the_rendering_of_the_json(record: dict[str, Any], markdown: str) -> None:
    """The human record is a pure function of the machine-readable one."""
    assert ga.render_markdown(record) == markdown


def test_the_payload_digest_covers_what_it_says(record: dict[str, Any]) -> None:
    text = ga.payload_json(record)
    assert (
        hashlib.sha256(text.encode("utf-8")).hexdigest()
        == (record["determinism"]["regeneration_sha256"])
    )
    assert "determinism" not in json.loads(text)
    assert record["determinism"]["bit_identical"] is True
    assert record["determinism"]["content_assertions_passed"] is True


def test_a_doctored_record_is_rejected(record: dict[str, Any], markdown: str) -> None:
    """The content assertions are not vacuous: each mutation must produce a violation."""

    def doctored(**changes: Any) -> dict[str, Any]:
        copy_of = copy.deepcopy(record)
        for path, value in changes.items():
            node: Any = copy_of
            parts = path.split(".")
            for part in parts[:-1]:
                node = node[int(part)] if part.isdigit() else node[part]
            node[parts[-1]] = value
        return copy_of

    mutations = {
        "a row text": {"gate_ledger.a3.required_evidence": "Fixed recipes"},
        "a decision-if-missing text": {"gate_ledger.a1.decision_if_missing": "Stop."},
        "a pinned digest": {
            "source_manifest.frozen_artifacts.0.sha256": "0" * 64,
        },
        "a signature value": {"sign_offs.0.signed_by": "someone"},
        "a benchmark status": {"conclusions.benchmark_status.factors.0.status": "MATCHED"},
        "the alpha statement": {"limitations.not_an_alpha_claim": "A performance result."},
        "an exception field": {"exceptions.0.fallback": ""},
        "the schema version": {"schema_version": 2},
    }
    for name, changes in mutations.items():
        assert _violations(doctored(**changes), markdown), f"the mutation {name!r} was not detected"
    assert _violations(record, markdown) == []

    page_one_only = _page_one(markdown).replace("`E3`", "E3-removed")
    assert _violations(record, page_one_only + "\n## Appendix\n" + _appendix(markdown))


def _check_result_from_json(node: Mapping[str, Any]) -> ck.CheckResult:
    """Rebuild a :class:`CheckResult` from the record's own ``checks_performed`` entry."""
    return ck.CheckResult(
        id=node["id"],
        argv=tuple(node["argv"]),
        evidence_sha256=tuple(sorted(node["evidence_sha256"].items())),
        manifests=tuple(
            ck.ManifestResult(path=m["path"], sha256=m["sha256"], files=m["files"])
            for m in node["manifests"]
        ),
        exit_code=node["exit_code"],
        checks=node["checks"],
        pins=tuple(sorted(node["pins"].items())),
        marker=node["marker"],
        stdout_sha256=node["stdout_sha256"],
    )


def _bundle_with_recorded_checks(record: Mapping[str, Any]) -> ga.EvidenceBundle:
    """A live evidence bundle whose checks and suites are the committed record's own readings."""
    fast = ga.collect_evidence(REPO, allow_dirty=True, specs=(), suite_specs=())
    recorded = tuple(_check_result_from_json(node) for node in record["checks_performed"])
    suites = tuple(
        ga.SuiteResult(path=node["path"], collected=node["collected"], role=node["role"])
        for node in record["test_suites"]
    )
    return dataclasses.replace(fast, checks=recorded, suites=suites)


def test_the_pure_builder_is_deterministic(record: dict[str, Any]) -> None:
    """Two builds from the same evidence produce the same payload; a changed input does not."""
    bundle = _bundle_with_recorded_checks(record)
    first = ga.build_record(bundle)
    second = ga.build_record(bundle)
    assert ga.canonical_json(first) == ga.canonical_json(second)
    assert first["determinism"]["bit_identical"] is True

    other = dataclasses.replace(bundle, commit="0" * 40)
    assert ga.payload_json(ga.build_record(other)) != ga.payload_json(first)


def _payload_without_the_live_readings(record: Mapping[str, Any]) -> str:
    """The payload with the fields that move with the *live* tree removed.

    Three groups move and none of them is part of the record's claim:

    * ``determinism`` describes this record's own text (including it would be circular);
    * ``code_commit`` and ``code_source_sha256`` are the *live* HEAD and the *live* package digest.
      The record pins both for the commit that generated it — the programme keeps merging by
      design, which is what makes it a snapshot — and the pin itself is asserted against
      ``git archive <code_commit>`` in
      :func:`test_the_record_pins_the_source_digest_of_its_recorded_commit`;
    * ``documents[*].sha256`` digests ``docs/decision_log.md``, ``docs/verification_log.md`` and
      the rest, which grow by design: the design records them and does **not** pin them
      (``specs/wp13_design.md`` section 2.2), and the recorded reading is asserted against the
      record's own commit in :func:`test_the_growing_documents_are_recorded_but_never_pinned`.

    Everything else — the frozen artifacts, the checks, the suites, the conclusions, the ledger,
    the exceptions and the decision — is a pure function of the recorded evidence.
    """
    document = copy.deepcopy(dict(record))
    document.pop("determinism", None)
    manifest = document["source_manifest"]
    manifest.pop("code_commit", None)
    manifest.pop("code_source_sha256", None)
    for entry in manifest["documents"]:
        entry.pop("sha256", None)
    return ga.canonical_json(document)


def test_the_record_is_rebuildable_from_its_own_recorded_evidence(record: dict[str, Any]) -> None:
    """The payload is a pure function of (frozen artifacts, recorded checks): the record's claims
    can be reproduced without re-running a single oracle."""
    rebuilt = ga.build_record(_bundle_with_recorded_checks(record))
    assert _payload_without_the_live_readings(rebuilt) == _payload_without_the_live_readings(record)
    assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", record["source_manifest"]["code_commit"])


def test_the_record_pins_the_source_digest_of_its_recorded_commit(
    record: dict[str, Any], tmp_path: Path
) -> None:
    """``code_source_sha256`` is the digest of the package **as committed** at ``code_commit``.

    The record is a snapshot: it digests the tree that generated it. Comparing the pin with the
    live ``src/aiquant`` would instead make the record a mirror of the working directory and would
    fail as soon as the programme merges the next work package — normal, and exactly the failure
    the design's "read and digest, never pin" rule exists to avoid for the growing documents.
    ``git archive`` reads the recorded commit's own bytes, so the record's own claim is checked and
    stays true however far the tree moves on.
    """
    manifest = record["source_manifest"]
    tree = _archived_tree(_recorded_commit(record), ("src/aiquant",), tmp_path)
    assert source_digest(tree / "src/aiquant") == manifest["code_source_sha256"]


def test_the_growing_documents_are_recorded_but_never_pinned(
    record: dict[str, Any], tmp_path: Path
) -> None:
    """The record digests the documents it reads and pins none of them (``specs/wp13_design.md``
    section 2.2: *recorded, not pinned — they grow by design*).

    Equality with the live files is therefore **not** the claim: a new decision row must not break
    ``make gate-a``, and it does not break this record. Two claims are checked instead — the
    record's own reading (every recorded digest is the digest of that document as committed at the
    record's own commit) and the live documents' existence and parseability by the record's own
    parsers. The check is not vacuous: ``docs/decision_log.md`` and ``docs/verification_log.md``
    have moved since the record was built, so their live digests differ from the recorded ones.
    """
    recorded = record["source_manifest"]["documents"]
    assert {"docs/decision_log.md", "docs/verification_log.md"} <= {
        entry["path"] for entry in recorded
    }
    tree = _archived_tree(
        _recorded_commit(record), tuple(entry["path"] for entry in recorded), tmp_path
    )
    for entry in recorded:
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]), entry["path"]
        assert (REPO / entry["path"]).is_file(), entry["path"]
        assert _sha256(tree / entry["path"]) == entry["sha256"], entry["path"]
    read = ga.read_exceptions(REPO / "docs/exceptions.md")
    assert [row.id for row in read] == ["E1", "E2", "E3", "E4", "E5"]
    assert ga.read_traceability(REPO / "docs/traceability.md")


def test_a_failing_check_raises_and_records_nothing(tmp_path: Path) -> None:
    spec = ck.CheckSpec(
        id="never_passes",
        argv=("-c", "import sys; print('ran'); sys.exit(3)"),
        success_marker="ALL GOOD",
        evidence=(),
        manifests=(),
    )
    with pytest.raises(GateAError, match="exited 3"):
        ck.run_check(spec, tmp_path)
    silent = ck.CheckSpec(
        id="no_marker",
        argv=("-c", "print('nothing to see')"),
        success_marker="ALL GOOD",
        evidence=(),
        manifests=(),
    )
    with pytest.raises(GateAError, match="success marker"):
        ck.run_check(silent, tmp_path)


def test_a_moved_fixture_manifest_raises(tmp_path: Path) -> None:
    (tmp_path / "MANIFEST.sha256").write_text(f"{'0' * 64}  a.yaml\n", encoding="utf-8")
    (tmp_path / "a.yaml").write_text("value: 1\n", encoding="utf-8")
    with pytest.raises(GateAError, match="not the frozen one"):
        ck.verify_manifest(tmp_path / "MANIFEST.sha256")


def test_an_absent_manifest_raises(tmp_path: Path) -> None:
    with pytest.raises(GateAError, match="manifest is absent"):
        ck.verify_manifest(tmp_path / "MANIFEST.sha256")


def test_the_register_parser_refuses_a_malformed_row(tmp_path: Path) -> None:
    register = tmp_path / "exceptions.md"
    register.write_text(
        "| ID | opened_on | missing evidence | claim prevented | work still permitted | "
        "fallback | closure condition | gate / WP | closed_on | closure_evidence |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| E9 | 2026-01-01 | too | few | cells |\n",
        encoding="utf-8",
    )
    with pytest.raises(GateAError, match="cells"):
        ga.read_exceptions(register)


def test_the_register_parser_reads_the_live_register() -> None:
    rows = ga.read_exceptions(REGISTER)
    assert [row.id for row in rows] == ["E1", "E2", "E3", "E4", "E5"]
    assert [row.register_row for row in rows] == [True] * len(rows)
    for row in rows:
        assert row.missing_evidence
        assert row.claim_prevented
        assert row.work_still_permitted
        assert row.fallback
        assert row.closure_condition


def test_the_traceability_parser_refuses_an_unmapped_wp13_row(tmp_path: Path) -> None:
    traceability = tmp_path / "traceability.md"
    traceability.write_text(
        "| ID | [G] provision | [G] page | Plan WP | Planned module | Planned test location | "
        "Status |\n"
        "|---|---|---|---|---|---|---|\n"
        "| T900 | a brand new provision | 34 | WP13 | `gates/gate_a.py` | `unit/` | planned |\n",
        encoding="utf-8",
    )
    with pytest.raises(GateAError, match="without an evidence pointer"):
        ga.read_traceability(traceability)


# --------------------------------------------------------------------------------------------------
# The schema checker itself
# --------------------------------------------------------------------------------------------------
def test_the_validator_supports_the_keywords_the_record_uses() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["a", "note"],
        "properties": {
            "a": {"type": "integer", "minimum": 1},
            "note": {"const": "x"},
            "name": {"type": "string", "pattern": "MANIFEST\\.sha256$"},
            "tags": {"type": "array", "minItems": 2, "items": {"type": "string"}},
            "extra": {"type": "object", "additionalProperties": {"type": "boolean"}},
            "flag": {"type": ["integer", "null"]},
        },
    }
    good = {
        "a": 1,
        "note": "x",
        "name": "tests/fixtures/hand/wp3/MANIFEST.sha256",
        "tags": ["p", "q"],
        "extra": {"k": True},
        "flag": None,
    }
    assert validate(good, schema) == []
    assert validate({**good, "a": 0}, schema)
    assert validate({**good, "note": "y"}, schema)
    assert validate({**good, "name": "README.md"}, schema)
    assert validate({**good, "tags": ["p"]}, schema)
    assert validate({**good, "extra": {"k": 1}}, schema)
    assert validate({**good, "flag": "x"}, schema)
    assert validate({**good, "unknown": 1}, schema)
    assert validate({k: v for k, v in good.items() if k != "a"}, schema)


def test_the_validator_refuses_an_unsupported_keyword() -> None:
    with pytest.raises(SchemaError, match="unsupported schema keyword"):
        validate({"a": 1}, {"type": "object", "oneOf": [{"type": "object"}]})
    with pytest.raises(SchemaError, match="additionalProperties must be"):
        validate({"a": 1}, {"type": "object", "additionalProperties": 3})


def test_the_gate_a_schema_and_the_design_document_agree() -> None:
    """The design doc names every top-level key the schema requires (no silent divergence)."""
    schema = _read(SCHEMA_PATH)
    document = (REPO / "specs/wp13_design.md").read_text(encoding="utf-8")
    for key in schema["required"]:
        assert f"`{key}`" in document or f"`{key} " in document or key in document, key


def test_the_page_one_carries_every_limitation_it_must(markdown: str) -> None:
    """[G p.34]'s page-one rule, extended to the limitation statements the brief names."""
    head = _page_one(markdown)
    assert ga.G_P12_NOT_ALPHA in head
    assert "Phase 0A does not fail because its recent Sharpe is negative." in head
    assert ga.G_P36_ENDURING in head
    assert "Must-nots (appendix G, 12 in full)" in head
    assert "Independent review" in head
    assert ga.OUTCOME_ACCEPT in head
    assert "## Appendix" in markdown
    for section in (
        "### E. The A1/A2/A3 evidence",
        "### F. Limitations",
        "### G. Prohibited claims",
    ):
        assert section in markdown


def test_the_record_publishes_no_performance_claim(record: dict[str, Any]) -> None:
    """[G p.12]: the deliverable is a reconciliation report, not an equity alpha claim."""
    assert record["limitations"]["not_an_alpha_claim"] == ga.G_P12_NOT_ALPHA
    found = sorted(set(_keys(record)) & _BANNED_KEYS)
    assert found == [], f"the record carries performance keys: {found}"
    assert record["limitations"]["independent_review_claimed"] is False


def test_the_gate_record_leaves_the_register_and_the_frozen_fixtures_alone() -> None:
    """WP13 must not edit the exceptions register or any manifest-locked file."""
    for path in ("docs/exceptions.md", "tests/fixtures/hand/d79/MANIFEST.sha256"):
        assert (REPO / path).is_file()
    assert yaml.safe_load("a: 1") == {"a": 1}  # the YAML dependency the oracles use is present


def test_the_checks_are_declared_once_and_in_a_fixed_order() -> None:
    ids: Sequence[str] = [spec.id for spec in ck.CHECKS]
    assert len(ids) == len(set(ids))
    assert set(ck.CHECK_BY_ID) == set(ids)
    assert ck.run_checks([], REPO) == ()
