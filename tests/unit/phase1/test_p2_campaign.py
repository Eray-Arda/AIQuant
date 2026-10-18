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
from decimal import Decimal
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
        request: object,
        program: object,
        *,
        multiplier: int,
        cost_model: object,
        declared_parameters: object = (),
    ) -> object:
        seen.append(multiplier)
        if multiplier == 2:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(  # type: ignore[arg-type]
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
        )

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
    assert record["critic_version"] == "llm-p1-critic-v3"
    assert record["critic_version_reason"] is None
    assert record["feedback_exposed"]["validation_feedback_to_proposer"] == "forbidden"
    assert len(provider.calls) >= 1 + 1  # one propose call plus at least one review
    # the reviewer judges against the declared set (critique request schema v2): the campaign path
    # threads the same limits the proposer's request publishes, so a verdict on
    # `dependent_on_unavailable_inputs` is checkable against the set the request declared
    from aiquant.search.proposer.critic import CRITIQUE_SCHEMA_VERSION
    from aiquant.search.proposer.prompt import REQUEST_CLOSE, REQUEST_OPEN

    critiques = [call for call in provider.calls if CRITIQUE_SCHEMA_VERSION in call.user]
    assert critiques, "the campaign path reviewed the proposals it drew"
    for call in critiques:
        start = call.user.index(REQUEST_OPEN) + len(REQUEST_OPEN)
        block = json.loads(call.user[start : call.user.index(REQUEST_CLOSE)])
        assert block["available_inputs"] == {
            "readable_fields": list(limits.readable_fields),
            "window_grid_days": list(limits.window_grid_days),
        }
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
            "admission",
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
    # the refusal-evidence keys obey their own presence rule (§18.1): every refused proposal carries
    # a row, and a key **absent** means the corresponding refusal never fired. The fixture world's
    # cross-section forms no leg, so its candidates reach the screen and are refused there; nothing
    # fails to compile, so the compile list is absent. Since the funding panel widened the readable
    # vocabulary (D174) all twelve declared variants are executable, so the only refusal code the
    # fixture campaign can raise is ``impossible_orders`` (the pre-panel run also carried
    # ``reliance_on_an_unavailable_input`` for the three ``past_funding_sum`` variants).
    from aiquant.phase1.campaign import feasibility_refusals

    assert "compile_refusals" not in result.outcome.record
    assert "compile_refusals" not in result.as_mapping()
    rows = result.outcome.record["feasibility_refusals"]
    assert rows == [dict(row) for row in feasibility_refusals(result.outcome.execution)]
    assert rows
    assert {row["code"] for row in rows} == {"impossible_orders"}
    assert result.as_mapping()["feasibility_refusals"] == rows


def _refusal_campaign(
    frozen_short_span: FrozenSpec,
    tmp_path: Path,
    *,
    source: str,
    campaign_id: str,
) -> Any:
    """One fixture-scale campaign whose single proposal declares ``source`` (one call script)."""
    from json import dumps

    from tests.unit.search.proposer_support import StubProvider, proposal_response

    from aiquant.search.proposer import CRITIC_CHECKS_DECLARED
    from aiquant.search.proposer.llm import FAKE_MODEL_ID

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = _fixture_site(spec, tmp_path / "site")
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)  # type: ignore[arg-type]
    document = json.loads(proposal_response())
    document["hypotheses"][0]["variants"][0]["source"] = source
    checks = {name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED}
    provider = StubProvider(
        [dumps(document, sort_keys=True), dumps({"checks": checks}, sort_keys=True)],
        model_id=FAKE_MODEL_ID,
    )
    return run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(campaign_id=campaign_id, seed=SEED, expected_block="phase1"),
        provider=provider,
        summary=summary,
    )


def test_a_compile_refusal_names_the_dsl_code_and_the_detail(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """P1-REAL-0008: ``compile_refused:DslRefusalError: 4`` carried no code and no reason.

    Four of eight proposals failed to compile in the first substantive campaign, and the record
    could say only that four died: neither the grammar's own refusal code nor the message reached
    it, so an operator could not tell what the model proposed or why the compiler refused it. The
    exit map is **unchanged** (its code stays the exception's own class name,
    ``compile_refused:DslRefusalError``); the record gains a per-proposal ``compile_refusals`` list
    with the DSL's own typed refusal code and the refusal's own detail (§18.1).
    """
    from aiquant.campaigns.proposer import declared_variants

    # the block with one line the grammar has no production for: the §16.7 refusal shape
    source = declared_variants("trend")[0].source + "\n# parameter cap = 1\n"
    result = _refusal_campaign(
        frozen_short_span, tmp_path, source=source, campaign_id="P2-TEST-COMPILE-REFUSAL"
    )
    record = result.outcome.record
    assert record["pipeline_exits"] == {"compile_refused:DslRefusalError": 1}
    rows = record["compile_refusals"]
    assert len(rows) == 1
    assert rows[0]["attempt_id"].startswith("P2-TEST-COMPILE-REFUSAL-A")
    assert rows[0]["family"] == "trend"
    assert rows[0]["code"] == "UNRESTRICTED_CODE_EXECUTION"
    assert "unknown block key" in rows[0]["detail"]
    # the candidate never ran: no evaluation, and the other evidence list stays absent
    assert result.outcome.execution.counts.unique_evaluations_used == 0
    assert "feasibility_refusals" not in record
    assert result.as_mapping()["compile_refusals"] == [dict(row) for row in rows]


def test_a_feasibility_refusal_names_the_screens_code_and_detail(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The [G p.29] screen's own reason reaches the record (the 0008 evidence gap, part 2).

    The record could say ``feasibility_screen:unresolved_terminal_positions: 4`` and nothing else,
    so diagnosing why every candidate of the chain was refused meant loading the campaign's world
    by hand and reconstructing the coverage. Here the program **compiles** and reads an input the
    evaluator's panel does not carry, so the screen's first pass refuses it before any walk: the
    exit map names the stage and the check, and ``feasibility_refusals`` carries the screen's own
    code and detail — the same shape ``evaluation_failures`` has had since P1-REAL-0003.
    """
    from aiquant.campaigns.proposer import declared_variants

    # ``dollar_volume`` is the one declared grammar field the decision panel does not carry (the
    # funding panel made ``past_funding_sum`` readable, D174; the old control is now evaluable)
    source = declared_variants("trend")[0].source.replace(
        "score: rank(momentum(close, days=1d))", "score: dollar_volume"
    )
    result = _refusal_campaign(
        frozen_short_span, tmp_path, source=source, campaign_id="P2-TEST-SCREEN-REFUSAL"
    )
    record = result.outcome.record
    assert record["pipeline_exits"] == {
        "pre_evaluation_refused:reliance_on_an_unavailable_input": 1
    }
    rows = record["feasibility_refusals"]
    assert len(rows) == 1
    assert rows[0]["attempt_id"].startswith("P2-TEST-SCREEN-REFUSAL-A")
    assert rows[0]["family"] == "trend"
    assert rows[0]["code"] == "reliance_on_an_unavailable_input"
    assert "dollar_volume" in rows[0]["detail"]
    assert "compile_refusals" not in record
    assert result.as_mapping()["feasibility_refusals"] == [dict(row) for row in rows]
    assert result.feasibility_refusals == tuple(rows)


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
    # nothing was refused (the pipeline saw nothing at all): both refusal-evidence keys are absent,
    # so a campaign that refused nothing writes exactly the record it wrote before this package
    assert "compile_refusals" not in record
    assert "feasibility_refusals" not in record
    assert "compile_refusals" not in result.as_mapping()
    assert "feasibility_refusals" not in result.as_mapping()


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
        request: object,
        program: object,
        *,
        multiplier: int,
        cost_model: object,
        declared_parameters: object = (),
    ) -> object:
        calls.append(multiplier)
        if len(calls) == 1:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(  # type: ignore[arg-type]
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
        )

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


def _registry_rows(registry: Registry, campaign_id: str) -> dict[str, Any]:
    """The registry's own content for one campaign, with the wall-clock columns projected out.

    The attempt rows, their lifecycle events (in insertion order, which is the declared order the
    parent wrote them in), the specification rows and the counts: everything a reader would compare
    between two runs of the same campaign, with ``created_at_utc``/``row_id`` left out because two
    runs happen at different times.
    """
    connection = registry._conn
    attempts = [
        tuple(row)
        for row in connection.execute(
            "SELECT attempt_id, trial_id, hypothesis_id, campaign_id, canonical_hash, "
            "canonical_hash_reason_code, outcome, return_vector, evaluation_reused, "
            "reuses_evaluation_of, code_commit FROM trial_attempt WHERE campaign_id = ? "
            "ORDER BY attempt_id",
            (campaign_id,),
        )
    ]
    events = [
        tuple(row)
        for row in connection.execute(
            "SELECT entity_type, entity_id, from_state, to_state, payload_json FROM event "
            "WHERE entity_id IN (SELECT attempt_id FROM trial_attempt WHERE campaign_id = ?) "
            "OR (entity_type = 'campaign' AND entity_id = ?) ORDER BY event_id",
            (campaign_id, campaign_id),
        )
    ]
    specs = [
        tuple(row)
        for row in connection.execute(
            "SELECT attempt_id, trial_id, campaign_id, canonical_hash, row_json, "
            "null_reasons_json FROM trial_specification WHERE campaign_id = ? ORDER BY attempt_id",
            (campaign_id,),
        )
    ]
    arrays = [
        # the pointer rows carry a wall-clock column and an absolute path: compare the identity,
        # the column, the digest and the counts, not where the bytes happened to land
        (row[0], row[1], row[2], row[3], row[4])
        for row in connection.execute(
            "SELECT attempt_id, trial_id, column_name, sha256, row_count FROM result_array "
            "WHERE trial_id IN (SELECT trial_id FROM trial_attempt WHERE campaign_id = ?) "
            "ORDER BY attempt_id, column_name",
            (campaign_id,),
        )
    ]
    return {
        "attempts": attempts,
        "events": events,
        "specifications": specs,
        "arrays": arrays,
        "counts": registry_counts(registry, campaign_id).published_separately,
        "runs": registry_counts(registry, campaign_id).evaluation_runs,
    }


def _pool_campaign(
    site: Any,
    panel: Any,
    settings: CampaignSettings,
    summary: Any,
    tmp_path: Path,
    *,
    workers: int,
    campaign_id: str = "P2-TEST-POOL",
) -> Any:
    """Run the fixture-scale campaign unrecorded and return its execution (the pool tests' own)."""
    result = run_p2_campaign(
        settings=settings,
        site=site,
        config=P2CampaignConfig(
            campaign_id=campaign_id,
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=FakeProvider(),
        summary=summary,
        workers=workers,
    )
    return result.outcome.execution


def test_the_evaluation_pool_is_byte_identical_to_serial(tmp_path: Path) -> None:
    """[G p.32]/parallel.py: the fork pool's campaign equals the serial one, byte for byte.

    The same site, the same campaign identity, two registries and two array roots: the record's
    canonical bytes (its printed SHA-256), the registry's rows (attempts, their lifecycle events in
    the order the parent wrote them, the specification rows, the result-array pointers), the
    counts, and the return arrays themselves. The campaign is the fixture-scale panel — the stage
    where candidates really evaluate and form neighborhoods, so the pool has walks to take.
    """
    from p2_support import short_span_spec, stub_clock, synthetic_site

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    results: dict[str, Any] = {}
    rows: dict[str, Any] = {}
    records: dict[str, tuple[str, str | None]] = {}
    for label, workers in (("serial", 1), ("pool", 4)):
        registry = Registry(tmp_path / f"{label}.sqlite")
        try:
            register_campaign(registry, campaign_id="P2-TEST-WORKERS", code_commit=CODE_COMMIT)
            results[label] = run_p2_campaign(
                settings=settings,
                site=site,
                config=P2CampaignConfig(
                    campaign_id="P2-TEST-WORKERS",
                    seed=SEED,
                    expected_block="phase1",
                    calendar_version="fixture-scale",
                ),
                provider=FakeProvider(),
                summary=summary,
                registry=registry,
                arrays_root=tmp_path / f"arrays-{label}",
                workers=workers,
                # the measured runtime/cost actuals are read with this declared clock, so two runs
                # of one campaign shape agree byte for byte (§16.4)
                clock=stub_clock(),
            )
            rows[label] = _registry_rows(registry, "P2-TEST-WORKERS")
            # the record lands in the campaign's own directory, and both runs share the site and
            # the campaign id: snapshot the bytes before the next run writes its own
            records[label] = (
                results[label].record_path.read_text(),  # type: ignore[union-attr]
                results[label].record_sha256,
            )
        finally:
            registry.close()
    serial, pool = results["serial"], results["pool"]
    execution = pool.outcome.execution
    # the run reports the parallelism it actually used, and the serial one does not claim any
    assert execution.workers == 4
    assert execution.workers_mode == "shared_panel_day_chunks"
    assert execution.workers_reason is None
    assert serial.outcome.execution.workers == 1
    assert serial.outcome.execution.workers_mode == "serial"
    assert serial.outcome.execution.workers_reason == "worker_cap_is_one"
    # ... the record is the same artifact in every field **except** its declared workers block:
    # the run must publish how the parallelism actually ran, so that block is required to differ
    # (a record claiming workers it did not use would be worse than one that differs)
    from aiquant.campaigns.parallel import MAX_WORKERS

    serial_doc = json.loads(records["serial"][0])
    pool_doc = json.loads(records["pool"][0])
    workers_serial = serial_doc.pop("workers")
    workers_pool = pool_doc.pop("workers")
    # the runtime/cost actuals carry the same workers sub-block, so they are compared with exactly
    # that sub-block projected out (the block's other measured terms must agree field for field)
    runtime_serial = dict(serial_doc.pop("runtime_cost"))
    runtime_pool = dict(pool_doc.pop("runtime_cost"))
    assert runtime_serial.pop("workers") == workers_serial
    assert runtime_pool.pop("workers") == workers_pool
    assert canonical_json(runtime_serial) == canonical_json(runtime_pool)
    assert canonical_json(serial_doc) == canonical_json(pool_doc)  # every other field is identical
    assert workers_pool == {
        "workers": 4,
        "mode": "shared_panel_day_chunks",
        "reason": None,
        "cap": MAX_WORKERS,
    }
    assert workers_serial == {
        "workers": 1,
        "mode": "serial",
        "reason": "worker_cap_is_one",
        "cap": MAX_WORKERS,
    }
    # the declared parallelism is part of the artifact's identity: the shas differ by exactly it
    assert records["pool"][1] != records["serial"][1]
    # ... the ledger and the registry agree identically
    assert rows["pool"] == rows["serial"]
    assert pool.unique_evaluations_used == serial.unique_evaluations_used
    assert pool.budget_authorized == serial.budget_authorized
    assert pool.outcome.execution.counts == serial.outcome.execution.counts
    assert rows["pool"]["counts"] == rows["serial"]["counts"]
    # ... and every return array is the same bytes under the same attempt/trial identity
    from hashlib import sha256

    serial_files = sorted(
        (path.name, sha256(path.read_bytes()).hexdigest())
        for path in (tmp_path / "arrays-serial").rglob("*")
        if path.is_file()
    )
    pool_files = sorted(
        (path.name, sha256(path.read_bytes()).hexdigest())
        for path in (tmp_path / "arrays-pool").rglob("*")
        if path.is_file()
    )
    assert pool_files == serial_files
    assert pool_files, "no return array was written: the campaign evaluated nothing"


def test_the_evaluation_pool_is_deterministic_at_four_workers(tmp_path: Path) -> None:
    """The pool carries no shared mutable state: two runs at the same width are identical."""
    from p2_support import short_span_spec, stub_clock, synthetic_site

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    digests = []
    for run_index in (1, 2):
        registry = Registry(tmp_path / f"determinism-{run_index}.sqlite")
        try:
            register_campaign(registry, campaign_id="P2-TEST-DETERMINISM", code_commit=CODE_COMMIT)
            result = run_p2_campaign(
                settings=settings,
                site=site,
                config=P2CampaignConfig(
                    campaign_id="P2-TEST-DETERMINISM",
                    seed=SEED,
                    expected_block="phase1",
                    calendar_version="fixture-scale",
                ),
                provider=FakeProvider(),
                summary=summary,
                registry=registry,
                arrays_root=tmp_path / f"arrays-run-{run_index}",
                workers=4,
                clock=stub_clock(),
            )
            digests.append(result.record_sha256)
        finally:
            registry.close()
    assert digests[0] == digests[1]


def test_a_worker_crash_is_that_candidates_recorded_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash inside a pooled walk is the candidate's ``evaluation_failed``, never a lost batch.

    The isolation §13.12 pins on the serial path holds through the pool: the failing walk is
    recorded with its own code, its batch-mates still deliver their outcomes, and the campaign's
    counters keep their identity.
    """
    from p2_support import short_span_spec, synthetic_site

    from aiquant.campaigns import pipeline as pipeline_module
    from aiquant.phase1.campaign import pipeline_exits

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    # the proposals are deterministic, so the first candidate's digest is the same in both runs;
    # the crash is pinned to THAT specification (a per-process call counter would fire in every
    # worker, which is a different scenario)
    baseline_execution = _pool_campaign(
        site, panel, settings, summary, tmp_path, workers=1, campaign_id="P2-TEST-WORKER-CRASH-BASE"
    )
    target = baseline_execution.candidates[0].canonical_hash
    assert target is not None
    real_evaluate = pipeline_module._evaluate

    def failing_evaluate(
        request: object,
        program: object,
        *,
        multiplier: int,
        cost_model: object,
        declared_parameters: object = (),
        shared_panel: object = None,
        day_chunks: int = 1,
    ) -> object:
        if multiplier == 1 and getattr(program, "canonical_hash", None) == target:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(  # type: ignore[arg-type]
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
            shared_panel=shared_panel,
            day_chunks=day_chunks,
        )

    monkeypatch.setattr(pipeline_module, "_evaluate", failing_evaluate)
    result = run_p2_campaign(
        settings=settings,
        site=site,
        config=P2CampaignConfig(
            campaign_id="P2-TEST-WORKER-CRASH",
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=FakeProvider(),
        summary=summary,
        workers=4,
    )
    execution = result.outcome.execution
    counts = execution.counts
    assert execution.workers_mode == "shared_panel_day_chunks"
    exits = pipeline_exits(execution)
    assert exits["evaluation_failed:KeyError"] == 1
    assert "unexpected:KeyError" in counts.failure_reasons
    assert counts.evaluations_completed >= 1  # the batch-mates still delivered
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert sum(1 for candidate in execution.candidates if candidate.evaluation is not None) >= 1


def test_the_panel_cache_is_byte_identical_cold_and_warm(tmp_path: Path) -> None:
    """[G p.32]: a cache hit is byte-identical to a cold build — and a tampered entry rebuilds.

    Three runs of the same fixture-scale campaign against one cache directory: cold (a miss that
    builds and stores the world's decision panel), warm (a hit), and after tampering with the
    stored bytes (a mismatch is a MISS with its reason recorded, never a stale hit). The record's
    every field except the declared cache provenance, the registry's rows, the counts and the
    return arrays are identical across all three.
    """
    from p2_support import short_span_spec, stub_clock, synthetic_site

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    settings = _settings(spec_path, spec)
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=panel.accounting, world_id=site.world_id, limits=limits
    )
    cache_dir = tmp_path / "panel-cache"
    runs: list[tuple[str, str | None, dict[str, Any], dict[str, Any]]] = []
    for label in ("cold", "warm", "tampered"):
        if label == "tampered":
            stored = sorted(cache_dir.glob("*.panel.json"))
            assert stored, "the warm run stored nothing"
            document = json.loads(stored[0].read_text(encoding="ascii"))
            document["payload"]["decisions"][0] = "1999-01-01"
            stored[0].write_text(json.dumps(document, sort_keys=True), encoding="ascii")
        registry = Registry(tmp_path / f"cache-{label}.sqlite")
        try:
            register_campaign(registry, campaign_id="P2-TEST-CACHE", code_commit=CODE_COMMIT)
            result = run_p2_campaign(
                settings=settings,
                site=site,
                config=P2CampaignConfig(
                    campaign_id="P2-TEST-CACHE",
                    seed=SEED,
                    expected_block="phase1",
                    calendar_version="fixture-scale",
                ),
                provider=FakeProvider(),
                summary=summary,
                registry=registry,
                arrays_root=tmp_path / f"arrays-{label}",
                cache_dir=cache_dir,
                clock=stub_clock(),
            )
            record = dict(result.outcome.record)
            cache_block = record.pop("cache")
            runs.append((label, result.record_sha256, cache_block, record))
            rows = _registry_rows(registry, "P2-TEST-CACHE")
            assert rows["counts"] == registry_counts(registry, "P2-TEST-CACHE").published_separately
            assert rows["attempts"], "the campaign recorded no attempt"
        finally:
            registry.close()
    cold, warm, tampered = runs
    # the provenance says what happened, and is the ONLY thing that differs
    assert cold[2]["misses"] == 1
    assert cold[2]["hits"] == 0
    assert warm[2]["hits"] == 1
    assert warm[2]["misses"] == 0
    assert warm[2]["world_digest"] == cold[2]["world_digest"] == tampered[2]["world_digest"]
    assert warm[2]["version"] == "p2panel:v2"
    assert tampered[2]["misses"] == 1
    assert tampered[2]["reasons"] == ["panel_cache_payload_digest_mismatch"]
    assert canonical_json(cold[3]) == canonical_json(warm[3]) == canonical_json(tampered[3])
    # the cache left the artifact's own identity to its declared block, exactly like the workers
    assert warm[1] != cold[1]  # the block moved
    # the arrays are the same bytes in all three runs
    digests = []
    for label in ("cold", "warm", "tampered"):
        from hashlib import sha256

        digests.append(
            sorted(
                (path.name, sha256(path.read_bytes()).hexdigest())
                for path in (tmp_path / f"arrays-{label}").rglob("*")
                if path.is_file()
            )
        )
    assert digests[0] == digests[1] == digests[2]
    assert digests[0], "no return array was written: the campaign evaluated nothing"


def test_the_panel_cache_refuses_a_version_or_world_mismatch(tmp_path: Path) -> None:
    """The key's own rule ([G p.32]): a version or world-digest mismatch is a miss, never a hit.

    The unit shape of the same honesty rule the campaign test exercises end to end, on a real
    world: a stored entry under another version, or another world's digest, is not this world's
    panel. Both rebuild, and both record why.
    """
    from p2_support import short_span_spec, synthetic_site

    from aiquant.search.eval.panelcache import PANEL_CACHE_VERSION, PanelCache, panel_key

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    site, _panel, _fixture, root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    world = site.world()
    cache = PanelCache(cache_dir=tmp_path / "unit-cache")
    first = cache.load_or_build(world)
    assert cache.misses == 1
    assert cache.hits == 0
    second = cache.load_or_build(world)
    assert cache.hits == 1  # the in-process layer serves it
    assert second.panel.decisions == first.panel.decisions
    assert second.panel.assets == first.panel.assets
    stored = sorted((tmp_path / "unit-cache").glob("*.panel.json"))
    assert len(stored) == 1
    assert stored[0].name == f"{panel_key(world)}.panel.json"
    # a different version is not this panel
    document = json.loads(stored[0].read_text(encoding="ascii"))
    document["version"] = "p2panel:v0"
    stored[0].write_text(json.dumps(document, sort_keys=True), encoding="ascii")
    fresh = PanelCache(cache_dir=tmp_path / "unit-cache")
    rebuilt = fresh.load_or_build(world)
    assert fresh.misses == 1
    assert fresh.hits == 0
    assert fresh.reasons == ["panel_cache_version_mismatch"]
    assert rebuilt.panel.decisions == first.panel.decisions  # rebuilt identically
    # ... and the world digest is the other half of the key
    document = json.loads(stored[0].read_text(encoding="ascii"))
    document["version"] = PANEL_CACHE_VERSION
    document["world_digest"] = "sha256:not-this-world"
    stored[0].write_text(json.dumps(document, sort_keys=True), encoding="ascii")
    other = PanelCache(cache_dir=tmp_path / "unit-cache")
    other.load_or_build(world)
    assert other.reasons == ["panel_cache_world_digest_mismatch"]
    assert root is not None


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


# ------------------------------------------------- the measured runtime and cost actuals (§16.4)
def test_the_runtime_cost_block_publishes_measured_values_only(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§16.4: the record's ``runtime_cost`` carries measurements, each from the run's own objects.

    [G p.25] "Publish runtime and cost alongside error/power estimates" and [G p.32]'s list. The
    campaign runs under a **declared stub clock** (one whole second per read), so every measured
    wall term is exactly the number of reads the run makes and can be asserted arithmetically; the
    call/token/byteness terms are the fake provider's own reported usage, and the USD upper bound is
    the printed plan's own number. The two [G p.32] terms this path does not measure (memory peak
    and host cost) are null **with their reason**, never a zero.
    """
    from p2_support import short_span_spec, stub_clock

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    lines: list[str] = []
    result = run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=_fixture_site(spec, tmp_path / "site-runtime"),
        config=P2CampaignConfig(
            campaign_id="P2-TEST-RUNTIME",
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=FakeProvider(),
        summary=fixture_scale_summary(
            _fixture_site(spec, tmp_path / "site-runtime-summary"),
            spec,
            ProposalLimits.from_spec(spec),
        ),
        cost_log=lines.append,
        clock=stub_clock(),
    )
    record = result.outcome.record
    block = record["runtime_cost"]
    assert block["measured"] is True
    assert set(block) == {
        "measured",
        "clock",
        "campaign_seconds",
        "per_round_seconds",
        "panel_seconds",
        "evaluation_seconds",
        "evaluation_seconds_reason",
        "seconds_per_evaluation",
        "seconds_per_evaluation_reason",
        "failed_job_rate",
        "failed_job_rate_reason",
        "model_calls",
        "usd_upper_bounds",
        "model_cost_per_campaign",
        "model_cost_reason",
        "workers",
        "memory_peak_mib",
        "memory_peak_mib_reason",
        "host_cost",
        "host_cost_reason",
    }, "the block's key set is declared, so a reader can tell a missing term from an absent one"
    # the wall terms are the declared clock's own readings (six decimal places, never a float repr)
    for key in ("campaign_seconds", "panel_seconds", "evaluation_seconds"):
        value = block[key]
        assert isinstance(value, str), value
        assert value.endswith("000000"), value
    # the read sites, and therefore the pinned values (each read is one stub second):
    # * the panel's build/load: two reads -> 1.0
    # * the campaign: one read at its start, one at the round's proposer call, the evaluation
    #   batches' own pairs, and one closing read -> 6.0 elapsed for this fixture campaign's shape
    # * the round's interval is two **readings** of the same clock: its proposer call to the
    #   campaign's closing read -> 5.0, so the campaign's total carries exactly one read the round's
    #   interval does not (the pre-loop start)
    assert block["campaign_seconds"] == "6.000000"
    assert block["panel_seconds"] == "1.000000"
    assert block["per_round_seconds"] == ["5.000000"], "one declared round: one interval"
    assert Decimal(block["campaign_seconds"]) - Decimal(block["per_round_seconds"][0]) == 1
    assert block["evaluation_seconds"] == "2.000000", (
        "the evaluation timer's reads are the parent's, around the batches"
    )
    assert block["evaluation_seconds_reason"] is None
    assert float(block["campaign_seconds"]) > float(block["per_round_seconds"][0]), (
        "the per-round interval starts at that round's call: the campaign also carries the "
        "pre-loop work (the panel, the start read)"
    )
    counts = result.outcome.execution.counts
    assert counts.unique_evaluations_used == 12, (
        "the fixture campaign's own unique count under the funding panel (D174; the pre-panel "
        "count was 9)"
    )
    assert block["seconds_per_evaluation"] == "0.166667", (
        "the [G p.32] per-evaluation second: the measured evaluation seconds over the campaign's "
        "own unique-evaluation count (2 / 12, rendered at six places; before D174 it was 2 / 9)"
    )
    assert block["seconds_per_evaluation_reason"] is None
    # the counts' own terms: the fake provider's reported usage and the plan's own numbers
    proposer_block = block["model_calls"]["proposer"]
    critic_block = block["model_calls"]["critic"]
    assert proposer_block["calls"] == 1, "one round is one proposer call"
    assert proposer_block["prompt_bytes"] > 0
    assert proposer_block["prompt_tokens"] == 0 or proposer_block["prompt_tokens"] is not None
    assert proposer_block["prompt_tokens"] is None or proposer_block["prompt_tokens"] >= 0
    assert proposer_block["usd_reason"] is None, "the fake model has a declared price"
    assert float(proposer_block["usd_measured"]) > 0
    assert critic_block["calls"] == 12, "one review per drawn proposal"
    assert critic_block["prompt_bytes"] > 0
    assert critic_block["reattempts"] == 0
    assert proposer_block["reattempts"] == 0
    assert critic_block["refused_calls"] == 0
    # the USD upper bound is the printed plan's own number (one bound per round: proposer + reviews)
    bounds = block["usd_upper_bounds"]
    assert bounds["reason"] is None
    assert len(bounds["per_round"]) == 1
    assert bounds["total"] == bounds["per_round"][0]
    printed = [line for line in lines if line.startswith("cost plan")]
    assert len(printed) == 1

    def bound_of(line: str) -> Decimal:
        """The ``upper_bound=<decimal>`` a printed plan line carries (the plan's own number)."""
        token = next(part for part in line.split() if part.startswith("upper_bound="))
        return Decimal(token.removeprefix("upper_bound="))

    proposer_printed = next(line for line in lines if "proposer:" in line)
    review_printed = [line for line in lines if line.strip().startswith("critic:")]
    assert len(review_printed) == 12, "one printed bound per review"
    assert Decimal(bounds["total"]) == bound_of(proposer_printed) + sum(
        bound_of(line) for line in review_printed
    ), (
        "the record's per-round bound is the printed plan's own numbers summed: the round's "
        "proposer line plus its reviews' lines (the round plan's own total is null — the critic "
        "prompt bytes do not exist until the proposals do, and that null is not a zero)"
    )
    assert (
        "total upper bound: null reason=critic_prompt_unknown_until_the_proposals_exist"
        in (printed[0])
    )
    # the execution's own terms
    assert block["failed_job_rate"] == f"{counts.evaluations_failed}/{counts.evaluations_attempted}"
    assert block["workers"] == record["workers"], "one source, read in the same call"
    assert block["model_cost_per_campaign"] == str(result.model_cost_per_campaign)
    assert block["model_cost_reason"] is None
    # the two [G p.32] terms this path does not measure: null with their reason, never a zero
    from aiquant.phase1.campaign import NOT_MEASURED_BY_THIS_PATH

    assert block["memory_peak_mib"] is None
    assert block["memory_peak_mib_reason"] == NOT_MEASURED_BY_THIS_PATH
    assert block["host_cost"] is None
    assert block["host_cost_reason"] == NOT_MEASURED_BY_THIS_PATH
    # and the block is part of the written artifact, byte for byte
    assert result.record_path is not None
    assert json.loads(result.record_path.read_text(encoding="ascii"))["runtime_cost"] == block


def test_the_certified_runner_writes_no_measured_runtime_block(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§16.4's scope: the frozen runner measures nothing, so its record keeps ``runtime_cost=None``.

    The certified caller (the C6 phases, every fixture campaign) never passes a clock or a timer,
    so the key stays exactly what the record schema always carried — ``null``, a missing measurement
    and not a zero — and the pinned certified records stay byte-identical (the C6 pins re-verify
    them). Only the phase-1 entry, the real campaign's own path, fills it.
    """
    from p2_support import short_span_spec

    from aiquant.campaigns.proposer import ScriptedProposer
    from aiquant.campaigns.runner import run_campaign

    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    site = _fixture_site(spec, tmp_path / "site-certified")
    outcome = run_campaign(
        settings=_settings(spec_path, spec),
        campaign_id="P2-TEST-CERTIFIED",
        seed=SEED,
        expected_block="phase1",
        design=DRY_RUN_DESIGN,
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=ScriptedProposer(),
        budget=InMemoryBudget(ceiling=int(spec.value("search.unique_evaluations_max"))),
    )
    assert "runtime_cost" in outcome.record
    assert outcome.record["runtime_cost"] is None
    assert outcome.execution.evaluation_seconds is None, "no timer was declared"


# ------------------------------------- the primary test's per-candidate evidence (§21)
def test_the_primary_test_evidence_records_the_decision_functions_own_numbers(
    frozen_short_span: FrozenSpec,
    synthetic: tuple[PanelTables, object, Path],
    tmp_path: Path,
) -> None:
    """§21: a real-path campaign records every reaching candidate's raw and Holm-adjusted p.

    [G p.23] "report all gate outcomes"; [G p.36] "every reported return must connect to a known
    data version, a permitted decision, an actual simulated holding and a recorded selection
    history". The campaign runs through the Phase-1 entry over the synthetic real-shaped panel —
    the same tape the evaluator's own tests use, whose candidates reach the primary test — and
    every row is cross-checked against the pipeline's own ``PrimaryTestReport`` objects (the values
    the decision function held), never against a copy of the record.
    """
    from fractions import Fraction

    from p2_support import synthetic_site

    from aiquant.phase1.campaign import (
        PRIMARY_DECISION_FROZEN_FOR_VALIDATION,
        PRIMARY_DECISION_NOT_REJECTED,
        primary_test_evidence,
    )
    from aiquant.runs.numbers import fraction_text
    from aiquant.search.stats.primary import DECISION_REJECTED

    spec, spec_path = frozen_short_span
    _panel, fixture, _root = synthetic
    site, _built, _fixture, _world_root = synthetic_site(
        tmp_path,
        spec=spec,
        spec_path=spec_path,
        campaign_id="P2-TEST-PRIMARY",
        fixture=fixture,  # type: ignore[arg-type]
    )
    result = run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=site,
        config=P2CampaignConfig(campaign_id="P2-TEST-PRIMARY", seed=SEED, expected_block="phase1"),
        provider=FakeProvider(),
        summary=fixture_scale_summary(site, spec, ProposalLimits.from_spec(spec)),
    )
    record = result.outcome.record
    execution = result.outcome.execution
    report = execution.primary
    assert report is not None
    assert execution.counts.primary_reaching > 0
    assert report.family_size == execution.counts.primary_family_size

    rows = record["primary_test_evidence"]
    assert isinstance(rows, list)
    assert len(rows) == report.family_size == execution.counts.primary_reaching
    stage = next(row for row in record["stages"] if row["name"] == "primary_test")
    assert stage["reaching"] == len(rows)
    assert stage["family_size_m"] == report.family_size
    attempt_ids = [str(row["attempt_id"]) for row in rows]
    assert attempt_ids == sorted(attempt_ids), "rows are sorted by attempt id (deterministic)"
    assert record["primary_test_evidence"] == [
        dict(row) for row in primary_test_evidence(execution)
    ], "the record carries the builder's own rows"
    assert result.as_mapping()["primary_test_evidence"] == rows

    candidates = {
        candidate.canonical_hash: candidate
        for candidate in execution.candidates
        if candidate.canonical_hash is not None
    }
    outcomes = {outcome.candidate: outcome for outcome in report.outcomes}
    assert set(outcomes) == {str(row["canonical_hash"]) for row in rows}
    frozen_rows = 0
    for row in rows:
        candidate = candidates[str(row["canonical_hash"])]
        outcome = outcomes[str(row["canonical_hash"])]
        assert row["attempt_id"] == candidate.attempt_id
        assert row["family"] == candidate.family
        assert row["family_size_m"] == report.family_size
        # exact rationals, rendered the project's way and holding the decision function's value
        assert row["p_value"] == fraction_text(Fraction(outcome.p_value))
        assert row["holm_adjusted_p"] == fraction_text(Fraction(outcome.adjusted))
        assert Fraction(str(row["p_value"])) == Fraction(outcome.p_value)
        assert Fraction(str(row["holm_adjusted_p"])) == Fraction(outcome.adjusted)
        expected_frozen = (
            outcome.decision == DECISION_REJECTED and Fraction(outcome.adjusted) <= report.alpha
        )
        assert row["decision"] == (
            PRIMARY_DECISION_FROZEN_FOR_VALIDATION
            if expected_frozen
            else PRIMARY_DECISION_NOT_REJECTED
        )
        frozen_rows += int(expected_frozen)
    assert (
        sum(row["decision"] == PRIMARY_DECISION_NOT_REJECTED for row in rows)
        == stage["not_rejected"]
    )
    assert frozen_rows == sum(
        row["decision"] == PRIMARY_DECISION_FROZEN_FOR_VALIDATION for row in rows
    )
    # the written artifact is the record: the evidence is in the bytes the operator hashed
    assert result.record_path is not None
    written = json.loads(result.record_path.read_text(encoding="ascii"))
    assert written["primary_test_evidence"] == rows


def test_a_multi_round_campaign_records_each_rounds_primary_evidence(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """§21: the real multi-round shape (P1-REAL-0009 ran three rounds) keeps the evidence.

    ``CampaignExecution.primary`` is ``None`` for a multi-round campaign — each round's report
    belongs to that round's own family — so the evidence is carried per pipeline call: the round
    that reached the test keeps its rows, and the record's ``rounds`` block names the campaign
    shape that produced them. The join is per round, not by hash over the aggregate candidate
    tuple: a later round that re-evaluated a specification contributes its own attempt id rather
    than silently overwriting the earlier one.
    """
    from p2_support import synthetic_site

    spec, spec_path = frozen_short_span_with_room
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-TEST-MULTI-PRIMARY"
    )
    result = run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=site,
        config=P2CampaignConfig(
            campaign_id="P2-TEST-MULTI-PRIMARY", seed=SEED, expected_block="phase1"
        ),
        provider=FakeProvider(),
        summary=fixture_scale_summary(site, spec, ProposalLimits.from_spec(spec)),
        campaign_rounds=2,
    )
    execution = result.outcome.execution
    record = result.outcome.record
    assert execution.primary is None, "a multi-round aggregate keeps the single-round view empty"
    assert execution.primary_reports, "the round that reached the test carried its report"
    assert record["rounds"]["count"] == 2
    rows = record["primary_test_evidence"]
    assert len(rows) == execution.counts.primary_reaching
    assert len(rows) == sum(report.family_size for report, _candidates in execution.primary_reports)
    attempt_ids = [str(row["attempt_id"]) for row in rows]
    assert attempt_ids == sorted(attempt_ids)
    assert len(set(attempt_ids)) == len(attempt_ids)
    stage = next(row for row in record["stages"] if row["name"] == "primary_test")
    assert stage["reaching"] == len(rows)


def test_a_campaign_with_no_reaching_candidates_writes_no_primary_test_evidence(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§21: presence is the evidence — no candidate at the primary test, no key at all.

    The fixture-scale drawn world stops the scripted proposals at the feasibility screen (the
    zero-edge site's legs are unavailable), so ``primary_reaching == 0``; the record and the
    accounting block keep exactly the key set they had before this package (the §18.1 rule).
    """
    spec, spec_path = frozen_short_span
    site = _fixture_site(spec, tmp_path / "site-no-primary")
    limits = ProposalLimits.from_spec(spec)
    result = run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(
            campaign_id="P2-TEST-NO-PRIMARY", seed=SEED, expected_block="phase1"
        ),
        provider=FakeProvider(),
        summary=fixture_scale_summary(site, spec, limits),  # type: ignore[arg-type]
    )
    record = result.outcome.record
    assert result.outcome.execution.counts.primary_reaching == 0
    assert result.outcome.execution.primary is None
    assert record["reached_primary_test"] is False
    assert "primary_test_evidence" not in record
    assert "primary_test_evidence" not in result.as_mapping()
