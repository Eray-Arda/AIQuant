"""The D180 hypothesis/specification writers: exact rows, append-only, typed refusals.

Guide basis: [G p.26] group 1 ("Attempt/trial/hypothesis/campaign IDs, parent IDs, family,
mechanism, expected sign, falsification condition"), group 2 ("Original proposal, canonical DSL,
parameters, portfolio rule, code commit, compiler version") and "State transitions are
append-only". The writers insert one row through the registry's transaction; the schema's own
triggers refuse UPDATE and DELETE. Declared parameters are exact fraction text
(``aiquant.runs.numbers.fraction_text``); a float is never accepted.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.registry.trials import (
    HYPOTHESIS_REQUIRED_KEYS,
    SPECIFICATION_REQUIRED_KEYS,
    HypothesisRecord,
    RecordRowError,
    TrialSpecificationRecord,
    record_hypothesis,
    record_trial_specification,
)
from aiquant.runs.numbers import fraction_text

COMMIT = "dddddddddddddddddddddddddddddddddddddddd"
CLOCK = datetime(2026, 10, 17, 12, 0, 0, tzinfo=UTC)
HASH = "ab" * 32

CARD: dict[str, dict[str, object]] = {
    "what_is_predicted": {"value": "momentum persists", "null_reason": None},
    "why_the_effect_might_exist": {
        "value": None,
        "null_reason": "the model gave no mechanism",
    },
}


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)


def _hypothesis_row() -> dict[str, object]:
    return {
        "attempt_id": "P1-REAL-0001-A0001",
        "campaign_id": "P1-REAL-0001",
        "hypothesis_id": "HYP-trend",
        "family": "trend",
        "variant_name": "trend_w7",
        "card": CARD,
        "declared_windows_days": [7],
        "declared_parameters": {"half_life_days": fraction_text(Fraction(7, 2))},
    }


def _hypothesis_record(**overrides: object) -> HypothesisRecord:
    values: dict[str, Any] = {
        "attempt_id": "P1-REAL-0001-A0001",
        "hypothesis_id": "HYP-trend",
        "campaign_id": "P1-REAL-0001",
        "trial_id": "TR-0123456789abcdef",
        "row_json": _hypothesis_row(),
        "null_reasons_json": {
            "card.why_the_effect_might_exist.value": "the model gave no mechanism"
        },
    }
    values.update(overrides)
    return HypothesisRecord(**values)


def _specification_row(*, compiled: bool = True) -> dict[str, object]:
    row: dict[str, object] = {
        "attempt_id": "P1-REAL-0001-A0001",
        "campaign_id": "P1-REAL-0001",
        "family": "trend",
        "variant_name": "trend_w7",
        "canonical_dsl": "strategy: trend_v1\nscore: momentum(close, days=7)",
        "original_proposal": "strategy: trend_v1\nscore: momentum(close, days=7)",
        "declared_windows_days": [7],
        "declared_parameters": {"half_life_days": fraction_text(Fraction(7, 2))},
        "compiled": compiled,
    }
    if not compiled:
        row["refusal_code"] = "DslRefusalError"
    return row


def _specification_record(*, compiled: bool = True) -> TrialSpecificationRecord:
    return TrialSpecificationRecord(
        attempt_id="P1-REAL-0001-A0001",
        campaign_id="P1-REAL-0001",
        canonical_hash=HASH if compiled else None,
        trial_id="TR-0123456789abcdef" if compiled else None,
        row_json=_specification_row(compiled=compiled),
        null_reasons_json={},
    )


def test_a_hypothesis_row_round_trips_through_canonical_json(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        record = _hypothesis_record()
        row_id = record_hypothesis(registry, record, code_commit=COMMIT)
        stored = registry._conn.execute(
            "SELECT attempt_id, trial_id, hypothesis_id, campaign_id, row_json, "
            "null_reasons_json, created_at_utc, code_commit FROM hypothesis WHERE row_id = ?",
            (row_id,),
        ).fetchone()
        assert stored is not None
        assert tuple(stored)[:4] == (
            "P1-REAL-0001-A0001",
            "TR-0123456789abcdef",
            "HYP-trend",
            "P1-REAL-0001",
        )
        assert stored["created_at_utc"] == "2026-10-17T12:00:00.000000Z"
        assert stored["code_commit"] == COMMIT
        body = json.loads(str(stored["row_json"]))
        assert body == _hypothesis_row()
        assert str(stored["row_json"]) == canonical_json(_hypothesis_row())
        assert str(stored["null_reasons_json"]) == canonical_json(record.null_reasons_json)
    finally:
        registry.close()


def test_a_specification_row_round_trips_with_its_hash_or_its_refusal(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        compiled_id = record_trial_specification(
            registry, _specification_record(compiled=True), code_commit=COMMIT
        )
        refused_id = record_trial_specification(
            registry, _specification_record(compiled=False), code_commit=COMMIT
        )
        rows = {
            int(row["row_id"]): row
            for row in registry._conn.execute(
                "SELECT row_id, attempt_id, trial_id, campaign_id, canonical_hash, row_json "
                "FROM trial_specification"
            )
        }
        compiled = rows[compiled_id]
        assert compiled["canonical_hash"] == HASH
        assert compiled["trial_id"] == "TR-0123456789abcdef"
        assert json.loads(str(compiled["row_json"]))["canonical_dsl"] == (
            "strategy: trend_v1\nscore: momentum(close, days=7)"
        )
        refused = rows[refused_id]
        assert refused["canonical_hash"] is None
        assert refused["trial_id"] is None
        body = json.loads(str(refused["row_json"]))
        assert body["compiled"] is False
        assert body["refusal_code"] == "DslRefusalError"
    finally:
        registry.close()


@pytest.mark.parametrize("table", ["hypothesis", "trial_specification"])
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_the_append_only_triggers_refuse_update_and_delete(
    tmp_path: Path, table: str, operation: str
) -> None:
    registry = _registry(tmp_path)
    try:
        if table == "hypothesis":
            row_id = record_hypothesis(registry, _hypothesis_record(), code_commit=COMMIT)
        else:
            row_id = record_trial_specification(
                registry, _specification_record(), code_commit=COMMIT
            )
        statement = (
            f"UPDATE {table} SET row_json = '{{}}' WHERE row_id = ?"  # noqa: S608 - literal name
            if operation == "update"
            else f"DELETE FROM {table} WHERE row_id = ?"  # noqa: S608 - literal name
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            registry._conn.execute(statement, (row_id,))
        # the row is still there: the trigger aborted the statement, it did not run it
        count = registry._conn.execute(
            f"SELECT count(*) FROM {table} WHERE row_id = ?",  # noqa: S608 - literal table name
            (row_id,),
        ).fetchone()[0]
        assert int(count) == 1
    finally:
        registry.close()


def test_a_row_id_collision_is_refused_instead_of_replaced(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        row_id = record_hypothesis(registry, _hypothesis_record(), code_commit=COMMIT)
        columns = (
            "row_id, attempt_id, trial_id, hypothesis_id, campaign_id, row_json, "
            "null_reasons_json, created_at_utc, code_commit"
        )
        values = (
            row_id,
            "P1-REAL-0002-A0001",
            None,
            "HYP-trend",
            "P1-REAL-0002",
            "{}",
            "{}",
            "2026-10-17T12:00:00.000000Z",
            COMMIT,
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            registry._conn.execute(
                f"INSERT INTO hypothesis ({columns}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608
                values,
            )
    finally:
        registry.close()


def test_required_keys_are_refused_with_a_typed_code() -> None:
    row = _hypothesis_row()
    del row["family"]
    with pytest.raises(RecordRowError) as missing:
        _hypothesis_record(row_json=row)
    assert missing.value.code == "required_field_missing"
    assert all(key in HYPOTHESIS_REQUIRED_KEYS for key in ("family", "card"))

    specification = _specification_row()
    del specification["canonical_dsl"]
    with pytest.raises(RecordRowError) as specification_missing:
        TrialSpecificationRecord(
            attempt_id="A",
            campaign_id="C",
            row_json=specification,
            null_reasons_json={},
            canonical_hash=HASH,
        )
    assert specification_missing.value.code == "required_field_missing"
    assert "canonical_dsl" in SPECIFICATION_REQUIRED_KEYS


def test_a_null_without_a_reason_and_a_reason_without_a_null_both_refuse() -> None:
    row = _hypothesis_row()
    row["mechanism"] = None
    with pytest.raises(RecordRowError) as unreasoned:
        _hypothesis_record(row_json=row)
    assert unreasoned.value.code == "null_reason_mismatch"

    with pytest.raises(RecordRowError) as dangling:
        _hypothesis_record(
            null_reasons_json={
                "card.why_the_effect_might_exist.value": "the model gave no mechanism",
                "family": "not_null",
            }
        )
    assert dangling.value.code == "null_reason_mismatch"

    bad_card = _hypothesis_row()
    bad_card["card"] = {"what_is_predicted": {"value": None, "null_reason": None}}
    with pytest.raises(RecordRowError) as card_error:
        _hypothesis_record(row_json=bad_card)
    assert card_error.value.code == "invalid_card"


@pytest.mark.parametrize(
    "parameters",
    [
        {"window": 7},
        {"window": 7.0},
        {"window": "7/0"},
        {"window": ""},
    ],
)
def test_declared_parameters_are_exact_fraction_text_never_a_float(
    parameters: dict[str, object],
) -> None:
    row = _hypothesis_row()
    row["declared_parameters"] = parameters
    with pytest.raises(RecordRowError) as refused:
        _hypothesis_record(row_json=row)
    assert refused.value.code == "required_field_missing"


def test_declared_windows_must_be_integers() -> None:
    row = _hypothesis_row()
    row["declared_windows_days"] = [7.5]
    with pytest.raises(RecordRowError) as refused:
        _hypothesis_record(row_json=row)
    assert refused.value.code == "required_field_missing"


def test_a_null_hash_requires_the_refusal_code_and_a_present_hash_is_bare() -> None:
    row = _specification_row(compiled=False)
    del row["refusal_code"]
    with pytest.raises(RecordRowError) as unreasoned:
        TrialSpecificationRecord(
            attempt_id="A",
            campaign_id="C",
            row_json=row,
            null_reasons_json={},
            canonical_hash=None,
        )
    assert unreasoned.value.code == "refusal_code_missing"

    with pytest.raises(RecordRowError) as prefixed:
        TrialSpecificationRecord(
            attempt_id="A",
            campaign_id="C",
            row_json=_specification_row(),
            null_reasons_json={},
            canonical_hash=f"sha256:{HASH}",
        )
    assert prefixed.value.code == "invalid_canonical_hash"

    with pytest.raises(RecordRowError) as contradiction:
        TrialSpecificationRecord(
            attempt_id="A",
            campaign_id="C",
            row_json=_specification_row(compiled=False),
            null_reasons_json={},
            canonical_hash=HASH,
        )
    assert contradiction.value.code == "invalid_canonical_hash"


def test_join_keys_must_be_non_empty() -> None:
    with pytest.raises(RecordRowError) as empty_attempt:
        _hypothesis_record(attempt_id="")
    assert empty_attempt.value.code == "join_key_missing"

    with pytest.raises(RecordRowError) as empty_campaign:
        _hypothesis_record(campaign_id=" ")
    assert empty_campaign.value.code == "join_key_missing"

    registry_row = _hypothesis_record()
    with pytest.raises(RecordRowError) as empty_hypothesis:
        HypothesisRecord(
            attempt_id="A",
            hypothesis_id="",
            campaign_id="C",
            row_json=registry_row.row_json,
            null_reasons_json=registry_row.null_reasons_json,
        )
    assert empty_hypothesis.value.code == "join_key_missing"


def test_the_record_copies_its_input_mapping(tmp_path: Path) -> None:
    row = _hypothesis_row()
    record = _hypothesis_record(row_json=row)
    row["family"] = "mutated-after-construction"
    registry = _registry(tmp_path)
    try:
        row_id = record_hypothesis(registry, record, code_commit=COMMIT)
        stored = registry._conn.execute(
            "SELECT row_json FROM hypothesis WHERE row_id = ?", (row_id,)
        ).fetchone()
        assert stored is not None
        assert json.loads(str(stored["row_json"]))["family"] == "trend"
    finally:
        registry.close()


def test_the_writer_refuses_an_empty_code_commit(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        with pytest.raises(RecordRowError) as refused:
            record_hypothesis(registry, _hypothesis_record(), code_commit="")
        assert refused.value.code == "join_key_missing"
        assert registry._conn.execute("SELECT count(*) FROM hypothesis").fetchone()[0] == 0
    finally:
        registry.close()
