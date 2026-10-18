"""The whole-campaign runner: propose (swappable) then the shared pipeline ([G p.24, 25, 28]).

Design: ``specs/c6_design.md`` sections 5 and 6, and ``specs/p2_design.md`` §14 for the loop's
``rounds`` option (E-P2-9: one round is the certified one-round path; two or more run the same
propose -> review -> execute cycle once per round inside one campaign). The runner:

1. refuses to start without a **FROZEN** spec (``aiquant.search.spec.require_frozen``), a **locked
   partition** (the three ``C0B-MEASURED`` leaves resolved) and a **campaign manifest seeded from
   the frozen seed block** (the seed must be a member of the block the caller claims);
2. asks the proposer for the campaign's proposals (the only swappable component), once per round,
   with the same request every round (no mid-campaign feedback, [G p.28]);
3. reviews them with the round-start critic (C6-R15) and hands the accepted ones that no stopped
   family refuses to :func:`aiquant.campaigns.pipeline.execute_campaign` with C1's budget authority;
4. builds the campaign record from the pipeline's counts, aggregated over the rounds
   (:mod:`aiquant.campaigns.rounds`).

No clock, no network, no hidden global: every input is a declared argument, and the campaign's
manifest carries the spec hash, the code commit, the seed, the world manifest and the spec status.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.baseline import DeclaredBaseline, venue_series
from aiquant.campaigns.critic import CRITIC_VERSION
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import (
    Critic,
    CriticEvidence,
    FeedbackPayload,
    Proposal,
    Proposer,
    ProposerProvenance,
    ProposerRequest,
)
from aiquant.campaigns.pipeline import (
    BudgetAuthority,
    CampaignExecution,
    CampaignRequest,
    PriorEvaluations,
    execute_campaign,
)
from aiquant.campaigns.record import (
    CRITIC_VERSION_REASON_NO_EVIDENCE,
    PROMPT_HASH_REASON_NO_LLM,
    campaign_record,
)
from aiquant.campaigns.rounds import (
    FIXED_BUDGET_REACHED,
    ROUNDS_EXHAUSTED,
    CampaignRound,
    admit_to_the_ceiling,
    budget_reached,
    campaign_critic_block,
    campaign_execution,
    hypothesis_accounting,
    round_numbering,
    stop_after,
    stopped_families,
)
from aiquant.campaigns.seeds import CALIBRATION, CERTIFICATION, unused_seed_probe
from aiquant.nulls.manifest import DesignRole, WorldIndexRow, WorldManifest, design_index
from aiquant.search.dsl import DslLimits
from aiquant.search.eval import FeatureCache, FrozenPortfolioSpec, frozen_portfolio_specification
from aiquant.search.eval.panel_sharing import SharedPanel
from aiquant.search.eval.world import WorldTables
from aiquant.search.spec import FROZEN_STATUS, SearchSpec, require_frozen
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "DECLARED_SEED_BLOCKS",
    "NO_PRIOR_EVALUATION_MATCHED",
    "PHASE1",
    "CampaignOutcome",
    "CampaignSettings",
    "CriticBoardRow",
    "CriticReview",
    "declared_feedback",
    "require_campaign_design",
    "require_fitted_generator",
    "require_locked_partition",
    "reuse_block",
    "review_proposals",
    "run_campaign",
]

#: Why a reuse-enabled campaign's record carries zero reused evaluations: no compiled specification
#: matched a prior evaluation at this campaign's own inputs (missing is never a silent zero).
NO_PRIOR_EVALUATION_MATCHED: Final = "no_proposal_matched_a_prior_evaluation_at_identical_inputs"

#: Phase 1's own declared seed block (the E-P2-2 ruling): a real campaign is neither the
#: calibration nor the certification block (PD39's seed-manifest identity belongs to the 0C
#: blocks), and the frozen 0C manifest carries no Phase-1 seeds — so this block is a
#: **declaration** the record carries, never a manifest claim.
PHASE1: Final = "phase1"

#: The blocks a campaign may declare when it carries **no** seed manifest: the two 0C blocks
#: (whose frozen manifest is the 0C one) and Phase 1's own. With a manifest, ``phase1`` is not
#: legal: the manifest proves a seed's block and none of its seeds belongs to Phase 1 (PD39).
DECLARED_SEED_BLOCKS: Final[tuple[str, ...]] = (CALIBRATION, CERTIFICATION, PHASE1)

#: Why a record's seed block carries no manifest identity: no manifest was passed, so the block is
#: the campaign's own declaration (the Phase-1 case; the 0C blocks' proof needs the 0C manifest).
SEED_MANIFEST_NULL_REASON: Final = (
    "no_seed_manifest_was_passed: the block is a declared label of this campaign, not a manifest "
    "identity (the frozen 0C manifest proves only the calibration and certification blocks)"
)

#: The C0B-MEASURED leaves the partition lock fills (C0b; PD30; [G p.21]).
_PARTITION_LOCK_PATHS: tuple[str, ...] = (
    "partition.market_data_cutoff",
    "partition.first_discovery_date",
    "partition.coverage_digest",
)

#: The generator leaf a campaign needs filled (PD45; C5's fit; D141's operator note).
_GENERATOR_PATH: Final = "generator.fitted_vector"
#: The one item the filled vector must carry: the zero conditional mean is enforced, exactly
#: ([G p.24]/PD45 state it; the min-is-not-validation point is that an *unfilled* leaf refuses).
_GENERATOR_REQUIRED_ITEM: Final = "zero_conditional_mean=enforced_exactly"


def require_locked_partition(spec: SearchSpec) -> None:
    """Refuse a campaign while the partition lock is unresolved (the three C0B-MEASURED leaves).

    Raises:
        CampaignError: a leaf carries no value (``PARTITION_NOT_LOCKED``).
    """
    missing: list[str] = []
    for path in _PARTITION_LOCK_PATHS:
        try:
            spec.value(path)
        except KeyError:
            missing.append(path)
    if missing:
        raise CampaignError(
            f"the partition lock is not filled: {missing} carry no value (C0B-MEASURED; PD30; "
            "[G p.21]); a campaign never runs against an unlocked partition",
            CampaignRefusal.PARTITION_NOT_LOCKED,
        )


def require_fitted_generator(spec: SearchSpec) -> None:
    """Refuse a campaign while the zero-edge generator is unfitted (PD45; D141's operator note).

    The campaign worlds are generated from the fitted generator parameters, so a spec whose
    ``generator.fitted_vector`` is unresolved — the pre-C5 state — must not start one. The check
    is deliberately minimal and typed (the *values* are the fit report's and the C5 tests' to
    verify): the leaf must exist, be a non-empty list of ``key=value`` strings, and carry the
    zero-conditional-mean declaration the fitted vector is defined to hold. It is called beside
    :func:`require_locked_partition` at every campaign entry.

    Raises:
        CampaignError: the leaf is unresolved, empty, or not the declared block
            (``GENERATOR_NOT_FITTED``).
    """
    try:
        value = spec.value(_GENERATOR_PATH)
    except KeyError:
        raise CampaignError(
            f"{_GENERATOR_PATH} carries no value (unresolved): the zero-edge generator is unfitted "
            "and a campaign never runs on it (PD45; D141; the C5 fit fills the vector and the fit "
            "report publishes every measured/fitted/tolerance cell)",
            CampaignRefusal.GENERATOR_NOT_FITTED,
        ) from None
    items = value if isinstance(value, list) else [value]
    if not items or any(not isinstance(item, str) or "=" not in item for item in items):
        raise CampaignError(
            f"{_GENERATOR_PATH} is not the fitted vector's declared block (a non-empty list of "
            f"'key=value' strings), got {value!r}; a campaign never runs on a malformed generator "
            "record (PD45)",
            CampaignRefusal.GENERATOR_NOT_FITTED,
        )
    if _GENERATOR_REQUIRED_ITEM not in items:
        raise CampaignError(
            f"{_GENERATOR_PATH} does not carry {_GENERATOR_REQUIRED_ITEM!r}: the fitted vector "
            "must state the enforced zero conditional mean ([G p.24]/PD45); an incomplete record "
            "is not a fitted generator",
            CampaignRefusal.GENERATOR_NOT_FITTED,
        )


def require_campaign_design(design: str, manifest: WorldManifest) -> WorldIndexRow:
    """The runner-level design refusal: a scenario world is never a campaign world.

    The design resolves through :func:`aiquant.nulls.manifest.design_index` (canonical name, world
    id or guide name), so no spelling of the economic-friction world can start a campaign here:
    [G p.24] ("Keep a separate economic-friction stress world for that case") and [G p.25]/PD38
    (the bound is over the principal null designs) make the exclusion a refusal at the campaign
    start, not a note in the nulls CLI.

    Raises:
        CampaignError: the design resolves to no declared world, or to the scenario-only world
            (``DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET``).
    """
    try:
        row = design_index(design)
    except KeyError as exc:
        raise CampaignError(
            str(exc), CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
        ) from None
    if row.design_role is DesignRole.SCENARIO_ONLY:
        raise CampaignError(
            f"the design {design!r} resolves to the scenario world {row.world_id} "
            f"({row.guide_name}); [G p.24] keeps the economic-friction stress world separate from "
            "the clean no-edge campaigns and the [G p.25] campaign error estimate never absorbs it",
            CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET,
        )
    if row.world_id != manifest.world_id:
        raise CampaignError(
            f"the design {design!r} declares the world {row.world_id} but the campaign carries the "
            f"{manifest.world_id} manifest; a campaign record is never mislabelled",
            CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET,
        )
    return row


def declared_feedback(spec: SearchSpec) -> Mapping[str, object]:
    """The feedback the proposer is given ([G p.28], PD40: fixed and recorded per campaign).

    The payload names the discovery-only summaries exposed (the ``proposer.interface`` leaf), the
    frozen ``[G p.35]`` no-validation-feedback rule and the critic's declared check list.
    """
    return {
        "frequency": "once per campaign, after the campaign budget is exhausted",
        "content": [
            "discovery-only summaries: missingness, exposure, costs, the fixed scorecard, "
            "rejection reasons"
        ],
        "interface": str(spec.value("proposer.interface")),
        "validation_feedback_to_proposer": str(
            spec.value("search.validation_feedback_to_proposer")
        ),
        "critic_checks": [str(check) for check in spec.value("proposer.critic_checks")],
    }


def _recorded_critic(
    campaign_id: str,
    critic_version: str | None,
    critic_evidence: CriticEvidence | None,
) -> tuple[str, str | None]:
    """The ``(version, reason)`` the record carries for the critic that reviewed the campaign.

    With evidence, the version is the critic's own and the reason is ``None`` - the field names a
    critic whose verdicts exist. Without it, the version is a declaration and the record says so
    (:data:`aiquant.campaigns.record.CRITIC_VERSION_REASON_NO_EVIDENCE`), which is the honest 0C
    reading while no critic is wired into the campaign path ([G p.25]: evidence, not assertion).

    Raises:
        CampaignError: the evidence names another campaign, or a declared version contradicts the
            evidence's own (``CAMPAIGN_COUNT_MISMATCH``: a record is never mislabelled).
    """
    if critic_evidence is None:
        declared = CRITIC_VERSION if critic_version is None else critic_version
        return (declared, CRITIC_VERSION_REASON_NO_EVIDENCE)
    if critic_evidence.campaign_id != campaign_id:
        raise CampaignError(
            f"the critic's evidence covers the campaign {critic_evidence.campaign_id!r} but this "
            f"campaign is {campaign_id!r}; a record never carries another campaign's review",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    if critic_evidence.verdict_count < 1:
        raise CampaignError(
            f"the critic's evidence for {campaign_id!r} carries no verdicts, so it is not evidence "
            "that anything was reviewed",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    if critic_version is not None and critic_version != critic_evidence.version:
        raise CampaignError(
            f"the declared critic version {critic_version!r} contradicts the evidence's own "
            f"{critic_evidence.version!r}; the record names the critic that actually reviewed",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    return (critic_evidence.version, None)


@dataclass(frozen=True, slots=True)
class CampaignSettings:
    """The frozen settings one campaign is configured by (read from the spec, never hard-coded)."""

    spec: SearchSpec
    spec_path: str
    code_commit: str
    limits: DslLimits
    parameters: C4Parameters
    portfolio: FrozenPortfolioSpec
    bootstrap_repetitions: int
    block_length_days: int
    unique_evaluations_max: int
    max_hypotheses: int
    max_variants_per_hypothesis: int
    neighborhood_max_slots: int
    neighborhood_max_evaluations: int
    shortlist_cap: int
    scale: str = "frozen"

    @classmethod
    def from_spec(
        cls,
        spec: SearchSpec,
        *,
        spec_path: str,
        code_commit: str,
        limits: DslLimits,
        parameters: C4Parameters,
        scale: str = "frozen",
    ) -> CampaignSettings:
        """Read every setting from the frozen spec ([G p.35], PD40, PD52)."""
        block_lengths: Any = spec.value("bootstrap.block_lengths_days")
        return cls(
            spec=spec,
            spec_path=spec_path,
            code_commit=code_commit,
            limits=limits,
            parameters=parameters,
            portfolio=frozen_portfolio_specification(),
            bootstrap_repetitions=int(spec.value("bootstrap.diagnostic_repetitions")),
            block_length_days=min(int(day) for day in block_lengths),
            unique_evaluations_max=int(spec.value("search.unique_evaluations_max")),
            max_hypotheses=int(spec.value("search.hypotheses_max")),
            max_variants_per_hypothesis=int(spec.value("proposer.variants_per_hypothesis_max")),
            neighborhood_max_slots=int(spec.value("neighborhood.variants_per_candidate_max")),
            neighborhood_max_evaluations=int(
                spec.value("neighborhood.evaluations_per_campaign_max")
            ),
            shortlist_cap=int(spec.value("promotion.shortlist_cap_families")),
            scale=scale,
        )

    def require_frozen(self) -> None:
        """The campaign-path freeze gate (``SPEC_NOT_FROZEN`` when the spec is a draft).

        Raises:
            CampaignError: the spec's status is not ``aiquant.search.spec.FROZEN_STATUS`` (whose
                current value is ``FROZEN_v4``; every earlier frozen version is superseded).
        """
        try:
            require_frozen(self.spec)
        except Exception as exc:
            raise CampaignError(str(exc), CampaignRefusal.SPEC_NOT_FROZEN) from None


@dataclass(frozen=True, slots=True)
class CriticBoardRow:
    """One reviewed proposal's verdict (the [G p.28] critique, as the record carries it)."""

    attempt_id: str
    family: str
    variant: str
    accepted: bool
    failed_checks: tuple[str, ...]
    detail: str

    def to_mapping(self) -> dict[str, object]:
        """The row as the record stores it (a passing row names no failed check)."""
        return {
            "attempt_id": self.attempt_id,
            "family": self.family,
            "variant": self.variant,
            "accepted": self.accepted,
            "failed_checks": list(self.failed_checks),
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class CriticReview:
    """One propose-stage review round (reading C6-R15): what passed and what the critic said.

    ``critic`` is the **advanced** instance: when the round ends, every accepted proposal advances
    it through the critic's own :meth:`~aiquant.campaigns.interfaces.Critic.accept`, so a caller
    that runs another round passes this instance and the campaign's selection history accumulates.
    Nothing is cloned silently: the instance handed to the next round is the one this review
    produced.
    """

    reviewed: int
    accepted: tuple[Proposal, ...]
    board: tuple[CriticBoardRow, ...]
    critic: Critic

    @property
    def refused(self) -> int:
        """How many reviewed proposals were refused."""
        return self.reviewed - len(self.accepted)

    def refused_per_check(self) -> dict[str, int]:
        """How many reviewed proposals failed each frozen check (a proposal may fail several)."""
        counts: dict[str, int] = {}
        for row in self.board:
            for check in row.failed_checks:
                counts[check] = counts.get(check, 0) + 1
        return counts

    def to_mapping(self) -> dict[str, object]:
        """The record's ``critic`` block: the version-independent review state and the board."""
        return {
            "reviewed": self.reviewed,
            "reviewed_reason": None,
            "accepted": len(self.accepted),
            "refused": self.refused,
            "refused_per_check": self.refused_per_check(),
            "board": [row.to_mapping() for row in self.board],
        }


def review_proposals(critic: Critic, proposals: Sequence[Proposal]) -> CriticReview:
    """The [G p.28] propose-stage filter: review one round's proposals, keep the accepted ones.

    The review runs **before the pipeline sees anything**: a refused proposal is dropped and never
    evaluated. The critic's verdicts never enter the frozen decision function (PD54): they can drop
    a proposal before evaluation, and they can promote nothing.

    **Round semantics (reading C6-R15).** A round is one proposer call - the campaign's declared
    hypothesis set, whose proposals are the declared variants of its families ([G p.28]: "20
    hypothesis proposals, at most five declared variants each"). Every proposal in the round is
    reviewed against the state the round **starts** with, and the critic advances (through its own
    ``accept``: the accepted variant joins ``accepted_variants``, its family joins
    ``represented_families``) **when the round ends**. Advancing mid-round would make a family's own
    sibling variants "already represented" and refuse them: measured on the fixture campaign, the
    scripted critic then drops 8 of the 12 scripted proposals (``R_b`` 4 -> 2), so the round
    boundary is what the scripted critic's two fields intend - ``accepted_variants`` is the
    within-campaign duplicate guard, ``represented_families`` is the campaign's selection history
    ("reopening a family is a new campaign carrying its selection history", [G p.28]), which a
    *later* round of the same campaign must not spend budget on. A caller that runs another round
    threads the returned :attr:`CriticReview.critic`; nothing is cloned silently.

    Args:
        critic: the reviewer; the passed instance answers every review in this round and is
            advanced into :attr:`CriticReview.critic`.
        proposals: the proposals one proposer call emitted, in their declared order.
    """
    accepted: list[Proposal] = []
    board: list[CriticBoardRow] = []
    for proposal in proposals:
        outcome = critic.review(proposal)
        board.append(
            CriticBoardRow(
                attempt_id=proposal.attempt_id,
                family=proposal.family,
                variant=proposal.variant.name,
                accepted=outcome.accepted,
                failed_checks=outcome.failed_checks,
                detail=outcome.detail,
            )
        )
        if outcome.accepted:
            accepted.append(proposal)
    successor = critic
    for proposal in accepted:
        successor = successor.accept(proposal)
    return CriticReview(
        reviewed=len(proposals), accepted=tuple(accepted), board=tuple(board), critic=successor
    )


def _round_review(critic: Critic | None, proposed: Sequence[Proposal]) -> CriticReview | None:
    """One round's [G p.28] propose-stage filter (``None``: this campaign runs no critic).

    The loop's own call site for :func:`review_proposals`: the instance it passes is the successor
    the previous round produced (C6-R15's cross-round state), and the review it returns is that
    round's recorded evidence and the state the next round starts from.
    """
    if critic is None:
        return None
    return review_proposals(critic, proposed)


def reuse_block(execution: CampaignExecution) -> Mapping[str, object]:
    """The record's ``reuse`` block: what a reuse-enabled campaign reused, and from where (§15).

    Written **only** when the option was declared (the ``rounds`` block's precedent: a certified
    record's key set is unchanged), and it names every reuse row — the attempt, the specification's
    hash, the prior trial id the row records in ``reuses_evaluation_of`` and the prior attempt and
    campaign that ran the walk — so a reader can follow the reuse back to its evidence without a
    query. Zero reuse carries its reason (:data:`NO_PRIOR_EVALUATION_MATCHED`), never a bare 0.
    """
    rows: list[dict[str, object]] = []
    for candidate in execution.candidates:
        prior = candidate.reused_prior
        if prior is None:
            continue
        rows.append(
            {
                "attempt_id": candidate.attempt_id,
                "canonical_hash": candidate.canonical_hash,
                "trial_id": prior.trial_id,
                "prior_attempt_id": prior.attempt_id,
                "prior_campaign_id": prior.campaign_id,
            }
        )
    return {
        "declared": True,
        "evaluations_reused": len(rows),
        "reused": rows,
        "reason": None if rows else NO_PRIOR_EVALUATION_MATCHED,
    }


@dataclass(frozen=True, slots=True)
class CampaignOutcome:
    """One campaign's record, the pipeline execution behind it, and the critic after the campaign.

    ``record`` is the record's own mutable JSON mapping: the runner writes its ``budget``,
    ``world_root``, ``baseline``, ``held_families`` and ``frozen_families`` blocks into it, and a
    phase driver (``aiquant.phase1.campaign``) may add its own declared blocks (the campaign's grid
    and limits) to the same mapping before the record is hashed or written.

    ``critic`` is ``None`` when no critic was passed to :func:`run_campaign`; otherwise it is the
    advanced instance the filter produced (the caller's own object is never mutated - a critic
    advances through ``accept``, which returns its successor state).
    """

    record: dict[str, Any]
    execution: CampaignExecution
    critic: Critic | None = None


def run_campaign(
    *,
    settings: CampaignSettings,
    campaign_id: str,
    seed: int,
    expected_block: str,
    design: str,
    world: WorldTables,
    manifest: WorldManifest,
    world_root: Path,
    decisions: tuple[str, ...],
    return_days: tuple[str, ...],
    proposer: Proposer,
    budget: BudgetAuthority,
    seed_manifest: Any | None = None,
    declared_baseline: DeclaredBaseline | None = None,
    declared_baseline_note: str = "",
    cache: FeatureCache | None = None,
    critic_version: str | None = None,
    critic: Critic | None = None,
    critic_evidence: CriticEvidence | None = None,
    workers: int = 1,
    panel: object | None = None,
    rounds: int = 1,
    reuse_prior_evaluations: bool = False,
    prior_evaluations: PriorEvaluations | None = None,
    timer: Callable[[], float] | None = None,
    progress: Callable[[str], None] | None = None,
    round_recorder: Callable[[CampaignExecution], None] | None = None,
    shared_panel: SharedPanel | None = None,
) -> CampaignOutcome:
    """Run one campaign end to end and return its record.

    Args:
        settings: the frozen settings (spec, code commit, limits, portfolio).
        campaign_id: the campaign's identity (``[G p.26]`` "a campaign_id above the search").
        seed: the campaign's declared seed (from the frozen manifest's block).
        expected_block: the block the campaign declares its seed belongs to: ``calibration`` or
            ``certification`` (proved against the frozen 0C manifest when one is passed) or
            ``phase1`` — Phase 1's own declared block, legal exactly when no manifest is passed
            (E-P2-2: the 0C manifest holds no Phase-1 seeds, so ``phase1`` is never a claim a
            manifest could verify). The block is recorded in ``seed_block`` with its provenance.
        design: the design id the campaign certifies (PD38's principal designs).
        world: the loaded world (its region is the caller's declared context).
        manifest: the world's manifest ([G p.25]: generator parameters and seed per campaign).
        world_root: where the world's M2 tables are written (recorded for the receipt).
        decisions: the decision days of the campaign.
        return_days: the return days, aligned with ``decisions``.
        proposer: the (swappable) proposer.
        budget: the budget authority (C1's ledger for a recorded campaign).
        seed_manifest: the frozen manifest: when given, the seed is proved to belong to its block.
        declared_baseline: the **declared** venue baseline a real campaign takes (D148/C6-R8: the
            frozen artefact, never a re-derivation). When given it **takes precedence** over the
            in-world equal-weight construction, its label becomes the record's baseline note and its
            ``identity`` is written into the record's ``baseline.declared`` block. A declared
            series that does not carry exactly one value per return day refuses
            (``BASELINE_MISSING``: nothing is trimmed or filled). ``None`` is the fixture-scale
            path, where C6-R8's in-world series is the ratified construction.
        declared_baseline_note: a free-text note for a declared baseline artefact (recorded beside
            the note the series carries).
        cache: an optional feature cache (the evaluator's own, region-gated).
        critic_version: the critic that reviewed the campaign, when one did (Phase 1's LLM critic
            records its own version, PD54); the 0C scripted critic's version is the default. A
            passed ``critic`` names itself: ``critic.version`` is what the record carries. A
            version passed this way is a *declaration*, and the record says so by carrying
            :data:`aiquant.campaigns.record.CRITIC_VERSION_REASON_NO_EVIDENCE`.
        critic: the [G p.28] propose-stage filter, when one runs (reading C6-R15): every proposal is
            reviewed before the pipeline sees anything, a refused proposal is dropped and never
            evaluated, and the review is recorded. ``None`` runs no filter (the pipeline then sees
            the proposer's proposals unchanged), and a passed instance is advanced through its own
            ``accept`` - the campaign's selection history accumulates in the successor state, which
            :class:`CampaignOutcome` carries.
        critic_evidence: the critic's own recorded verdicts for this campaign (PD54). When given,
            the recorded ``critic_version`` is derived from it (and a ``critic_version`` that
            disagrees is refused), so the field names a critic whose evidence exists in the same
            artefact rather than a string assembled separately from the review it claims.
        rounds: how many **rounds** the campaign may propose (``specs/p2_design.md`` §14; E-P2-9).
            One round is one proposer call: the same request every round (no mid-campaign feedback,
            [G p.28]), the critic reviewing all of the round's proposals against the round-start
            state and advancing at the round's close (C6-R15), the accepted proposals entering the
            frozen pipeline once per round. The loop stops at the campaign's fixed budget ([G p.28]:
            it never authorizes a round it cannot pay for), at a family whose fixed variants all
            failed the screens, at two consecutive rounds with zero accepted-and-evaluable proposals
            (the ratified K = 2 default), or by raising on an infrastructure/data defect; the round
            it stopped at and the rule that stopped it are recorded in ``record["rounds"]``. The
            default is ``1``: the one-round path is the certified code path, byte for byte.
        reuse_prior_evaluations: whether the campaign may **reuse a prior registry evaluation**
            instead of buying the same evidence again (§15; [G p.26] "Exact duplicates can reuse a
            cached evaluation", [G p.28] "Reopening the family is a new campaign with inherited
            selection history"). When it is on, a compiled specification whose canonical hash a
            prior **evaluated** attempt already holds — under this campaign's own inputs, which the
            resolver proves — is recorded as a ``duplicate`` reusing that evaluation: no walk, no
            authorization, no budget, no survivor, exactly like a within-campaign duplicate (whose
            behaviour and counts this option leaves untouched). The record gains its ``reuse`` block
            **only when the option is declared** (the ``rounds`` precedent: a certified record's key
            set is unchanged), and the option is a declaration: it never turns itself on.
        prior_evaluations: the memory the option consults (the parent's resolver, e.g.
            ``aiquant.phase1.campaign.RegistryPriorEvaluations`` over C1's registry). It is passed
            exactly when the option is declared — a declared option with no memory refuses
            (``REUSE_PRIOR_EVALUATIONS_MISSING``) rather than silently evaluating everything, and a
            memory without the declaration refuses too (the option is never used implicitly).
        timer: the **declared clock** the evaluation timer reads (§16.4; [G p.32] "Measure
            evaluation seconds"): passed to every round's request, read in the parent around each
            evaluation batch, so the walks are timed and the workers stay pure. ``None`` (the
            certified callers) measures nothing: the campaign reports ``evaluation_seconds = None``,
            never a zero.
        progress: the sink for **one progress line per evaluation batch** (§19.4): the stage, the
            batch size, the mode and workers actually used and the batch's measured seconds, written
            through the caller's own log sink. It is operator evidence only — never a record field
            and never a decision input — so ``None`` (the certified callers) leaves every byte of
            every record where it was.
        round_recorder: an optional sink for each **completed round's** execution
            (:class:`~aiquant.campaigns.pipeline.CampaignExecution`), called once per round the
            moment that round closes and **before the next round's proposer call**. It exists so a
            driver's per-round accounting (the phase-1 entry's registry writes, §22) is committed
            while the campaign is still running: a later round's refusal must not discard a
            completed round's attempts ([G p.26]: "every attempt remains in the log"). ``None``
            (every certified caller) changes nothing; the callback is opaque to the runner — it
            writes no record field and no count, and its position between rounds is its only
            contract.
        shared_panel: the panel published **once** for this campaign
            (``search.eval.panel_sharing.SharedPanel``; ``specs/shared_eval_design.md``). When it
            is given and ``workers`` exceeds one, every round's pipeline hands it the chunk plan and
            each evaluation's compiled expressions are evaluated over contiguous day chunks in
            spawned workers attached to the one shared panel; no Python-object panel or world heap
            is inherited, so memory does not scale with the worker count. ``None`` (every caller
            that predates the shared panel) keeps the certified path. The caller owns the object
            and closes it; the runner never publishes a panel on its own.

    Raises:
        CampaignError: any boundary refusal of ``specs/c6_design.md`` §6,
            ``CAMPAIGN_ROUNDS_INVALID`` for a round count below one, or
            ``REUSE_PRIOR_EVALUATIONS_MISSING`` for the reuse declaration/memory mismatch.
    """
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        raise CampaignError(
            f"rounds={rounds!r}: a campaign proposes at least once (round 1 is the certified path, "
            "specs/p2_design.md section 14), so the declared round count is a positive integer",
            CampaignRefusal.CAMPAIGN_ROUNDS_INVALID,
        )
    if reuse_prior_evaluations and prior_evaluations is None:
        raise CampaignError(
            "reuse_prior_evaluations is declared but no prior-evaluation memory was passed "
            "(prior_evaluations=...): the option is opt-in and explicit, so a declared reuse that "
            "has nothing to resolve against refuses rather than silently evaluating everything "
            "(specs/p2_design.md section 15; [G p.26])",
            CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING,
        )
    if prior_evaluations is not None and not reuse_prior_evaluations:
        raise CampaignError(
            "a prior-evaluation memory was passed but reuse_prior_evaluations is not declared: the "
            "option is never used implicitly, so the declaration and the memory are passed "
            "together (specs/p2_design.md section 15)",
            CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING,
        )
    settings.require_frozen()
    require_locked_partition(settings.spec)
    require_fitted_generator(settings.spec)
    if seed_manifest is not None:
        # the manifest proves the block: a phase1 claim is not one of its blocks and refuses
        unused_seed_probe(seed_manifest, seed, expects=expected_block)
    elif expected_block not in DECLARED_SEED_BLOCKS:
        raise CampaignError(
            f"the block {expected_block!r} is neither calibration nor certification nor "
            f"{PHASE1} (PD39: the two 0C blocks are proved against their frozen manifest; "
            f"{PHASE1} is Phase 1's own declared block and carries no manifest - E-P2-2)",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    row: WorldIndexRow = require_campaign_design(design, manifest)
    request = ProposerRequest(
        campaign_id=campaign_id,
        world_id=manifest.world_id,
        seed=seed,
        max_hypotheses=settings.max_hypotheses,
        max_variants_per_hypothesis=settings.max_variants_per_hypothesis,
        feedback=FeedbackPayload(
            frequency="once per campaign, after the campaign budget is exhausted",
            content=(
                "discovery-only summaries: missingness, exposure, costs, the fixed scorecard, "
                "rejection reasons",
            ),
            validation_feedback_to_proposer=str(
                settings.spec.value("search.validation_feedback_to_proposer")
            ),
        ),
    )
    provenance: ProposerProvenance | None = (
        proposer if isinstance(proposer, ProposerProvenance) else None
    )
    if provenance is not None:
        provenance.start_campaign(campaign_id)
    # the declared venue baseline is resolved once, before the first round: a series that does not
    # align refuses here, before any call is made (the same refusal, one spend earlier)
    baseline_returns, baseline_note = venue_series(
        world, decisions=decisions, return_days=return_days, declared=declared_baseline
    )
    if declared_baseline_note:
        baseline_note = f"{baseline_note}; {declared_baseline_note}"
    # ---- the loop (E-P2-9; one round is the certified code path) ------------------------------
    # propose (the same request every round) -> review all of the round's proposals against the
    # round-start state -> execute the accepted ones -> the critic advances at the round boundary.
    executed: list[CampaignRound] = []
    stop_reason = ROUNDS_EXHAUSTED
    reviewer = critic
    emitted = 0
    admitted_so_far = 0
    for index in range(1, rounds + 1):
        if executed and budget_reached(
            executed,
            max_hypotheses=settings.max_hypotheses,
            unique_evaluations_max=settings.unique_evaluations_max,
        ):
            # [G p.28]: "The scheduler refuses further evaluations when the budget is exhausted" -
            # the driver never authorizes a round the campaign can no longer pay for (neither its
            # admissions nor its evaluations)
            stop_reason = FIXED_BUDGET_REACHED
            break
        proposed = round_numbering(
            proposer.propose(request), campaign_id=campaign_id, emitted_before=emitted
        )
        emitted += len(proposed)
        # the declared hypothesis ceiling is hard (§16.1): the round admits only the first
        # `remaining` proposals in the model's declared order and refuses the tail, recorded below
        admitted, refused_by_ceiling = admit_to_the_ceiling(
            proposed, already_admitted=admitted_so_far, max_hypotheses=settings.max_hypotheses
        )
        admitted_so_far += len(admitted)
        review = _round_review(reviewer, admitted)
        accepted = admitted if review is None else review.accepted
        stopped = stopped_families([round_.execution for round_ in executed])
        entering = tuple(proposal for proposal in accepted if proposal.family not in stopped)
        execution = execute_campaign(
            CampaignRequest(
                campaign_id=campaign_id,
                code_commit=settings.code_commit,
                seed=seed,
                proposals=entering,
                world=world,
                decision_days=decisions,
                return_days=return_days,
                baseline_returns=baseline_returns,
                context=world.context,
                limits=settings.limits,
                portfolio=settings.portfolio,
                parameters=settings.parameters,
                bootstrap_seed=seed,
                bootstrap_repetitions=settings.bootstrap_repetitions,
                block_length_days=settings.block_length_days,
                unique_evaluations_max=settings.unique_evaluations_max,
                neighborhood_max_slots=settings.neighborhood_max_slots,
                neighborhood_max_evaluations=settings.neighborhood_max_evaluations,
                shortlist_cap=settings.shortlist_cap,
                baseline_note=baseline_note,
                cache=cache,
                workers=workers,
                panel=panel,
                prior_evaluations=prior_evaluations,
                timer=timer,
                progress=progress,
            ),
            budget=budget,
            shared_panel=shared_panel,
        )
        # [G p.26]'s identity/specification rows exist for every proposal the ceiling **admitted**,
        # including the ones the critic or the family stop refused before the pipeline: the
        # proposal object (family, card, DSL source) exists nowhere else after this loop. The
        # execution is replaced in memory only; no record field or count reads the tuple, and the
        # default `()` keeps a caller that does not record byte-identical.
        execution = replace(execution, proposals=admitted)
        executed.append(
            CampaignRound(
                index=index,
                proposed=proposed,
                entering=entering,
                critic=review,
                stopped_families=len(accepted) - len(entering),
                execution=execution,
                refused_by_ceiling=refused_by_ceiling,
            )
        )
        # the round is complete: hand it to the caller now, before the next round can refuse, so a
        # later refusal cannot discard this round's accounting (the phase-1 entry's registry rows
        # and arrays; §22 of specs/p2_design.md, [G p.26] "every attempt remains in the log")
        if round_recorder is not None:
            round_recorder(execution)
        # C6-R15: the instance threaded into the next round is exactly the successor this round's
        # review produced (nothing is cloned silently), so the campaign's selection history
        # accumulates across rounds
        reviewer = None if review is None else review.critic
        reason = stop_after(executed)
        if reason is not None:
            stop_reason = reason
            break
    aggregate = campaign_execution(executed, campaign_id=campaign_id)
    # the proposals the campaign actually worked on (the accepted ones the family stop did not
    # refuse - what the pipeline saw, one round at a time): the record's family structure
    proposals = tuple(proposal for round_ in executed for proposal in round_.entering)
    reviewed_by, critic_reason = _recorded_critic(campaign_id, critic_version, critic_evidence)
    record = campaign_record(
        campaign_id=campaign_id,
        world=manifest,
        row=row,
        design=design,
        seed=seed,
        proposals=proposals,
        counts=aggregate.counts,
        spec_path=settings.spec_path,
        spec_status_required=FROZEN_STATUS,
        spec_sha256=settings.spec.sha256,
        code_commit=settings.code_commit,
        proposer_policy_version=proposer.policy_version,
        proposer_seed=proposer.proposer_seed,
        proposer_seed_reason=proposer.proposer_seed_reason,
        critic_version=(
            # the object that reviewed names itself; otherwise the recorded evidence (or the
            # declared string) does
            critic.version if critic is not None else reviewed_by
        ),
        critic_version_reason=critic_reason,
        critic=None if critic is None else campaign_critic_block(executed),
        feedback=declared_feedback(settings.spec),
        runtime_cost=None,
        scale=settings.scale,
        prompt_hash=None if provenance is None else provenance.prompt_hash,
        prompt_hash_reason=(
            PROMPT_HASH_REASON_NO_LLM if provenance is None else provenance.prompt_hash_reason
        ),
    )
    accounting = hypothesis_accounting(executed, max_hypotheses=settings.max_hypotheses)
    if not accounting.reconciles:  # pragma: no cover - the driver's own arithmetic
        raise CampaignError(
            "the campaign's hypothesis accounting does not reconcile: drawn "
            f"{accounting.drawn} != admitted {accounting.admitted} + refused "
            f"{accounting.refused_by_ceiling} (specs/p2_design.md section 16.1)",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    record["budget"] = {
        # the proposals that entered the pipeline — the documented meaning of this key
        # (specs/lpr_design.md; specs/p2_rounds_design.md section 6.4). The ceiling's own number is
        # the admitted count (§16.1), written below exactly when a refusal fired: a record in which
        # nothing was refused is exactly a record in which drawn == admitted, and the certified
        # fixture record's key set stays byte-identical.
        "hypothesis_proposals": aggregate.counts.proposals,
        "hypothesis_proposals_max": settings.max_hypotheses,
        "unique_evaluations_used": aggregate.counts.unique_evaluations_used,
        "unique_evaluations_max": settings.unique_evaluations_max,
        "scheduler_ceiling_respected": (
            aggregate.counts.unique_evaluations_used <= settings.unique_evaluations_max
        ),
    }
    if accounting.refused_by_ceiling:
        record["budget"].update(accounting.to_mapping())
    # the loop's own evidence (§14): the rounds it ran, the rule that ended it, and one row per
    # round. Written when the campaign **declares** a multi-round shape - the loop's evidence exists
    # exactly when the loop is a loop; a `rounds=1` campaign's record is the certified one, byte for
    # byte (§14's scope guarantee: "every certified caller ... is byte-identical"), and its round
    # count is the caller's declaration, which the phase-1 CLI prints beside the record.
    if rounds > 1:
        record["rounds"] = {
            "count": len(executed),
            "stop_reason": stop_reason,
            # the campaign's own hypothesis accounting (§16.3): the rounds' draws, admissions and
            # ceiling refusals, reconciling exactly (drawn = admitted + refused_by_ceiling)
            "drawn": accounting.drawn,
            "admitted": accounting.admitted,
            "refused_by_ceiling": accounting.refused_by_ceiling,
            "per_round": [round_.to_mapping() for round_ in executed],
        }
    # the reuse declaration's own evidence (§15): what the campaign reused and where the reused
    # evidence lives. Written exactly when the option is declared — the certified record's key set
    # (rounds == 1, no reuse) is untouched, byte for byte.
    if reuse_prior_evaluations:
        record["reuse"] = dict(reuse_block(aggregate))
    record["world_root"] = str(world_root)
    # the seed's block and its provenance: a declared label, or the frozen manifest that proved it.
    # A Phase-1 campaign declares `phase1` and carries no manifest identity, because none exists
    # for that block (E-P2-2; PD39: the manifest is the 0C blocks' identity, not a Phase-1 claim).
    record["seed_block"] = {
        "block": expected_block,
        "seed": seed,
        "provenance": "manifest_verified" if seed_manifest is not None else "declared",
        "manifest_id": None if seed_manifest is None else str(seed_manifest.manifest_id),
        "manifest_frozen_at": None if seed_manifest is None else str(seed_manifest.frozen_at),
        "manifest_null_reason": None if seed_manifest is not None else SEED_MANIFEST_NULL_REASON,
    }
    record["baseline"] = {
        "note": baseline_note,
        "declared": None if declared_baseline is None else declared_baseline.record_block(),
        "declared_reason": (
            "no_declared_series_was_passed: the in-world construction was used (C6-R8)"
            if declared_baseline is None
            else None
        ),
        "decision_scenario": str(settings.spec.value("costs.decision_scenario")),
        "scenarios_reported": list(settings.spec.value("costs.all_scenarios_reported")),
    }
    record["held_families"] = list(aggregate.held_families)
    record["frozen_families"] = list(aggregate.frozen_families)
    return CampaignOutcome(record=record, execution=aggregate, critic=reviewer)
