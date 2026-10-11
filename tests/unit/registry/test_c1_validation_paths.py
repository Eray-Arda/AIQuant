"""C1: the refusal and validation paths of the registry layer and the seal.

Every branch here is a refusal the C1 acceptance or the fixture names: an undefined count is an
error, a run of statements that cannot be read is refused, a receipt cannot be built from a
half-formed manifest, and a clock that is not a clock is a defect, not a default.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from aiquant.holdout.seal import (
    AccessContext,
    AccessRole,
    HoldoutUseCounter,
    ReceiptManifest,
    Region,
    RegionCalendar,
    RegistryReceiptStore,
    SealedAccessError,
    SealedArtefact,
    SealedReader,
    Store,
    build_receipt_manifest,
    canonical_manifest_json,
    feature_cache_builder,
    plot_cache_writer,
    receipt_timestamp,
    report_generator,
    search_query,
)
from aiquant.registry.codes import RefusalCode
from aiquant.registry.sqlite_events import (
    TRIAL_TRANSITION_ALLOWED_TABLE,
    InvalidTransitionError,
    Registry,
    legacy_v2_ddl,
    migrate_v2_to_v3,
    table_digest,
    table_rows,
)
from aiquant.registry.trials import (
    RECORD_GROUPS,
    AttemptRecord,
    BudgetLedger,
    RecordGroupError,
    ResultArrayStore,
    RetryError,
    insert_group_row,
    record_attempt,
    record_campaign,
    validate_group_row,
    validate_retry,
)
from aiquant.search.spec import DEFAULT_SPEC_PATH, load_search_spec, parse_search_spec

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
CLOCK = datetime(2026, 10, 11, 9, 0, 0, tzinfo=UTC)
HASH = "8" * 64


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)


def _spec_text() -> str:
    """The shipped spec's text, so a manipulation below cannot drift from the real file."""
    return Path(DEFAULT_SPEC_PATH).read_text(encoding="utf-8")


def _build_v2(path: Path) -> None:
    """A minimal real v2 registry (one snapshot row, one event) built from the frozen v2 DDL."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        for ddl in legacy_v2_ddl():
            conn.execute(ddl)
        conn.execute(
            "INSERT INTO source_snapshot (snapshot_id, provider, url, fetched_at, sha256, "
            "byte_size, row_count, row_count_basis, schema_version, license_note, coverage, "
            "adapter_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "src_a-aaaaaaaaaaaaaaaa",
                "src_a",
                "u",
                "2026-10-01T00:00:00.000000Z",
                "a" * 64,
                1,
                1,
                "caller_supplied",
                "v1",
                "n",
                "c",
                COMMIT,
            ),
        )
        conn.execute(
            "INSERT INTO event (entity_type, entity_id, from_state, to_state, payload_json, "
            "created_at_utc, code_commit) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "trial",
                "TR-LEGACY-1",
                "proposed",
                "queued",
                "{}",
                "2026-10-04T00:00:00.000000Z",
                COMMIT,
            ),
        )
        conn.execute("PRAGMA user_version = 2")
    finally:
        conn.close()


# -- trials.py: row validation --------------------------------------------------------------------


def test_an_unknown_group_index_refuses(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        with pytest.raises(RecordGroupError) as exc:
            insert_group_row(
                registry,
                group_index=7,
                attempt_id="A",
                campaign_id="C",
                row={},
                null_reasons={},
                code_commit=COMMIT,
            )
        assert exc.value.code == "unknown_group"
    finally:
        registry.close()


def test_join_keys_must_be_present_and_consistent(
    c1: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    group1 = c1["02_record_groups"]["groups"][0]
    registry = _registry(tmp_path)
    try:
        with pytest.raises(RecordGroupError) as exc:
            insert_group_row(
                registry,
                group_index=1,
                attempt_id="  ",
                campaign_id="CAMP-C1EX",
                row=group1["worked_row"],
                null_reasons=group1["null_reasons"],
                code_commit=COMMIT,
            )
        assert exc.value.code == "join_key_missing"
        with pytest.raises(RecordGroupError) as exc:
            insert_group_row(
                registry,
                group_index=1,
                attempt_id="ATT-001",
                campaign_id="CAMP-OTHER",
                row=group1["worked_row"],
                null_reasons=group1["null_reasons"],
                code_commit=COMMIT,
            )
        assert exc.value.code == "join_key_contradiction"
        with pytest.raises(RecordGroupError) as exc:
            insert_group_row(
                registry,
                group_index=1,
                attempt_id="ATT-OTHER",
                campaign_id="CAMP-C1EX",
                row=group1["worked_row"],
                null_reasons=group1["null_reasons"],
                code_commit=COMMIT,
            )
        assert exc.value.code == "join_key_contradiction"
    finally:
        registry.close()


def test_group_rows_must_be_complete(c1: dict[str, dict[str, Any]]) -> None:
    group = RECORD_GROUPS[0]
    with pytest.raises(RecordGroupError, match="misses required field"):
        validate_group_row(group, {"attempt_id": "A", "campaign_id": "C"}, {})
    worked = c1["02_record_groups"]["groups"][0]["worked_row"]
    with pytest.raises(RecordGroupError, match="unknown reason code"):
        validate_group_row(group, worked, {"parent_ids": "not_a_code"})


# -- trials.py: attempt and retry invariants ------------------------------------------------------


def _record(attempt_id: str = "ATT-1", **changes: object) -> AttemptRecord:
    fields: dict[str, object] = {
        "attempt_id": attempt_id,
        "hypothesis_id": "H",
        "campaign_id": "C",
        "outcome": "completed",
        "canonical_hash": HASH,
        "trial_id": "TR-1",
        "return_vector": True,
    }
    fields.update(changes)
    return AttemptRecord(**fields)  # type: ignore[arg-type]


def test_attempt_record_field_invariants() -> None:
    with pytest.raises(ValueError, match="attempt_id must be a non-empty"):
        _record(attempt_id=" ")
    with pytest.raises(ValueError, match="reuses_evaluation_of is set"):
        _record(reuses_evaluation_of="TR-1")
    with pytest.raises(ValueError, match="a retry links to a predecessor in the failed state"):
        _record(retry_of="ATT-0", inputs_changed=True)
    with pytest.raises(ValueError, match="does not declare itself a retry"):
        _record(retry_of="ATT-0", predecessor_state="failed", inputs_changed=True)
    with pytest.raises(ValueError, match="inputs_changed is a retry declaration"):
        _record(inputs_changed=True)


def _predecessor() -> Any:
    return type("P", (), {"attempt_id": "ATT-0", "outcome": "failed", "canonical_hash": HASH})()


def test_validate_retry_refuses_each_contradiction() -> None:
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=False,
            retry_of="ATT-0",
            inputs_changed=None,
            canonical_hash=HASH,
            predecessor_canonical_hash=None,
            predecessor=None,
        )
    assert exc.value.code is RefusalCode.RETRY_NO_PREDECESSOR
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of=None,
            inputs_changed=None,
            canonical_hash=HASH,
            predecessor_canonical_hash=None,
            predecessor=None,
        )
    assert exc.value.code is RefusalCode.RETRY_NO_PREDECESSOR
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of="ATT-MISSING",
            inputs_changed=False,
            canonical_hash=HASH,
            predecessor_canonical_hash=HASH,
            predecessor=None,
        )
    assert exc.value.code is RefusalCode.RETRY_NO_PREDECESSOR
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of="ATT-0",
            inputs_changed=False,
            canonical_hash="9" * 64,
            predecessor_canonical_hash=HASH,
            predecessor=_predecessor(),
        )
    assert exc.value.code is RefusalCode.RETRY_INPUTS_CLAIM_CONTRADICTED
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of="ATT-0",
            inputs_changed=None,
            canonical_hash=HASH,
            predecessor_canonical_hash=HASH,
            predecessor=_predecessor(),
        )
    assert exc.value.code is RefusalCode.RETRY_INPUTS_CLAIM_CONTRADICTED


def test_record_campaign_needs_an_id(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="campaign_id must be a non-empty"):
            record_campaign(registry, campaign_id="", code_commit=COMMIT)
    finally:
        registry.close()


def test_record_attempt_refuses_an_empty_or_misplaced_sequence(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="state_sequence must not be empty"):
            record_attempt(registry, _record(), state_sequence=(), code_commit=COMMIT)
        with pytest.raises(InvalidTransitionError) as exc:
            record_attempt(
                registry, _record("ATT-2"), state_sequence=("queued",), code_commit=COMMIT
            )
        assert exc.value.code is RefusalCode.TRANSITION_INITIAL_INVALID
    finally:
        registry.close()


# -- trials.py: the budget ledger and the array store ---------------------------------------------


def _spec_with_ceiling(value: str) -> Any:
    text = _spec_text().replace(
        "unique_evaluations_max:\n    value: 1000",
        f"unique_evaluations_max:\n    value: {value}",
    )
    return parse_search_spec(text)


def test_the_ledger_refuses_an_impossible_ceiling(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="must be a positive int"):
            BudgetLedger(registry, "C", _spec_with_ceiling("0"))
        with pytest.raises(ValueError, match="must be a positive int"):
            BudgetLedger(registry, "C", _spec_with_ceiling("true"))
    finally:
        registry.close()


def test_authorize_returns_the_decision_when_it_passes(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="C", code_commit=COMMIT)
        ledger = BudgetLedger(registry, "C", load_search_spec())
        decision = ledger.authorize(HASH, code_commit=COMMIT)
        assert decision.allowed
        assert decision.projected == 1
        assert ledger.authorized == 1
        assert ledger.pending == 1
    finally:
        registry.close()


def test_the_array_store_exposes_its_root_and_validates_dates(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        store = ResultArrayStore(registry, tmp_path / "data")
        assert store.root == tmp_path / "data"
        assert store.get(999) is None
        assert store.find("ATT-NONE", "net_return") is None
        with pytest.raises(ValueError, match="dates must be non-empty strings"):
            store.record(
                attempt_id="A",
                trial_id="T",
                campaign_id="C",
                column_name="net_return",
                dates=("",),
                values=("0.1",),
                calendar_version="cal-v1",
                code_commit=COMMIT,
            )
    finally:
        registry.close()


def test_the_array_pointer_can_be_built_for_an_attempt(tmp_path: Path) -> None:
    """``find`` addresses a stored pointer by (attempt, column)."""
    registry = _registry(tmp_path)
    try:
        store = ResultArrayStore(registry, tmp_path / "data")
        written = store.record(
            attempt_id="A",
            trial_id="T",
            campaign_id="C",
            column_name="net_return",
            dates=("2024-06-03",),
            values=("0.09",),
            calendar_version="cal-v1",
            code_commit=COMMIT,
        )
        assert store.find("A", "net_return") == written
        assert store.get(written.array_id) == written
    finally:
        registry.close()


# -- sqlite_events.py: the digest and migration helpers -------------------------------------------


def test_table_rows_validates_its_arguments(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        conn = sqlite3.connect(registry.path)
        try:
            with pytest.raises(ValueError, match="no such table"):
                table_rows(conn, "scratch", order_by="a")
            with pytest.raises(ValueError, match="unknown order_by column"):
                table_rows(conn, "event", order_by="nope")
            with pytest.raises(ValueError, match="unknown order_by column"):
                table_digest(conn, "event", order_by="event_id, nope")
        finally:
            conn.close()
    finally:
        registry.close()


def test_the_migration_refuses_a_foreign_version(tmp_path: Path) -> None:
    path = tmp_path / "r.sqlite3"
    Registry(path).close()
    raw = sqlite3.connect(path, isolation_level=None)
    try:
        raw.execute("PRAGMA user_version = 1")
        with pytest.raises(RuntimeError, match="no migration path is defined"):
            migrate_v2_to_v3(raw, code_commit=COMMIT, clock=lambda: CLOCK)
    finally:
        raw.close()


def test_the_migration_owns_its_transaction_when_it_runs_directly(tmp_path: Path) -> None:
    """On an autocommit connection the migration opens and commits its own transaction."""
    path = tmp_path / "r.sqlite3"
    _build_v2(path)
    raw = sqlite3.connect(path, isolation_level=None)
    try:
        assert raw.in_transaction is False
        before = raw.execute("SELECT * FROM event ORDER BY event_id").fetchall()
        record = migrate_v2_to_v3(raw, code_commit=COMMIT, clock=lambda: CLOCK)
        assert record.rows_unchanged
        assert raw.in_transaction is False
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 3
        seeded = raw.execute(
            f"SELECT count(*) FROM {TRIAL_TRANSITION_ALLOWED_TABLE}"  # noqa: S608
        ).fetchone()[0]
        assert seeded == 12
        assert raw.execute("SELECT count(*) FROM registry_migration_log").fetchone()[0] == 1
        assert raw.execute("SELECT * FROM event ORDER BY event_id").fetchall() == before
    finally:
        raw.close()


# -- seal.py: the receipt builder and the clock ---------------------------------------------------


def test_receipt_timestamp_refusals() -> None:
    with pytest.raises(ValueError, match="must be a datetime"):
        receipt_timestamp("2026-10-11T09:00:00Z")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="must be UTC"):
        receipt_timestamp(datetime(2026, 10, 11, 9, 0, 0, tzinfo=timezone(timedelta(hours=1))))
    assert receipt_timestamp(datetime(2026, 10, 11, 9, 0, 0, tzinfo=UTC)) == "2026-10-11T09:00:00Z"


def test_a_half_formed_receipt_manifest_refuses() -> None:
    common: dict[str, Any] = {
        "access_id": "HA-1",
        "access_index": 1,
        "artefact_bytes": 1,
        "artefact_path": "sealed/x.csv",
        "artefact_sha256": HASH,
        "freeze_id": "FRZ-1",
        "holdout_id": "H",
        "requested_at": "2026-10-11T09:00:00Z",
        "roles": ("final_reviewer:rev-1",),
        "written_at": "2026-10-11T09:00:00Z",
    }
    manifest = build_receipt_manifest(**common)
    assert canonical_manifest_json(manifest) == manifest.canonical_json()
    with pytest.raises(ValueError, match="requested_at must be the receipt"):
        build_receipt_manifest(**{**common, "requested_at": "2026-10-11 09:00"})
    with pytest.raises(ValueError, match="written_at must be the receipt"):
        build_receipt_manifest(**{**common, "written_at": "2026-10-11T09:00:00.5Z"})
    with pytest.raises(ValueError, match="access_index must be >= 1"):
        build_receipt_manifest(**{**common, "access_index": 0})
    with pytest.raises(ValueError, match="at least one role"):
        build_receipt_manifest(**{**common, "roles": ()})
    assert isinstance(manifest, ReceiptManifest)


def test_the_use_counter_reports_status_only() -> None:
    class _Store:
        def used(self, holdout_id: str, freeze_id: str) -> int:
            return 0

        def record(self, manifest: ReceiptManifest, *, code_commit: str) -> None:
            raise AssertionError("a status query must not write a receipt")

        def exists(self, access_id: str) -> bool:
            return False

    counter = HoldoutUseCounter(_Store(), uses_per_pair=1)
    assert counter.uses_per_pair == 1
    assert counter.remaining("H", "F") == 1


def test_the_seal_refuses_a_spec_without_the_one_use_count(tmp_path: Path) -> None:
    text = _spec_text().replace("historical_holdout_uses", "renamed_holdout_uses")
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="never supplied at runtime"):
            SealedReader(
                root=tmp_path / "sealed",
                calendar=RegionCalendar.from_search_spec(load_search_spec()),
                receipts=RegistryReceiptStore(registry),
                frozen=(),
                spec=parse_search_spec(text),
            )
    finally:
        registry.close()


def test_the_seal_refuses_a_non_positive_one_use_count(tmp_path: Path) -> None:
    text = _spec_text().replace(
        "historical_holdout_uses:\n    value: 1", "historical_holdout_uses:\n    value: 0"
    )
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="must be a positive int"):
            SealedReader(
                root=tmp_path / "sealed",
                calendar=RegionCalendar.from_search_spec(load_search_spec()),
                receipts=RegistryReceiptStore(registry),
                frozen=(),
                spec=parse_search_spec(text),
            )
    finally:
        registry.close()


def test_the_seal_exposes_its_root_and_refuses_a_broken_clock(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        spec = load_search_spec()
        reader = SealedReader(
            root=tmp_path / "sealed",
            calendar=RegionCalendar.from_search_spec(spec),
            receipts=RegistryReceiptStore(registry),
            frozen=(),
            spec=spec,
            clock="not a clock",  # type: ignore[arg-type]
        )
        assert reader.root == tmp_path / "sealed"
        assert reader.counter.uses_per_pair == 1
        with pytest.raises(TypeError, match="must be callable"):
            reader._now()
    finally:
        registry.close()


def test_a_holdout_context_may_address_a_sealed_path(tmp_path: Path) -> None:
    """Inside the final reviewer's holdout region the sealed path is in scope, so no gate fires."""
    calendar = RegionCalendar.from_search_spec(load_search_spec())
    context = AccessContext.for_final_reviewer(calendar)
    sealed_root = tmp_path / "sealed-root"
    target = sealed_root / "synthetic" / "x.csv"
    assert search_query(context, target, sealed_root=sealed_root) == target
    assert report_generator(context, target, sealed_root=sealed_root) == target
    assert (
        feature_cache_builder(context, target, input_dates=("2025-04-02",), sealed_root=sealed_root)
        == target
    )
    assert (
        plot_cache_writer(context, target, input_dates=("2025-04-02",), sealed_root=sealed_root)
        == target
    )


def test_the_seal_refuses_a_mismatched_holdout_or_a_missing_file(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        spec = load_search_spec()
        reader = SealedReader(
            root=tmp_path / "sealed",
            calendar=RegionCalendar.from_search_spec(spec),
            receipts=RegistryReceiptStore(registry),
            frozen=("FRZ-1",),
            spec=spec,
            clock=lambda: CLOCK,
        )
        artefact = SealedArtefact(
            artefact_id="x",
            store=Store.SEALED_RESULTS_STORE,
            relative_path="synthetic/x.csv",
            region=Region.HOLDOUT,
            holdout_id="HOLD-1",
        )
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-OTHER",
                freeze_id="FRZ-1",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.HOLDOUT,
                access_id="HA-1",
                requested_at="2026-10-11T09:00:00Z",
                roles=("final_reviewer:rev-1",),
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
        with pytest.raises(SealedAccessError, match="does not exist"):
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-1",
                freeze_id="FRZ-1",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.HOLDOUT,
                access_id="HA-1",
                requested_at="2026-10-11T09:00:00Z",
                roles=("final_reviewer:rev-1",),
                code_commit=COMMIT,
            )
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 0
        )
    finally:
        registry.close()


def test_proposer_context_field_type_refusals() -> None:
    """A proposer-context section must be a mapping and its reasons a sequence."""
    from aiquant.holdout.seal import ProposerContext, build_proposer_context

    with pytest.raises(SealedAccessError):
        ProposerContext(scorecard=[("a", "b")])  # type: ignore[arg-type]
    with pytest.raises(SealedAccessError, match="rejection_reasons must be a sequence"):
        build_proposer_context({"rejection_reasons": 3})
    context = build_proposer_context({"missingness": None, "scorecard": {"a": 1}})
    assert dict(context.missingness) == {}
    assert context.holdout_access_status is None


def test_null_reason_membership_is_typed() -> None:
    from aiquant.registry.codes import is_null_reason

    assert is_null_reason("no_predecessor")
    assert is_null_reason("pre_listing")
    assert not is_null_reason("because")
    assert not is_null_reason(None)


def test_the_append_only_message_is_the_fixture_code(tmp_path: Path) -> None:
    """The trigger's observable message is the fixture's ``APPEND_ONLY_OVERWRITE_REFUSED`` case."""
    from aiquant.registry.codes import APPEND_ONLY_TRIGGER_MESSAGE, RefusalCode

    assert APPEND_ONLY_TRIGGER_MESSAGE == "append-only"
    assert RefusalCode.APPEND_ONLY_OVERWRITE_REFUSED in set(RefusalCode)
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="C", code_commit=COMMIT)
        conn = sqlite3.connect(registry.path, isolation_level=None)
        try:
            with pytest.raises(sqlite3.IntegrityError) as exc:
                conn.execute("UPDATE event SET to_state = 'queued'")
        finally:
            conn.close()
        assert str(exc.value) == APPEND_ONLY_TRIGGER_MESSAGE
    finally:
        registry.close()


def test_validate_retry_names_a_missing_predecessor() -> None:
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of="ATT-0",
            inputs_changed=False,
            canonical_hash=HASH,
            predecessor_canonical_hash=HASH,
            predecessor=type(
                "P", (), {"attempt_id": "ATT-OTHER", "outcome": "failed", "canonical_hash": HASH}
            )(),  # type: ignore[arg-type]
        )
    assert exc.value.code is RefusalCode.RETRY_NO_PREDECESSOR


def test_validate_retry_refuses_a_non_failed_predecessor() -> None:
    with pytest.raises(RetryError) as exc:
        validate_retry(
            is_retry=True,
            retry_of="ATT-0",
            inputs_changed=False,
            canonical_hash=HASH,
            predecessor_canonical_hash=HASH,
            predecessor=type(
                "P", (), {"attempt_id": "ATT-0", "outcome": "completed", "canonical_hash": HASH}
            )(),  # type: ignore[arg-type]
        )
    assert exc.value.code is RefusalCode.RETRY_PREDECESSOR_NOT_FAILED


def test_the_index_falls_back_for_a_store_without_one(tmp_path: Path) -> None:
    """A minimal ``ReceiptStore`` still gets 1-based indices."""
    registry = _registry(tmp_path)
    try:
        root = tmp_path / "sealed"
        (root / "synthetic").mkdir(parents=True)
        (root / "synthetic" / "x.csv").write_text("date,net_return\n", encoding="utf-8")

        class _Minimal:
            def __init__(self) -> None:
                self.recorded: list[str] = []

            def used(self, holdout_id: str, freeze_id: str) -> int:
                return len(self.recorded)

            def record(self, manifest: ReceiptManifest, *, code_commit: str) -> None:
                self.recorded.append(manifest.access_id)

            def exists(self, access_id: str) -> bool:
                return access_id in self.recorded

        spec = load_search_spec()
        store = _Minimal()
        reader = SealedReader(
            root=root,
            calendar=RegionCalendar.from_search_spec(spec),
            receipts=store,
            frozen=("FRZ-1",),
            spec=spec,
            clock=lambda: CLOCK,
        )
        reader.expose(
            artefact=SealedArtefact(
                artefact_id="x",
                store=Store.SEALED_RESULTS_STORE,
                relative_path="synthetic/x.csv",
                region=Region.HOLDOUT,
                holdout_id="H",
            ),
            holdout_id="H",
            freeze_id="FRZ-1",
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id="HA-1",
            requested_at="2026-10-11T09:00:00Z",
            roles=("final_reviewer:rev-1",),
            code_commit=COMMIT,
        )
        assert store.recorded == ["HA-1"]
    finally:
        registry.close()
