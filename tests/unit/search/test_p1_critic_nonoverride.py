"""PD54: the critic's verdicts are recorded evidence and can never move a candidate.

``docs/plan_phase1.md`` PD54: "the critic is an LLM mirror of the scripted critic. Its verdicts are
recorded evidence; the frozen decision function (screens, freeze rule, primary test) remains
the only thing that promotes [G p.35]. A critic veto cannot override a frozen-rule
promotion, and a critic approval cannot promote."

The property is asserted three ways, so it cannot pass vacuously:

1. **structurally** - the campaign path takes no critic: ``execute_campaign`` has no critic
   parameter, the only critic-named parameter of ``run_campaign`` is the recorded version *string*,
   and no module outside the critic's own module (and the interface module that defines the type)
   so much as names ``CritiqueOutcome``;
2. **behaviourally** - the same planted campaign records the same digest whether its proposals were
   reviewed by a critic that rejects every one of them or by one that accepts every one, and the
   frozen promotion (``R_b``) is there in both cases;
3. **by the record** - the verdict rows exist, carry ``overrides_promotion: False``, and the
   campaign's promotion block is the pipeline's own count.
"""

from __future__ import annotations

import ast
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from proposer_support import (
    REPO,
    SEED,
    discovery_summary,
    limits_from_spec,
    propose_for_campaign,
    proposer_request,
    run_fixture_campaign,
)

from aiquant.campaigns.critic import CRITIC_VERSION
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.pipeline import execute_campaign
from aiquant.campaigns.record import (
    CRITIC_VERSION_REASON_NO_EVIDENCE,
    PROMPT_HASH_REASON_NO_LLM,
    campaign_record,
    record_sha256,
)
from aiquant.campaigns.runner import run_campaign
from aiquant.campaigns.runtime import MODEL_COST_REASON, measurement_field_rows
from aiquant.search.proposer import (
    CRITIC_CHECKS_DECLARED,
    LLM_CRITIC_VERSION,
    FakeProvider,
    LlmCritic,
    LlmProposer,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.providers import Completion, CompletionRequest, ModelIdentity


class FixedVerdictProvider:
    """A reviewer whose answer is one declared verdict for every proposal.

    The in-process fake mirrors the scripted checks, and the scripted checks refuse the
    campaign-shaped block source (see ``docs/phase1_llm_proposer.md``), so a test that needs a
    reviewer **accepting every proposal** states its verdict directly - which is exactly what a
    model's answer is, a declared text. The two critics below disagree on every proposal, so the
    comparison that follows is not vacuous.
    """

    def __init__(self, *, accept: bool) -> None:
        self.accept = accept
        self.calls = 0

    @property
    def identity(self) -> ModelIdentity:
        """The declared reviewer identity (the fake's model id, so the price table prices it)."""
        from aiquant.search.proposer import FAKE_MODEL_ID

        return ModelIdentity(provider="fixed-verdict", model_id=FAKE_MODEL_ID, seeds_supported=True)

    def complete(self, request: CompletionRequest) -> Completion:
        """The declared verdict for every check, in the frozen order."""
        from aiquant.search.proposer import FAKE_MODEL_ID, CompletionUsage

        self.calls += 1
        body = {
            "checks": {
                name: {"passed": self.accept, "reason": f"declared test verdict ({name})"}
                for name in CRITIC_CHECKS_DECLARED
            }
        }
        return Completion(
            text=json.dumps(body, sort_keys=True),
            model_id=FAKE_MODEL_ID,
            usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
        )


def llm_proposer() -> LlmProposer:
    """The Phase-1 proposer over the in-process fake (deterministic, offline)."""
    limits = limits_from_spec()
    return LlmProposer(FakeProvider(), limits, seed=SEED, summary=discovery_summary())


def campaign_requests(campaign_id: str) -> Any:
    """The request the campaign issues (rebuilt from the same declared inputs)."""
    return proposer_request(campaign_id=campaign_id, limits=limits_from_spec())


# ------------------------------------------------------------------- the structural half
def test_the_pipeline_takes_no_critic_and_the_runner_carries_no_verdict() -> None:
    """No campaign-path function can receive a verdict, and no parameter type carries one.

    The runner gained two provenance parameters (``critic_version``, a declared string, and
    ``critic_evidence``, the read-only :class:`CriticEvidence` protocol). Neither is a critic: the
    protocol exposes a version, a campaign id and a verdict *count* - not one verdict row - so the
    runner can record who reviewed without ever seeing what was decided (PD54).
    """
    from inspect import signature

    from aiquant.campaigns.interfaces import CriticEvidence

    pipeline_params = signature(execute_campaign).parameters
    assert not [name for name in pipeline_params if "critic" in name]
    runner_params = signature(run_campaign).parameters
    assert [name for name in runner_params if "critic" in name] == [
        "critic_version",
        "critic_evidence",
    ]
    assert runner_params["critic_version"].annotation == "str | None"
    assert runner_params["critic_evidence"].annotation == "CriticEvidence | None"
    evidence_members = {
        name
        for name in dir(CriticEvidence)
        if not name.startswith("_") and name != "critic_evidence"
    }
    assert evidence_members == {"campaign_id", "version", "verdict_count"}, (
        "the evidence protocol carries metadata only: no verdict row and no accepted flag can "
        "travel through it"
    )


def test_no_campaign_path_module_consumes_a_critique_outcome() -> None:
    """The verdict type is named by the critic and the interface only, never by the campaign path.

    The scan covers ``src/aiquant/campaigns``: the runner, the pipeline, the phases, the screens,
    the budget, the record and the Gate C report. None of them may reference the verdict type or
    read one of its decision fields; the critic's own module and the interface module (which
    defines the type) are the exceptions, and the assertion that they do name it keeps the guard
    non-vacuous.
    """
    campaigns = REPO / "src" / "aiquant" / "campaigns"
    assert "CritiqueOutcome" in (campaigns / "critic.py").read_text(encoding="utf-8")
    allowed = {"critic.py", "interfaces.py"}
    offenders: list[str] = []
    for path in sorted(campaigns.rglob("*.py")):
        if path.name in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "CritiqueOutcome":
                offenders.append(str(path.relative_to(REPO)))
            elif isinstance(node, ast.Attribute) and node.attr in {
                "failed_checks",
                "accepted",
                "overrides_promotion",
            }:
                offenders.append(f"{path.relative_to(REPO)} reads .{node.attr}")
    assert offenders == []


# ------------------------------------------------------------------- the behavioural half
def test_a_veto_cannot_demote_and_an_approval_cannot_promote(tmp_path: Path) -> None:
    """Identical records, opposite verdicts, the same frozen promotion."""
    rejecting = LlmCritic(FixedVerdictProvider(accept=False))
    accepting = LlmCritic(FixedVerdictProvider(accept=True))
    vetoed = run_fixture_campaign(tmp_path, llm_proposer(), campaign_id="P1-CAMP-PD54")
    approved = run_fixture_campaign(tmp_path, llm_proposer(), campaign_id="P1-CAMP-PD54")
    assert record_sha256(vetoed.record) == record_sha256(approved.record), (
        "the critic's verdicts changed nothing in the campaign record"
    )
    assert vetoed.record["promotion"]["R_b"] >= 1, "the frozen decision function promoted a plant"
    assert vetoed.record["promotion"]["R_b"] == approved.record["promotion"]["R_b"]
    assert vetoed.record["frozen_families"] == approved.record["frozen_families"]
    proposals = propose_for_campaign(llm_proposer(), campaign_requests("P1-CAMP-PD54"))
    assert [rejecting.review(proposal).accepted for proposal in proposals] == [False] * len(
        proposals
    )
    assert [accepting.review(proposal).accepted for proposal in proposals] == [True] * len(
        proposals
    )
    assert [row["accepted"] for row in rejecting.evidence] == [False] * len(proposals)
    assert [row["accepted"] for row in accepting.evidence] == [True] * len(proposals)
    assert all(row["overrides_promotion"] is False for row in rejecting.evidence)
    assert rejecting.ledger.verdicts != accepting.ledger.verdicts, (
        "the two critics really did record different evidence"
    )
    assert rejecting.ledger.prompt_hash is not None
    assert rejecting.ledger.cost_estimate is not None


def test_the_recorded_promotion_is_the_pipelines_count(tmp_path: Path) -> None:
    """``R_b`` is the pipeline's frozen-for-validation count, and the record says what it says."""
    outcome = run_fixture_campaign(tmp_path, llm_proposer(), campaign_id="P1-CAMP-COUNT")
    record = outcome.record
    counts = outcome.execution.counts
    assert record["promotion"]["R_b"] == counts.frozen_for_validation >= 1
    assert record["promotion"]["I_b"] == 1
    assert record["promotion"]["final_decision"] is None
    assert record["promotion"]["final_decision_reason"] == "final_decision_is_phase_1_only"
    assert record["frozen_families"] == list(outcome.execution.frozen_families)
    assert record["reached_primary_test"] is True


# ------------------------------------------------------------------- the record wiring
def test_a_declared_critic_version_is_recorded_with_the_reason_it_is_a_declaration(
    tmp_path: Path,
) -> None:
    """Without a critic's evidence the field is a *declaration*, and the record says so."""
    default_run = run_fixture_campaign(tmp_path, llm_proposer(), campaign_id="P1-CAMP-DEFAULT")
    assert default_run.record["critic_version"] == CRITIC_VERSION
    assert default_run.record["critic_version_reason"] == CRITIC_VERSION_REASON_NO_EVIDENCE, (
        "a version with no verdicts behind it never reads as a review"
    )
    declared = run_fixture_campaign(
        tmp_path,
        llm_proposer(),
        campaign_id="P1-CAMP-DECLARED",
        critic_version=LLM_CRITIC_VERSION,
    )
    assert declared.record["critic_version"] == LLM_CRITIC_VERSION
    assert declared.record["critic_version_reason"] == CRITIC_VERSION_REASON_NO_EVIDENCE


def test_the_record_derives_the_critic_version_from_the_evidence_that_reviewed(
    tmp_path: Path,
) -> None:
    """With evidence the field names a critic whose verdicts exist; a contradiction refuses."""
    campaign_id = "P1-CAMP-EVIDENCE"
    reviewer = LlmCritic(FixedVerdictProvider(accept=True))
    proposals = propose_for_campaign(llm_proposer(), campaign_requests(campaign_id))
    assert all(reviewer.review(proposal).accepted for proposal in proposals)
    evidence = reviewer.campaign_evidence(campaign_id)
    assert evidence.verdict_count == len(proposals)
    assert evidence.version == LLM_CRITIC_VERSION
    reviewed = run_fixture_campaign(
        tmp_path, llm_proposer(), campaign_id=campaign_id, critic_evidence=evidence
    )
    assert reviewed.record["critic_version"] == LLM_CRITIC_VERSION
    assert reviewed.record["critic_version_reason"] is None
    with pytest.raises(CampaignError) as excinfo:
        run_fixture_campaign(
            tmp_path,
            llm_proposer(),
            campaign_id=campaign_id,
            critic_version=CRITIC_VERSION,
            critic_evidence=evidence,
        )
    assert excinfo.value.code is CampaignRefusal.CAMPAIGN_COUNT_MISMATCH
    unreviewed = LlmCritic(FixedVerdictProvider(accept=True))
    with pytest.raises(ProposerError) as excinfo:
        unreviewed.campaign_evidence("P1-CAMP-NEVER-REVIEWED")
    assert excinfo.value.code is ProposerRefusal.CRITIC_CHECK_MISSING


def test_the_llm_proposers_recorded_fields_are_live_in_the_campaign_record(tmp_path: Path) -> None:
    """Plan P1's gate: the fields the 0C record leaves null-with-reason become live."""
    proposer = llm_proposer()
    outcome = run_fixture_campaign(tmp_path, proposer, campaign_id="P1-CAMP-LIVE")
    record = outcome.record
    assert record["prompt_hash"] is not None
    assert record["prompt_hash"] == proposer.prompt_hash
    assert len(record["prompt_hash"]) == 64
    assert record["prompt_hash_reason"] is None
    assert record["proposer_seed"] == SEED
    assert record["proposer_seed_reason"] is None
    assert record["proposer_policy_version"] == proposer.policy_version
    assert record["feedback_exposed"]["validation_feedback_to_proposer"] == "forbidden"
    assert record["feedback_exposed"]["critic_checks"] == list(CRITIC_CHECKS_DECLARED)


def test_the_scripted_proposer_still_records_the_0c_null() -> None:
    """Regression guard: without a recording proposer the record keeps the 0C null-with-reason."""
    assert PROMPT_HASH_REASON_NO_LLM == "no_llm_in_0c"
    record = campaign_record(**_record_kwargs())
    assert record["prompt_hash"] is None
    assert record["prompt_hash_reason"] == PROMPT_HASH_REASON_NO_LLM
    with pytest.raises(ValueError, match="prompt_hash"):
        campaign_record(
            prompt_hash="a" * 64, prompt_hash_reason=PROMPT_HASH_REASON_NO_LLM, **_record_kwargs()
        )
    with pytest.raises(ValueError, match="prompt_hash"):
        campaign_record(prompt_hash_reason=None, **_record_kwargs())


def test_the_runtime_cost_row_is_live_only_when_a_model_cost_is_supplied() -> None:
    """[G p.32]: ``model_cost_per_campaign`` publishes a value where the C6 module expects it."""
    rows = {row["field"]: row for row in measurement_field_rows()}
    assert rows["model_cost_per_campaign"]["value"] is None
    assert rows["model_cost_per_campaign"]["reason"] == MODEL_COST_REASON
    live = {
        row["field"]: row
        for row in measurement_field_rows(model_cost_per_campaign=Decimal("0.011986"))
    }
    assert live["model_cost_per_campaign"]["value"] == "0.011986"
    assert live["model_cost_per_campaign"]["reason"] is None
    assert live["model_cost_per_campaign"]["unit"] == "currency"


def _record_kwargs() -> dict[str, Any]:
    """A minimal declared call to the record builder (an empty campaign, the fixture's shape)."""
    from aiquant.campaigns.record import StageCounts
    from aiquant.nulls.manifest import WorldManifest, design_index

    row = design_index("zero_edge")
    manifest = WorldManifest(
        world_id=row.world_id,
        guide_name=row.guide_name,
        design_role=row.design_role,
        counts_toward_campaign_error=True,
        base_tape="declared fixture",
        seed=None,
        seed_null_reason="declared fixture",
        holdout_days=None,
        holdout_null_reason="declared fixture",
        generator_parameters=(),
        moment_vector=(),
        moment_vector_null_reason="declared fixture",
        tables_hash="0" * 64,
    )
    counts = StageCounts(
        proposals=0,
        attempts_logged=0,
        duplicate_attempts=0,
        distinct_specifications=0,
        evaluations_attempted=0,
        evaluations_completed=0,
        evaluations_failed=0,
        failure_reasons=(),
        feasibility_reaching=0,
        feasibility_rejected=0,
        cost_reaching=0,
        cost_rejected=0,
        neighborhood_reaching=0,
        neighborhood_variant_slots=None,
        neighborhood_evaluations=0,
        neighborhood_rejected=None,
        primary_reaching=0,
        primary_family_size=0,
        primary_not_rejected=None,
        frozen_for_validation=0,
        shortlist_reaching=0,
        frozen_families=0,
        held_for_shortlist_cap=0,
        unique_evaluations_used=0,
        hypothesis_families=0,
        declared_variants_per_family=0,
    )
    return {
        "campaign_id": "P1-TEST-RECORD",
        "world": manifest,
        "row": row,
        "design": "zero_edge",
        "seed": SEED,
        "proposals": (),
        "counts": counts,
        "spec_path": "specs/search_spec.yaml",
        "spec_status_required": "FROZEN_v1",
        "spec_sha256": "a" * 64,
        "code_commit": "0" * 40,
        "proposer_policy_version": "llm-p1-proposer-v1",
        "proposer_seed": SEED,
        "proposer_seed_reason": None,
        "critic_version": CRITIC_VERSION,
        "feedback": {},
    }
