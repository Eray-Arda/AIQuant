"""C1 acceptance: the `[G p.26]` count taxonomy, canonical-hash dedup and the `[G p.28]` ceiling.

The worked registry state of ``04_counts_and_budget.yaml`` (ATT-101 … ATT-107) is rebuilt attempt
by attempt through the real API, and the four counts are recounted: 7 / 3 / 3 / 1, with the run
run count 4 published beside them (R4: the ceiling counts **distinct canonical hashes**, so a
duplicate at the ceiling is allowed and a retry with changed inputs is not).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.codes import RefusalCode
from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.registry.trials import (
    AttemptRecord,
    BudgetLedger,
    RegistryBudgetError,
    RetryError,
    budget_decision,
    budget_used,
    counts,
    record_attempt,
    record_campaign,
)
from aiquant.search.spec import SearchSpec, SearchSpecError, parse_search_spec

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
CLOCK = datetime(2026, 10, 11, 9, 0, 46, tzinfo=UTC)

_MINIMAL_SPEC = """
metadata: {spec_version: {value: 1, source: "[G p.9]"}, status: {value: "DRAFT_v1",
  source: "[G p.3]"}}
search:
  unique_evaluations_max: {value: 1000, source: "[G p.35]"}
  hypotheses_max: {value: 20, source: "[G p.35]"}
certification: {fresh_null_campaigns_per_design: {value: 100, source: "[G p.35]"}}
partition: {discovery_end: {value: "2023-12-31", source: "PD30"},
  validation_start: {value: "2024-01-01", source: "PD30"},
  validation_end: {value: "2025-03-31", source: "PD30"},
  holdout_start: {value: "2025-04-01", source: "PD30"},
  holdout_end: {value: "2026-09-30", source: "PD30"}}
purge_embargo: {pilot_label_horizon_days: {value: 1, source: "PD31"}}
walk_forward: {min_non_overlapping_test_blocks: {value: 4, source: "[G p.22]"}}
primary_test: {alpha_one_sided: {value: "0.05", source: "PD33"}}
pbo: {blocks: {value: 8, source: "[G p.22]"}}
cpcv: {groups: {value: 6, source: "[G p.22]"}}
dsr: {headline_n: {value: "unique", source: "PD36"}}
bootstrap: {diagnostic_repetitions: {value: 1000, source: "[G p.20]"}}
nulls: {campaigns_per_design: {value: 100, source: "[G p.25]"}}
seeds: {certification_campaigns_per_design: {value: 100, source: "[G p.35]"}}
proposer: {variants_per_hypothesis_max: {value: 5, source: "[G p.28]"}}
budget: {campaign_count_never_reduced: {value: true, source: "PD41"}}
costs: {decision_scenario: {value: "1x", source: "PD42"}}
dsl_limits: {window_units: {value: "completed_days", source: "PD43"}}
missing_score: {missing_never_ranked: {value: true, source: "[G p.27]"}}
generator: {zero_conditional_mean_enforced: {value: true, source: "PD45"}}
merne: {rule: {value: "2x", source: "PD46"}}
registry: {schema_version_from: {value: 2, source: "PD47"}}
promotion: {promotion_state: {value: "frozen_for_validation", source: "[G p.26]"}}
power: {runs_per_cell: {value: 100, source: "PD50"}}
region_scoping: {real_holdout_uses_in_0c: {value: 0, source: "PD51"}}
neighborhood: {screen: {value: "median", source: "[G p.29]"}}
gates: {c1_decision_if_missing: {value: "block_all_real_search", source: "[G p.34]"}}
missing_data: {missing_is_zero: {value: false, source: "[G p.7]"}}
unresolved: {c0b_measured_blocks: {unresolved: true, source: "PD30"}}
"""


def _spec() -> SearchSpec:
    return parse_search_spec(_MINIMAL_SPEC)


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)


def _spec_with_ceiling(ceiling: int) -> SearchSpec:
    """The minimal spec with the `[G p.35]` ceiling replaced (the source attribution stays)."""
    return parse_search_spec(
        _MINIMAL_SPEC.replace(
            'unique_evaluations_max: {value: 1000, source: "[G p.35]"}',
            f'unique_evaluations_max: {{value: {ceiling}, source: "[G p.35]"}}',
        )
    )


def _attempt(
    attempt_id: str,
    *,
    trial_id: str | None,
    canonical_hash: str | None,
    outcome: str,
    return_vector: bool,
    **changes: object,
) -> AttemptRecord:
    fields: dict[str, object] = {
        "attempt_id": attempt_id,
        "hypothesis_id": "HYP-C1EX",
        "campaign_id": "CAMP-C1EX",
        "outcome": outcome,
        "trial_id": trial_id,
        "canonical_hash": canonical_hash,
        "return_vector": return_vector,
    }
    fields.update(changes)
    return AttemptRecord(**fields)  # type: ignore[arg-type]


def test_canonical_strings_and_digests(c1: dict[str, dict[str, Any]]) -> None:
    """``S1``/``S2``/``S3`` and the one-token-change assertion reproduced byte-for-byte."""
    inputs = c1["00_inputs"]["spec_canonical_strings"]
    doc = c1["04_counts_and_budget"]["canonicalisation"]
    for entry in doc["specs"]:
        name = entry["spec"]
        assert entry["canonical_json"] == inputs[name]["canonical_json"]
        text = canonical_json(inputs[name]["object"])
        assert text == inputs[name]["canonical_json"]
        assert hashlib.sha256(text.encode()).hexdigest() == inputs[name]["sha256"]
        assert len(text.encode()) == entry["bytes"] == inputs[name]["bytes"]
    assertion = doc["one_token_change_assertion"]
    first, second = inputs["S1"]["canonical_json"], inputs["S2"]["canonical_json"]
    differing = [i for i in range(len(first)) if first[i] != second[i]]
    assert differing == [assertion["differing_char_index"]]
    assert len(differing) == assertion["differing_char_count"] == 1
    ha, hb = inputs["S1"]["sha256"], inputs["S2"]["sha256"]
    prefix = 0
    while prefix < 64 and ha[prefix] == hb[prefix]:
        prefix += 1
    assert prefix == assertion["digest_common_prefix_chars"] == 1
    assert assertion["digest_changed"] is True
    assert inputs["S3"]["object"]["portfolio_rule"] != inputs["S1"]["object"]["portfolio_rule"]


def _build_worked_state(registry: Registry, c1: dict[str, dict[str, Any]]) -> None:
    """The 7 attempts of ``04``'s worked registry state, through the real API."""
    hashes = {
        name: c1["00_inputs"]["spec_canonical_strings"][name]["sha256"]
        for name in ("S1", "S2", "S3")
    }
    record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
    record_attempt(
        registry,
        _attempt(
            "ATT-101",
            trial_id="TR-101",
            canonical_hash=hashes["S1"],
            outcome="rejected",
            return_vector=True,
        ),
        state_sequence=("proposed", "queued", "running", "completed", "rejected"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-102",
            trial_id="TR-101",
            canonical_hash=hashes["S1"],
            outcome="duplicate",
            return_vector=False,
            evaluation_reused=True,
            reuses_evaluation_of="TR-101",
        ),
        state_sequence=("proposed", "duplicate"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-103",
            trial_id="TR-103",
            canonical_hash=hashes["S2"],
            outcome="completed",
            return_vector=True,
        ),
        state_sequence=("proposed", "queued", "running", "completed"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-104",
            trial_id="TR-104",
            canonical_hash=hashes["S3"],
            outcome="failed",
            return_vector=False,
        ),
        state_sequence=("proposed", "queued", "running", "failed"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-105",
            trial_id=None,
            canonical_hash=None,
            canonical_hash_reason_code="compilation_failed",
            outcome="invalid",
            return_vector=False,
        ),
        state_sequence=("proposed", "invalid"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-106",
            trial_id="TR-106",
            canonical_hash=hashes["S3"],
            outcome="completed",
            return_vector=True,
            is_retry=True,
            retry_of="ATT-104",
            predecessor_state="failed",
            inputs_changed=False,
            predecessor_canonical_hash=hashes["S3"],
        ),
        state_sequence=("proposed", "queued", "running", "completed"),
        code_commit=COMMIT,
    )
    record_attempt(
        registry,
        _attempt(
            "ATT-107",
            trial_id="TR-103",
            canonical_hash=hashes["S2"],
            outcome="duplicate",
            return_vector=False,
            evaluation_reused=True,
            reuses_evaluation_of="TR-103",
        ),
        state_sequence=("proposed", "duplicate"),
        code_commit=COMMIT,
    )


def test_the_worked_registry_state_recounts(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """7 attempts / 3 unique evaluations / 3 analyzable trials / 1 campaign, runs 4."""
    doc = c1["04_counts_and_budget"]
    registry = _registry(tmp_path)
    try:
        _build_worked_state(registry, c1)
        assert doc["worked_registry_state"]["attempt_count"] == 7
        taxonomy = counts(registry, "CAMP-C1EX")
        declared = doc["counts"]
        assert taxonomy.attempts == declared["attempts"] == 7
        assert (
            taxonomy.unique_evaluated_specifications
            == declared["unique_evaluated_specifications"]
            == 3
        )
        assert (
            taxonomy.statistically_analyzable_trials
            == declared["statistically_analyzable_trials"]
            == 3
        )
        assert taxonomy.campaigns == declared["campaigns"] == 1
        assert taxonomy.evaluation_runs == declared["evaluation_runs_informational"] == 4
        assert taxonomy.results_unreadable_trials == 0
        assert taxonomy.published_separately == (7, 3, 3, 1)
        assert list(declared["published_separately"]) == [
            "attempts",
            "unique_evaluated_specifications",
            "statistically_analyzable_trials",
            "campaigns",
        ]
        # The inequality the fixture states: a subset chain.
        assert taxonomy.attempts >= taxonomy.unique_evaluated_specifications
        assert taxonomy.unique_evaluated_specifications >= taxonomy.statistically_analyzable_trials
        assert budget_used(registry, "CAMP-C1EX") == 3
        assert doc["budget"]["budget_used_after_worked_state"] == 3
        assert 1000 - 3 == 997
    finally:
        registry.close()


def test_every_attempt_stays_in_the_log(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """Duplicates, failures and the compilation failure all remain rows (immutability)."""
    registry = _registry(tmp_path)
    try:
        _build_worked_state(registry, c1)
        rows = registry._conn.execute(
            "SELECT attempt_id, outcome, evaluation_reused, return_vector, canonical_hash, "
            "canonical_hash_reason_code FROM trial_attempt ORDER BY attempt_id"
        ).fetchall()
        assert [str(row["attempt_id"]) for row in rows] == [f"ATT-{n}" for n in range(101, 108)]
        by_id = {str(row["attempt_id"]): row for row in rows}
        assert str(by_id["ATT-102"]["outcome"]) == "duplicate"
        assert int(by_id["ATT-102"]["evaluation_reused"]) == 1
        assert int(by_id["ATT-102"]["return_vector"]) == 0
        assert str(by_id["ATT-105"]["outcome"]) == "invalid"
        assert by_id["ATT-105"]["canonical_hash"] is None
        assert str(by_id["ATT-105"]["canonical_hash_reason_code"]) == "compilation_failed"
        assert str(by_id["ATT-104"]["outcome"]) == "failed"
    finally:
        registry.close()


def test_dedup_rules(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The five dedup rows of ``04``: what a duplicate, a one-token change and a retry each do."""
    rules = {row["case"]: row for row in c1["04_counts_and_budget"]["dedup_rules"]}
    hashes = {
        name: c1["00_inputs"]["spec_canonical_strings"][name]["sha256"]
        for name in ("S1", "S2", "S3")
    }
    assert hashes["S1"] != hashes["S2"]
    assert rules["identical_canonical_hash"]["expected"] == {
        "reuses_cached_evaluation": True,
        "new_unique_evaluation": False,
        "attempt_logged": True,
        "new_trial_id": False,
    }
    assert rules["one_token_change"]["expected"] == {
        "reuses_cached_evaluation": False,
        "new_unique_evaluation": True,
        "attempt_logged": True,
        "new_trial_id": True,
    }
    assert rules["retry_with_unchanged_inputs_after_failure"]["expected"] == {
        "reuses_cached_evaluation": False,
        "new_unique_evaluation": False,
        "attempt_logged": True,
        "reran": True,
    }
    assert (
        rules["identical_returns_on_one_sample_different_formulas"]["expected"]["semantic_dedup"]
        == "separate_from_return_clustering"
    )
    registry = _registry(tmp_path)
    try:
        _build_worked_state(registry, c1)
        # The duplicate reuses TR-101's evaluation and owns no vector.
        assert (
            registry._conn.execute(
                "SELECT count(*) FROM trial_attempt WHERE attempt_id = 'ATT-102' "
                "AND return_vector = 0 AND evaluation_reused = 1 "
                "AND reuses_evaluation_of = 'TR-101'"
            ).fetchone()[0]
            == 1
        )
        # A duplicate may not reuse a cache under any other outcome.
        with pytest.raises(ValueError, match="only a duplicate attempt"):
            _attempt(
                "ATT-X",
                trial_id="TR-1",
                canonical_hash=hashes["S1"],
                outcome="completed",
                return_vector=True,
                evaluation_reused=True,
            )
    finally:
        registry.close()


def test_budget_rows(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The five ceiling rows of ``04``, through the pure rule and through the ledger."""
    block = c1["04_counts_and_budget"]["budget"]
    ceiling = block["ceiling"]
    assert ceiling == 1000
    for row in block["rows"]:
        decision = budget_decision(
            unique_evaluations_used=row["unique_evaluations_used"],
            pending_authorizations=0,  # the fixture's pure rows carry no reservations
            requested_unique_evaluations=row["requested_unique_evaluations"],
            ceiling=ceiling,
        )
        assert decision.projected == row["projected"]
        assert decision.verdict == row["verdict"], row["case"]
        if row["verdict"] == "refused":
            assert decision.code is RefusalCode.BUDGET_CEILING_EXCEEDED
            assert decision.code.value == row["code"]
        else:
            assert decision.code is None
            assert row["code"] is None

    registry = _registry(tmp_path)
    try:
        _build_worked_state(registry, c1)
        ledger = BudgetLedger(registry, "CAMP-C1EX", _spec())
        assert ledger.ceiling == 1000
        assert ledger.used == 3
        assert ledger.proposed == 3  # the duplicate ATT-102 adds no distinct hash
        assert ledger.remaining == 997
        # A brand-new specification is allowed at 3 used.
        assert ledger.decision("0" * 64).requested_unique_evaluations == 1
        # A duplicate of an already-counted hash adds nothing.
        assert (
            ledger.decision(
                c1["00_inputs"]["spec_canonical_strings"]["S1"]["sha256"]
            ).requested_unique_evaluations
            == 0
        )
    finally:
        registry.close()


def test_the_ceiling_is_a_spec_value_not_a_runtime_argument(tmp_path: Path) -> None:
    """The ledger reads `[G p.35]`'s ceiling from the spec; a spec without it is refused."""
    spec = _spec()
    assert spec.value("search.unique_evaluations_max") == 1000
    broken = parse_search_spec(_MINIMAL_SPEC.replace("unique_evaluations_max", "renamed"))
    registry = _registry(tmp_path)
    try:
        with pytest.raises(ValueError, match="never supplied at runtime"):
            BudgetLedger(registry, "CAMP-1", broken)
    finally:
        registry.close()


def test_the_ceiling_refuses_one_beyond(tmp_path: Path) -> None:
    """A campaign at its ceiling refuses a new evaluation and allows a duplicate (R4)."""
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
        record_attempt(
            registry,
            _attempt(
                "ATT-1",
                trial_id="TR-1",
                canonical_hash="a" * 64,
                outcome="completed",
                return_vector=True,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        ledger = BudgetLedger(registry, "CAMP-C1EX", _spec_with_ceiling(1))
        assert ledger.ceiling == 1
        assert ledger.used == 1
        assert ledger.remaining == 0
        with pytest.raises(RegistryBudgetError) as exc:
            ledger.authorize("b" * 64, code_commit=COMMIT)
        assert exc.value.code is RefusalCode.BUDGET_CEILING_EXCEEDED
        # 1000 used + 1 requested is 1001 > 1000: the plan's C6 acceptance row.
        refused = budget_decision(
            unique_evaluations_used=1000,
            pending_authorizations=0,
            requested_unique_evaluations=1,
            ceiling=1000,
        )
        assert refused.projected == 1001
        assert refused.code is RefusalCode.BUDGET_CEILING_EXCEEDED
        # A duplicate at the ceiling is allowed: 1000 + 0 + 0 <= 1000.
        assert ledger.decision("a" * 64).allowed
        assert budget_decision(
            unique_evaluations_used=1000,
            pending_authorizations=0,
            requested_unique_evaluations=0,
            ceiling=1000,
        ).allowed
    finally:
        registry.close()


def test_a_never_run_proposal_is_not_a_free_evaluation(tmp_path: Path) -> None:
    """Reviewer probe (finding 3): the ceiling counts distinct hashes *evaluated*, not proposed.

    The probe's exact state: A1 ran H1; A2 proposed H2 but never ran it; ceiling 1. H2 has a
    ``trial_attempt`` row but no ``running`` event, so it is not yet an evaluation — and it is not
    free either: authorizing it would raise the distinct-evaluated count from 1 to 2 > 1.
    **Refused direction:** the decision for H2 must be ``BUDGET_CEILING_EXCEEDED`` and
    ``authorize(H2)`` must raise; the buggy code credited the never-run proposal as a cache hit
    (requested 0, projected 1, allowed), so running it took ``used`` to 2 > 1.
    """
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
        record_attempt(
            registry,
            _attempt(
                "A1",
                trial_id="TR-1",
                canonical_hash="1" * 64,
                outcome="completed",
                return_vector=True,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        record_attempt(
            registry,
            _attempt(
                "A2",
                trial_id="TR-2",
                canonical_hash="2" * 64,
                outcome="queued",
                return_vector=False,
            ),
            state_sequence=("proposed", "queued"),
            code_commit=COMMIT,
        )
        ledger = BudgetLedger(registry, "CAMP-C1EX", _spec_with_ceiling(1))
        assert ledger.used == 1  # only H1 ran
        assert ledger.proposed == 2  # H1 and the never-run H2 are both proposed
        assert ledger.authorized == 0  # nothing was authorized through the ledger
        assert ledger.pending == 0
        assert ledger.remaining == 0
        decision = ledger.decision("2" * 64)
        assert decision.requested_unique_evaluations == 1
        assert decision.pending_authorizations == 0
        assert decision.projected == 2
        assert decision.verdict == "refused"
        assert decision.code is RefusalCode.BUDGET_CEILING_EXCEEDED
        assert not decision.allowed
        with pytest.raises(RegistryBudgetError) as exc:
            ledger.authorize("2" * 64, code_commit=COMMIT)
        assert exc.value.code is RefusalCode.BUDGET_CEILING_EXCEEDED
        assert ledger.authorized == 0  # the refusal recorded no reservation
        # The never-run proposal added nothing by itself: one evaluation, one run.
        assert counts(registry, "CAMP-C1EX").unique_evaluated_specifications == 1
        assert counts(registry, "CAMP-C1EX").evaluation_runs == 1

        # The cache-hit direction at the same ceiling: a duplicate of the *evaluated* H1 adds 0 and
        # is allowed, and recording it does not move any count.
        duplicated = ledger.decision("1" * 64)
        assert duplicated.requested_unique_evaluations == 0
        assert duplicated.allowed
        record_attempt(
            registry,
            _attempt(
                "A3",
                trial_id="TR-1",
                canonical_hash="1" * 64,
                outcome="duplicate",
                return_vector=False,
                evaluation_reused=True,
                reuses_evaluation_of="A1",
            ),
            state_sequence=("proposed", "duplicate"),
            code_commit=COMMIT,
        )
        assert ledger.used == 1

        # A run that ignores the refusal is outside the ledger's authority: it takes used to 2, and
        # the ledger then reports the campaign over its ceiling and authorizes no further hash.
        record_attempt(
            registry,
            _attempt(
                "A4",
                trial_id="TR-2",
                canonical_hash="2" * 64,
                outcome="completed",
                return_vector=True,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        assert ledger.used == 2
        # ``remaining`` is ``ceiling - used``, so an over-ceiling state stays visible as a deficit
        # rather than being clamped to a zero that reads as "on budget".
        assert ledger.remaining == -1
        assert ledger.decision("2" * 64).requested_unique_evaluations == 0  # now evaluated
        assert ledger.decision("3" * 64).verdict == "refused"
    finally:
        registry.close()


def test_an_authorization_reserves_the_last_slot(tmp_path: Path) -> None:
    """The authorization reservation: the ceiling is charged at first *authorization*.

    At 999 used of the 1,000 ceiling: authorizing A passes and pending becomes 1; re-authorizing A
    is free (already authorized); a second distinct hash B must then REFUSE (999 + 1 pending + 1 =
    1,001), so two pending authorizations can never take the same last slot. Running A moves it from
    pending to used (used 1,000, pending 0); a re-authorization of A is free again (already
    evaluated). The reservation is durable: a fresh ledger on the same registry sees it.
    """
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
        for index in range(1, 1000):  # 999 distinct evaluated specifications
            record_attempt(
                registry,
                _attempt(
                    f"ATT-{index:04d}",
                    trial_id=f"TR-{index:04d}",
                    canonical_hash=f"{index:064x}",
                    outcome="completed",
                    return_vector=True,
                ),
                state_sequence=("proposed", "queued", "running", "completed"),
                code_commit=COMMIT,
            )
        ledger = BudgetLedger(registry, "CAMP-C1EX", _spec())
        assert ledger.used == 999
        assert ledger.pending == 0
        assert ledger.remaining == 1
        hash_a = "a" * 64
        hash_b = "b" * 64

        first = ledger.authorize(hash_a, code_commit=COMMIT)
        assert first.allowed
        assert first.pending_authorizations == 0
        assert first.requested_unique_evaluations == 1
        assert first.projected == 1000
        assert ledger.authorized == 1
        assert ledger.pending == 1
        assert ledger.remaining == 0
        # Durable: a fresh ledger on the same registry sees the reservation.
        assert BudgetLedger(registry, "CAMP-C1EX", _spec()).pending == 1

        # Re-authorizing the already-authorized hash is free and records nothing new.
        again = ledger.authorize(hash_a, code_commit=COMMIT)
        assert again.requested_unique_evaluations == 0
        assert again.projected == 1000
        assert ledger.authorized == 1

        # The second distinct hash must REFUSE: the last slot is already reserved.
        assert ledger.decision(hash_b).projected == 1001
        with pytest.raises(RegistryBudgetError) as exc:
            ledger.authorize(hash_b, code_commit=COMMIT)
        assert exc.value.code is RefusalCode.BUDGET_CEILING_EXCEEDED
        assert ledger.pending == 1

        # Run A: it moves from pending to used.
        record_attempt(
            registry,
            _attempt(
                "ATT-A",
                trial_id="TR-A",
                canonical_hash=hash_a,
                outcome="completed",
                return_vector=True,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        assert ledger.used == 1000
        assert ledger.pending == 0
        assert ledger.remaining == 0
        reauthorized = ledger.authorize(hash_a, code_commit=COMMIT)
        assert reauthorized.requested_unique_evaluations == 0
        assert reauthorized.projected == 1000
        with pytest.raises(RegistryBudgetError):
            ledger.authorize(hash_b, code_commit=COMMIT)
    finally:
        registry.close()


def test_retry_inputs_changed_at_the_ceiling_would_be_a_new_evaluation(
    c1: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    """R4: ``inputs_changed`` means a new canonical hash, so the ceiling counts it."""
    block = {row["case"]: row for row in c1["04_counts_and_budget"]["budget"]["rows"]}
    changed = block["retry_with_changed_inputs_at_ceiling"]
    decision = budget_decision(
        unique_evaluations_used=changed["unique_evaluations_used"],
        pending_authorizations=0,
        requested_unique_evaluations=changed["requested_unique_evaluations"],
        ceiling=1000,
    )
    assert decision.verdict == "refused"
    assert decision.code.value == changed["code"]
    registry = _registry(tmp_path)
    try:
        _build_worked_state(registry, c1)
        # ATT-106 is the fixture's retry with unchanged inputs: it ran again but added no hash.
        row = registry._conn.execute(
            "SELECT inputs_changed FROM trial_attempt WHERE attempt_id = 'ATT-106'"
        ).fetchone()
        assert int(row["inputs_changed"]) == 0
        assert counts(registry, "CAMP-C1EX").unique_evaluated_specifications == 3
    finally:
        registry.close()


def test_a_retry_that_changes_inputs_is_a_new_specification(tmp_path: Path) -> None:
    """A changed retry carries a new hash, a new trial id and a new unique evaluation."""
    registry = _registry(tmp_path)
    try:
        record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
        record_attempt(
            registry,
            _attempt(
                "ATT-1",
                trial_id="TR-1",
                canonical_hash="a" * 64,
                outcome="failed",
                return_vector=False,
            ),
            state_sequence=("proposed", "queued", "running", "failed"),
            code_commit=COMMIT,
        )
        record_attempt(
            registry,
            _attempt(
                "ATT-2",
                trial_id="TR-2",
                canonical_hash="b" * 64,
                outcome="completed",
                return_vector=True,
                is_retry=True,
                retry_of="ATT-1",
                predecessor_state="failed",
                inputs_changed=True,
                predecessor_canonical_hash="a" * 64,
            ),
            state_sequence=("proposed", "queued", "running", "completed"),
            code_commit=COMMIT,
        )
        taxonomy = counts(registry, "CAMP-C1EX")
        assert taxonomy.attempts == 2
        assert taxonomy.unique_evaluated_specifications == 2
        assert taxonomy.evaluation_runs == 2
        with pytest.raises(RetryError):
            record_attempt(
                registry,
                _attempt(
                    "ATT-3",
                    trial_id="TR-3",
                    canonical_hash="b" * 64,
                    outcome="completed",
                    return_vector=True,
                    is_retry=True,
                    retry_of="ATT-2",
                    predecessor_state="failed",
                    inputs_changed=False,
                    predecessor_canonical_hash="b" * 64,
                ),
                state_sequence=("proposed",),
                code_commit=COMMIT,
            )
    finally:
        registry.close()


def test_budget_decision_rejects_impossible_inputs() -> None:
    with pytest.raises(ValueError, match="must be >= 0"):
        budget_decision(
            unique_evaluations_used=-1,
            pending_authorizations=0,
            requested_unique_evaluations=0,
            ceiling=1000,
        )
    with pytest.raises(ValueError, match="must be >= 0"):
        budget_decision(
            unique_evaluations_used=0,
            pending_authorizations=-1,
            requested_unique_evaluations=0,
            ceiling=1000,
        )
    with pytest.raises(ValueError, match="must be positive"):
        budget_decision(
            unique_evaluations_used=0,
            pending_authorizations=0,
            requested_unique_evaluations=0,
            ceiling=0,
        )


def test_the_real_spec_file_has_the_ceiling() -> None:
    """The shipped DRAFT spec carries the `[G p.35]` ceiling the ledger reads."""
    from aiquant.search.spec import load_search_spec

    spec = load_search_spec()
    assert spec.value("search.unique_evaluations_max") == 1000
    assert spec.value("search.historical_holdout_uses") == 1


def test_search_spec_errors_are_typed() -> None:
    with pytest.raises(SearchSpecError):
        parse_search_spec("metadata: {}")
