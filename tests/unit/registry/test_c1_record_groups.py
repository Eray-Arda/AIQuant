"""C1 acceptance: the six `[G p.26]` record groups round-trip, and result arrays never vanish.

The round trip is the fixture's: every required field of a group's verbatim cell is present or
explicitly ``null`` **with a reason**, and the set of dotted null paths equals the declared reason
paths exactly (`02_record_groups.yaml`). The array cases are the fixture's three integrity failures.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.codes import RESULTS_UNREADABLE_MARKER, RefusalCode
from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.registry.trials import (
    RECORD_GROUPS,
    ArrayPointer,
    AttemptRecord,
    RecordGroupError,
    ResultArrayStore,
    ResultsUnreadableError,
    array_integrity,
    counts,
    insert_group_row,
    iter_result_arrays,
    null_paths,
    record_attempt,
    record_campaign,
    record_result_array,
    validate_group_row,
)

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
HASH_S1 = "837417f9c27f3fadab965b1427b23b047ecb68c95c5e58efe27c3c330b488e5d"
CLOCK = datetime(2026, 10, 11, 9, 0, 46, tzinfo=UTC)


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)


def _stored_row(registry: Registry, table: str, row_id: int) -> dict[str, Any]:
    # S608 false positive: `table` is one of the fixture's own planned_table values.
    statement = f"SELECT row_json, null_reasons_json FROM {table} WHERE row_id = ?"  # noqa: S608
    row = registry._conn.execute(statement, (row_id,)).fetchone()
    return {
        "row": json.loads(str(row["row_json"])),
        "null_reasons": json.loads(str(row["null_reasons_json"])),
    }


@pytest.mark.parametrize("group_index", range(1, 7))
def test_six_groups_round_trip(
    c1: dict[str, dict[str, Any]], group_index: int, tmp_path: Path
) -> None:
    """Every worked row of ``02`` stored and read back byte-for-byte, with its declared reasons."""
    group = c1["02_record_groups"]["groups"][group_index - 1]
    worked = group["worked_row"]
    reasons = group["null_reasons"]
    assert group["group_index"] == group_index
    assert RECORD_GROUPS[group_index - 1].planned_table == group["planned_table"]
    assert RECORD_GROUPS[group_index - 1].guide_verbatim == group["guide_verbatim"]
    assert list(RECORD_GROUPS[group_index - 1].required_fields) == group["required_fields"]
    validate_group_row(RECORD_GROUPS[group_index - 1], worked, reasons)

    registry = _registry(tmp_path)
    try:
        example = c1["02_record_groups"]["worked_example"]
        row_id = insert_group_row(
            registry,
            group_index=group_index,
            attempt_id=worked.get("attempt_id", example["attempt_id"]),
            campaign_id=worked.get("campaign_id", example["campaign_id"]),
            row=worked,
            null_reasons=reasons,
            code_commit=COMMIT,
            trial_id=example["trial_id"],
            hypothesis_id=example["hypothesis_id"],
        )
        stored = _stored_row(registry, group["planned_table"], row_id)
        assert stored["row"] == worked
        assert stored["null_reasons"] == reasons
        assert canonical_json(stored["row"]) == json.dumps(
            worked, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
    finally:
        registry.close()


def test_null_walk_is_equality_not_containment(c1: dict[str, dict[str, Any]]) -> None:
    """A reason for a present value, or a null without one, both refuse."""
    group = RECORD_GROUPS[0]
    worked = c1["02_record_groups"]["groups"][0]["worked_row"]
    reasons = c1["02_record_groups"]["groups"][0]["null_reasons"]
    # A reason declared for a value that is present.
    with pytest.raises(RecordGroupError, match="null paths"):
        validate_group_row(group, worked, {**reasons, "family": "no_predecessor"})
    # A null with no reason.
    with pytest.raises(RecordGroupError, match="null paths"):
        validate_group_row(group, worked, {})
    # A reason outside the closed vocabulary.
    with pytest.raises(RecordGroupError, match="unknown reason code"):
        validate_group_row(group, worked, {"parent_ids": "because"})


def test_null_paths_use_list_indices(c1: dict[str, dict[str, Any]]) -> None:
    """The dotted-path shape the fixture pins (``gate_values[3].verdict``)."""
    group5 = c1["02_record_groups"]["groups"][4]
    paths = null_paths(group5["worked_row"])
    assert tuple(sorted(paths)) == tuple(sorted(group5["null_reasons"]))
    assert "gate_values[3].verdict" in paths
    group6 = c1["02_record_groups"]["groups"][5]
    assert "status_transitions[0].from_state" in null_paths(group6["worked_row"])
    assert len(group5["null_cases"]) == 1
    assert [len(g["null_cases"]) for g in c1["02_record_groups"]["groups"]] == [1, 1, 1, 3, 1, 3]
    assert sum(len(g["null_cases"]) for g in c1["02_record_groups"]["groups"]) == 10


def test_group4_carries_the_two_plan_extras(c1: dict[str, dict[str, Any]]) -> None:
    """The row has the eight `[G p.26]` fields plus the plan extras and the digest."""
    group = c1["02_record_groups"]["groups"][3]
    worked = group["worked_row"]
    assert set(group["required_fields"]) <= set(worked)
    assert {"proposer_policy_version", "response_digest"} <= set(worked)
    assert hashlib.sha256(worked["response"].encode()).hexdigest() == worked["response_digest"]
    assert worked["seed"] == 20261011


def test_group5_pointer_objects_address_one_artefact(c1: dict[str, dict[str, Any]]) -> None:
    """The two pointer columns of the Results cell address one file, two columns."""
    worked = c1["02_record_groups"]["groups"][4]["worked_row"]
    gross, net = worked["daily_gross_returns"], worked["daily_net_returns"]
    assert gross["path"] == net["path"]
    assert gross["sha256"] == net["sha256"]
    assert gross["row_count"] == net["row_count"] == 3
    assert gross["calendar_version"] == net["calendar_version"] == "cal-v1"
    assert (gross["column"], net["column"]) == ("gross_return", "net_return")
    text = c1["02_record_groups"]["groups"][4]["artefact_content_exact"]
    assert len(text.encode()) == 118
    assert hashlib.sha256(text.encode()).hexdigest() == gross["sha256"]


def test_result_array_integrity_cases(c1: dict[str, dict[str, Any]]) -> None:
    """The fixture's three cases through the verdict function the loader uses."""
    block = c1["02_record_groups"]["result_array_integrity"]
    text = c1["02_record_groups"]["groups"][4]["artefact_content_exact"]
    assert hashlib.sha256(text[:100].encode()).hexdigest() == block["cases"][0]["observed_sha256"]
    seen = {"RESULTS_UNREADABLE"}
    for case in block["cases"]:
        verdict = array_integrity(
            recorded_sha256=case["recorded_sha256"],
            recorded_row_count=case["recorded_row_count"],
            observed_sha256=case["observed_sha256"],
            observed_bytes=case["observed_bytes"],
            observed_row_count=(3 if case["case"] == "row_count_mismatch" else None),
        )
        assert not verdict.ok, case["case"]
        assert verdict.code is RefusalCode.RESULTS_UNREADABLE
        assert verdict.trial_marker == RESULTS_UNREADABLE_MARKER
        assert str(verdict.code) in seen
    assert len(block["cases"]) == 3
    # A matching array is not flagged.
    good = array_integrity(
        recorded_sha256=block["cases"][0]["recorded_sha256"],
        recorded_row_count=3,
        observed_sha256=block["cases"][0]["recorded_sha256"],
        observed_bytes=118,
        observed_row_count=3,
    )
    assert good.ok
    assert good.code is None
    assert good.trial_marker is None


def test_a_torn_or_rewritten_array_is_recorded_and_raised(tmp_path: Path) -> None:
    """A real Parquet array, tampered two ways: refused, marked, and excluded from analyzable."""
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-1", code_commit=COMMIT)
        record_attempt(
            registry,
            AttemptRecord(
                attempt_id="ATT-1",
                hypothesis_id="HYP-1",
                campaign_id="CAMP-1",
                outcome="completed",
                canonical_hash=HASH_S1,
                trial_id="TR-1",
                return_vector=True,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        store = ResultArrayStore(registry, tmp_path / "data")
        pointers = record_result_array(
            store,
            attempt_id="ATT-1",
            trial_id="TR-1",
            campaign_id="CAMP-1",
            dates=("2024-06-03", "2024-06-04", "2024-06-05"),
            gross_returns=("0.001234", "0.000321", "-0.000456"),
            net_returns=("0.001134", "0.000221", "-0.000556"),
            calendar_version="cal-v1",
            code_commit=COMMIT,
        )
        net = pointers["net_return"]
        assert store.read(net, code_commit=COMMIT) == (
            ("2024-06-03", "0.001134"),
            ("2024-06-04", "0.000221"),
            ("2024-06-05", "-0.000556"),
        )
        assert net.as_database_pointer() == {
            "path": str(tmp_path / "data" / "CAMP-1" / "ATT-1_net_return.parquet"),
            "sha256": net.sha256,
            "row_count": 3,
            "column": "net_return",
            "calendar_version": "cal-v1",
        }
        assert counts(registry, "CAMP-1").statistically_analyzable_trials == 1

        # 1. a torn array (truncated bytes)
        path = Path(net.path)
        original = path.read_bytes()
        path.write_bytes(original[: len(original) // 2])
        with pytest.raises(ResultsUnreadableError) as exc:
            store.read(net, code_commit=COMMIT)
        assert exc.value.code is RefusalCode.RESULTS_UNREADABLE

        # 2. a rewound array whose bytes are not the recorded ones
        path.write_bytes(original + b"\x00")
        with pytest.raises(ResultsUnreadableError):
            store.read(net, code_commit=COMMIT)
    finally:
        registry.close()

    # The trial keeps its attempt and its unique evaluation; it is excluded from analyzable only.
    check = _registry(tmp_path)
    try:
        taxonomy = counts(check, "CAMP-1")
        assert taxonomy.attempts == 1
        assert taxonomy.unique_evaluated_specifications == 1
        assert taxonomy.statistically_analyzable_trials == 0
        assert taxonomy.results_unreadable_trials == 1
        markers = check._conn.execute(
            "SELECT code, trial_marker, trial_id FROM result_array_integrity"
        ).fetchall()
        assert len(markers) == 2
        for marker in markers:
            assert str(marker["code"]) == RefusalCode.RESULTS_UNREADABLE
            assert str(marker["trial_marker"]) == RESULTS_UNREADABLE_MARKER
            assert str(marker["trial_id"]) == "TR-1"
    finally:
        check.close()


def test_every_evaluated_candidate_retains_its_array(tmp_path: Path) -> None:
    """No delete path exists: a losing candidate's array is still stored and readable."""
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-1", code_commit=COMMIT)
        for index, outcome in enumerate(("completed", "completed", "failed")):
            attempt = f"ATT-{index}"
            record_attempt(
                registry,
                AttemptRecord(
                    attempt_id=attempt,
                    hypothesis_id="HYP-1",
                    campaign_id="CAMP-1",
                    outcome=outcome,
                    canonical_hash=HASH_S1,
                    trial_id=f"TR-{index}",
                    return_vector=outcome == "completed",
                ),
                state_sequence=("proposed", "queued", "running", outcome),
                code_commit=COMMIT,
            )
            store = ResultArrayStore(registry, tmp_path / "data")
            pointers = record_result_array(
                store,
                attempt_id=attempt,
                trial_id=f"TR-{index}",
                campaign_id="CAMP-1",
                dates=("2024-06-03",),
                gross_returns=("0.1",),
                net_returns=("0.09",),
                calendar_version="cal-v1",
                code_commit=COMMIT,
            )
            for pointer in pointers.values():
                assert Path(pointer.path).is_file()
        arrays = list(iter_result_arrays(registry, "CAMP-1"))
        assert len(arrays) == 6
        assert all(Path(pointer.path).is_file() for pointer in arrays)
    finally:
        registry.close()


def test_recording_the_same_array_twice_is_refused(tmp_path: Path) -> None:
    """The pointer table is append-only, so nothing is overwritten."""
    registry = _registry(tmp_path)
    try:
        store = ResultArrayStore(registry, tmp_path / "data")
        arguments: dict[str, Any] = {
            "attempt_id": "ATT-1",
            "trial_id": "TR-1",
            "campaign_id": "CAMP-1",
            "column_name": "net_return",
            "dates": ("2024-06-03",),
            "values": ("0.09",),
            "calendar_version": "cal-v1",
            "code_commit": COMMIT,
        }
        store.record(**arguments)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store.record(**arguments)
    finally:
        registry.close()


def test_array_arguments_are_validated(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        store = ResultArrayStore(registry, tmp_path / "data")
        common: dict[str, Any] = {
            "attempt_id": "ATT-1",
            "trial_id": "TR-1",
            "campaign_id": "CAMP-1",
            "column_name": "net_return",
            "dates": ("2024-06-03",),
            "values": ("0.09",),
            "calendar_version": "cal-v1",
            "code_commit": COMMIT,
        }
        with pytest.raises(ValueError, match="column_name must be one of"):
            store.record(**{**common, "column_name": "close"})
        with pytest.raises(ValueError, match="dates but"):
            store.record(**{**common, "values": ("0.1", "0.2")})
        with pytest.raises(ValueError, match="empty array is not stored"):
            store.record(**{**common, "dates": (), "values": ()})
        with pytest.raises(ValueError, match="decimal strings"):
            store.record(**{**common, "values": (0.09,)})
    finally:
        registry.close()


def test_a_rewound_pointer_that_has_no_file_is_refused(tmp_path: Path) -> None:
    """A pointer whose file disappeared is a refusal, never an empty read."""
    registry = _registry(tmp_path)
    try:
        store = ResultArrayStore(registry, tmp_path / "data")
        pointer = store.record(
            attempt_id="ATT-1",
            trial_id="TR-1",
            campaign_id="CAMP-1",
            column_name="net_return",
            dates=("2024-06-03",),
            values=("0.09",),
            calendar_version="cal-v1",
            code_commit=COMMIT,
        )
        Path(pointer.path).unlink()
        with pytest.raises(ResultsUnreadableError, match="does not match its pointer"):
            store.read(pointer, code_commit=COMMIT)
        assert isinstance(pointer, ArrayPointer)
    finally:
        registry.close()
