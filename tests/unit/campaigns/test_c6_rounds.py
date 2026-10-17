"""E-P2-9: the campaign's proposal rounds — the loop, its stops, its totals, the certified default.

Design: ``specs/p2_design.md`` §14 (the ratified driver delta) and ``specs/p2_rounds_design.md``
(this package's own design: the totals table, the reachability measurement, the escalations). The
fixture-scale world is the C6 suite's own ``planted_edge`` realization, whose scripted candidates
reach the **screens**: round 1 proposes twelve candidates (four families, three declared variants
each), four fail the feasibility screen, two fail the cost screen, three families survive — and
``reversal_with_cost_limit`` is **stopped** (all three of its variants fail the cost screen). From
round 2 on the model's identical draw is therefore refused either by the critic
(``already_represented``: the family is in the campaign's selection history) or by the driver (a
family whose fixed variants have all failed the screen), and a proposer that offers *only* the
stopped family makes the family stop the cause of the campaign's end. Every scenario below is the
measured fixture arithmetic under the widened funding panel (D174), not an assumption about it; the
pre-panel arithmetic (six feasibility rejections, two survivors) is recorded in
``reports/gate_c/recertification.json``.

The certified default is proved three ways (``specs/p2_rounds_design.md`` §8): the signature's
default, the **pre-loop record bytes** (two constants captured from commit ``1cb195a``, the tree
before this package), and the whole certified suite running untouched.
"""

from __future__ import annotations

import hashlib
import sys
from copy import deepcopy
from fractions import Fraction
from inspect import signature
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import support
from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.critic import ScriptedCritic
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import Critic, Proposal, Proposer, ProposerRequest
from aiquant.campaigns.phases import CERTIFICATION_PHASE, PhaseConfig, planted_site, run_phase
from aiquant.campaigns.proposer import FAMILY_NAMES, ScriptedProposer
from aiquant.campaigns.rounds import (
    FIXED_BUDGET_REACHED,
    HYPOTHESIS_CEILING_REACHED,
    NO_PROGRESS_ROUNDS_K,
    NO_PROGRESS_TWO_EMPTY_ROUNDS,
    STOPPED_FAMILY_ALL_VARIANTS_FAILED,
)
from aiquant.campaigns.runner import CampaignOutcome, CampaignSettings, run_campaign
from aiquant.campaigns.seeds import CERTIFICATION, ManifestShape, SeedManifest, draw_manifest
from aiquant.search.spec import SearchSpec, canonical_json, parse_search_spec
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40
#: The family the fixture campaign's screens stop (measured, not assumed): all three of its declared
#: variants reach the cost screen and fail it, while ``trend``, ``cross_sectional_momentum`` and
#: ``past_funding_interaction`` each keep a candidate past it. (Before the funding panel widened the
#: readable vocabulary, ``past_funding_interaction`` was the second stopped family: its three
#: variants were refused before evaluation as an unavailable input; D174 and the recertification
#: ledger record the move.)
DEAD_FAMILIES = ("reversal_with_cost_limit",)
#: The families that survive the screens at fixture scale (their variants are the campaign's own
#: selection history, so a re-proposal of them is the critic's business, not the family stop's).
LIVE_FAMILIES = ("trend", "cross_sectional_momentum", "past_funding_interaction")
#: The certified fixture campaign's own arithmetic (the C6 fixture suite's numbers, one round).
#: Recertified under the funding panel (D174): the three ``past_funding_sum`` variants now evaluate,
#: so evaluations 9 -> 12, feasibility rejections 6 -> 4, neighborhood slots 10 -> 15, frozen
#: candidates 4 -> 6 and unique evaluations 14 -> 19; the two cost rejections are unchanged.
FIXTURE_PROPOSALS = 12
FIXTURE_EVALUATED = 12
FIXTURE_FEASIBILITY_REJECTED = 4
FIXTURE_COST_REJECTED = 2
FIXTURE_NEIGHBORHOOD = 15
FIXTURE_KEPT = 6
FIXTURE_UNIQUE = 19

#: The pre-loop bytes of the certified fixture campaign (commit ``1cb195a``): the SHA-256 of its
#: record's canonical JSON with only the environment-dependent ``world_root`` (a temporary
#: directory) removed. Every other key is the certified record's — and the absence of ``rounds`` is
#: part of the bytes: this constant is what proves the loop's default writes the pre-loop record.
#: Recertified under the funding panel (D174; ``reports/gate_c/recertification.json``): the
#: pre-panel pin was ``41beacce85088ac73bdb46c4d7e55a52e1de70053da30f3efd243d1bebb3d6a6``.
CERTIFIED_FIXTURE_RECORD_SHA256 = "82872d581adea84e44cf34685028155fd90be3a272811b90fa04c93eeee5d57b"

#: The same pin for the fixture **certification phase** (``run_phase``: two campaigns, workers=1):
#: the SHA-256 of the canonical JSON of the phase's two records with ``world_root`` removed.
#: Recertified under the funding panel (D174; the same ledger): the pre-panel pin was
#: ``ebdfb193871cdcda2bd1a35f514cb2bd2727e591cd5ae6f3c42a11a96ace9196``.
CERTIFIED_PHASE_RECORDS_SHA256 = "183979ba5414680c7d95e6dad8bc418eed86cd25a9584bca369d510459e313c1"

#: The manifest identity the two pins were captured with (the C6 filter tests' own block).
PIN_MANIFEST_ID = "SEED-C6-FILTER-0001"


class DeadOnlyAfterRoundOne:
    """Round 1 offers the scripted set; every later round offers only the dead family.

    A proposer whose draw varies per round is exactly what D150 records of a real model (both
    measured endpoints are seed-non-reproducible), and the fiction is the one §14 names:
    "re-proposal
    is the model's choice, and it cannot be asked not to". Here it re-proposes families whose fixed
    variants the screens have already refused, which is what makes the **family stop** the cause of
    the campaign's end rather than the model's luck.
    """

    def __init__(self) -> None:
        self.inner = ScriptedProposer()
        self.calls = 0

    @property
    def policy_version(self) -> str:
        """The scripted policy's version (PD53)."""
        return self.inner.policy_version

    @property
    def proposer_seed(self) -> int | None:
        """The scripted proposer records no seed (it runs no RNG)."""
        return self.inner.proposer_seed

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why no seed is recorded."""
        return self.inner.proposer_seed_reason

    def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
        """Round 1: the scripted set. Later rounds: the stopped families' own proposals."""
        self.calls += 1
        proposals = self.inner.propose(request)
        if self.calls == 1:
            return proposals
        return tuple(proposal for proposal in proposals if proposal.family in DEAD_FAMILIES)


def _spec_with(overrides: tuple[tuple[str, object], ...]) -> SearchSpec:
    """The frozen fixture spec with declared leaf overrides (the real loader, never a patch).

    The budget-stop tests need a spec whose own ceiling a fixture-scale campaign reaches; the leaf
    is replaced in the fixture tree exactly as ``p2_support.short_span_spec`` replaces the partition
    dates, and the text is re-parsed by the production loader so a bad override refuses here.
    """
    tree: dict[str, Any] = deepcopy(dict(frozen_fixture_spec().tree))
    for dotted, value in overrides:
        support._set_value(tree, dotted, value)
    return parse_search_spec(yaml.safe_dump(tree, sort_keys=True, allow_unicode=True))


def _settings(spec: SearchSpec | None = None) -> CampaignSettings:
    resolved = frozen_fixture_spec() if spec is None else spec
    return CampaignSettings.from_spec(
        resolved,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(resolved),
        parameters=C4Parameters.from_search_spec(resolved),
        scale="fixture_scale",
    )


#: The declared ceiling the multi-round scenarios that want three rounds of twelve proposals carry
#: (§16.1: the hypothesis ceiling is hard, so a campaign that proposes 12 + 12 + 12 must declare
#: room for 36 admissions). The override goes through the real loader, like the fixture-span
#: overrides: the ceiling is a spec value, never a runtime argument.
ROOM_FOR_THREE_ROUNDS = 40


def _with_room() -> SearchSpec:
    """The fixture spec with a declared ceiling that can pay for the scenario's three rounds."""
    return _spec_with((("search.hypotheses_max", ROOM_FOR_THREE_ROUNDS),))


def _manifest(
    designs: tuple[str, ...] = ("planted_edge",), *, manifest_id: str = "SEED-C6-ROUNDS-0001"
) -> SeedManifest:
    return draw_manifest(
        frozen_fixture_spec(),
        ManifestShape(
            designs=designs,
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id=manifest_id,
    )


def _campaign(
    out_dir: Path,
    *,
    rounds: int = 1,
    critic: Critic | None = None,
    proposer: Proposer | None = None,
    spec: SearchSpec | None = None,
    ceiling: int = 1000,
    campaign_id: str = "ROUNDS-CAMP",
    manifest_id: str = "SEED-C6-ROUNDS-0001",
) -> CampaignOutcome:
    """One planted-edge fixture campaign, with the loop's own options (the C6 runner's inputs)."""
    resolved = frozen_fixture_spec() if spec is None else spec
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=out_dir
    )
    site.write()
    return run_campaign(
        settings=_settings(resolved),
        campaign_id=campaign_id,
        seed=200000,
        expected_block=CERTIFICATION,
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=ScriptedProposer() if proposer is None else proposer,
        budget=InMemoryBudget(ceiling=ceiling),
        seed_manifest=_manifest(manifest_id=manifest_id),
        critic=critic,
        rounds=rounds,
    )


def _canonical_bytes(record: dict[str, Any]) -> str:
    """The record's bytes with the one environment-dependent key removed (the pin's own recipe)."""
    return canonical_json({key: value for key, value in record.items() if key != "world_root"})


def _rounds_of(record: dict[str, Any]) -> dict[str, Any]:
    """The record's ``rounds`` block, refused when it is missing (the tests assert its presence)."""
    block = record.get("rounds")
    assert isinstance(block, dict), "the campaign declared several rounds and recorded none"
    return block


def _per_round(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The record's per-round rows, in round order."""
    rows = _rounds_of(record).get("per_round")
    assert isinstance(rows, list)
    return [dict(row) for row in rows]


# ------------------------------------------------------------------ the certified default (the pin)
def test_the_default_is_one_round_and_its_record_is_the_certified_one(tmp_path: Path) -> None:
    """``rounds`` defaults to 1, a one-round record carries no ``rounds`` key, and it is pre-loop.

    §14's scope guarantee: "The loop is a new option: ``run_campaign(rounds=1)`` is the default and
    the one-round path is the existing code path, so every certified caller ... is byte-identical".
    The block is the *loop's* evidence and exists exactly when the loop is a loop; with one declared
    round the record is the pre-loop record, byte for byte.
    """
    assert signature(run_campaign).parameters["rounds"].default == 1
    default = _campaign(tmp_path, campaign_id="ROUNDS-DEFAULT")
    explicit = _campaign(tmp_path, rounds=1, campaign_id="ROUNDS-DEFAULT")
    assert "rounds" not in default.record
    assert "rounds" not in explicit.record
    assert _canonical_bytes(default.record) == _canonical_bytes(explicit.record)
    assert default.execution.counts == explicit.execution.counts


def test_the_certified_fixture_record_hashes_to_the_pre_loop_value(tmp_path: Path) -> None:
    """The pre-loop record bytes, pinned: the loop moved nothing in a certified record.

    The constant was captured from commit ``1cb195a`` (the tree **before** this package) by hashing
    the canonical JSON of exactly this campaign's record with ``world_root`` removed; the same
    recipe, run after the loop landed, must hash to the same value. A future intentional change to
    the certified record path updates the constant deliberately (the repo's fixture-binding
    pattern), never as a side effect of a driver change.
    """
    outcome = _campaign(
        tmp_path,
        critic=ScriptedCritic(),
        campaign_id="FILTER-CAMP",
        manifest_id=PIN_MANIFEST_ID,
    )
    text = _canonical_bytes(outcome.record)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == CERTIFIED_FIXTURE_RECORD_SHA256
    assert outcome.execution.counts.unique_evaluations_used == FIXTURE_UNIQUE
    assert outcome.record["promotion"]["R_b"] == FIXTURE_KEPT


def test_the_certified_phase_records_hash_to_the_pre_loop_value(tmp_path: Path) -> None:
    """The same pin for the certified **phase** path: ``run_phase``'s two records, byte for byte.

    The certification phase is what the Gate C record is assembled from, so its per-campaign records
    are the most certified artefacts this change could have moved.
    """
    config = PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=_manifest(designs=("zero_edge",), manifest_id=PIN_MANIFEST_ID),
        designs=("zero_edge",),
        out_dir=tmp_path / "phase",
        campaigns_per_design=2,
        power_runs_per_cell=1,
        workers=1,
        scale="fixture_scale",
    )
    result = run_phase(config)
    assert len(result.records) == 2
    assert all("rounds" not in record for record in result.records)
    stripped = [
        {key: value for key, value in dict(record).items() if key != "world_root"}
        for record in result.records
    ]
    assert (
        hashlib.sha256(canonical_json(stripped).encode("utf-8")).hexdigest()
        == CERTIFIED_PHASE_RECORDS_SHA256
    )


def test_the_certified_fixture_compiles_every_proposal_and_carries_no_refusal_key(
    tmp_path: Path,
) -> None:
    """The certified campaign compiles every proposal: the compile-refusal list is empty.

    `specs/p2_design.md` §18: the per-refusal evidence lists (``compile_refusals``,
    ``feasibility_refusals``) are written by the Phase-1 record writer — the frozen runner this
    certified path goes through does not write them at all, which is why the pinned digests above
    cannot move. This is the mechanism beside the byte proof: **no scripted proposal fails to
    compile**, so even the Phase-1 writer would add no compile list here. (The fixture world's
    short history does make the [G p.29] screen refuse some candidates — that is the fixture's own
    recorded behaviour, and a Phase-1 campaign over it publishes the screen's rows; the certified
    runner's record is unchanged either way.)
    """
    from aiquant.phase1.campaign import compile_refusals, feasibility_refusals

    outcome = _campaign(
        tmp_path,
        critic=ScriptedCritic(),
        campaign_id="FILTER-CAMP",
        manifest_id=PIN_MANIFEST_ID,
    )
    assert outcome.execution.counts.proposals > 0
    assert all(candidate.compiled for candidate in outcome.execution.candidates)
    assert compile_refusals(outcome.execution) == ()
    assert feasibility_refusals(outcome.execution)  # the fixture's own screen refusals, recorded
    assert "compile_refusals" not in outcome.record
    assert "feasibility_refusals" not in outcome.record


def test_the_certified_fixture_reaches_the_primary_test_and_gains_no_evidence_key(
    tmp_path: Path,
) -> None:
    """The certified fixture campaign **does** reach the primary test — and still gains no key.

    `specs/p2_design.md` §21: the per-candidate ``primary_test_evidence`` list is written by the
    Phase-1 record writer, not by the frozen runner this certified path goes through. The gate is
    therefore the **caller's supply**, never ``reaching > 0``: this campaign's kept candidates do
    reach the test (the §18.1 mechanism test, applied to §21), so a conditional written on the
    count would have moved the pinned record — and it did not. The two digests above (the fixture
    record and the certification phase records) are the byte proof beside this mechanism.
    """
    outcome = _campaign(
        tmp_path,
        critic=ScriptedCritic(),
        campaign_id="FILTER-CAMP",
        manifest_id=PIN_MANIFEST_ID,
    )
    assert outcome.execution.counts.primary_reaching > 0
    assert outcome.execution.primary is not None
    assert "primary_test_evidence" not in outcome.record


def test_a_round_count_below_one_refuses(tmp_path: Path) -> None:
    """A campaign proposes at least once: ``0`` and ``-1`` are refused before any call."""
    for bad in (0, -1):
        with pytest.raises(CampaignError) as refusal:
            _campaign(tmp_path, rounds=bad, campaign_id=f"ROUNDS-REFUSE-{bad}")
        assert refusal.value.code is CampaignRefusal.CAMPAIGN_ROUNDS_INVALID
        assert "positive integer" in str(refusal.value)


# --------------------------------------------------------------------------------- the stop rules
def test_the_budget_stop_never_authorizes_a_round_it_cannot_pay_for(tmp_path: Path) -> None:
    """[G p.28]/[G p.35]: the loop stops before a round the campaign's ceiling cannot pay for.

    Both ceilings are read from the frozen spec (never a runtime argument): the fixture round spends
    19 unique evaluations (the recertified arithmetic, D174), and its twelve proposals are the
    proposal ceiling's own unit here. Either ceiling reached ends the campaign after one round, with
    the reason recorded.
    """
    evaluations = _spec_with((("search.unique_evaluations_max", FIXTURE_UNIQUE),))
    by_evaluations = _campaign(
        tmp_path,
        rounds=5,
        critic=ScriptedCritic(),
        spec=evaluations,
        ceiling=FIXTURE_UNIQUE,
        campaign_id="ROUNDS-CEIL-EVALS",
    )
    block = _rounds_of(by_evaluations.record)
    assert block["count"] == 1
    assert block["stop_reason"] == FIXED_BUDGET_REACHED
    assert by_evaluations.record["budget"]["unique_evaluations_used"] == FIXTURE_UNIQUE
    assert by_evaluations.record["budget"]["unique_evaluations_max"] == FIXTURE_UNIQUE
    assert by_evaluations.record["budget"]["scheduler_ceiling_respected"] is True

    proposals = _spec_with((("search.hypotheses_max", FIXTURE_PROPOSALS),))
    by_proposals = _campaign(
        tmp_path, rounds=5, critic=ScriptedCritic(), spec=proposals, campaign_id="ROUNDS-CEIL-PROPS"
    )
    block = _rounds_of(by_proposals.record)
    assert block["count"] == 1
    assert block["stop_reason"] == FIXED_BUDGET_REACHED
    assert by_proposals.record["budget"]["hypothesis_proposals"] == FIXTURE_PROPOSALS
    assert by_proposals.record["budget"]["hypothesis_proposals_max"] == FIXTURE_PROPOSALS


def test_the_family_stop_refuses_a_dead_family_and_never_reevaluates_it(tmp_path: Path) -> None:
    """[G p.28]'s hard ceiling (§16.1, the controller's ruling): 20 admitted of 24 drawn, 4 refused.

    With no critic to drop the re-proposal first, rounds 2 hands the driver the same twelve
    proposals: the round **admits only the first eight** (the remaining room of
    ``search.hypotheses_max = 20``, the declared order cutting ``past_funding_interaction``'s three
    proposals off as the tail), refusing the tail with the recorded code
    ``hypothesis_ceiling_reached`` — and the two admitted ``reversal_with_cost_limit`` proposals
    (the dead family, whose variants all failed the cost screen in round 1) are then refused **by
    the driver** (``stopped_families``) while the six admitted ``trend`` and
    ``cross_sectional_momentum`` proposals enter. Being the same specifications round 1 already
    evaluated, those consume no new unique evaluation ([G p.26]: the campaign's distinct count stays
    19, the one-round value). The campaign now stands **at** its ceiling, so the pre-round guard
    refuses a third round: the reason is the fixed budget, not the declaration — and the two numbers
    the ruling asks for are recorded and reconcile exactly (24 drawn = 20 admitted + 4 refused). The
    dead family never reached the pipeline again.
    """
    outcome = _campaign(tmp_path, rounds=3, campaign_id="ROUNDS-FAMILY-STOP")
    counts = outcome.execution.counts
    rows = _per_round(outcome.record)
    assert [row["index"] for row in rows] == [1, 2]
    assert [row["proposed"] for row in rows] == [12, 12]
    assert [row["drawn"] for row in rows] == [12, 12]
    assert [row["admitted"] for row in rows] == [12, 8]
    assert [row["refused_by_ceiling"] for row in rows] == [0, 4]
    assert [row["stopped_families"] for row in rows] == [0, 2]
    assert [row["evaluated"] for row in rows] == [12, 6]
    assert [row["screened"] for row in rows] == [6, 2]
    assert [row["reviewed"] for row in rows] == [None, None], "no critic ran"
    assert rows[1]["rejected_per_check"] == {HYPOTHESIS_CEILING_REACHED: 4}, (
        "the round's own refusals by code: the ceiling's tail, and no critic check"
    )
    assert counts.proposals == 12 + 6
    assert counts.unique_evaluations_used == FIXTURE_UNIQUE
    # the ruling's arithmetic, both numbers recorded (the draw the proposer returned and the
    # admitted count), reconciling exactly - and the ceiling's own number sitting at its maximum
    budget = outcome.record["budget"]
    assert budget["hypothesis_proposals"] == 18, "the pipeline's own count keeps its meaning"
    assert budget["hypothesis_proposals_max"] == 20
    assert budget["hypothesis_proposals_drawn"] == 24
    assert budget["hypothesis_proposals_admitted"] == 20
    assert budget["hypothesis_proposals_refused_by_ceiling"] == 4
    assert (
        budget["hypothesis_proposals_admitted"] + budget["hypothesis_proposals_refused_by_ceiling"]
        == budget["hypothesis_proposals_drawn"]
    )
    assert budget["hypothesis_proposals_admitted"] <= budget["hypothesis_proposals_max"]
    block = _rounds_of(outcome.record)
    assert block["count"] == 2
    assert block["stop_reason"] == FIXED_BUDGET_REACHED
    assert (block["drawn"], block["admitted"], block["refused_by_ceiling"]) == (24, 20, 4)
    # the refused tail is classified once in the campaign's exits, and it never reached the critic
    # or the pipeline: no attempt row, no authorization, no evaluation
    from aiquant.phase1.campaign import pipeline_exits

    exits = pipeline_exits(outcome.execution)
    assert exits["hypothesis_ceiling_refused:hypothesis_ceiling_reached"] == 4
    # the dead family never reached the pipeline again: round 1's candidates are the only ones
    later = {candidate.family for candidate in outcome.execution.candidates[FIXTURE_PROPOSALS:]}
    # round 2's admitted eight are trend (3), cross-sectional momentum (3) and reversal (2); the
    # funding family's three proposals are the ceiling's refused tail, so they never reached the
    # pipeline either
    assert later == {"trend", "cross_sectional_momentum"}
    assert later <= set(LIVE_FAMILIES)
    assert set(DEAD_FAMILIES).isdisjoint(later)


def test_a_round_of_stopped_families_names_the_family_stop(tmp_path: Path) -> None:
    """The family stop ends the campaign when a round offers nothing but stopped families.

    Both mechanisms reach the same reason, which is the point of the cause-based label: without a
    critic the **driver** refuses the three proposals (``stopped_families`` 3 per round, the dead
    family's three declared variants); with the scripted critic the family is in the selection
    history and the **critic** refuses them first. Either way no round after the first can make
    progress on what the model offered, and the reason names the family stop rather than the model's
    draws — while the campaign still stops at the ratified ``K = 2``, never cutting a round that
    could have made progress.
    """
    without_critic = _campaign(
        tmp_path,
        rounds=5,
        proposer=DeadOnlyAfterRoundOne(),
        spec=_with_room(),
        campaign_id="ROUNDS-FAMILY-CAUSE",
    )
    rows = _per_round(without_critic.record)
    assert [row["proposed"] for row in rows] == [12, 3, 3]
    assert [row["stopped_families"] for row in rows] == [0, 3, 3]
    assert [row["evaluated"] for row in rows] == [12, 0, 0]
    assert _rounds_of(without_critic.record)["stop_reason"] == STOPPED_FAMILY_ALL_VARIANTS_FAILED
    assert without_critic.execution.counts.unique_evaluations_used == FIXTURE_UNIQUE

    with_critic = _campaign(
        tmp_path,
        rounds=5,
        critic=ScriptedCritic(),
        proposer=DeadOnlyAfterRoundOne(),
        spec=_with_room(),
        campaign_id="ROUNDS-FAMILY-CAUSE-CRITIC",
    )
    rows = _per_round(with_critic.record)
    assert [row["proposed"] for row in rows] == [12, 3, 3]
    assert [row["stopped_families"] for row in rows] == [0, 0, 0], "the critic refused them first"
    assert [row["refused"] for row in rows] == [0, 3, 3]
    assert [row["rejected_per_check"] for row in rows][1:] == [
        {"already_represented": 3},
        {"already_represented": 3},
    ]
    assert _rounds_of(with_critic.record)["stop_reason"] == STOPPED_FAMILY_ALL_VARIANTS_FAILED
    assert _rounds_of(with_critic.record)["count"] == NO_PROGRESS_ROUNDS_K + 1 == 3


def test_the_no_progress_stop_fires_at_two_empty_rounds(tmp_path: Path) -> None:
    """The ratified ``K = 2`` default: two consecutive empty rounds end the campaign.

    Every family is in the critic's selection history at round 1, so every round is empty and no
    family ever reaches a screen: the reason is the model's own draws failing the same gates twice
    (``no_progress_two_empty_rounds``), not the family stop — and the loop stops at two rounds even
    though five were declared. The critic's evidence is the whole campaign's: 24 verdicts, all
    refusals, all ``already_represented``.
    """
    critic = ScriptedCritic(represented_families=frozenset(FAMILY_NAMES))
    outcome = _campaign(
        tmp_path,
        rounds=5,
        critic=critic,
        spec=_with_room(),
        campaign_id="ROUNDS-NO-PROGRESS",
    )
    block = _rounds_of(outcome.record)
    assert block["count"] == NO_PROGRESS_ROUNDS_K == 2
    assert block["stop_reason"] == NO_PROGRESS_TWO_EMPTY_ROUNDS
    assert outcome.execution.counts.proposals == 0
    assert outcome.execution.counts.unique_evaluations_used == 0
    assert outcome.record["reached_primary_test"] is False
    assert outcome.record["critic"]["reviewed"] == 24
    assert outcome.record["critic"]["accepted"] == 0
    assert outcome.record["critic"]["refused"] == 24
    assert outcome.record["critic"]["refused_per_check"] == {"already_represented": 24}
    for row in _per_round(outcome.record):
        assert row["proposed"] == 12
        assert row["accepted"] == 0
        assert row["refused"] == 12
        assert row["rejected_per_check"] == {"already_represented": 12}
        assert row["evaluated"] == 0
        assert row["stopped_families"] == 0


def test_the_represented_families_are_refused_in_later_rounds(tmp_path: Path) -> None:
    """[G p.28]: "reopening a family is a new campaign carrying its selection history".

    Round 1 accepts and evaluates all twelve proposals; every later round re-proposes the same
    families and the critic refuses them with its own recorded check — the campaign's selection
    history, threaded round to round by the instance each review returned (C6-R15). Here the reason
    is *not* the family stop: two families survived the screens (their variants are accepted and
    evaluated), so the stop is the model's own draws failing the same gates twice.
    """
    outcome = _campaign(
        tmp_path,
        rounds=3,
        critic=ScriptedCritic(),
        spec=_with_room(),
        campaign_id="ROUNDS-HISTORY",
    )
    record = outcome.record
    assert record["critic"]["reviewed"] == 36
    assert record["critic"]["accepted"] == 12
    assert record["critic"]["refused"] == 24
    assert record["critic"]["refused_per_check"] == {"already_represented": 24}
    board = record["critic"]["board"]
    assert isinstance(board, list)
    refused = [row for row in board if not row["accepted"]]
    accepted = [row for row in board if row["accepted"]]
    assert len(refused) == 24
    assert len(accepted) == 12
    assert {check for row in refused for check in row["failed_checks"]} == {"already_represented"}
    assert all(row["detail"] == "every check passed" for row in accepted)
    rows = _per_round(record)
    assert [row["accepted"] for row in rows] == [12, 0, 0]
    assert [row["refused"] for row in rows] == [0, 12, 12]
    assert _rounds_of(record)["stop_reason"] == NO_PROGRESS_TWO_EMPTY_ROUNDS


def test_the_attempt_ids_are_unique_across_rounds(tmp_path: Path) -> None:
    """[G p.26]: every proposal gets an attempt_id — and no campaign writes one twice.

    The parser numbers one response from ``A0001``, so the driver numbers the campaign's attempts
    over the campaign: round 2's first attempt continues round 1's count. The registry's
    ``trial_attempt`` primary key is why this matters — the board, the exit evidence and the attempt
    rows all address a proposal by that id.
    """
    outcome = _campaign(
        tmp_path,
        rounds=3,
        critic=ScriptedCritic(),
        spec=_with_room(),
        campaign_id="ROUNDS-IDS",
    )
    board = outcome.record["critic"]["board"]
    assert isinstance(board, list)
    ids = [str(row["attempt_id"]) for row in board]
    assert len(ids) == 36
    assert len(set(ids)) == 36, "two rounds wrote the same attempt id"
    assert ids[0] == "ROUNDS-IDS-A0001"
    assert ids[12] == "ROUNDS-IDS-A0013", "round 2 continues the campaign's numbering"
    assert ids[24] == "ROUNDS-IDS-A0025"


def test_the_campaign_totals_are_the_rounds_totals(tmp_path: Path) -> None:
    """§14: the existing counts become the campaign totals, the derived rates recomputed once.

    The rounds' own counts are the measured fixture arithmetic; the campaign's are their sums — or,
    for the hash-identity count, the campaign's own set ([G p.26]) — and the record reads them
    exactly as a one-round record does: ``budget``, ``stages``, ``candidate_level_pass_rates``,
    ``promotion`` and the family structure. The three rounds' twelve accepted proposals are round
    1's alone, so every campaign total is the certified one-round value.
    """
    outcome = _campaign(
        tmp_path,
        rounds=3,
        critic=ScriptedCritic(),
        spec=_with_room(),
        campaign_id="ROUNDS-TOTALS",
    )
    record = outcome.record
    rows = _per_round(record)
    counts = outcome.execution.counts
    assert sum(int(row["proposed"]) for row in rows) == 36
    assert sum(int(row["evaluated"]) for row in rows) == FIXTURE_EVALUATED
    assert counts.evaluations_completed == FIXTURE_EVALUATED
    assert (
        sum(int(row["screened"]) for row in rows)
        == FIXTURE_FEASIBILITY_REJECTED + FIXTURE_COST_REJECTED
    )
    assert counts.feasibility_rejected == FIXTURE_FEASIBILITY_REJECTED
    assert counts.cost_rejected == FIXTURE_COST_REJECTED
    assert counts.neighborhood_evaluations == FIXTURE_NEIGHBORHOOD
    assert sum(int(row["kept"]) for row in rows) == FIXTURE_KEPT == counts.frozen_for_validation
    assert counts.proposals == FIXTURE_PROPOSALS
    assert counts.unique_evaluations_used == FIXTURE_UNIQUE
    assert record["budget"]["hypothesis_proposals"] == FIXTURE_PROPOSALS
    assert record["budget"]["unique_evaluations_used"] == FIXTURE_UNIQUE
    stages = {stage["name"]: stage for stage in record["stages"]}
    assert stages["admission"]["reaching"] == FIXTURE_PROPOSALS
    assert stages["feasibility_screen"]["rejected"] == FIXTURE_FEASIBILITY_REJECTED
    assert stages["cost_screen"]["rejected"] == FIXTURE_COST_REJECTED
    assert stages["neighborhood_study"]["neighborhood_evaluations"] == FIXTURE_NEIGHBORHOOD
    assert stages["freeze_rule"]["frozen_for_validation"] == FIXTURE_KEPT
    assert record["promotion"]["R_b"] == FIXTURE_KEPT
    assert record["promotion"]["I_b"] == 1
    assert record["reached_primary_test"] is True
    assert record["frozen_families"] == list(outcome.execution.frozen_families)
    assert sorted(record["frozen_families"]) == sorted(LIVE_FAMILIES)
    assert record["held_families"] == []
    assert record["hypothesis_families"]["count"] == len(FAMILY_NAMES)
    rates = {row["gate"]: row for row in record["candidate_level_pass_rates"]}
    assert rates["feasibility_screen"]["rate"] == "8/12"
    assert rates["cost_screen"]["rate"] == "6/8"
    assert rates["overall_promotion"]["rate"] == "6/12"


def test_one_pipeline_call_per_round_and_the_critic_threads_across(tmp_path: Path) -> None:
    """The loop's shape: one proposer call per round, one review per proposal, one pipeline call.

    The proposer is called once per round (a round *is* one proposer call, C6-R15) — three rounds,
    three calls, each returning the scripted twelve — and the critic instance threaded into the next
    round is the successor the previous round's review returned, so its verdicts and its selection
    history accumulate in one campaign-wide record and in one critic evidence ledger.
    """
    calls: list[str] = []

    class CountingProposer:
        """The scripted proposer with its calls counted (the wrapper is what the loop sees)."""

        def __init__(self) -> None:
            self.inner = ScriptedProposer()

        @property
        def policy_version(self) -> str:
            """The scripted policy's version."""
            return self.inner.policy_version

        @property
        def proposer_seed(self) -> int | None:
            """The scripted proposer's recorded seed (``None``)."""
            return self.inner.proposer_seed

        @property
        def proposer_seed_reason(self) -> str | None:
            """Why the scripted proposer records no seed."""
            return self.inner.proposer_seed_reason

        def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
            """Count the call, then answer with the scripted set."""
            calls.append(request.campaign_id)
            return self.inner.propose(request)

    outcome = _campaign(
        tmp_path,
        rounds=3,
        critic=ScriptedCritic(),
        proposer=CountingProposer(),
        spec=_with_room(),
        campaign_id="ROUNDS-CALLS",
    )
    assert calls == ["ROUNDS-CALLS"] * 3
    assert outcome.critic is not None
    assert outcome.record["critic"]["reviewed"] == 36
    assert len(_per_round(outcome.record)) == 3
