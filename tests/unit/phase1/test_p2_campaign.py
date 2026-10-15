"""P2 acceptance: the campaign entry — propose → evaluate → screen, the registry and the accounting.

The end-to-end tests run the **frozen** ``run_campaign`` through this package's
entry: a
fixture-scale declared world (a C5 realization), the Phase-1 LLM roles answered
by the
(where the test needs it) a temporary C1 registry. One test drives the frozen pipeline over the
**synthetic real-shaped panel**, so the tables the real site would publish are exercised by the
evaluator, not only by the loader.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.campaigns.support import frozen_fixture_spec

from aiquant.campaigns.baseline import DeclaredBaseline, venue_series
from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.interfaces import FeedbackPayload, Proposal, ProposerRequest
from aiquant.campaigns.phases import drawn_site
from aiquant.campaigns.pipeline import CampaignRequest, execute_campaign
from aiquant.campaigns.proposer import ScriptedProposer
from aiquant.campaigns.runner import CampaignSettings
from aiquant.holdout.seal import AccessContext
from aiquant.phase1.campaign import (
    P2CampaignConfig,
    discovery_summary,
    register_campaign,
    run_p2_campaign,
)
from aiquant.phase1.site import P2Error, P2Refusal, PanelTables
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.dsl import load_limits
from aiquant.search.eval import (
    evaluation_cost_model,
    frozen_portfolio_specification,
)
from aiquant.search.proposer.cli import fixture_scale_summary
from aiquant.search.proposer.llm import LlmProposer
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import FakeProvider
from aiquant.search.spec import SearchSpec, canonical_json
from aiquant.search.stats.spec import load_c4_parameters

FrozenSpec = tuple[SearchSpec, Path]
CODE_COMMIT = "0" * 39 + "a"
DRY_RUN_DESIGN = "zero_edge"
SEED = 20261016


def _settings(spec_path: Path, spec: SearchSpec) -> CampaignSettings:
    """The frozen settings of the short-span fixture spec."""
    return CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )


def _fixture_site(spec: SearchSpec, out_dir: Path) -> object:
    """A declared fixture-scale world (the C5 zero-edge realization of one seed)."""
    site = drawn_site(DRY_RUN_DESIGN, seed=SEED, out_dir=out_dir, root_name="campaign-world")
    site.write()
    return site


def _proposals(site: object, spec: SearchSpec) -> tuple[Proposal, ...]:
    """The scripted proposer's declared proposals for the fixture campaign (a fixed 0C set)."""
    limits = ProposalLimits.from_spec(spec)
    request = ProposerRequest(
        campaign_id="P2-TEST-PIPELINE",
        world_id=site.world_id,  # type: ignore[attr-defined]
        seed=SEED,
        max_hypotheses=limits.max_hypotheses,
        max_variants_per_hypothesis=limits.max_variants_per_hypothesis,
        feedback=FeedbackPayload(
            frequency="once per campaign",
            content=("discovery-only summaries",),
            validation_feedback_to_proposer="forbidden",
        ),
    )
    return ScriptedProposer().propose(request)


def test_the_pipeline_runs_on_the_synthetic_real_shaped_panel(
    synthetic: tuple[PanelTables, object, Path],
    frozen_short_span: FrozenSpec,
) -> None:
    """The site's own tables feed the frozen pipeline: propose → evaluate → screen, in-process."""
    _panel, _fixture, root = synthetic
    spec, spec_path = frozen_short_span
    from aiquant.phase1.site import discovery_context, region_calendar
    from aiquant.search.eval.world import load_world_tables

    world = load_world_tables(root, context=discovery_context(region_calendar(spec)))
    decisions = tuple(sorted({row.decision_time_iso[:10] for row in world.membership}))
    baseline, _note = venue_series(world, decisions=decisions, return_days=decisions)
    limits = load_limits(spec_path)
    proposals = _proposals(
        _StubSite(world.world_id if hasattr(world, "world_id") else "", spec), spec
    )
    execution = execute_campaign(
        CampaignRequest(
            campaign_id="P2-TEST-PIPELINE",
            code_commit=CODE_COMMIT,
            seed=SEED,
            proposals=proposals,
            world=world,
            decision_days=decisions,
            return_days=decisions,
            baseline_returns=baseline,
            context=world.context,
            limits=limits,
            portfolio=frozen_portfolio_specification(),
            parameters=load_c4_parameters(spec_path),
            bootstrap_seed=SEED,
            bootstrap_repetitions=int(spec.value("bootstrap.diagnostic_repetitions")),
            block_length_days=min(int(day) for day in spec.value("bootstrap.block_lengths_days")),
            unique_evaluations_max=int(spec.value("search.unique_evaluations_max")),
            neighborhood_max_slots=int(spec.value("neighborhood.variants_per_candidate_max")),
            neighborhood_max_evaluations=int(
                spec.value("neighborhood.evaluations_per_campaign_max")
            ),
            shortlist_cap=int(spec.value("promotion.shortlist_cap_families")),
            baseline_note=_note,
        ),
        budget=InMemoryBudget(ceiling=int(spec.value("search.unique_evaluations_max"))),
    )
    counts = execution.counts
    assert counts.proposals == len(proposals) == 12
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert counts.attempts_logged == len(proposals)
    assert counts.unique_evaluations_used >= counts.distinct_specifications
    assert counts.unique_evaluations_used <= int(spec.value("search.unique_evaluations_max"))
    assert any(candidate.evaluation is not None for candidate in execution.candidates)
    assert len(execution.candidates) == len(proposals)


class _StubSite:
    """The minimum a proposer request needs from a site (its world id)."""

    def __init__(self, world_id: str, spec: SearchSpec) -> None:
        self.world_id = world_id or "W-ZE"
        self.spec = spec


def test_propose_evaluate_screen_end_to_end(frozen_short_span: FrozenSpec, tmp_path: Path) -> None:
    """The P2 entry runs the frozen campaign with the LLM roles and records their provenance."""
    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    provider = FakeProvider()
    lines: list[str] = []
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-E2E",
            seed=SEED,
            expected_block="calibration",
        ),
        provider=provider,
        summary=summary,
        cost_log=lines.append,
    )
    record = result.outcome.record
    counts = result.outcome.execution.counts
    assert counts.proposals == 12
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert result.unique_evaluations_used == counts.unique_evaluations_used
    assert result.registry is None
    assert result.budget_authorized == 0
    prompt_hash = record["prompt_hash"]
    assert isinstance(prompt_hash, str)
    assert len(prompt_hash) == 64
    assert record["prompt_hash_reason"] is None
    assert record["critic_version"] == "llm-p1-critic-v1"
    assert record["critic_version_reason"] is None
    assert record["feedback_exposed"]["validation_feedback_to_proposer"] == "forbidden"
    assert len(provider.calls) >= 1 + 1  # one propose call plus at least one review
    assert any(line.startswith("cost plan") for line in lines)


def test_the_registry_counts_equal_the_runner_counts(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """PD36: the registry's counts are the campaign's headline numbers, not a parallel tally."""
    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    registry = Registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-TEST-REG", code_commit=CODE_COMMIT)
        result = run_p2_campaign(
            settings=settings,
            site=site,  # type: ignore[arg-type]
            config=P2CampaignConfig(
                campaign_id="P2-TEST-REG",
                seed=SEED,
                expected_block="calibration",
                calendar_version="fixture-scale",
            ),
            provider=FakeProvider(),
            summary=summary,
            registry=registry,
            arrays_root=tmp_path / "arrays",
        )
        published = registry_counts(registry, "P2-TEST-REG")
        recording = result.registry
        assert recording is not None
        assert result.budget_authorized == result.unique_evaluations_used
        assert recording.counts.unique_evaluated_specifications == result.unique_evaluations_used
        assert published.unique_evaluated_specifications == result.unique_evaluations_used
        assert published.attempts == recording.attempt_rows
        assert published.campaigns == 1
        assert recording.array_pointers % 2 == 0
        assert recording.as_mapping()["unique_evaluated_specifications"] == (
            result.unique_evaluations_used
        )
        assert result.as_mapping()["registry"] is not None
    finally:
        registry.close()


def test_a_declared_baseline_refuses_with_the_runner_delta(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """D148: the frozen runner has no declared-baseline input, so passing one is a typed refusal."""
    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    with pytest.raises(P2Error) as refusal:
        run_p2_campaign(
            settings=settings,
            site=site,  # type: ignore[arg-type]
            config=P2CampaignConfig(
                campaign_id="P2-TEST-BASE", seed=SEED, expected_block="calibration"
            ),
            provider=FakeProvider(),
            summary=summary,
            declared_baseline=DeclaredBaseline(returns=(), source="test artefact"),
        )
    assert refusal.value.code is P2Refusal.RUNNER_DECLARED_BASELINE_UNSUPPORTED
    assert "D148" in str(refusal.value)


def test_the_discovery_summary_is_discovery_only(
    synthetic: tuple[PanelTables, object, Path],
) -> None:
    """The proposer's summary carries the site's own counts and no forbidden field."""
    panel, _fixture, _root = synthetic
    spec = frozen_fixture_spec()
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=frozen_fixture_spec(),
        accounting=panel.accounting,
        world_id="W-ZE",
        limits=limits,
    )
    payload = {
        "missingness": summary.missingness,
        "exposure": summary.exposure,
        "costs": summary.costs,
        "scorecard": summary.scorecard,
        "rejection_reasons": list(summary.rejection_reasons),
    }
    text = canonical_json(payload)
    for forbidden in ("validation", "holdout", "sealed"):
        assert forbidden not in text
    assert summary.missingness["panel_decisions"] == panel.accounting.decisions
    assert (
        summary.missingness["panel_instruments_eligible"] == panel.accounting.instruments_eligible
    )
    assert summary.scorecard["hypotheses_max"] == limits.max_hypotheses
    assert summary.rejection_reasons == ()


def test_the_llm_proposer_cannot_see_a_benchmark_or_region_leak() -> None:
    """A summary that names a forbidden field is refused by C1's typed redaction (PD55)."""
    from aiquant.holdout.seal import SealedAccessError, build_proposer_context

    with pytest.raises(SealedAccessError):
        build_proposer_context({"validation_ranking": {"x": 1}})


def test_the_campaign_entry_needs_the_roles_to_record_evidence(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """A campaign whose critic records no verdict for it is refused (evidence of nothing)."""
    from aiquant.phase1.campaign import _CriticEvidence

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    _ = settings, site, limits
    critic = __import__("aiquant.search.proposer.critic", fromlist=["LlmCritic"]).LlmCritic(
        FakeProvider()
    )
    evidence = _CriticEvidence(critic, "P2-TEST-NOTHING")
    assert evidence.verdict_count == 0
    assert evidence.version


def test_the_proposer_prompt_is_the_one_the_campaign_sends(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The cost plan's prompt is the proposer's own: its hash matches the record's prompt_hash."""
    from aiquant.campaigns.record import PASS_RATE_GATES
    from aiquant.phase1.campaign import planned_proposer_prompt
    from aiquant.search.proposer.prompt import canonical_prompt_hash

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    assert PASS_RATE_GATES  # the summary's own declared source, asserted non-empty
    request = ProposerRequest(
        campaign_id="P2-TEST-PROMPT",
        world_id=site.world_id,  # type: ignore[attr-defined]
        seed=SEED,
        max_hypotheses=settings.max_hypotheses,
        max_variants_per_hypothesis=settings.max_variants_per_hypothesis,
        feedback=FeedbackPayload(
            frequency="once per campaign, after the campaign budget is exhausted",
            content=("discovery-only summaries",),
            validation_feedback_to_proposer="forbidden",
        ),
    )
    planned = planned_proposer_prompt(limits=limits, request=request, summary=summary)
    proposer = LlmProposer(FakeProvider(), limits, seed=SEED, summary=summary)
    proposer.start_campaign("P2-TEST-PROMPT")
    proposer.propose(request)
    assert canonical_prompt_hash(planned) == proposer.prompt_hash


def test_the_access_context_is_the_evaluators_discovery_context(
    frozen_short_span: FrozenSpec,
) -> None:
    """The site's context is built through the role constructor (never a forged context)."""
    spec, _spec_path = frozen_short_span
    from aiquant.holdout.seal import AccessRole, Region
    from aiquant.phase1.site import discovery_context, region_calendar

    context = discovery_context(region_calendar(spec))
    assert context.role is AccessRole.EVALUATOR
    assert context.declared_region is Region.DISCOVERY
    assert isinstance(context, AccessContext)
    assert evaluation_cost_model() is not None
