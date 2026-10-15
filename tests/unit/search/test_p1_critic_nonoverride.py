"""PD54: the critic's verdicts are recorded evidence and can never move a candidate.

``docs/plan_phase1.md`` PD54: "the critic is an LLM mirror of the scripted critic. Its verdicts are
recorded evidence; the frozen decision function (screens, freeze rule, primary test) remains
the only thing that promotes [G p.35]. A critic veto cannot override a frozen-rule
promotion, and a critic approval cannot promote."

Reading C6-R15 (``specs/c6_design.md``; the controller's ruling of 2026-10-12) refined the role:
the runner now takes an optional critic as the **propose-stage filter** (it reviews every proposal
before the pipeline sees anything and drops the refused ones), the CLI/phase driver constructs the
scripted critic, and the review is recorded in the campaign record. PD54's property survives the
refinement and is what these tests pin:

1. **structurally** - the frozen decision function takes no critic: ``execute_campaign`` has no
   critic-named parameter, and no decision-function module (the pipeline, the screens, the budget,
   the record, the Gate C report) names ``CritiqueOutcome`` or reads a verdict field. The runner's
   critic-named parameters are the filter object, the recorded version *string* and the read-only
   ``CriticEvidence`` protocol (a version, a campaign id and a verdict *count* - never a verdict
   row), and the filter is the runner's only use of a verdict;
2. **behaviourally** - a critic that accepts every proposal reproduces the no-critic promotion
   exactly (an approval promotes nothing), and a critic that rejects every proposal drops every
   proposal *before* evaluation (a veto demotes nothing, because nothing the frozen rules promoted
   is ever touched - the pipeline sees no proposal at all);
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

    The in-process fake mirrors the scripted checks - which now accept the campaign-shaped block
    source as well (the scripted critic's unavailable-input check reads the source's *references*
    through the frozen DSL parser) - but a mirror cannot produce a verdict the test chooses: a test
    that needs a reviewer **rejecting every proposal** states its verdict directly, which is exactly
    what a model's answer is, a declared text. The two critics below disagree on every proposal, so
    the comparison that follows is not vacuous.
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
#: The frozen decision function's own modules (PD54/C6-R15): none of them may name a verdict.
DECISION_FUNCTION_MODULES = (
    "pipeline.py",
    "screen.py",
    "budget.py",
    "record.py",
    "gate_c.py",
    "calibration.py",
    "bound.py",
    "power.py",
    "runtime.py",
    "baseline.py",
)


def test_the_frozen_decision_function_takes_no_critic_and_the_runner_only_the_filter() -> None:
    """No decision function can receive a verdict; the runner's critic parameters carry none.

    The runner gained two provenance parameters (``critic_version``, a declared string, and
    ``critic_evidence``, the read-only :class:`CriticEvidence` protocol). Neither is a critic: the
    protocol exposes a version, a campaign id and a verdict *count* - not one verdict row - so the
    runner can record who reviewed without ever seeing what was decided (PD54). The filter
    (``critic``) is the runner's only use of a verdict (C6-R15).
    """
    from inspect import signature

    from aiquant.campaigns.interfaces import CriticEvidence

    pipeline_params = signature(execute_campaign).parameters
    assert not [name for name in pipeline_params if "critic" in name]
    runner_params = signature(run_campaign).parameters
    assert [name for name in runner_params if "critic" in name] == [
        "critic_version",
        "critic",
        "critic_evidence",
    ]
    assert runner_params["critic_version"].annotation == "str | None"
    assert runner_params["critic"].annotation == "Critic | None"
    assert runner_params["critic_evidence"].annotation == "CriticEvidence | None"
    assert "critic" not in run_campaign.__code__.co_varnames[:2]
    evidence_members = {
        name
        for name in dir(CriticEvidence)
        if not name.startswith("_") and name != "critic_evidence"
    }
    assert evidence_members == {"campaign_id", "version", "verdict_count"}, (
        "the evidence protocol carries metadata only: no verdict row and no accepted flag can "
        "travel through it"
    )


def test_no_decision_function_module_consumes_a_critique_outcome() -> None:
    """The verdict type is read by the critic, the interface and the runner's filter only.

    The scan covers the frozen decision function's modules (C6-R15/PD54): the pipeline, the
    screens, the budget, the record and the Gate C report may not name the verdict type or read one
    of its decision fields. The critic's own module, the interface module that defines the type and
    the runner (whose only use is the propose-stage filter) are the exceptions, and the assertions
    below keep the guard non-vacuous by naming what was scanned and what the runner does with it.
    """
    campaigns = REPO / "src" / "aiquant" / "campaigns"
    assert "CritiqueOutcome" in (campaigns / "critic.py").read_text(encoding="utf-8")
    offenders: list[str] = []
    for name in DECISION_FUNCTION_MODULES:
        path = campaigns / name
        assert path.is_file(), f"the decision-function module {name} is missing"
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
    # the runner's critic use is the propose-stage filter, never a decision input
    runner_source = (campaigns / "runner.py").read_text(encoding="utf-8")
    assert "review_proposals(critic, proposed)" in runner_source
    assert runner_source.count("execute_campaign(") == 1
    assert "critic=critic" not in runner_source, "the filter is never handed to the pipeline"


# ------------------------------------------------------------------- the behavioural half
def test_an_approval_cannot_promote_and_a_veto_only_drops_before_evaluation(tmp_path: Path) -> None:
    """PD54 under the C6-R15 filter: approval reproduces the no-critic promotion; veto drops all."""
    accepting = LlmCritic(FixedVerdictProvider(accept=True))
    rejecting = LlmCritic(FixedVerdictProvider(accept=False))
    plain = run_fixture_campaign(tmp_path, llm_proposer(), campaign_id="P1-CAMP-PD54")
    approved = run_fixture_campaign(
        tmp_path, llm_proposer(), campaign_id="P1-CAMP-PD54", critic=accepting
    )
    vetoed = run_fixture_campaign(
        tmp_path, llm_proposer(), campaign_id="P1-CAMP-PD54", critic=rejecting
    )
    # an approval promotes nothing: the frozen rules produce exactly the same promotion
    assert plain.record["promotion"]["R_b"] >= 1, "the frozen decision function promoted a plant"
    assert approved.record["promotion"] == plain.record["promotion"]
    assert approved.record["frozen_families"] == plain.record["frozen_families"]
    assert approved.record["reached_primary_test"] == plain.record["reached_primary_test"] is True
    # the accepting review really ran (12 verdicts, all accepted) and is recorded
    assert approved.record["critic"]["reviewed"] == 12
    assert approved.record["critic"]["accepted"] == 12
    assert approved.record["critic"]["refused"] == 0
    assert approved.record["critic_version"] == LLM_CRITIC_VERSION, (
        "the object that reviewed names itself in the record"
    )
    assert accepting.ledger.verdicts != []
    # a veto demotes nothing: there is no promoted candidate to touch - the pipeline never sees one
    assert vetoed.record["promotion"]["R_b"] == 0
    assert vetoed.record["promotion"]["I_b"] == 0
    assert vetoed.record["reached_primary_test"] is False
    assert vetoed.execution.counts.proposals == 0
    assert vetoed.execution.counts.unique_evaluations_used == 0
    assert vetoed.record["critic"]["reviewed"] == 12
    assert vetoed.record["critic"]["accepted"] == 0
    assert vetoed.record["critic"]["refused"] == 12
    assert all(row["overrides_promotion"] is False for row in rejecting.evidence)
    assert [row["accepted"] for row in rejecting.evidence] == [False] * 12
    assert [row["accepted"] for row in accepting.evidence] == [True] * 12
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
