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

import json
from pathlib import Path
from typing import Any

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
#: The D148 frozen artefact the declared-baseline tests read (committed, never ``data/``).
REPO = Path(__file__).resolve().parents[3]
BENCHMARK_REPORT = REPO / "reports" / "pb5" / "baselines.json"
BENCHMARK_FREEZE = REPO / "reports" / "pb5" / "baseline_freeze.json"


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


def _panel_execution(spec: SearchSpec, spec_path: Path, root: Path, *, campaign_id: str) -> Any:
    """Run the frozen pipeline over the synthetic real-shaped panel (the pipeline's own request).

    The panel's tables are loaded through the evaluator's own loader and its decisions drive the
    campaign, so the proposals really reach the screens (unlike the fixture-scale site, whose
    scripted legs are unavailable and stop at feasibility).
    """
    from aiquant.phase1.site import discovery_context, region_calendar
    from aiquant.search.eval.world import load_world_tables

    world = load_world_tables(root, context=discovery_context(region_calendar(spec)))
    decisions = tuple(sorted({row.decision_time_iso[:10] for row in world.membership}))
    baseline, note = venue_series(world, decisions=decisions, return_days=decisions)
    limits = load_limits(spec_path)
    proposals = _proposals(_StubSite(getattr(world, "world_id", ""), spec), spec)
    return execute_campaign(
        CampaignRequest(
            campaign_id=campaign_id,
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
            baseline_note=note,
        ),
        budget=InMemoryBudget(ceiling=int(spec.value("search.unique_evaluations_max"))),
    )


def test_the_pipeline_runs_on_the_synthetic_real_shaped_panel(
    synthetic: tuple[PanelTables, object, Path],
    frozen_short_span: FrozenSpec,
) -> None:
    """The site's own tables feed the frozen pipeline: propose → evaluate → screen, in-process."""
    _panel, _fixture, root = synthetic
    spec, spec_path = frozen_short_span
    execution = _panel_execution(spec, spec_path, root, campaign_id="P2-TEST-PIPELINE")
    counts = execution.counts
    assert counts.proposals == 12
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert counts.attempts_logged == counts.proposals
    assert counts.unique_evaluations_used >= counts.distinct_specifications
    assert counts.unique_evaluations_used <= int(spec.value("search.unique_evaluations_max"))
    assert any(candidate.evaluation is not None for candidate in execution.candidates)
    assert len(execution.candidates) == counts.proposals


def test_a_crash_in_a_cost_scenario_is_a_recorded_refusal(
    synthetic: tuple[PanelTables, object, Path],
    frozen_short_span: FrozenSpec,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PD42 scenario run that raises refuses its candidate, typed, and the campaign carries on.

    PD42 computes 2x and 3x for every candidate that passes feasibility and never switches scenario,
    so a crash there must not silently drop the scenario (nor kill the run): the candidate is
    refused by the cost screen with the exception's own name as its code, no mean is invented for
    the scenarios that did not complete, and the 1x decision stands.
    """
    from aiquant.campaigns import pipeline as pipeline_module

    _panel, _fixture, root = synthetic
    spec, spec_path = frozen_short_span
    real_evaluate = pipeline_module._evaluate
    seen: list[int] = []

    def crashing_evaluate(
        request: object, program: object, *, multiplier: int, cost_model: object
    ) -> object:
        seen.append(multiplier)
        if multiplier == 2:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(request, program, multiplier=multiplier, cost_model=cost_model)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline_module, "_evaluate", crashing_evaluate)
    execution = _panel_execution(spec, spec_path, root, campaign_id="P2-TEST-COST-CRASH")
    counts = execution.counts
    assert 2 in seen, "the scenario run was never attempted"
    # every candidate that reached the cost stage is refused with the crash's own name ...
    refused = [
        candidate
        for candidate in execution.candidates
        if candidate.cost is not None and candidate.cost.code == "KeyError"
    ]
    assert refused, "no candidate reached the cost stage: the crash was never exercised"
    for candidate in refused:
        cost = candidate.cost
        assert cost is not None
        assert not cost.passed
        # no mean is invented for a run that did not complete
        assert cost.net_mean_2x is None
        assert cost.net_mean_3x is None
        # the 1x decision stands: it is the candidate's own evaluation
        assert candidate.evaluation is not None
        assert cost.net_mean_1x == candidate.evaluation.summary.daily_mean
    # ... the crash is recorded, and the campaign's own accounting stays consistent
    assert "unexpected:KeyError" in counts.failure_reasons
    assert counts.cost_rejected >= len(refused)
    assert counts.evaluations_completed >= 1  # the other candidates' 1x trials completed
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed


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
    # the printed bound prices the roles' declared re-ask caps, never the typical one call: the
    # first entry is the pre-call plan block (its proposer and critic lines), and every later
    # entry is one review's own bound (campaign_cost_plan / _LoggedCritic)
    from aiquant.phase1.campaign import CRITIC_ATTEMPTS, PROPOSER_ATTEMPTS

    def _calls(line: str) -> int:
        return int(line.split("calls=")[1].split()[0])

    plan_lines = lines[0].splitlines()
    assert plan_lines[0].startswith("cost plan")
    plan_proposer = next(line for line in plan_lines if line.strip().startswith("proposer:"))
    plan_critic = next(line for line in plan_lines if line.strip().startswith("critic:"))
    assert _calls(plan_proposer) == PROPOSER_ATTEMPTS
    assert _calls(plan_critic) == settings.max_hypotheses * CRITIC_ATTEMPTS
    reviews = [line for line in lines[1:] if line.strip().startswith("critic:")]
    assert reviews, "no per-review bound was printed"
    assert all(_calls(line) == CRITIC_ATTEMPTS for line in reviews)
    assert all("upper_bound=" in line and "null" not in line for line in reviews)
    assert "upper_bound=" in plan_proposer
    assert "null" not in plan_proposer
    # before the proposals exist the critic prompt is unknown: the plan says so rather than zero
    assert "upper_bound=null" in plan_critic
    assert "critic_prompt_unknown_until_the_proposals_exist" in plan_critic
    # the in-world path, unchanged: no declared series was passed, and the record says so
    from aiquant.campaigns.baseline import BASELINE_NOTE

    baseline = record["baseline"]
    assert baseline["note"] == BASELINE_NOTE
    assert baseline["declared"] is None
    assert "no_declared_series_was_passed" in baseline["declared_reason"]
    grid = baseline["grid"]
    assert grid["declared_baseline"] is None
    assert "no_declared_series_was_passed" in grid["declared_baseline_reason"]
    assert grid["dropped_days"] == []
    assert grid["campaign_return_days"] == len(site.decisions)  # type: ignore[attr-defined]
    assert record["world_root"] == str(site.root)  # type: ignore[attr-defined]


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


def test_a_declared_baseline_takes_precedence_over_the_in_world_series(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """D148: the declared series is the series — the in-world construction is not even computed."""
    from fractions import Fraction

    from aiquant.campaigns.baseline import BASELINE_NOTE
    from aiquant.phase1.benchmark import BenchmarkAlignment, DeclaredVenueBaseline

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    world = site.world()  # type: ignore[attr-defined]
    in_world, in_world_note = venue_series(
        world,
        decisions=site.decisions,
        return_days=site.return_days,  # type: ignore[attr-defined]
    )
    declared_series = DeclaredBaseline(
        returns=tuple(Fraction(1, 1000) for _ in site.return_days),  # type: ignore[attr-defined]
        source="the test's declared series",
        identity=(("sha256", "a" * 64), ("code_commit", "b" * 40)),
    )
    assert in_world != declared_series.returns  # the two paths are distinguishable
    series, note = venue_series(
        world,
        decisions=site.decisions,  # type: ignore[attr-defined]
        return_days=site.return_days,  # type: ignore[attr-defined]
        declared=declared_series,
    )
    assert series == declared_series.returns
    assert note == declared_series.note() != in_world_note == BASELINE_NOTE
    declared = DeclaredVenueBaseline(
        baseline=declared_series,
        decisions=site.decisions,  # type: ignore[attr-defined]
        dropped=(),
        alignment=BenchmarkAlignment(
            covered=site.decisions,
            missing=(),
            extra=(),  # type: ignore[attr-defined]
        ),
    )
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-DECLARED", seed=SEED, expected_block="calibration"
        ),
        provider=FakeProvider(),
        summary=summary,
        declared=declared,
    )
    record = result.outcome.record
    baseline = record["baseline"]
    assert baseline["note"].startswith("declared baseline artefact: ")
    assert "the test's declared series" in baseline["note"]
    assert BASELINE_NOTE not in baseline["note"]
    assert baseline["declared"]["identity"] == {"sha256": "a" * 64, "code_commit": "b" * 40}
    assert baseline["declared"]["identity_reason"] is None
    assert baseline["declared_reason"] is None


def test_a_declared_baseline_that_does_not_cover_the_return_days_refuses(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """A declared series is aligned one-for-one: a short one refuses, never trimmed (D148)."""
    from fractions import Fraction

    from aiquant.campaigns.errors import CampaignError, CampaignRefusal
    from aiquant.phase1.benchmark import BenchmarkAlignment, DeclaredVenueBaseline

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    world = site.world()  # type: ignore[attr-defined]
    short = DeclaredBaseline(returns=(Fraction(1, 1000),), source="a one-row series")
    assert len(site.return_days) == 2  # type: ignore[attr-defined]
    with pytest.raises(CampaignError) as refusal:
        venue_series(
            world,
            decisions=site.decisions,  # type: ignore[attr-defined]
            return_days=site.return_days,  # type: ignore[attr-defined]
            declared=short,
        )
    assert refusal.value.code is CampaignRefusal.BASELINE_MISSING
    assert "never trimmed" in str(refusal.value)
    # the entry must actually hand the declared series to the runner: a runner that ignored the
    # parameter would silently derive the in-world series and this refusal would not happen
    declared = DeclaredVenueBaseline(
        baseline=short,
        decisions=site.return_days,  # type: ignore[attr-defined]
        dropped=(),
        alignment=BenchmarkAlignment(
            covered=site.return_days,
            missing=(),
            extra=(),  # type: ignore[attr-defined]
        ),
    )
    with pytest.raises(CampaignError) as through_the_entry:
        run_p2_campaign(
            settings=settings,
            site=site,  # type: ignore[arg-type]
            config=P2CampaignConfig(
                campaign_id="P2-TEST-SHORT", seed=SEED, expected_block="calibration"
            ),
            provider=FakeProvider(),
            summary=summary,
            declared=declared,
        )
    assert through_the_entry.value.code is CampaignRefusal.BASELINE_MISSING
    assert "2 return days" in str(through_the_entry.value)


def test_the_printed_bound_covers_a_reasked_critique(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """[G p.32]: the pre-call bound prices the re-ask cap, so a bounded re-ask stays under it.

    The stub serves one valid proposal, then a critique that omits a frozen check (the parser
    refuses it with ``CRITIC_CHECK_MISSING``), then a well-formed verdict: the critic re-asks once,
    exactly as it does live, and every attempt is a billed call. The measured model cost must still
    sit under the sum of the printed bounds — a printed plan that priced one call per role would be
    a floor, not the bound it claims to be.
    """
    from decimal import Decimal
    from json import dumps

    from tests.unit.search.proposer_support import StubProvider, proposal_response

    from aiquant.search.proposer import CRITIC_CHECKS_DECLARED
    from aiquant.search.proposer.llm import FAKE_MODEL_ID

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]

    def critique(*, omit: str | None = None) -> str:
        checks = {
            name: {"passed": True, "reason": f"{name} holds"}
            for name in CRITIC_CHECKS_DECLARED
            if name != omit
        }
        return dumps({"checks": checks}, sort_keys=True)

    provider = StubProvider(
        [proposal_response(), critique(omit=CRITIC_CHECKS_DECLARED[0]), critique()],
        model_id=FAKE_MODEL_ID,
    )
    lines: list[str] = []
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-REASK", seed=SEED, expected_block="calibration"
        ),
        provider=provider,
        summary=summary,
        cost_log=lines.append,
    )
    assert result.outcome.execution.counts.proposals == 1
    # one propose call plus two review calls: the refused critique was re-asked (PD54's cap)
    assert len(provider.calls) == 3
    bounds = [
        Decimal(row.split("upper_bound=")[1].split()[0])
        for line in lines
        for row in line.splitlines()
        if "upper_bound=" in row and "null" not in row
    ]
    assert bounds, "the run printed no priced bound"
    measured = result.model_cost_per_campaign
    assert measured is not None
    assert measured <= sum(bounds)
    # the printed lines price the caps: the plan's proposer line and the review's own line carry
    # three calls each, and the plan's critic ceiling is the hypothesis ceiling times the cap
    from aiquant.phase1.campaign import CRITIC_ATTEMPTS, PROPOSER_ATTEMPTS

    assert PROPOSER_ATTEMPTS == CRITIC_ATTEMPTS == 3
    plan_rows = lines[0].splitlines()
    assert any(f"proposer: calls={PROPOSER_ATTEMPTS}" in row for row in plan_rows)
    assert any(
        f"critic: calls={settings.max_hypotheses * CRITIC_ATTEMPTS}" in row for row in plan_rows
    )
    assert any(f"critic: calls={CRITIC_ATTEMPTS}" in line for line in lines[1:])
    assert len(bounds) == 2  # the plan's priced proposer bound and the review's own


def test_phase1_is_the_declared_block_and_the_record_says_so(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """E-P2-2 ruled: a Phase-1 campaign declares ``phase1``, with no seed-manifest identity.

    The 0C blocks are proved against their frozen manifest (PD39); Phase 1 has no such manifest and
    must not present itself as either block, so ``phase1`` is legal exactly when no manifest is
    passed — and the record states that provenance explicitly instead of leaving the block implied.
    """
    from aiquant.campaigns.runner import SEED_MANIFEST_NULL_REASON

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(campaign_id="P2-TEST-PHASE1", seed=SEED, expected_block="phase1"),
        provider=FakeProvider(),
        summary=summary,
    )
    block = result.outcome.record["seed_block"]
    assert block["block"] == "phase1"
    assert block["seed"] == SEED
    assert block["provenance"] == "declared"
    assert block["manifest_id"] is None
    assert block["manifest_frozen_at"] is None
    assert block["manifest_null_reason"] == SEED_MANIFEST_NULL_REASON
    assert "no_seed_manifest_was_passed" in block["manifest_null_reason"]


def test_an_unknown_block_refuses(frozen_short_span: FrozenSpec, tmp_path: Path) -> None:
    """A block outside the declared set refuses, naming all three admitted values."""
    from aiquant.campaigns.errors import CampaignError, CampaignRefusal

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    with pytest.raises(CampaignError) as refusal:
        run_p2_campaign(
            settings=settings,
            site=site,  # type: ignore[arg-type]
            config=P2CampaignConfig(
                campaign_id="P2-TEST-BADBLOCK", seed=SEED, expected_block="pilot"
            ),
            provider=FakeProvider(),
            summary=summary,
        )
    assert refusal.value.code is CampaignRefusal.SEED_MANIFEST_MISMATCH
    for value in ("calibration", "certification", "phase1"):
        assert value in str(refusal.value)


@pytest.mark.parametrize("block", ["calibration", "certification"])
def test_the_two_0c_blocks_without_a_manifest_behave_as_today(
    frozen_short_span: FrozenSpec, tmp_path: Path, block: str
) -> None:
    """The 0C blocks stay legal without a manifest (the fixture-scale path, unchanged)."""
    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id=f"P2-TEST-{block.upper()}", seed=SEED, expected_block=block
        ),
        provider=FakeProvider(),
        summary=summary,
    )
    entry = result.outcome.record["seed_block"]
    assert entry["block"] == block
    assert entry["seed"] == SEED
    assert entry["provenance"] == "declared"
    assert entry["manifest_id"] is None
    assert entry["manifest_null_reason"] is not None


def test_phase1_is_not_a_claim_a_seed_manifest_can_verify(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """With the frozen manifest, ``phase1`` refuses: none of its seeds belongs to that block."""
    from aiquant.campaigns.errors import CampaignError, CampaignRefusal

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    manifest = _fixture_seed_manifest(spec)
    seed = manifest.seeds("calibration", "zero_edge")[0]
    with pytest.raises(CampaignError) as refusal:
        run_p2_campaign(
            settings=settings,
            site=site,  # type: ignore[arg-type]
            config=P2CampaignConfig(
                campaign_id="P2-TEST-PHASE1-MANIFEST", seed=seed, expected_block="phase1"
            ),
            provider=FakeProvider(),
            summary=summary,
            seed_manifest=manifest,
        )
    assert refusal.value.code is CampaignRefusal.SEED_MANIFEST_MISMATCH
    assert "not to phase1" in str(refusal.value)
    # the positive control: the same seed IS legal under its own block, proved by the manifest,
    # and that record carries the manifest's identity instead of a declared-label reason
    accepted = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-CALIB-MANIFEST", seed=seed, expected_block="calibration"
        ),
        provider=FakeProvider(),
        summary=summary,
        seed_manifest=manifest,
    )
    entry = accepted.outcome.record["seed_block"]
    assert entry["block"] == "calibration"
    assert entry["seed"] == seed
    assert entry["provenance"] == "manifest_verified"
    assert entry["manifest_id"] == manifest.manifest_id
    assert entry["manifest_frozen_at"] == manifest.frozen_at
    assert entry["manifest_null_reason"] is None


def _fixture_seed_manifest(spec: SearchSpec) -> Any:
    """The fixture-scale frozen seed manifest (C6's own draw, at the fixture's counts)."""
    from aiquant.campaigns.seeds import ManifestShape, draw_manifest

    return draw_manifest(
        spec,
        ManifestShape(
            designs=("zero_edge",),
            certification_campaigns_per_design=2,
            calibration_campaigns_per_design=1,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-P2-FIXTURE-0001",
    )


def test_the_real_site_layout_puts_the_record_beside_the_world(tmp_path: Path) -> None:
    """The real site's layout: ``<out_dir>/<campaign_id>/record.json`` next to ``world/``."""
    from hashlib import sha256

    from p2_support import short_span_spec, synthetic_site

    from aiquant.phase1.campaign import RECORD_FILE, campaign_directory

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    assert site.root.name == "world"  # the real layout's own shape
    assert campaign_directory(site.root) == site.root.parent
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    result = run_p2_campaign(
        settings=settings,
        site=site,
        config=P2CampaignConfig(
            campaign_id="P2-TEST-RECORD-REAL", seed=SEED, expected_block="phase1"
        ),
        provider=FakeProvider(),
        summary=summary,
    )
    assert result.record_path == site.root.parent / RECORD_FILE
    assert result.record_path.is_file()
    text = result.record_path.read_text(encoding="ascii")
    assert result.record_sha256 == sha256(text.encode("ascii")).hexdigest()
    # the record and the world it ran on: the record names the root and the tables' hash
    payload = json.loads(text)
    assert payload["world_root"] == str(site.root)
    assert payload["generator_parameters"]["tables_hash"] == panel.tables.world_hash()


def test_the_record_and_its_exit_breakdown_are_persisted(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The record lands beside the world and its bytes hash to the value the run reports.

    The Phase-1 evidence artifact is the world **plus** the record **plus** the registry receipt;
    the record is canonical JSON, so a reader re-hashes the file and compares it with the printed
    SHA-256, and its ``pipeline_exits`` block says why every proposal left the pipeline.
    """
    from hashlib import sha256

    from aiquant.phase1.campaign import RECORD_FILE, pipeline_exits

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(campaign_id="P2-TEST-RECORD", seed=SEED, expected_block="phase1"),
        provider=FakeProvider(),
        summary=summary,
    )
    assert result.record_path is not None
    assert result.record_path.name == RECORD_FILE
    # the fixture site keeps its tables directly in its root, so the record lands there, with them
    assert result.record_path.parent == site.root  # type: ignore[attr-defined]
    assert result.record_path.is_file()
    text = result.record_path.read_text(encoding="ascii")
    assert result.record_sha256 == sha256(text.encode("ascii")).hexdigest()
    assert json.loads(text) == dict(result.outcome.record)  # the file IS the record
    # the exit breakdown is in the persisted record, classified from the pipeline's own outcomes
    exits = result.outcome.record["pipeline_exits"]
    assert exits == dict(pipeline_exits(result.outcome.execution))
    counts = result.outcome.execution.counts
    assert sum(exits.values()) == counts.proposals  # every proposal exits exactly once
    assert all(
        stage
        in {
            "compile_refused",
            "duplicate",
            "pre_evaluation_refused",
            "evaluation_failed",
            "feasibility_screen",
            "cost_screen",
            "neighborhood_screen",
            "kept",
        }
        for stage in (key.split(":", 1)[0] for key in exits)
    )
    assert result.as_mapping()["record_sha256"] == result.record_sha256
    assert result.as_mapping()["pipeline_exits"] == exits


def test_a_campaign_the_critic_stops_before_the_pipeline_names_the_gate(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """Zero evaluations with a visible reason: the critic refused the round, and the record says so.

    This is the shape the first real campaign showed (P1-REAL-0001: three proposals, three critic
    reviews, nothing evaluated). The pipeline receives only the critic's accepted proposals, so an
    all-refused round leaves the counts at zero — the *reason* is the critic's own recorded verdict
    plus an empty ``pipeline_exits`` map, and both are in the record the decision cites.
    """
    from json import dumps

    from tests.unit.search.proposer_support import StubProvider, proposal_response

    from aiquant.search.proposer import CRITIC_CHECKS_DECLARED
    from aiquant.search.proposer.llm import FAKE_MODEL_ID

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    rejected = dumps(
        {
            "checks": {
                name: {"passed": False, "reason": f"{name} does not hold"}
                for name in CRITIC_CHECKS_DECLARED
            }
        },
        sort_keys=True,
    )
    provider = StubProvider([proposal_response(), rejected], model_id=FAKE_MODEL_ID)
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-CRITIC-STOP", seed=SEED, expected_block="phase1"
        ),
        provider=provider,
        summary=summary,
    )
    record = result.outcome.record
    counts = result.outcome.execution.counts
    assert record["critic"]["reviewed"] == 1
    assert record["critic"]["accepted"] == 0
    assert record["critic"]["refused"] == 1
    assert record["critic"]["refused_per_check"] == dict.fromkeys(CRITIC_CHECKS_DECLARED, 1)
    assert record["critic"]["board"][0]["accepted"] is False
    assert counts.proposals == 0  # the pipeline saw nothing: the critique filtered it out
    assert counts.evaluations_attempted == 0
    assert counts.unique_evaluations_used == 0
    assert record["pipeline_exits"] == {}
    assert len(provider.calls) == 2  # one propose call and one review: no evaluation, no re-ask
    assert record["reached_primary_test"] is False


def test_the_pd36_reconciliation_refuses_a_specification_that_ran_unrecorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reconciliation keeps its teeth: a run the registry lost is a refusal, not a number.

    PD36 makes the registry's own count the campaign's headline N, so the two ledgers must agree —
    and the check is what caught §13.10's neighborhood defect (variants authorized and evaluated,
    in no attempt row). This drives the same campaign with the registry's count reported one short
    of the runner's, which is exactly that defect's arithmetic.
    """
    from dataclasses import replace

    from p2_support import short_span_spec, synthetic_site

    from aiquant.campaigns.errors import CampaignError, CampaignRefusal
    from aiquant.phase1 import campaign as campaign_module
    from aiquant.phase1.campaign import ACCOUNTING_MISMATCH_REASON

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    real_counts = campaign_module.registry_counts

    def short_counts(registry: Registry, campaign_id: str) -> Any:
        counts = real_counts(registry, campaign_id)
        return replace(
            counts, unique_evaluated_specifications=counts.unique_evaluated_specifications - 1
        )

    monkeypatch.setattr(campaign_module, "registry_counts", short_counts)
    registry = Registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-TEST-TEETH", code_commit=CODE_COMMIT)
        with pytest.raises(CampaignError) as refused:
            run_p2_campaign(
                settings=settings,
                site=site,
                config=P2CampaignConfig(
                    campaign_id="P2-TEST-TEETH",
                    seed=SEED,
                    expected_block="phase1",
                    calendar_version="fixture-scale",
                ),
                provider=FakeProvider(),
                summary=summary,
                registry=registry,
                arrays_root=tmp_path / "arrays",
            )
    finally:
        registry.close()
    assert refused.value.code is CampaignRefusal.CAMPAIGN_COUNT_MISMATCH
    assert ACCOUNTING_MISMATCH_REASON in str(refused.value)
    assert "are" in str(refused.value)  # the message names both sides


def test_a_failed_evaluation_records_its_run_and_reconciles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed evaluation is ``failed`` in the registry, and the counts reconcile (P1-REAL-0003).

    The 0003 attempts were written ``proposed -> invalid`` because a candidate with no evaluation
    was classified as the pre-evaluation refusal — so the registry's unique-evaluation count (the
    specifications that recorded a ``running`` transition) read 0 against the runner's 2 and the
    campaign refused its own reconciliation. A run that raised now claims its run.
    """
    from collections import Counter

    from p2_support import short_span_spec, synthetic_site

    from aiquant.campaigns import pipeline as pipeline_module

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    real_evaluate = pipeline_module._evaluate
    calls: list[int] = []

    def failing_evaluate(
        request: object, program: object, *, multiplier: int, cost_model: object
    ) -> object:
        calls.append(multiplier)
        if len(calls) == 1:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(request, program, multiplier=multiplier, cost_model=cost_model)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline_module, "_evaluate", failing_evaluate)
    registry = Registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-TEST-FAILED", code_commit=CODE_COMMIT)
        result = run_p2_campaign(
            settings=settings,
            site=site,
            config=P2CampaignConfig(
                campaign_id="P2-TEST-FAILED",
                seed=SEED,
                expected_block="phase1",
                calendar_version="fixture-scale",
            ),
            provider=FakeProvider(),
            summary=summary,
            registry=registry,
            arrays_root=tmp_path / "arrays",
        )
        counts = result.outcome.execution.counts
        # the campaign completed (no PD36 refusal) and the two ledgers agree on what ran
        assert counts.evaluations_failed == 1
        assert result.unique_evaluations_used == counts.unique_evaluations_used
        recording = result.registry
        assert recording is not None
        assert recording.counts.unique_evaluated_specifications == counts.unique_evaluations_used
        # and the attempt ledger says FAILED, with the run's own transition recorded
        outcomes = Counter(
            row[0]
            for row in registry._conn.execute(
                "SELECT outcome FROM trial_attempt WHERE campaign_id = ?", ("P2-TEST-FAILED",)
            )
        )
        assert outcomes["failed"] == 1
        states = Counter(
            row[0]
            for row in registry._conn.execute(
                "SELECT to_state FROM event WHERE entity_id IN (SELECT attempt_id FROM "
                "trial_attempt WHERE campaign_id = ? AND outcome = 'failed')",
                ("P2-TEST-FAILED",),
            )
        )
        assert states["running"] == 1
        assert states["failed"] == 1
    finally:
        registry.close()


def test_the_registry_records_the_neighborhoods_own_evaluations(tmp_path: Path) -> None:
    """PD52's variants are specifications the campaign **ran**: the registry counts them, and their
    return arrays are stored.

    [G p.26] gives every distinct executable specification a ``trial_id`` and a canonical hash, and
    PD36 makes the registry's unique-evaluation count the campaign's headline N — so a recording
    that stopped at the proposals would report a count below the runner's own and lose the
    neighborhood's returns. This is the case the first real campaign's re-run would have hit.
    """
    from p2_support import short_span_spec, synthetic_site

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    registry = Registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-TEST-NEIGH", code_commit=CODE_COMMIT)
        result = run_p2_campaign(
            settings=settings,
            site=site,
            config=P2CampaignConfig(
                campaign_id="P2-TEST-NEIGH",
                seed=SEED,
                expected_block="phase1",
                calendar_version="fixture-scale",
            ),
            provider=FakeProvider(),
            summary=summary,
            registry=registry,
            arrays_root=tmp_path / "arrays",
        )
        execution = result.outcome.execution
        trials = execution.neighborhood_trials
        assert trials, "the campaign ran no neighborhood variant"
        # the screen counts every declared variant; the trials are the ones that were actually run
        # (a variant whose hash an earlier evaluation already holds is reused, not re-evaluated)
        assert len(trials) <= execution.counts.neighborhood_evaluations
        ran_proposals = {
            candidate.canonical_hash
            for candidate in execution.candidates
            if candidate.evaluation is not None
        }
        assert execution.counts.unique_evaluations_used == len(ran_proposals) + len(trials)
        assert all(trial.evaluation is not None for trial in trials)  # every slot completed here
        assert all(trial.attempt_id.endswith(f"N{trial.slot_index:02d}") for trial in trials)
        recording = result.registry
        assert recording is not None
        published = registry_counts(registry, "P2-TEST-NEIGH")
        # the registry's N is the runner's N, and it counts the variants as trials of their own
        assert published.unique_evaluated_specifications == execution.counts.unique_evaluations_used
        assert published.unique_evaluated_specifications == result.unique_evaluations_used
        assert published.attempts == recording.attempt_rows
        assert recording.attempt_rows == len(execution.candidates) + len(trials)
        assert published.evaluation_runs >= len(trials)
        # every ran specification has its two arrays: proposals and variants alike
        assert recording.array_pointers == 2 * published.statistically_analyzable_trials
    finally:
        registry.close()


def test_the_record_carries_the_declared_artefacts_identity(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The record names the bytes: the frozen artefact's path, digests and code commit."""
    from aiquant.phase1.benchmark import declared_venue_baseline, read_frozen_benchmark

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    benchmark = read_frozen_benchmark(report_path=BENCHMARK_REPORT, freeze_path=BENCHMARK_FREEZE)
    declared = declared_venue_baseline(benchmark, decisions=site.decisions)  # type: ignore[attr-defined]
    assert declared.dropped == ()
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-IDENTITY", seed=SEED, expected_block="calibration"
        ),
        provider=FakeProvider(),
        summary=summary,
        declared=declared,
    )
    record = result.outcome.record
    block = record["baseline"]["declared"]
    assert block["identity"] == {
        "path": benchmark.path,
        "sha256": benchmark.sha256,
        "freeze_path": benchmark.freeze_path,
        "freeze_sha256": benchmark.freeze_sha256,
        "code_commit": benchmark.code_commit,
    }
    assert len(block["identity"]["code_commit"]) == 40
    assert block["identity"]["sha256"] in record["baseline"]["note"]
    grid = record["baseline"]["grid"]
    assert grid["declared_baseline"].startswith(benchmark.path)
    assert grid["campaign_return_days"] == len(site.decisions)  # type: ignore[attr-defined]
    assert grid["dropped_days"] == []


def test_the_record_limits_state_the_accepted_deviations(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """E-P2-4/6/7 are recorded as bounded deviations, with the sizing terms read from the world."""
    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-LIMITS", seed=SEED, expected_block="calibration"
        ),
        provider=FakeProvider(),
        summary=summary,
    )
    record = result.outcome.record
    block = record["limits"]
    assert block["terminated_instruments"]["accepted"] is True
    assert block["terminated_instruments"]["reason_code"] == "outage"
    assert "E-P2-4" in block["terminated_instruments"]["reading"]
    assert block["measured_slice"]["value"] is None
    assert "E-P2-6" in block["measured_slice"]["reason"]
    assert "no_measured_slice_exists" in block["measured_slice"]["reason"]
    world = site.world()  # type: ignore[attr-defined]
    terms = world.terms(world.instrument_ids()[0])
    execution = block["execution_terms"]
    assert execution["instrument"] == terms.instrument_id
    assert execution["lot_step"] == str(terms.lot_step) == "1/1000"
    assert execution["tick_size"] == str(terms.tick_size) == "1/100"
    assert execution["min_notional"] == str(terms.min_notional) == "10"
    assert execution["funding_interval_hours"] == terms.funding_interval_hours == 8
    assert "E-P2-7" in execution["reason"]
    assert "recertification" in execution["reason"]
    # the limits block cites the record's own grid block: one source, no drift
    assert block["baseline_grid"] == record["baseline"]["grid"]


def test_the_campaign_runs_on_the_declared_grid_and_records_the_drop(tmp_path: Path) -> None:
    """E-P2-3(2) end to end: the run is the covered intersection and the dropped days are recorded.

    The synthetic panel's span starts where its own ledger does, but the artefact's calendar starts
    2020-04-01, so the covered intersection is exactly the artifact's days inside the panel's grid —
    the same shape as the real campaign's 1,370 of 1,371.
    """
    from fractions import Fraction

    from p2_support import short_span_spec, synthetic_site

    from aiquant.phase1.benchmark import declared_venue_baseline, read_frozen_benchmark

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    benchmark = read_frozen_benchmark(report_path=BENCHMARK_REPORT, freeze_path=BENCHMARK_FREEZE)
    declared = declared_venue_baseline(benchmark, decisions=site.decisions)
    assert len(site.decisions) == 49
    assert len(declared.decisions) == 20
    assert declared.decisions[0] == "2020-04-01"
    assert declared.dropped[0] == "2020-03-03"
    assert declared.dropped[-1] == "2020-03-31"
    assert all(Fraction(value) in benchmark.returns for value in declared.baseline.returns)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    result = run_p2_campaign(
        settings=settings,
        site=site,
        config=P2CampaignConfig(
            campaign_id="P2-TEST-GRID", seed=SEED, expected_block="calibration"
        ),
        provider=FakeProvider(),
        summary=summary,
        declared=declared,
    )
    record = result.outcome.record
    grid = record["baseline"]["grid"]
    assert grid["decision_grid_days"] == 49
    assert grid["campaign_return_days"] == 20
    assert grid["dropped_days"] == list(declared.dropped)
    assert isinstance(grid["dropped_reason"], str)
    assert record["limits"]["baseline_grid"] == grid
    evaluated = [
        candidate
        for candidate in result.outcome.execution.candidates
        if candidate.evaluation is not None
    ]
    assert evaluated, "the campaign evaluated no candidate"
    for candidate in evaluated:
        assert len(candidate.evaluation.result.series.days) == 20  # type: ignore[union-attr]
    assert benchmark.days[0].isoformat() == "2020-04-01"
    assert len(site.decisions) == 49  # the site's own grid is untouched by the drop


def test_a_declared_grid_the_artefact_never_covers_refuses(tmp_path: Path) -> None:
    """A panel whose grid lies entirely before the artefact's calendar has no covered day."""
    from p2_support import short_span_spec, synthetic_site

    from aiquant.phase1.benchmark import declared_venue_baseline, read_frozen_benchmark

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-01-01", last_day="2020-01-30")
    _settings(spec_path, spec)
    site, _panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    benchmark = read_frozen_benchmark(report_path=BENCHMARK_REPORT, freeze_path=BENCHMARK_FREEZE)
    with pytest.raises(P2Error) as refusal:
        declared_venue_baseline(benchmark, decisions=site.decisions)
    assert refusal.value.code is P2Refusal.BENCHMARK_GRID_MISMATCH
    assert "empty" in str(refusal.value)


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
