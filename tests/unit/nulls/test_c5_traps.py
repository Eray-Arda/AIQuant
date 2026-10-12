"""The C5 structural traps and the synthetic-holdout receipt path (one named test each).

Plan section 6 C5: "each mandatory trap is one named test and the four reject traps plus the
future-row and delayed-forecast traps are the C1 gate acceptance". The seal/receipt path is
exercised on the fixture's **synthetic** artefact only: the real sealed market holdout is never read
([G p.24], ``region_scoping.real_holdout_uses_in_0c = 0``).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.holdout.seal import (
    SEALED_RESULTS_ROOT,
    AccessContext,
    AccessRole,
    Region,
    SealedAccessError,
    SealedArtefact,
    SealedReader,
    Store,
    build_receipt_manifest,
)
from aiquant.nulls.traps import (
    TRAP_INJECTED_MILLI,
    delayed_funding_forecast,
    execution_delay_sensitivity,
    fill_instant_with_delay,
    full_sample_scaler_refusal,
    future_row_modification,
    holdout_path_refusal,
    trail3,
    trap_suite,
)
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.zero_edge import ZERO_EDGE_HOLDOUT_DAYS, zero_edge_world
from aiquant.search.dsl import (
    DslLimits,
    DslRefusalError,
    ScalerFit,
    compile_with_folds,
    load_limits,
)
from aiquant.search.spec import SearchSpec, load_search_spec

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / "specs" / "search_spec.yaml"
FIXTURE_DIR = REPO / "tests" / "fixtures" / "hand" / "c5"


@pytest.fixture(scope="module")
def limits() -> DslLimits:
    """The DSL limits read from the frozen spec (the only file the traps read)."""
    return load_limits(SPEC)


def test_t1_future_row_modification_leaves_earlier_features_and_targets_unchanged() -> None:
    """T1: the modification moves exactly the features whose window contains the cell."""
    outcome = future_row_modification(zero_edge_world())
    assert outcome.affected_feature_days == (8,)
    assert outcome.unaffected_feature_days == (3, 4, 5, 6, 7)
    assert outcome.trail3_before[7] == outcome.trail3_after[7]
    assert outcome.trail3_after[8] - outcome.trail3_before[8] == TRAP_INJECTED_MILLI / 1000
    assert outcome.labels_unaffected == (1, 2, 3, 4, 5, 6)
    assert outcome.labels_affected == (7,)
    for day, window in outcome.feature_window_index_set.items():
        assert window == (day - 2, day - 1, day)
    row = zero_edge_world().tape.row_of("AAA")
    assert trail3(row, 7) == Fraction(1, 1000)
    assert trail3(row, 8) == Fraction(14, 1000)


def test_t2_delayed_funding_forecast_moves_eligibility_at_the_right_decision() -> None:
    """T2: the delay makes D4/D5 ineligible and D6 eligible, with the PB2 coverage reason."""
    outcome = delayed_funding_forecast(
        decisions=("2026-07-04", "2026-07-05", "2026-07-06"),
        expected_publication="2026-07-04T12:00:00.000Z",
        actual_publication="2026-07-05T12:00:00.000Z",
    )
    assert outcome.eligible_before["2026-07-04"] is True
    assert outcome.eligible_after["2026-07-04"] is False
    assert outcome.eligible_after["2026-07-05"] is False
    assert outcome.eligible_after["2026-07-06"] is True
    assert outcome.first_decision_seeing_the_delayed_forecast == "2026-07-06"
    assert outcome.changed_decisions == ("2026-07-04", "2026-07-05")
    assert outcome.unchanged_decisions == ("2026-07-06",)
    assert outcome.exclusion_reason == "mark_or_funding_coverage_missing"


def test_t3a_negative_shift_is_rejected(limits: DslLimits) -> None:
    """T3a: ``lag(ret_1d, -1)`` is refused with C2's ``NEGATIVE_SHIFT``."""
    from aiquant.nulls.traps import negative_shift_refusal

    refusal = negative_shift_refusal(limits=limits)
    assert str(refusal.code) == "NEGATIVE_SHIFT"
    assert refusal.node == "lag(ret_1d, -1)"


def test_t3b_centered_window_is_rejected(limits: DslLimits) -> None:
    """T3b: a centred rolling window is refused with C2's ``CENTERED_ROLLING_WINDOW``."""
    from aiquant.nulls.traps import centered_window_refusal

    refusal = centered_window_refusal(limits=limits)
    assert str(refusal.code) == "CENTERED_ROLLING_WINDOW"
    assert "center=true" in refusal.node


def test_t3c_full_sample_scaler_is_rejected(limits: DslLimits) -> None:
    """T3c: a full-sample scaler is refused at compile time (``SCALER_NOT_FOLD_SCOPED``)."""
    refusal = full_sample_scaler_refusal(limits=limits)
    assert str(refusal.code) == "SCALER_NOT_FOLD_SCOPED"
    assert str(refusal.refused_at) == "limit_check"
    assert "no fold id" in refusal.detail or "full declared sample" in refusal.detail
    # the control: a fold-scoped fit compiles and lands in the compiled object's folds
    program = compile_with_folds(
        "strategy: c5_scaler_ok\n"
        "score: delta(close, days=1d)\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n",
        limits=limits,
        scaler_fits=(
            ScalerFit(
                fold_id="F1",
                training_start_utc="2024-01-01",
                training_end_utc="2024-06-30",
                fitted_parameters=(("mean", "1/2"),),
            ),
        ),
        sample_start_utc="2024-01-01",
        sample_end_utc="2025-12-31",
    )
    assert len(program.folds) == 1
    assert program.folds[0].fold_id == "F1"
    assert program.folds[0].training_end_utc == "2024-06-30"
    with pytest.raises(DslRefusalError) as boundary:
        compile_with_folds(
            "score: delta(close, days=1d)",
            limits=limits,
            scaler_fits=(ScalerFit("F2", "2024-01-01", "2025-12-31"),),
            sample_start_utc="2024-01-01",
            sample_end_utc="2025-12-31",
        )
    assert str(boundary.value.refusal.code) == "SCALER_NOT_FOLD_SCOPED"


def test_t3d_holdout_path_read_is_rejected() -> None:
    """T3d: a search-context read of the sealed path refuses with C1's own code."""
    calendar = synthetic_calendar(ZERO_EDGE_HOLDOUT_DAYS)
    context = AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)
    sealed_root = SEALED_RESULTS_ROOT
    error = holdout_path_refusal(
        context=context,
        target=sealed_root / "synthetic" / "W-ZE" / "daily_net_returns.csv",
        sealed_root=sealed_root,
    )
    assert str(error.code) == "SEALED_READ_REFUSED_SEARCH_QUERY"


def test_t4_execution_delay_sensitivity_reports_and_requires_no_decay() -> None:
    """T4: +1 hourly bar as a sensitivity; no decay shape is asserted ([G p.24] verbatim)."""
    outcome = execution_delay_sensitivity(decision_day="2026-06-05")
    assert outcome.primary_fill_instant == "2026-06-05T01:00:00.000Z"
    assert outcome.sensitivity_fill_instant == "2026-06-05T02:00:00.000Z"
    assert outcome.report_the_sensitivity_outcome is True
    assert outcome.report_the_primary_outcome_beside_it is True
    assert outcome.assert_smooth_decay is False
    assert outcome.assert_any_particular_decay is False
    assert fill_instant_with_delay("2026-06-05", delay_hours=1) == outcome.primary_fill_instant
    with pytest.raises(ValueError, match="at least one hour"):
        fill_instant_with_delay("2026-06-05", delay_hours=0)


def test_trap_suite_names_every_trap_and_its_code(limits: DslLimits) -> None:
    """The suite returns the six traps plus the sensitivity, each with its stage and owner."""
    calendar = synthetic_calendar(ZERO_EDGE_HOLDOUT_DAYS)
    context = AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)
    sealed_root = SEALED_RESULTS_ROOT
    outcomes = trap_suite(
        limits=limits,
        context=context,
        sealed_root=sealed_root,
        sealed_target=sealed_root / "synthetic" / "W-ZE" / "daily_net_returns.csv",
        world=zero_edge_world(),
    )
    names = [outcome.trap for outcome in outcomes]
    assert names == [
        "T1_future_row_modification",
        "T2_delayed_funding_forecast",
        "T3a_negative_shift",
        "T3b_centered_window",
        "T3c_full_sample_scaler",
        "T3d_holdout_path_read",
        "T4_execution_delay_sensitivity",
    ]
    codes = {outcome.trap: outcome.code for outcome in outcomes}
    assert codes["T3a_negative_shift"] == "NEGATIVE_SHIFT"
    assert codes["T3b_centered_window"] == "CENTERED_ROLLING_WINDOW"
    assert codes["T3c_full_sample_scaler"] == "SCALER_NOT_FOLD_SCOPED"
    assert codes["T3d_holdout_path_read"] == "SEALED_READ_REFUSED_SEARCH_QUERY"
    assert [outcome.is_c1_gate_acceptance for outcome in outcomes] == [True] * 6 + [False]


# ---------------------------------------------------------------------- the receipt (synthetic)
class InMemoryReceipts:
    """A tiny append-only receipt store (the seal's protocol; the registry store is C1's)."""

    def __init__(self) -> None:
        self.receipts: list[tuple[str, int]] = []
        self.manifests: dict[str, str] = {}

    def used(self, holdout_id: str, freeze_id: str) -> int:
        return sum(1 for pair in self.receipts if pair == (holdout_id, freeze_id))

    def next_index(self, holdout_id: str, freeze_id: str) -> int:
        return self.used(holdout_id, freeze_id) + 1

    def record(self, manifest: object, *, code_commit: str) -> None:
        del code_commit
        access_id = manifest.access_id  # type: ignore[attr-defined]
        self.receipts.append((manifest.holdout_id, manifest.freeze_id))  # type: ignore[attr-defined]
        self.manifests[access_id] = manifest.sha256()  # type: ignore[attr-defined]

    def exists(self, access_id: str) -> bool:
        return access_id in self.manifests


@pytest.fixture(scope="module")
def spec() -> SearchSpec:
    """The search spec the seal reads its one-use count from ([G p.35])."""
    return load_search_spec(SPEC)


def test_receipt_manifest_reproduces_the_fixture_and_the_one_use_rule(
    tmp_path: Path, spec: SearchSpec
) -> None:
    """The live seal path rebuilds the fixture's receipt exactly; a second access refuses."""
    fixture_bytes = (FIXTURE_DIR / "ze_holdout_returns.csv").read_bytes()
    assert hashlib.sha256(fixture_bytes).hexdigest() == (
        "fd5a0e96e4df26d77678e7527815a193cd822a165760edaa200248af70517883"
    )
    relative = Path("sealed") / "synthetic" / "W-ZE" / "daily_net_returns.csv"
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(fixture_bytes)
    receipts = InMemoryReceipts()
    reader = SealedReader(
        root=tmp_path,
        calendar=synthetic_calendar(ZERO_EDGE_HOLDOUT_DAYS),
        receipts=receipts,
        frozen={"FRZ-0001"},
        spec=spec,
        clock=lambda: datetime(2026, 10, 12, 9, 0, 0, tzinfo=UTC),
    )
    artefact = SealedArtefact(
        artefact_id="sealed-results-store/W-ZE/holdout_daily_net_returns",
        store=Store.SEALED_RESULTS_STORE,
        relative_path=str(relative),
        region=Region.HOLDOUT,
        holdout_id="HOLD-SYN-2",
    )
    assert relative.as_posix() == "sealed/synthetic/W-ZE/daily_net_returns.csv"
    roles = ("data_reviewer:rev-1", "final_reviewer:rev-1")
    reader.expose(
        artefact=artefact,
        holdout_id="HOLD-SYN-2",
        freeze_id="FRZ-0001",
        role=AccessRole.FINAL_REVIEWER,
        declared_region=Region.HOLDOUT,
        access_id="HA-0001",
        requested_at="2026-10-12T09:00:00Z",
        roles=roles,
        code_commit="c5",
    )
    expected = build_receipt_manifest(
        access_id="HA-0001",
        access_index=1,
        artefact_bytes=333,
        artefact_path="sealed/synthetic/W-ZE/daily_net_returns.csv",
        artefact_sha256="fd5a0e96e4df26d77678e7527815a193cd822a165760edaa200248af70517883",
        freeze_id="FRZ-0001",
        holdout_id="HOLD-SYN-2",
        requested_at="2026-10-12T09:00:00Z",
        roles=roles,
        written_at="2026-10-12T09:00:00Z",
    )
    assert receipts.manifests["HA-0001"] == expected.sha256()
    assert expected.canonical_json() == (
        '{"access_id":"HA-0001","access_index":1,"artefact_bytes":333,'
        '"artefact_path":"sealed/synthetic/W-ZE/daily_net_returns.csv",'
        '"artefact_sha256":"fd5a0e96e4df26d77678e7527815a193cd822a165760edaa200248af70517883",'
        '"freeze_id":"FRZ-0001","holdout_id":"HOLD-SYN-2","requested_at":"2026-10-12T09:00:00Z",'
        '"roles":["data_reviewer:rev-1","final_reviewer:rev-1"],"schema_version":1,'
        '"written_at":"2026-10-12T09:00:00Z"}'
    )
    assert str(len(expected.canonical_json())) == "405"
    with pytest.raises(SealedAccessError) as error:
        reader.expose(
            artefact=artefact,
            holdout_id="HOLD-SYN-2",
            freeze_id="FRZ-0001",
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id="HA-0002",
            requested_at="2026-10-12T09:00:00Z",
            roles=roles,
            code_commit="c5",
        )
    assert str(error.value.code) == "HOLDOUT_USE_EXHAUSTED"
    assert len(receipts.receipts) == 1  # the refused access writes no receipt
    assert Decimal(expected.artefact_bytes) == 333


def test_a_new_freeze_starts_a_new_use_pair(tmp_path: Path, spec: SearchSpec) -> None:
    """The one-use counter is per ``(holdout_id, freeze_id)``: a new freeze has its own use."""
    fixture_bytes = (FIXTURE_DIR / "ze_holdout_returns.csv").read_bytes()
    target = tmp_path / "sealed" / "synthetic" / "W-ZE" / "daily_net_returns.csv"
    target.parent.mkdir(parents=True)
    target.write_bytes(fixture_bytes)
    receipts = InMemoryReceipts()
    reader = SealedReader(
        root=tmp_path,
        calendar=synthetic_calendar(ZERO_EDGE_HOLDOUT_DAYS),
        receipts=receipts,
        frozen={"FRZ-0001", "FRZ-0002"},
        spec=spec,
        clock=lambda: datetime(2026, 10, 12, 9, 0, 0, tzinfo=UTC),
    )
    artefact = SealedArtefact(
        artefact_id="sealed-results-store/W-ZE/holdout_daily_net_returns",
        store=Store.SEALED_RESULTS_STORE,
        relative_path="sealed/synthetic/W-ZE/daily_net_returns.csv",
        region=Region.HOLDOUT,
        holdout_id="HOLD-SYN-2",
    )
    for freeze in ("FRZ-0001", "FRZ-0002"):
        reader.expose(
            artefact=artefact,
            holdout_id="HOLD-SYN-2",
            freeze_id=freeze,
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id=f"HA-{freeze[-4:]}",
            requested_at="2026-10-12T09:00:00Z",
            roles=("final_reviewer:rev-1",),
            code_commit="c5",
        )
    assert len(receipts.receipts) == 2
    assert reader.counter.status("HOLD-SYN-2", "FRZ-0001").value == "exhausted"
