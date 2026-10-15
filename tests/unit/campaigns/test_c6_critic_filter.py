"""C6-R15: the critic as the propose-stage filter of ``run_campaign``.

The gap this file closes (found while fixing the scripted critic's unavailable-input check): the
critic was constructed only in tests. ``run_campaign`` recorded a ``critic_version`` and never
called a critic, and neither did the CLI - so [G p.28]'s propose -> critique stage was missing from
the certified pipeline and Phase 1's LLM critic would have been decorative.

The controller's ruling (2026-10-12) wired it in:

* ``run_campaign(..., critic=...)`` reviews every proposal **before the pipeline sees anything**; a
  refused proposal is dropped and never evaluated, and the review is recorded in the campaign
  record (the ``critic`` block);
* the CLI/phase driver constructs the scripted critic per campaign, so calibration/certification/
  power run with the filter;
* the frozen decision function is untouched (PD54): the pipeline takes no critic, a refusal can
  only drop a proposal before evaluation, and an acceptance promotes nothing;
* the critic advances **at the round boundary** (the reading is recorded in ``specs/c6_design.md``
  C6-R15 and in ``review_proposals``'s docstring): mid-round advancement would refuse a family's own
  sibling variants, which moves the pinned fixture arithmetic (8 of 12 proposals dropped, ``R_b``
  4 -> 2), so all proposals of a round are reviewed against the state the round starts with.

Each property below is one named test; the fixture-scale campaign numbers are asserted to be the
same with and without the filter, because the scripted critic accepts every scripted proposal.
"""

from __future__ import annotations

import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.critic import CRITIC_VERSION, ScriptedCritic
from aiquant.campaigns.interfaces import Critic, ProposerRequest
from aiquant.campaigns.phases import CERTIFICATION_PHASE, PhaseConfig, planted_site, run_phase
from aiquant.campaigns.proposer import FAMILY_NAMES, ScriptedProposer
from aiquant.campaigns.record import CRITIC_NOT_RUN_REASON, CRITIC_ROLE_PROPOSE_STAGE_FILTER
from aiquant.campaigns.runner import (
    CampaignOutcome,
    CampaignSettings,
    review_proposals,
    run_campaign,
)
from aiquant.campaigns.seeds import CERTIFICATION, ManifestShape, SeedManifest, draw_manifest
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40


# ------------------------------------------------------------------------------------ the filter
def test_the_filter_drops_refused_families_before_the_pipeline(tmp_path: Path) -> None:
    """A critic with two families in its history: 6 proposals dropped, 6 reach the pipeline.

    The refusal is the scripted critic's own ``already_represented`` verdict, with its message; the
    dropped proposals leave no candidate outcome and consume no evaluation.
    """
    refused_families = frozenset({"reversal_with_cost_limit", "past_funding_interaction"})
    critic = ScriptedCritic(represented_families=refused_families)
    outcome = _planted_campaign(tmp_path, critic=critic)
    record = outcome.record
    counts = outcome.execution.counts

    assert counts.proposals == 6, "only the accepted proposals reach the pipeline"
    assert record["budget"]["hypothesis_proposals"] == 6
    assert record["hypothesis_families"]["count"] == 2
    stages = {stage["name"]: stage for stage in record["stages"]}
    assert stages["admission"]["reaching"] == 6
    assert stages["dedup"]["attempts_logged"] == 6
    candidates = {candidate.attempt_id for candidate in outcome.execution.candidates}
    assert set(record["critic"]["board"][0]) == {
        "attempt_id",
        "family",
        "variant",
        "accepted",
        "failed_checks",
        "detail",
    }
    rejected = {row["attempt_id"] for row in record["critic"]["board"] if not row["accepted"]}
    accepted = {row["attempt_id"] for row in record["critic"]["board"] if row["accepted"]}
    assert rejected == {f"FILTER-CAMP-A{index:04d}" for index in (7, 8, 9, 10, 11, 12)}
    assert accepted == {f"FILTER-CAMP-A{index:04d}" for index in range(1, 7)}
    assert candidates.isdisjoint(rejected), "a refused proposal never becomes a candidate"
    assert candidates == accepted, "every accepted proposal carries its attempt id through"
    for row in record["critic"]["board"]:
        assert row["failed_checks"] == ([] if row["accepted"] else ["already_represented"]), row[
            "attempt_id"
        ]
        if not row["accepted"]:
            assert "already represented" in row["detail"]
        else:
            assert row["detail"] == "every check passed"
    # the review counts and the per-check counts are the board's own arithmetic
    assert record["critic"]["reviewed"] == 12
    assert record["critic"]["accepted"] == 6
    assert record["critic"]["refused"] == 6
    assert record["critic"]["refused_per_check"] == {"already_represented": 6}
    assert record["critic"]["role"] == CRITIC_ROLE_PROPOSE_STAGE_FILTER
    assert record["critic"]["overrides_promotion"] is False
    assert record["critic_version"] == CRITIC_VERSION
    # the family level: the two refused families are gone, the two accepted ones are in the record
    assert refused_families.isdisjoint(
        {candidate.family for candidate in outcome.execution.candidates}
    )
    assert {candidate.family for candidate in outcome.execution.candidates} == set(
        FAMILY_NAMES
    ) - refused_families


def test_a_critic_that_accepts_everything_changes_no_campaign_number(tmp_path: Path) -> None:
    """The scripted critic accepts all 12: counts, promotion and record match the no-critic run."""
    # both runs write the same declared site into the same directory, so only the filter differs
    plain = _planted_campaign(tmp_path)
    filtered = _planted_campaign(tmp_path, critic=ScriptedCritic())
    assert filtered.record["critic"]["reviewed"] == 12
    assert filtered.record["critic"]["accepted"] == 12
    assert filtered.record["critic"]["refused"] == 0
    assert filtered.record["critic"]["refused_per_check"] == {}
    assert filtered.record["critic"]["board"] is not None
    assert plain.record["critic"]["reviewed"] is None
    assert plain.record["critic"]["reviewed_reason"] == CRITIC_NOT_RUN_REASON
    assert filtered.execution.counts == plain.execution.counts
    assert filtered.record["promotion"] == plain.record["promotion"]
    assert filtered.record["stages"] == plain.record["stages"]
    assert (
        filtered.record["candidate_level_pass_rates"]
        == (plain.record["candidate_level_pass_rates"])
    )
    assert filtered.record["frozen_families"] == plain.record["frozen_families"]
    assert filtered.record["hypothesis_families"] == plain.record["hypothesis_families"]
    # the only difference between the two records is the critic block itself
    left = {key: value for key, value in plain.record.items() if key != "critic"}
    right = {key: value for key, value in filtered.record.items() if key != "critic"}
    assert left == right


def test_no_critic_means_no_zero_counts(tmp_path: Path) -> None:
    """Missing is never zero: the block names the role and nulls the counts with their reason."""
    record = _planted_campaign(tmp_path).record
    block = record["critic"]
    assert block["role"] == CRITIC_ROLE_PROPOSE_STAGE_FILTER
    assert block["overrides_promotion"] is False
    assert block["reviewed"] is None
    assert block["reviewed_reason"] == CRITIC_NOT_RUN_REASON
    assert block["accepted"] is None
    assert block["refused"] is None
    assert block["refused_per_check"] is None
    assert block["board"] is None
    assert record["critic_version"] == CRITIC_VERSION


def test_the_state_threads_across_rounds(tmp_path: Path) -> None:
    """Round 2 of one campaign starts from round 1's successor: nothing is re-evaluated twice.

    [G p.28]: "reopening a family is a new campaign carrying its selection history" - a later round
    that re-proposes families the campaign already accepted is refused, and the instance threaded
    into it is the one the previous round produced.
    """
    request = ProposerRequest(
        campaign_id="FILTER-ROUND-0001",
        world_id="W-PE",
        seed=200000,
        max_hypotheses=20,
        max_variants_per_hypothesis=5,
    )
    proposals = ScriptedProposer().propose(request)
    first = review_proposals(ScriptedCritic(), proposals)
    assert len(first.accepted) == 12
    assert first.critic is not None
    assert first.critic.accepted_variants == frozenset(
        proposal.variant.name for proposal in proposals
    )
    assert first.critic.represented_families == set(FAMILY_NAMES)
    second = review_proposals(first.critic, proposals)
    assert second.accepted == ()
    assert second.refused == 12
    assert second.refused_per_check() == {"already_represented": 12}
    # a round reviewed against the SAME start state accepts the same set: the boundary, not the
    # proposal order, is what advances the critic
    again = review_proposals(ScriptedCritic(), proposals)
    assert again.accepted == first.accepted
    # a refused proposal never advances the state (the refusal branch leaves the critic untouched)
    lonely = review_proposals(
        ScriptedCritic(represented_families=frozenset({"trend"})), proposals[:1]
    )
    assert lonely.accepted == ()
    assert lonely.critic.represented_families == {"trend"}
    assert lonely.critic.accepted_variants == frozenset()


# --------------------------------------------------------------------------- the phase driver
def test_the_certification_phase_runs_with_the_scripted_critic(tmp_path: Path) -> None:
    """`make calibrate`'s phase driver passes the critic: every record carries its review."""
    result = run_phase(_phase_config(tmp_path, workers=1))
    assert len(result.records) == 2
    for record in result.records:
        block = record["critic"]
        assert record["critic_version"] == CRITIC_VERSION
        assert block["role"] == CRITIC_ROLE_PROPOSE_STAGE_FILTER
        assert block["overrides_promotion"] is False
        assert block["reviewed"] == 12
        assert block["accepted"] == 12
        assert block["refused"] == 0
        assert block["refused_per_check"] == {}
        assert len(block["board"]) == 12
        assert all(row["accepted"] for row in block["board"])
        # the filter is not a promotion: the pipeline's own freeze stage decides
        stages = {stage["name"]: stage for stage in record["stages"]}
        assert record["promotion"]["R_b"] == stages["freeze_rule"]["frozen_for_validation"]
    # the serial run and the pooled run agree byte for byte, critic block included
    pooled = run_phase(_phase_config(tmp_path, workers=2))
    assert pooled.digest() == result.digest()


def test_a_refused_proposal_never_consumes_an_evaluation(tmp_path: Path) -> None:
    """Dropping a *live* family removes its evaluations: the budget shrinks with the filter.

    ``trend`` is the family whose proposals would have been evaluated, so its three refused
    proposals are three evaluations the pipeline never attempts (9 -> 6) and four unique
    evaluations it never uses (14 -> 9); the whole path down to ``frozen_for_validation`` shrinks.
    """
    plain = _planted_campaign(tmp_path)
    filtered = _planted_campaign(
        tmp_path, critic=ScriptedCritic(represented_families=frozenset({"trend"}))
    )
    counts = filtered.execution.counts
    assert counts.proposals == 9
    assert counts.evaluations_attempted == plain.execution.counts.evaluations_attempted - 3
    assert counts.unique_evaluations_used < plain.execution.counts.unique_evaluations_used
    assert "trend" not in {candidate.family for candidate in filtered.execution.candidates}
    assert filtered.record["critic"]["refused"] == 3
    assert filtered.record["critic"]["refused_per_check"] == {"already_represented": 3}
    assert filtered.record["budget"]["unique_evaluations_used"] == counts.unique_evaluations_used


def test_the_filter_runs_before_the_pipeline_and_never_inside_it() -> None:
    """The wiring is the runner's: the pipeline takes no critic and reviews nothing (PD54)."""
    import inspect

    import aiquant.campaigns.pipeline as pipeline_module

    assert "critic" not in inspect.signature(pipeline_module.execute_campaign).parameters
    source = inspect.getsource(pipeline_module)
    assert "review_proposals" not in source
    assert "CritiqueOutcome" not in source
    # the pipeline's own argument list is proposals-first: the filter is what the runner hands it
    assert "proposals" in inspect.signature(pipeline_module.CampaignRequest).parameters


# ------------------------------------------------------------------------------------- helpers
def _settings() -> CampaignSettings:
    spec = frozen_fixture_spec()
    return CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )


def _manifest(designs: tuple[str, ...] = ("planted_edge",)) -> SeedManifest:
    spec = frozen_fixture_spec()
    return draw_manifest(
        spec,
        ManifestShape(
            designs=designs,
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-FILTER-0001",
    )


def _planted_campaign(out_dir: Path, *, critic: Critic | None = None) -> CampaignOutcome:
    """One planted-edge fixture campaign (C6 runner inputs), with the optional filter."""
    from aiquant.campaigns.budget import InMemoryBudget

    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=out_dir
    )
    site.write()
    return run_campaign(
        settings=_settings(),
        campaign_id="FILTER-CAMP",
        seed=200000,
        expected_block=CERTIFICATION,
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=ScriptedProposer(),
        budget=InMemoryBudget(ceiling=1000),
        seed_manifest=_manifest(),
        critic=critic,
    )


def _phase_config(out_dir: Path, *, workers: int) -> PhaseConfig:
    return PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=_manifest(designs=("zero_edge",)),
        designs=("zero_edge",),
        out_dir=out_dir,
        campaigns_per_design=2,
        power_runs_per_cell=1,
        workers=workers,
        scale="fixture_scale",
    )
