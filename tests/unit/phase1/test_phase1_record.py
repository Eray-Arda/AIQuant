"""The Phase-1 record (P6) and shortlist freeze (P3) tests.

Every test builds a synthetic, fixture-scale data root under ``tmp_path`` (three campaign records,
one older-shape record, two named absences and a minimal registry): no test reads ``data/``. The
committed spec, Gate C record, Gate C manifest and exceptions register are read (they are the
artifact's declared inputs and live in the repository).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from aiquant.phase1 import record_cli
from aiquant.phase1.record import (
    ARTIFACT_NAMES,
    REPORTS_SUBDIR,
    Phase1RecordError,
    build_artifacts,
    canonical_bytes,
    check_artifacts,
    open_registry_read_only,
    write_artifacts,
)
from aiquant.search.spec import load_search_spec

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "specs" / "search_spec.yaml"
GATE_C_RECORD = REPO / "reports" / "gate_c" / "gate_c.json"
GATE_C_MANIFEST = REPO / "reports" / "gate_c" / "manifest.json"
EXCEPTIONS = REPO / "docs" / "exceptions.md"

PRE_KLINES = "a" * 64
PRE_WORLD = "b" * 64
POST_KLINES = "c" * 64
POST_WORLD = "d" * 64


def _spec_sha() -> str:
    return load_search_spec(SPEC_PATH).sha256


def _stages(
    *, primary_reaching: int, family_size_m: int, dedup: int, completed: int
) -> list[dict[str, Any]]:
    return [
        {"name": "admission", "reaching": dedup, "passed_to_next": dedup, "rejected": 0},
        {
            "name": "dedup",
            "attempts_logged": dedup,
            "distinct_specifications": dedup,
            "duplicate_attempts": 0,
        },
        {
            "name": "evaluation",
            "evaluations_attempted": max(dedup - 1, 0),
            "evaluations_completed": completed,
            "evaluations_failed": max(dedup - 1 - completed, 0),
        },
        {
            "name": "feasibility_screen",
            "order": 1,
            "reaching": primary_reaching,
            "passed": primary_reaching,
            "rejected": 0,
        },
        {
            "name": "cost_screen",
            "order": 2,
            "reaching": primary_reaching,
            "passed": primary_reaching,
            "rejected": 0,
        },
        {
            "name": "neighborhood_study",
            "order": 3,
            "reaching": primary_reaching,
            "passed": primary_reaching,
            "rejected": 0,
            "neighborhood_evaluations": 1 if primary_reaching else 0,
            "neighborhood_variant_slots": 1 if primary_reaching else 0,
        },
        {
            "name": "primary_test",
            "order": 4,
            "reaching": primary_reaching,
            "family_size_m": family_size_m,
            "frozen_for_validation": 0,
            "not_rejected": primary_reaching,
            "one_sided_alpha": "1/20",
        },
        {
            "name": "freeze_rule",
            "order": 5,
            "reaching": primary_reaching,
            "frozen_for_validation": 0,
        },
        {
            "name": "shortlist_cap",
            "order": 6,
            "reaching": 0,
            "frozen_families": 0,
            "held_for_shortlist_cap": 0,
            "cap": 3,
        },
    ]


def _generator_parameters(klines: str, world_hash: str) -> dict[str, Any]:
    values: dict[str, Any] = {
        "source_klines_manifest": klines,
        "source_funding_manifest": "f" * 64,
        "source_mark_manifest": "9" * 64,
        "source_membership_log": "8" * 64,
        "decision_days": "1371",
        "instruments_eligible": "166",
        "instruments_ranked": "209",
        "tables_world_hash": world_hash,
        "world_kind": "real_panel",
    }
    return {
        "manifest_sha256": "7" * 64,
        "tables_hash": world_hash,
        "values": values,
    }


def _runtime(
    *,
    campaign_seconds: str,
    evaluation_seconds: str,
    panel_seconds: str,
    model_cost: str,
    upper: str,
    failed_rate: str | None,
) -> dict[str, Any]:
    return {
        "campaign_seconds": campaign_seconds,
        "evaluation_seconds": evaluation_seconds,
        "panel_seconds": panel_seconds,
        "model_cost_per_campaign": model_cost,
        "usd_upper_bounds": {"total": upper},
        "model_calls": {
            "proposer": {
                "calls": 1,
                "completion_tokens": 10,
                "prompt_bytes": 20,
                "prompt_tokens": 30,
                "reattempts": 0,
                "refused_calls": 0,
                "usd_measured": "0.001",
            },
            "critic": {
                "calls": 2,
                "completion_tokens": 40,
                "prompt_bytes": 50,
                "prompt_tokens": 60,
                "reattempts": 0,
                "refused_calls": 0,
                "usd_measured": "0.002",
            },
        },
        "failed_job_rate": failed_rate,
        "failed_job_rate_reason": (
            None if failed_rate else "no_evaluation_ran_so_there_is_no_per_evaluation_second"
        ),
        "seconds_per_evaluation": evaluation_seconds,
        "seconds_per_evaluation_reason": None,
        "host_cost": None,
        "host_cost_reason": "this_campaign_path_does_not_measure_this_term",
        "memory_peak_mib": None,
        "memory_peak_mib_reason": "this_campaign_path_does_not_measure_this_term",
        "measured": True,
    }


def _promotion() -> dict[str, Any]:
    return {
        "I_b": 0,
        "R_b": 0,
        "final_decision": None,
        "final_decision_reason": "final_decision_is_phase_1_only",
    }


def _record_0005() -> dict[str, Any]:
    return {
        "campaign_id": "P1-REAL-0005",
        "code_commit": "5" * 40,
        "design": "real_panel",
        "design_role": "real_discovery",
        "world": "W-RD",
        "scale": "frozen",
        "spec_sha256": _spec_sha(),
        "proposer_policy_version": "llm-p1-proposer-v9",
        "critic_version": "llm-p1-critic-v2",
        "budget": {
            "hypothesis_proposals": 2,
            "hypothesis_proposals_admitted": 2,
            "hypothesis_proposals_drawn": 2,
            "hypothesis_proposals_max": 20,
            "hypothesis_proposals_refused_by_ceiling": 0,
            "unique_evaluations_used": 1,
            "unique_evaluations_max": 1000,
        },
        "stages": _stages(primary_reaching=0, family_size_m=0, dedup=2, completed=1),
        "promotion": _promotion(),
        "pipeline_exits": {
            "evaluation_failed:MissingObservationError": 1,
            "feasibility_screen:unresolved_terminal_positions": 1,
        },
        "generator_parameters": _generator_parameters(PRE_KLINES, PRE_WORLD),
        "baseline": {"grid": {"campaign_return_days": 1370}},
        "frozen_families": [],
    }


def _record_0009() -> dict[str, Any]:
    return {
        "campaign_id": "P1-REAL-0009",
        "code_commit": "9" * 40,
        "design": "real_panel",
        "design_role": "real_discovery",
        "world": "W-RD",
        "scale": "frozen",
        "spec_sha256": _spec_sha(),
        "proposer_policy_version": "llm-p1-proposer-v9",
        "critic_version": "llm-p1-critic-v2",
        "budget": {
            "hypothesis_proposals": 3,
            "hypothesis_proposals_admitted": 3,
            "hypothesis_proposals_drawn": 3,
            "hypothesis_proposals_max": 20,
            "hypothesis_proposals_refused_by_ceiling": 0,
            "unique_evaluations_used": 2,
            "unique_evaluations_max": 1000,
        },
        "rounds": {
            "count": 3,
            "stop_reason": "no_progress_two_empty_rounds",
            "per_round": [],
            "admitted": 3,
            "drawn": 3,
            "refused_by_ceiling": 0,
        },
        "stages": _stages(primary_reaching=3, family_size_m=3, dedup=3, completed=2),
        "promotion": _promotion(),
        "pipeline_exits": {
            "compile_refused:DslRefusalError": 1,
            "kept:reached_the_primary_test": 3,
        },
        "generator_parameters": _generator_parameters(POST_KLINES, POST_WORLD),
        "cache": {"world_digest": f"sha256:{'e' * 64}"},
        "baseline": {"grid": {"campaign_return_days": 1370}},
        "frozen_families": [],
        "runtime_cost": _runtime(
            campaign_seconds="10.5",
            evaluation_seconds="7.25",
            panel_seconds="1.5",
            model_cost="0.010",
            upper="0.100",
            failed_rate="0/2",
        ),
    }


def _record_0012() -> dict[str, Any]:
    return {
        "campaign_id": "P1-REAL-0012",
        "code_commit": "2" * 40,
        "design": "real_panel",
        "design_role": "real_discovery",
        "world": "W-RD",
        "scale": "frozen",
        "spec_sha256": _spec_sha(),
        "proposer_policy_version": "llm-p1-proposer-v10",
        "critic_version": "llm-p1-critic-v2",
        "budget": {
            "hypothesis_proposals": 1,
            "hypothesis_proposals_admitted": 1,
            "hypothesis_proposals_drawn": 1,
            "hypothesis_proposals_max": 20,
            "hypothesis_proposals_refused_by_ceiling": 0,
            "unique_evaluations_used": 1,
            "unique_evaluations_max": 1000,
        },
        "rounds": {
            "count": 3,
            "stop_reason": "no_progress_two_empty_rounds",
            "per_round": [],
            "admitted": 1,
            "drawn": 1,
            "refused_by_ceiling": 0,
        },
        "stages": _stages(primary_reaching=1, family_size_m=1, dedup=1, completed=1),
        "promotion": _promotion(),
        "primary_test_evidence": [
            {
                "attempt_id": "P1-REAL-0012-A0002",
                "canonical_hash": "sha256:" + "6" * 64,
                "decision": "not_rejected",
                "family": "trend",
                "family_size_m": 1,
                "holm_adjusted_p": "915/1001",
                "p_value": "915/1001",
            }
        ],
        "pipeline_exits": {"kept:reached_the_primary_test": 1},
        "generator_parameters": _generator_parameters(POST_KLINES, POST_WORLD),
        "cache": {"world_digest": f"sha256:{'e' * 64}"},
        "baseline": {"grid": {"campaign_return_days": 1370}},
        "frozen_families": [],
        "runtime_cost": _runtime(
            campaign_seconds="20.25",
            evaluation_seconds="15.5",
            panel_seconds="2.5",
            model_cost="0.020",
            upper="0.200",
            failed_rate="0/1",
        ),
    }


def _record_0021() -> dict[str, Any]:
    reused = [
        {
            "attempt_id": f"P1-REAL-0021-A{index:04d}",
            "canonical_hash": f"sha256:{str(index) * 64}",
            "prior_attempt_id": f"P1-REAL-0009-A{index:04d}",
            "prior_campaign_id": "P1-REAL-0009",
            "trial_id": f"TR-{str(index) * 16}",
        }
        for index in range(1, 9)
    ]
    return {
        "campaign_id": "P1-REAL-0021",
        "code_commit": "1" * 40,
        "design": "real_panel",
        "design_role": "real_discovery",
        "world": "W-RD",
        "scale": "frozen",
        "spec_sha256": _spec_sha(),
        "proposer_policy_version": "llm-p1-proposer-v10",
        "critic_version": "llm-p1-critic-v2",
        "budget": {
            "hypothesis_proposals": 9,
            "hypothesis_proposals_admitted": 9,
            "hypothesis_proposals_drawn": 9,
            "hypothesis_proposals_max": 20,
            "hypothesis_proposals_refused_by_ceiling": 0,
            "unique_evaluations_used": 0,
            "unique_evaluations_max": 1000,
        },
        "rounds": {
            "count": 3,
            "stop_reason": "no_progress_two_empty_rounds",
            "per_round": [],
            "admitted": 9,
            "drawn": 9,
            "refused_by_ceiling": 0,
        },
        "stages": _stages(primary_reaching=0, family_size_m=0, dedup=0, completed=0),
        "promotion": _promotion(),
        "reuse": {
            "declared": True,
            "evaluations_reused": 8,
            "misses": {
                "no_prior_attempt_of_this_specification": 0,
                "prior_attempt_at_other_inputs": 0,
                "prior_attempt_not_successfully_evaluated": 0,
                "resolutions": 8,
                "reused": 8,
            },
            "reason": None,
            "reused": reused,
        },
        "pipeline_exits": {
            "duplicate:reused_an_evaluated_specification": 8,
            "compile_refused:DslRefusalError": 1,
        },
        "generator_parameters": _generator_parameters(POST_KLINES, POST_WORLD),
        "cache": {"world_digest": f"sha256:{'e' * 64}"},
        "baseline": {"grid": {"campaign_return_days": 1370}},
        "frozen_families": [],
        "runtime_cost": _runtime(
            campaign_seconds="5.75",
            evaluation_seconds="0.000003",
            panel_seconds="0.25",
            model_cost="0.030",
            upper="0.300",
            failed_rate=None,
        ),
    }


def _write_record(root: Path, record: Mapping[str, Any]) -> None:
    directory = root / "reports" / "phase1" / str(record["campaign_id"])
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "record.json").write_bytes(
        json.dumps(dict(record), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    )


def _receipt(
    campaign_id: str, *, klines: str, world_hash: str, manifest_seed: str, release: str
) -> tuple[str, str, str, str, str]:
    decision_table = {
        "world_hash": world_hash,
        "world_id": "W-RD",
        "decisions": 1371,
        "instruments_eligible": 166,
        "instruments_ranked": 209,
    }
    snapshots = [
        "8" * 64 + ":membership_log",
        klines + ":klines_manifest",
        "f" * 64 + ":funding_manifest",
        "9" * 64 + ":mark_manifest",
        _spec_sha() + ":search_spec.yaml",
    ]
    return (
        campaign_id,
        manifest_seed * 64,
        json.dumps(snapshots),
        json.dumps([f"bars_daily:{release}"]),
        json.dumps(decision_table, sort_keys=True),
    )


def _build_registry(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE event (event_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "entity_type TEXT, entity_id TEXT, from_state TEXT, to_state TEXT, "
            "payload_json TEXT, created_at_utc TEXT, code_commit TEXT)"
        )
        connection.execute(
            "CREATE TABLE trial_attempt (attempt_id TEXT PRIMARY KEY, trial_id TEXT, "
            "hypothesis_id TEXT, campaign_id TEXT, canonical_hash TEXT, outcome TEXT, "
            "return_vector INTEGER, evaluation_reused INTEGER, reuses_evaluation_of TEXT, "
            "created_at_utc TEXT, code_commit TEXT)"
        )
        connection.execute(
            "CREATE TABLE campaign_receipt (campaign_id TEXT, snapshot_ids_json TEXT, "
            "release_ids_json TEXT, decision_table_json TEXT, manifest_sha256 TEXT)"
        )
        connection.execute(
            "CREATE TABLE holdout_access_receipt (access_id TEXT, holdout_id TEXT, freeze_id TEXT)"
        )
        campaigns = [
            "P1-REAL-0001",
            "P1-REAL-0005",
            "P1-REAL-0009",
            "P1-REAL-0012",
            "P1-REAL-0014",
            "P1-REAL-0021",
        ]
        for index, campaign_id in enumerate(campaigns):
            connection.execute(
                "INSERT INTO event (entity_type, entity_id, from_state, to_state, "
                "payload_json, created_at_utc, code_commit) VALUES "
                "('campaign', ?, NULL, 'recorded', '{}', ?, ?)",
                (campaign_id, f"2026-10-17T00:00:{index:02d}Z", "e" * 40),
            )
        attempts: list[tuple[str, str, str | None, str, int, int, str | None]] = [
            ("P1-REAL-0005-A0001", "P1-REAL-0005", "5" * 64, "rejected", 1, 0, None),
            ("P1-REAL-0005-A0002", "P1-REAL-0005", "4" * 64, "failed", 0, 0, None),
            ("P1-REAL-0009-A0001", "P1-REAL-0009", "9" * 64, "screened", 1, 0, None),
            ("P1-REAL-0009-A0002", "P1-REAL-0009", "8" * 64, "rejected", 1, 0, None),
            ("P1-REAL-0009-A0003", "P1-REAL-0009", None, "invalid", 0, 0, None),
            ("P1-REAL-0009-A0001-N00", "P1-REAL-0009", "7" * 64, "screened", 1, 0, None),
            ("P1-REAL-0012-A0002", "P1-REAL-0012", "6" * 64, "screened", 1, 0, None),
        ]
        attempts.extend(
            (
                f"P1-REAL-0021-A{index:04d}",
                "P1-REAL-0021",
                str(index) * 64,
                "duplicate",
                0,
                1,
                "P1-REAL-0009-A0001",
            )
            for index in range(1, 9)
        )
        attempts.append(("P1-REAL-0021-A0009", "P1-REAL-0021", None, "invalid", 0, 0, None))
        for attempt in attempts:
            attempt_id, campaign_id, canonical_hash, outcome, running, reused, prior = attempt
            connection.execute(
                "INSERT INTO trial_attempt (attempt_id, trial_id, hypothesis_id, campaign_id, "
                "canonical_hash, outcome, return_vector, evaluation_reused, reuses_evaluation_of, "
                "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attempt_id,
                    "TR-" + attempt_id[-8:],
                    "HYP-trend",
                    campaign_id,
                    canonical_hash,
                    outcome,
                    running,
                    reused,
                    prior,
                    "2026-10-17T00:00:00Z",
                    "e" * 40,
                ),
            )
            if running:
                connection.execute(
                    "INSERT INTO event (entity_type, entity_id, from_state, to_state, "
                    "payload_json, created_at_utc, code_commit) VALUES "
                    "('attempt', ?, 'queued', 'running', '{}', ?, ?)",
                    (attempt_id, "2026-10-17T00:00:00Z", "e" * 40),
                )
        receipts = [
            _receipt(
                "P1-REAL-0001",
                klines=PRE_KLINES,
                world_hash=PRE_WORLD,
                manifest_seed="3",
                release="x",
            ),
            _receipt(
                "P1-REAL-0005",
                klines=PRE_KLINES,
                world_hash=PRE_WORLD,
                manifest_seed="5",
                release="x",
            ),
            _receipt(
                "P1-REAL-0009",
                klines=POST_KLINES,
                world_hash=POST_WORLD,
                manifest_seed="9",
                release="y",
            ),
            _receipt(
                "P1-REAL-0012",
                klines=POST_KLINES,
                world_hash=POST_WORLD,
                manifest_seed="2",
                release="y",
            ),
            _receipt(
                "P1-REAL-0021",
                klines=POST_KLINES,
                world_hash=POST_WORLD,
                manifest_seed="1",
                release="y",
            ),
        ]
        connection.executemany(
            "INSERT INTO campaign_receipt (campaign_id, manifest_sha256, snapshot_ids_json, "
            "release_ids_json, decision_table_json) VALUES (?, ?, ?, ?, ?)",
            receipts,
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def fixture(tmp_path: Path) -> dict[str, Path]:
    """A synthetic read-only data root, a registry and a fresh reports directory."""
    data_root = tmp_path / "data"
    (data_root / "reports" / "phase1").mkdir(parents=True)
    for record in (_record_0005(), _record_0009(), _record_0012(), _record_0021()):
        _write_record(data_root, record)
    _build_registry(data_root / "registry.sqlite")
    return {
        "data_root": data_root,
        "reports_dir": tmp_path / "reports",
        "registry": data_root / "registry.sqlite",
    }


def _build(fixture: dict[str, Path]):
    return build_artifacts(
        data_root=fixture["data_root"],
        reports_dir=fixture["reports_dir"],
        spec_path=SPEC_PATH,
        gate_c_record_path=GATE_C_RECORD,
        gate_c_manifest_path=GATE_C_MANIFEST,
        exceptions_path=EXCEPTIONS,
    )


def _snapshot(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_two_runs_are_byte_identical_and_check_passes(fixture: dict[str, Path]) -> None:
    first = _build(fixture)
    second = _build(fixture)
    assert first.files == second.files
    assert first.content_failures == ()
    directories = write_artifacts(first, fixture["reports_dir"])
    assert [path.name for path in directories] == list(ARTIFACT_NAMES)
    assert check_artifacts(second, fixture["reports_dir"]) == ()
    # A tampered artifact is caught.
    tampered = fixture["reports_dir"] / REPORTS_SUBDIR.name / "phase1_record.json"
    tampered.write_bytes(tampered.read_bytes() + b" ")
    assert check_artifacts(second, fixture["reports_dir"]) == (
        "phase1_record.json: bytes differ from the regeneration",
    )


def test_the_cli_writes_then_checks(
    fixture: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    args = [
        "--data-root",
        str(fixture["data_root"]),
        "--reports-dir",
        str(fixture["reports_dir"]),
        "--spec",
        str(SPEC_PATH),
        "--gate-c-record",
        str(GATE_C_RECORD),
        "--gate-c-manifest",
        str(GATE_C_MANIFEST),
        "--exceptions",
        str(EXCEPTIONS),
    ]
    assert record_cli.main(["--command", "record", *args]) == 0
    first_output = capsys.readouterr().out
    assert "content assertions: passed" in first_output
    assert record_cli.main(["--check", *args]) == 0
    second_output = capsys.readouterr().out
    assert "check: all artifacts match the regeneration" in second_output


def test_every_record_on_disk_appears_and_missing_campaigns_are_named(
    fixture: dict[str, Path],
) -> None:
    artifacts = _build(fixture)
    record = artifacts.record
    chain = record["chain"]
    assert chain["registered_campaigns"] == 6
    assert chain["records_present"] == 4
    assert [row["campaign_id"] for row in chain["campaigns"]] == [
        "P1-REAL-0005",
        "P1-REAL-0009",
        "P1-REAL-0012",
        "P1-REAL-0021",
    ]
    missing = {row["campaign_id"]: row for row in chain["campaigns_without_record"]}
    assert set(missing) == {"P1-REAL-0001", "P1-REAL-0014"}
    assert all(missing[campaign]["reason"] for campaign in missing)
    assert missing["P1-REAL-0001"]["registry"]["receipt_manifest_sha256"] == "3" * 64
    assert missing["P1-REAL-0014"]["registry"]["receipt_manifest_sha256"] is None
    promotions = record["verdict"]["promotions"]
    assert promotions["campaigns_without_record"] == ["P1-REAL-0001", "P1-REAL-0014"]
    assert promotions["campaigns_without_record_attempt_rows"] == {
        "P1-REAL-0001": 0,
        "P1-REAL-0014": 0,
    }
    assert promotions["campaigns_without_record_reason"]
    older = chain["older_shape"]
    assert older["rounds_absent"] == ["P1-REAL-0005"]
    assert older["runtime_cost_absent"] == ["P1-REAL-0005"]
    assert older["reuse_absent"] == ["P1-REAL-0005", "P1-REAL-0009", "P1-REAL-0012"]
    assert older["primary_test_evidence_absent"] == [
        "P1-REAL-0005",
        "P1-REAL-0009",
        "P1-REAL-0021",
    ]
    # Every primary-test evidence row from the records appears.
    source_rows: list[tuple[str, str]] = []
    source_p_values: set[str] = set()
    for campaign in chain["campaigns"]:
        rows = campaign["primary_test_evidence"]
        if isinstance(rows, list):
            source_rows.extend(
                (str(campaign["campaign_id"]), str(row["attempt_id"])) for row in rows
            )
            source_p_values.update(str(row["p_value"]) for row in rows)
    artifact_rows = {
        (row["campaign_id"], row["attempt_id"]) for row in record["primary_test_evidence"]["rows"]
    }
    assert artifact_rows == set(source_rows)
    assert set(record["primary_test_evidence"]["p_value_set"]) == source_p_values
    # 0009's three arrivals predate the evidence field; 0012's one row carries its numbers.
    evidence = record["primary_test_evidence"]
    assert evidence["arrival_total"] == 4
    assert evidence["recorded_rows"] == 1
    assert evidence["arrivals_without_p_values"] == [
        {
            "campaign_id": "P1-REAL-0009",
            "count": 3,
            "reason": (
                "the record predates the primary_test_evidence field (D167); "
                "the three p-values existed only in memory"
            ),
        }
    ]
    # The old-shape record's absent blocks are named, never zero.
    old = next(row for row in chain["campaigns"] if row["campaign_id"] == "P1-REAL-0005")
    assert old["rounds"] is None
    assert old["rounds_reason"]
    assert old["runtime_cost"] is None
    assert old["runtime_cost_reason"]
    assert old["reuse"] is None
    assert old["reuse_reason"]
    assert old["primary_test_evidence"] is None
    assert old["primary_test_evidence_reason"] == "no candidate reached the primary test"
    assert record["content_assertions"]["passed"] is True


def test_the_shortlist_freeze_is_empty_and_cites_the_rule_and_cap(
    fixture: dict[str, Path],
) -> None:
    artifacts = _build(fixture)
    freeze = artifacts.freeze
    spec = load_search_spec(SPEC_PATH)
    assert freeze["qualifying_families"] == []
    assert freeze["frozen_selection"] == []
    assert freeze["reason"] == "no candidate reached `frozen_for_validation` in any campaign"
    rule = freeze["selection_rule"]
    assert rule["path"] == "promotion.shortlist_cap_selection_rule"
    assert rule["value"] == spec.value("promotion.shortlist_cap_selection_rule")
    assert rule["source"] == "specs/search_spec.yaml promotion.shortlist_cap_selection_rule"
    assert rule["spec_source"]
    assert freeze["shortlist_cap"]["value"] == 3
    assert freeze["shortlist_cap"]["path"] == "promotion.shortlist_cap_families"
    assert freeze["shortlist_cap"]["spec_source"]
    assert freeze["holdout"]["read"] is False
    assert freeze["holdout"]["status"] == "never_used"
    assert freeze["holdout"]["receipt_count"] == 0
    assert freeze["holdout"]["used"] == 0
    assert "does not occur for an empty shortlist" in freeze["holdout"]["statement"]
    assert "remains unused" in freeze["holdout"]["statement"]
    assert freeze["evidence"]["campaigns_without_record"] == ["P1-REAL-0001", "P1-REAL-0014"]
    assert freeze["evidence"]["campaigns_without_record_attempt_rows"] == {
        "P1-REAL-0001": 0,
        "P1-REAL-0014": 0,
    }
    payload = {key: value for key, value in freeze.items() if key != "content_sha256"}
    assert freeze["content_sha256"] == hashlib.sha256(canonical_bytes(payload)).hexdigest()
    assert artifacts.record["freeze"] == freeze


def test_generation_writes_only_under_reports_phase1(fixture: dict[str, Path]) -> None:
    watched = [fixture["data_root"], REPO / "reports" / "gate_c"]
    watched_files = [SPEC_PATH, EXCEPTIONS]
    before = {str(root): _snapshot(root) for root in watched}
    before_files = {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in watched_files
    }
    artifacts = _build(fixture)
    write_artifacts(artifacts, fixture["reports_dir"])
    after = {str(root): _snapshot(root) for root in watched}
    after_files = {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in watched_files
    }
    assert before == after
    assert before_files == after_files
    written = sorted(
        path.relative_to(fixture["reports_dir"]).as_posix()
        for path in fixture["reports_dir"].rglob("*")
        if path.is_file()
    )
    assert written == sorted(f"phase1/{name}" for name in ARTIFACT_NAMES)


def test_an_unrecognised_record_directory_refuses_typed(fixture: dict[str, Path]) -> None:
    unexpected = fixture["data_root"] / "reports" / "phase1" / "NOT-A-CAMPAIGN"
    unexpected.mkdir()
    (unexpected / "record.json").write_bytes(b"{}")
    with pytest.raises(Phase1RecordError, match="SCHEMA_ERROR"):
        _build(fixture)


def test_the_registry_connection_is_read_only(fixture: dict[str, Path]) -> None:
    connection = open_registry_read_only(fixture["registry"])
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("CREATE TABLE forbidden_write (value INTEGER)")
    finally:
        connection.close()


def test_the_certified_pins_are_copied_not_moved(fixture: dict[str, Path]) -> None:
    artifacts = _build(fixture)
    gate_record = json.loads(GATE_C_RECORD.read_text(encoding="utf-8"))
    gate_manifest = json.loads(GATE_C_MANIFEST.read_text(encoding="utf-8"))
    pins = artifacts.record["certified_pins"]
    assert pins["spec_sha256"] == load_search_spec(SPEC_PATH).sha256
    assert pins["gate_c_spec_sha256"] == gate_record["spec"]["sha256"]
    assert pins["gate_c_spec_sha256"] == gate_manifest["spec_sha256"]
    assert pins["gate_c_record_sha256"] == hashlib.sha256(GATE_C_RECORD.read_bytes()).hexdigest()
    assert pins["campaigns_reaching_primary_test"] == 0
    assert pins["certified_neighborhood_size"] == 0
    assert {row["bound_upper_95"] for row in pins["certified_bound_per_design"]} == {
        "0.0295130496070399"
    }
    assert artifacts.record["bound_scope_d168"]["no_promotion_claim_rests_on_a_bound"] is True
    assert artifacts.record["bound_scope_d168"]["matched_null"]["harness_run"] is False
    assert artifacts.record["holdout"]["reservation"]["status"] == "never_used"
    # The certified artifacts are not rewritten by the build.
    assert gate_manifest["spec_status"] == "FROZEN_v4"


def test_the_accounting_is_the_registry_measurement(fixture: dict[str, Path]) -> None:
    artifacts = _build(fixture)
    accounting = artifacts.record["accounting"]
    assert accounting["attempts"]["total"] == 16
    assert accounting["attempts"]["proposals"] == 15
    assert accounting["attempts"]["neighborhood_slots"] == 1
    unique = accounting["unique_evaluated_specifications"]
    assert unique["proposals"] == 4
    assert unique["neighborhood_slots"] == 1
    assert unique["union"] == 5
    assert unique["proposals_complete_tape"] == 3
    assert unique["proposals_before_complete_tape"] == 1
    assert accounting["reuse_hits"]["registry_rows"] == 8
    assert accounting["reuse_hits"]["record_sum"] == 8
    assert accounting["campaign_draws"]["registry_proposal_attempt_rows"] == 15
    ceiling = accounting["ceiling_arithmetic"]
    assert ceiling["unique_evaluations_ceiling_over_recorded_campaigns"] == 4000
    assert ceiling["unique_evaluations_used_sum"] == 4
    assert ceiling["spec_ceilings"]["search.hypotheses_max"] == 20
    assert ceiling["spec_ceilings"]["search.unique_evaluations_max"] == 1000
    assert ceiling["spec_ceilings"]["search.expression_depth_max"] == 4
    assert ceiling["spec_ceilings"]["search.tunable_parameters_max"] == 2
    assert ceiling["campaigns_without_budget_block"] == ["P1-REAL-0001", "P1-REAL-0014"]
    runtime = artifacts.record["runtime_cost"]
    assert runtime["terms"]["campaign_seconds"]["sum"] == "36.50"
    assert runtime["terms"]["evaluation_seconds"]["sum"] == "22.750003"
    assert runtime["terms"]["model_cost_usd"]["sum"] == "0.060"
    assert runtime["terms"]["usd_upper_bound_total"]["sum"] == "0.600"
    assert runtime["records_without_measured_block"]["campaign_ids"] == ["P1-REAL-0005"]
    assert artifacts.record["exhaustion"]["campaign_id"] == "P1-REAL-0021"
    assert "reused: 8" in artifacts.record["exhaustion"]["quote"]
    assert artifacts.record["data_version"]["transition"]["between"] == [
        "P1-REAL-0005",
        "P1-REAL-0009",
    ]
