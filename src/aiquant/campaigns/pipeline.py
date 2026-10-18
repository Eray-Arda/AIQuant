"""The campaign pipeline: admission → dedup → compile → evaluate → screen → freeze → primary test.

Design: ``specs/c6_design.md`` sections 5 and 6. Authority: ``docs/search_protocol.md`` §(e)'s
frozen decision-function stage table, [G p.22, 24, 25] (one code path) and PD49 (the promotion
event).

**The one-code-path contract.** This module implements stages 0-7 and takes the proposals as an
argument; it imports **no proposer and no critic** (the AST test in
``tests/unit/campaigns/test_c6_runner.py`` asserts the import set). Phase 1 runs the identical
function with the LLM proposer behind the same protocol - the proposer is the only swappable
component [G p.28].

Every draw takes an explicit seed (the bootstrap plan's), a duplicate reuses its cached evaluation
and consumes no new unique evaluation ([G p.26]), a candidate that failed before a return vector
carries none while still counting as an attempt ([G p.26]), and C1's budget authority refuses beyond
the ceiling ([G p.28]).

**Prior-evaluation reuse** (§15, ``specs/p2_design.md``): when the caller hands the request a
:class:`PriorEvaluations` memory, a compiled specification the **registry** already holds an
evaluation of — at this campaign's own inputs — is recorded as a ``duplicate`` reusing that
evaluation, exactly like a within-campaign duplicate: no walk, no budget, ``proposed -> duplicate``,
no survivor. The parent resolves the hash before any authorization or dispatch; the workers still
never touch a registry or a ledger.

**PD52's slot cap is an admission rule** (§24, ``specs/p2_design.md``). [G p.29] chooses
neighborhoods before evaluating them, so a compiled variant's declared windows and parameters are
checked against ``neighborhood_max_slots`` before the candidate is authorized. An over-cap
declaration refuses **that candidate** — ``admission:neighborhood_size_exceeded``, ``proposed ->
invalid`` with its canonical hash, no ``running`` transition and no evaluation authorization — and
the campaign carries on with the remaining candidates. The survivor loop keeps the same check as a
defence-in-depth backstop; it should never fire for an admitted candidate.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any, Final, Protocol, TypeAlias

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import Proposal
from aiquant.campaigns.parallel import map_declared, worker_cap
from aiquant.campaigns.record import StageCounts
from aiquant.campaigns.screen import (
    CostOutcome,
    DeclaredSlot,
    FeasibilityOutcome,
    NeighborhoodOutcome,
    cost_screen,
    dsl_refusal_code,
    dsl_refusal_detail,
    feasibility_screen,
    neighborhood_screen,
    neighborhood_slots,
    refused_neighborhood,
)
from aiquant.crypto.ledger.costs import CostModel
from aiquant.holdout.seal import AccessContext
from aiquant.search.dsl import CompiledProgram, DslError, DslLimits, compile_source
from aiquant.search.eval import (
    EvaluationOutcome,
    EvaluationRequest,
    FeatureCache,
    FrozenPortfolioSpec,
    evaluate_trial,
    evaluation_cost_model,
)
from aiquant.search.eval.errors import EvaluationError
from aiquant.search.eval.features import PANEL_FIELDS, PanelBuild
from aiquant.search.eval.panel_sharing import SharedPanel
from aiquant.search.eval.world import WorldTables
from aiquant.search.stats.bootstrap import SeededPlan
from aiquant.search.stats.primary import PrimaryTestReport, primary_test
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "DECISION_REJECTED",
    "DECLARATION_CONFLICT",
    "NEIGHBORHOOD_SIZE_EXCEEDED",
    "SHORTLIST_CAP_HELD",
    "BudgetAuthority",
    "CampaignExecution",
    "CampaignRequest",
    "CandidateOutcome",
    "NeighborhoodTrial",
    "PriorEvaluation",
    "PriorEvaluations",
    "execute_campaign",
]

#: The reason the shortlist cap records for a family it held ([G p.28]; the protocol's own label).
SHORTLIST_CAP_HELD: Final = "shortlist_cap_held"

#: The Holm step's own decision text for a rejected hypothesis (C4's ``holm_correction``).
DECISION_REJECTED: Final = "rejected"

#: The fields the C3 evaluator can read (the decision panel's own vocabulary, one source of truth:
#: ``features.PANEL_FIELDS``). It is the physical columns the panel builds (close, eligible,
#: quote_volume, funding_rate, ret_1d) **plus the windowed fields it evaluates from them**
#: (past_funding_sum, volatility) — a windowed field is a field id of the compiled dependency graph,
#: so omitting it would keep the funding family refused at the pre-evaluation screen. A compiled
#: program declaring any other field is rejected at the feasibility screen with
#: ``reliance_on_an_unavailable_input`` before it is evaluated ([G p.29]; the reading is recorded in
#: ``specs/c6_design.md`` §6 and ``specs/funding_panel_design.md`` §2.4).
READABLE_FIELDS: Final = frozenset(PANEL_FIELDS)


class BudgetAuthority(Protocol):
    """The evaluation budget the scheduler consults ([G p.28]).

    C1's ledger (through :class:`aiquant.campaigns.budget.RegistryBudget`) and the pure counter
    (:class:`aiquant.campaigns.budget.InMemoryBudget`) both satisfy it: ``authorize`` either
    returns, or raises ``CampaignError(BUDGET_CEILING_REACHED)``.
    """

    def authorize(self, canonical_hash: str, *, code_commit: str) -> None:
        """Authorize one evaluation, or refuse by raising (a duplicate adds nothing)."""
        ...


@dataclass(frozen=True, slots=True)
class PriorEvaluation:
    """One prior registry evaluation a re-drawn specification may reuse ([G p.26]).

    ``trial_id`` is the prior attempt's own trial id — the cell a reuse row records in
    ``reuses_evaluation_of`` — and ``attempt_id``/``campaign_id`` name the row that ran the walk, so
    the campaign record can publish *where* the reused evidence lives.
    """

    trial_id: str
    attempt_id: str
    campaign_id: str


class PriorEvaluations(Protocol):
    """The memory of prior evaluations the **parent** consults before dispatch ([G p.26]).

    [G p.26]: "Exact duplicates can reuse a cached evaluation, but every attempt remains in the
    log." The resolver answers one question per compiled specification: has this exact
    specification already been evaluated, under **this campaign's own inputs**, by a recorded
    attempt? It is the caller's object (the registry-backed one lives in
    ``aiquant.phase1.campaign``), so the pipeline imports no registry and a worker never sees one:
    every resolution happens in the parent, before a batch is dispatched.

    A resolver returns a prior evaluation **only** when the prior attempt's recorded inputs are
    identical to the current campaign's; anything it cannot prove is a ``None`` (a fresh walk,
    never a guess).
    """

    def resolve(self, canonical_hash: str) -> PriorEvaluation | None:
        """The prior evaluation of this specification at these inputs, or ``None``."""
        ...


@dataclass(frozen=True, slots=True)
class CampaignRequest:
    """Everything one campaign is a pure function of.

    The proposer is **not** here: the caller (``runner.run_campaign``) proposes, which is what makes
    the proposer the only swappable component of the pipeline.
    """

    campaign_id: str
    code_commit: str
    seed: int
    proposals: tuple[Proposal, ...]
    world: WorldTables
    decision_days: tuple[str, ...]
    return_days: tuple[str, ...]
    baseline_returns: tuple[Fraction, ...]
    context: AccessContext
    limits: DslLimits
    portfolio: FrozenPortfolioSpec
    parameters: C4Parameters
    bootstrap_seed: int
    bootstrap_repetitions: int
    block_length_days: int
    unique_evaluations_max: int
    neighborhood_max_slots: int
    neighborhood_max_evaluations: int
    shortlist_cap: int
    baseline_note: str = ""
    cache: FeatureCache | None = None
    #: The requested evaluation workers ([G p.32]: capped by ``parallel.MAX_WORKERS``). The
    #: pipeline reports the workers it actually used and why, never the requested count alone.
    workers: int = 1
    #: The campaign's prebuilt decision panel (a candidate-independent derived primitive, §13.16):
    #: built once by the caller for this world and handed to every evaluation, in the parent and
    #: through the fork. ``None`` builds it inside each evaluation, as the certified path did.
    panel: Any | None = None
    #: The memory of prior evaluations this campaign may reuse ([G p.26]; ``specs/p2_design.md``
    #: §15): when it is given, a compiled specification whose hash it resolves to a prior
    #: evaluation at **this campaign's own inputs** is recorded as a ``duplicate`` reusing that
    #: evaluation, consumes no evaluation budget and is never walked. ``None`` is the certified
    #: path: every specification is evaluated as it always was.
    prior_evaluations: PriorEvaluations | None = None
    #: The **declared clock** the evaluation timer reads (§16.4; [G p.32] "Measure evaluation
    #: seconds"): each batch of walks is timed in the parent, so a forked worker never touches a
    #: clock and the walk's own determinism is untouched. ``None`` (the certified paths) measures
    #: nothing: the campaign's ``evaluation_seconds`` is then ``None``, never a zero.
    timer: Callable[[], float] | None = None
    #: A sink for **one progress line per evaluation batch** (§19.4): the stage, the batch size,
    #: the mode and worker count actually used, and the batch's measured wall seconds. It is
    #: evidence for an operator watching a long campaign — never a record field, never a result,
    #: never a decision input — so a caller that passes ``None`` (every certified path) runs
    #: byte-identically and a caller that passes its log sink sees each batch as it finishes.
    progress: Callable[[str], None] | None = None


@dataclass(frozen=True, slots=True)
class CandidateOutcome:
    """One candidate's whole path through the campaign (the raw material of the counts)."""

    attempt_id: str
    canonical_hash: str | None
    compiled: bool
    refused_code: str | None
    evaluation: EvaluationOutcome | None
    net_mean_1x: Fraction | None
    net_mean_2x: Fraction | None
    net_mean_3x: Fraction | None
    feasibility: FeasibilityOutcome | None
    cost: CostOutcome | None
    neighborhood: NeighborhoodOutcome | None
    adjusted_p: Fraction | None
    frozen_for_validation: bool
    duplicate_of: str | None = None
    family: str = ""
    #: The raised evaluation's own message when the candidate did not complete (its instrument and
    #: day for a missing observation): the exit evidence an operator needs without a traceback.
    refused_detail: str | None = None
    #: A **compile** refusal's own DSL code (`screen.dsl_refusal_code`: a ``DslRefusalError``'s
    #: frozen ``RefusalCode``, or the exception's own class name when the compiler raised another
    #: ``DslError``). It sits beside ``refused_code`` — which stays the exception class the exit map
    #: publishes — so the record's per-refusal evidence names the grammar's own code without moving
    #: an exit key (`specs/p2_design.md` §18.1).
    refused_dsl_code: str | None = None
    #: The **prior registry evaluation** this candidate reused, when it did (§15): set only for a
    #: cross-campaign reuse (a specification a prior campaign's attempt already evaluated at these
    #: inputs). It is ``None`` for an in-campaign duplicate — whose target is the campaign's own
    #: first attempt of the same hash — and for every candidate that ran. The contract is
    #: ``duplicate_of is not None`` for both kinds, so the exits, the survivors filter and the
    #: counts treat them identically.
    reused_prior: PriorEvaluation | None = None

    def with_values(self, **changes: Any) -> CandidateOutcome:
        """A copy of this outcome with the named fields replaced (the dataclass is frozen)."""
        values: dict[str, Any] = {
            "attempt_id": self.attempt_id,
            "canonical_hash": self.canonical_hash,
            "compiled": self.compiled,
            "refused_code": self.refused_code,
            "evaluation": self.evaluation,
            "net_mean_1x": self.net_mean_1x,
            "net_mean_2x": self.net_mean_2x,
            "net_mean_3x": self.net_mean_3x,
            "feasibility": self.feasibility,
            "cost": self.cost,
            "neighborhood": self.neighborhood,
            "adjusted_p": self.adjusted_p,
            "frozen_for_validation": self.frozen_for_validation,
            "duplicate_of": self.duplicate_of,
            "family": self.family,
            "refused_detail": self.refused_detail,
            "refused_dsl_code": self.refused_dsl_code,
            "reused_prior": self.reused_prior,
        }
        values.update(changes)
        return CandidateOutcome(**values)


@dataclass(frozen=True, slots=True)
class NeighborhoodTrial:
    """One PD52 neighborhood slot the campaign actually **ran** (its specification and outcome).

    The neighborhood's variants are distinct executable specifications: they are authorized against
    the budget and evaluated like any other candidate, so [G p.26] gives every one of them a
    ``trial_id`` and a canonical hash, and a failed one counts as attempted search with no return
    vector. The pipeline evaluated them, so it publishes them here — the caller's registry recording
    is what turns them into attempt rows and result arrays (and what makes the registry's
    unique-evaluation count the runner's own, instead of the proposals' alone).
    """

    owner_attempt_id: str
    owner_canonical_hash: str
    owner_family: str
    slot_index: int
    source: str
    canonical_hash: str
    evaluation: EvaluationOutcome | None
    refused_code: str | None

    @property
    def attempt_id(self) -> str:
        """The variant's own attempt id: the owning candidate's, plus its declared slot index."""
        return f"{self.owner_attempt_id}-N{self.slot_index:02d}"


@dataclass(frozen=True, slots=True)
class CampaignExecution:
    """One campaign's result: its candidates, its counts and its primary-test report."""

    campaign_id: str
    candidates: tuple[CandidateOutcome, ...]
    counts: StageCounts
    primary: PrimaryTestReport | None
    frozen_candidates: tuple[str, ...]
    frozen_families: tuple[str, ...]
    held_families: tuple[str, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)
    neighborhood_trials: tuple[NeighborhoodTrial, ...] = field(default_factory=tuple)
    #: The evaluations workers actually used (the largest batch that ran), and why the serial path
    #: was kept when it was (``None`` means a pool ran). One shape with the C6 phases.
    workers: int = 1
    workers_reason: str | None = "worker_cap_is_one"
    #: Which parallel path ran when ``workers_reason`` is ``None``: ``fork_pool`` (the C6 pool, one
    #: call per candidate) or ``shared_panel_day_chunks`` (the campaign's shared-panel path: one
    #: evaluation's day chunks across the workers, items serial in the parent). The default keeps
    #: every caller that predates the shared panel byte-identical.
    workers_strategy: str = "fork_pool"
    #: The canonical hashes an evaluation actually ran for, in declared order — the ledger's own
    #: attempted set (completed, failed and neighborhood evaluations alike, [G p.26]/C6-R3). A
    #: driver that runs this pipeline once per **round** (``specs/p2_design.md`` §14) takes the
    #: campaign's distinct count over this field, because a per-round split can evaluate one
    #: specification in two rounds (the budget authority charges the duplicate nothing, and PD36's
    #: registry comparison counts distinct hashes too).
    evaluated_hashes: tuple[str, ...] = field(default_factory=tuple)
    #: The attempt ids of the proposals the **declared hypothesis ceiling** refused before the
    #: pipeline (§16.1; [G p.28]'s hard total ceiling): the round's own refusal, recorded here so
    #: the campaign's exits (``phase1.campaign.pipeline_exits``) classify it exactly once. Empty on
    #: every certified path (a draw below the ceiling refuses nothing).
    ceiling_refused: tuple[str, ...] = field(default_factory=tuple)
    #: The measured wall seconds the evaluation batches took, or ``None`` when no timer was
    #: declared (§16.4; [G p.32] "Measure evaluation seconds"): read in the parent around each
    #: batch, so the value is a measurement and the workers stay pure.
    evaluation_seconds: float | None = None
    #: The primary test's report **and the candidates it tested**, one entry per pipeline call that
    #: reached the test, in round order. ``primary`` remains the single-round aggregate view (the
    #: C6 phases' shape); a multi-round campaign's aggregate carries every round's pair here, so
    #: the evidence writer joins each report to its own round's candidates even when one canonical
    #: hash is tested in two rounds (two attempt ids, two rows) -- the model P1-REAL-0009 ran in
    #: (``specs/p2_design.md`` §21).
    primary_reports: tuple[tuple[PrimaryTestReport, tuple[CandidateOutcome, ...]], ...] = ()
    #: The per-round executions that compose this aggregate, in round order (``specs/p2_design.md``
    #: §14/§22). Empty on a single pipeline call -- a round's own execution is the unit, and a
    #: one-round aggregate stays that round's object field for field -- and filled by
    #: :func:`aiquant.campaigns.rounds.campaign_execution` only when more than one round ran. A
    #: driver that must write each round's accounting **as the round closes** (a later round's
    #: refusal can then no longer discard it, [G p.26] "every attempt remains in the log") receives
    #: the same objects through ``run_campaign``'s ``round_recorder``; this field is the aggregate's
    #: own record of them, so a caller can reconcile what the runner ran with what was recorded.
    round_executions: tuple[CampaignExecution, ...] = ()
    #: The proposals this execution's round **admitted** under the declared hypothesis ceiling
    #: (the runner attaches them before the round closes; ``execute_campaign`` alone knows only the
    #: proposals the pipeline saw). They are in-memory only: no record field, count or hash reads
    #: them, and the default keeps every certified caller byte-identical. A recorder uses them to
    #: write the [G p.26] identity/specification rows (the proposal's family, card and DSL source
    #: exist nowhere else once the proposer has returned).
    proposals: tuple[Proposal, ...] = ()

    @property
    def unique_evaluations_used(self) -> int:
        """The campaign's distinct evaluated specifications, neighborhood included (R4)."""
        return self.counts.unique_evaluations_used

    @property
    def workers_mode(self) -> str:
        """The mode actually used: serial, or the parallel strategy that ran."""
        if self.workers_reason is not None or self.workers <= 1:
            return "serial"
        return self.workers_strategy


#: The pre-evaluation refusal code of a declaration conflict (see :func:`_declaration_conflict`).
DECLARATION_CONFLICT: Final = "declared_parameters_conflict"

#: The admission-time refusal code of a candidate whose declared PD52 neighborhood exceeds the cap
#: (``neighborhood.variants_per_candidate_max``): the exits publish it as
#: ``admission:neighborhood_size_exceeded``, and the candidate claims no ``running`` transition.
NEIGHBORHOOD_SIZE_EXCEEDED: Final = "neighborhood_size_exceeded"


def _declaration_conflict(
    declared: Sequence[tuple[str, Fraction]],
    evaluated: Sequence[tuple[str, Fraction]],
) -> str | None:
    """The refusal detail when a candidate's declaration differs from its reused walk's.

    ``None`` means the two declared tables are identical, so the reuse is an exact duplicate's.

    **The reading (recorded for ratification; ``specs/c6_design.md`` C6-R17).** The pipeline's
    specification identity is the canonical hash, and CR4 fixes that hash over the canonical
    **text**, which carries a declared parameter's *symbol* and never its declared *value*. The
    declared value is therefore part of the specification ([G p.26]'s record group lists
    "canonical DSL, **parameters**, portfolio rule, …"; [G p.27]: "searching several caps creates
    several trials") without being part of the hash, and a candidate that reuses an evaluated
    specification must at least declare the same values: otherwise the evaluation it would be given
    back is not its own — it would carry another declaration's value, which is exactly what
    :func:`_evaluate` must never do.

    Two proposals with one canonical text and different declarations are therefore **not exact
    duplicates** ([G p.26]: "Exact duplicates can use a cached evaluation"): this function refuses
    the reuse visibly instead of serving a value the candidate did not declare. The wider question —
    whether the pipeline's dedup, budget and record identity should carry the declared values so
    that two caps really are two trials — is escalated, not decided here; this function is the one
    place a ratification flips (it is the whole reuse gate).

    Args:
        declared: the candidate's own declared parameter table (declared order, exact rationals).
        evaluated: the table the already-evaluated specification of the same hash ran under.

    Returns:
        The refusal detail naming both tables, or ``None`` when they are identical (the reuse is
        then an exact duplicate's, section 5 of ``specs/c6_design.md``).
    """
    if tuple(declared) == tuple(evaluated):
        return None
    return (
        f"the specification's canonical text was already evaluated under declared parameters "
        f"{list(evaluated)}, and this candidate declares {list(declared)}; the declared value is "
        "part of the specification ([G p.26, p.27]) and a candidate is never evaluated under "
        "another declaration's value"
    )


def _reuse_conflict(
    ledger: _Ledger, declared: Sequence[tuple[str, Fraction]], digest: str
) -> str | None:
    """Whether the recorded walk of ``digest`` may be reused under ``declared`` — every reuse site.

    The one gate every reuse passes through: the candidate's direct path, the candidate's deferred
    path and the PD52 neighborhood slot path (§16.2). It refuses in **two** cases, both visibly:

    * the walk ran under a **different** declared table (:func:`_declaration_conflict`'s reading);
    * the walk's declared table was **not recorded** at all, so the reuse cannot be proved to be the
      requester's own. Every walked digest registers its declaration (``_Ledger.declarations``:
      proposal walks in the 1x stage, slot walks as they run), so this case is unreachable in the
      current flow — it is refused rather than raised so a gap in the ledger can never become a
      crash or a silently served value (§16.2).

    Args:
        ledger: the campaign's running ledger (its ``declarations`` map is the record of truth).
        declared: the requester's own declared parameter table (declared order, exact rationals).
        digest: the canonical hash whose recorded walk would be reused.
    """
    evaluated = ledger.declarations.get(digest)
    if evaluated is None:
        return (
            f"the specification's canonical text ({digest}) was already walked but the walk's "
            "declared parameter table was not recorded, so the reuse cannot be proved to be this "
            "requester's own; it is refused rather than guessed (specs/p2_design.md section 16.2)"
        )
    return _declaration_conflict(declared, evaluated)


def _refused_redeclaration(proposal: Proposal, digest: str, detail: str) -> CandidateOutcome:
    """One candidate's declaration conflict as a **refused repeat** — no walk, no reused result.

    The refusal carries the candidate's canonical hash, a reason code and the detail naming both
    tables, and a failed ``FeasibilityOutcome`` so the record's per-proposal exit map names it
    (``pre_evaluation_refused:<code>``, ``phase1.campaign.pipeline_exits``). No evaluation ran, so
    the candidate carries no return vector, consumed no budget slot and is counted as a repeated
    specification (``duplicate_attempts``: the attempt repeated a specification the campaign had
    already evaluated) rather than as a new distinct specification — which keeps the pinned
    relations intact (``unique_evaluations_used >= distinct_specifications``, the evaluation
    identity ``attempted - failed == completed`` and the feasibility chain
    ``reaching - rejected = passed``).
    """
    return CandidateOutcome(
        attempt_id=proposal.attempt_id,
        canonical_hash=digest,
        compiled=True,
        refused_code=DECLARATION_CONFLICT,
        evaluation=None,
        net_mean_1x=None,
        net_mean_2x=None,
        net_mean_3x=None,
        feasibility=FeasibilityOutcome(
            candidate=digest,
            passed=False,
            code=DECLARATION_CONFLICT,
            detail=detail,
        ),
        cost=None,
        neighborhood=None,
        adjusted_p=None,
        frozen_for_validation=False,
        family=proposal.family,
    )


def _declared_neighborhood_slots(
    program: CompiledProgram,
    proposal: Proposal,
    *,
    limits: DslLimits,
) -> tuple[DeclaredSlot, ...]:
    """PD52's declared slots for one compiled candidate (one construction, two callers).

    The admission guard (``_admission_refusal``) and the survivor loop's defence-in-depth backstop
    both build the declared neighborhood here, from the compiled program's canonical text and the
    proposal's declared windows and parameters. One construction means an admitted candidate's
    admission count and its study's declared count can never disagree (PD57: identically
    constructed everywhere).
    """
    return neighborhood_slots(
        source=program.canonical_text,
        declared_windows_days=proposal.variant.declared_windows_days,
        declared_parameters=proposal.variant.declared_parameters,
        limits=limits,
    )


def _neighborhood_size_detail(proposal: Proposal, *, constructed: int, max_slots: int) -> str:
    """The admission refusal's deterministic detail: the declaration and the arithmetic.

    No timestamp, no run identity: the same declaration always renders the same text, so a
    campaign's bytes cannot move between two runs on identical inputs.
    """
    return (
        f"the variant declares windows {list(proposal.variant.declared_windows_days)} and "
        f"parameters {list(proposal.variant.declared_parameters)}, whose PD52 neighborhood "
        f"constructs {constructed} slots, above the cap {max_slots}"
    )


def _admission_refusal(
    request: CampaignRequest,
    program: CompiledProgram,
    proposal: Proposal,
) -> CandidateOutcome | None:
    """PD52's slot cap at admission: an over-cap declaration refuses that candidate alone.

    [G p.29] chooses neighborhoods **before** evaluating them, so the declared construction is a
    property of the proposal and is checked as soon as its variant compiles. A candidate whose
    declaration constructs more than ``neighborhood_max_slots`` slots is recorded as a
    **pre-evaluation refusal** — ``proposed -> invalid`` with its canonical hash, no ``running``
    transition and no evaluation authorization — and the campaign carries on with the remaining
    candidates. The refusal carries a failed ``FeasibilityOutcome`` so the record's exit map
    classifies it (``admission:neighborhood_size_exceeded``) and its evidence list publishes the
    exact declaration and count.

    Returns:
        The refusal outcome, or ``None`` when the candidate is admitted.
    """
    declared_slots = _declared_neighborhood_slots(program, proposal, limits=request.limits)
    if len(declared_slots) <= request.neighborhood_max_slots:
        return None
    digest = program.canonical_hash
    detail = _neighborhood_size_detail(
        proposal,
        constructed=len(declared_slots),
        max_slots=request.neighborhood_max_slots,
    )
    return CandidateOutcome(
        attempt_id=proposal.attempt_id,
        canonical_hash=digest,
        compiled=True,
        refused_code=NEIGHBORHOOD_SIZE_EXCEEDED,
        evaluation=None,
        net_mean_1x=None,
        net_mean_2x=None,
        net_mean_3x=None,
        feasibility=FeasibilityOutcome(
            candidate=digest,
            passed=False,
            code=NEIGHBORHOOD_SIZE_EXCEEDED,
            detail=detail,
        ),
        cost=None,
        neighborhood=None,
        adjusted_p=None,
        frozen_for_validation=False,
        family=proposal.family,
    )


def _check_alignment(request: CampaignRequest) -> None:
    """The primary test's inputs must be aligned (no silent truncation, no zero-fill)."""
    if len(request.baseline_returns) != len(request.return_days):
        raise CampaignError(
            f"the baseline series has {len(request.baseline_returns)} rows for "
            f"{len(request.return_days)} return days",
            CampaignRefusal.BASELINE_MISSING,
        )
    if len(request.decision_days) != len(request.return_days):
        raise CampaignError(
            f"{len(request.decision_days)} decisions but {len(request.return_days)} return days",
            CampaignRefusal.BASELINE_MISSING,
        )


def _history_days(world: WorldTables, decision_days: Sequence[str]) -> int:
    """The daily-bar history the world holds strictly before its first decision."""
    if not decision_days:
        return 0
    first = min(decision_days)
    return sum(1 for day_iso in world.day_dates.values() if day_iso < first)


def _evaluate(
    request: CampaignRequest,
    program: CompiledProgram,
    *,
    multiplier: int,
    cost_model: CostModel,
    declared_parameters: tuple[tuple[str, Fraction], ...] = (),
    shared_panel: SharedPanel | None = None,
    day_chunks: int = 1,
) -> EvaluationOutcome:
    """One evaluation through the C3 entry point (the only accepted compiled form).

    ``declared_parameters`` is the **proposal's own declaration** (``Variant.declared_parameters``):
    [G p.27]'s "The funding cap has to be declared before evaluation" makes the declared value an
    input of the walk, so the evaluation binds it (never the panel, never a default). The default
    ``()`` is the certified case — a unit that reads no symbol — and is what a caller that has no
    declaration to pass gets.

    ``shared_panel``/``day_chunks`` are the campaign's parallel plan
    (``specs/shared_eval_design.md``): when both are set and the chunk count exceeds one, the
    compiled expressions are evaluated over
    contiguous day chunks in spawned workers attached to the shared panel; everything else (the
    account walk, the summary, the packet, the IC) runs here, unchanged. ``None``/``1`` is the
    certified serial path.
    """
    return evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=request.portfolio,
            world=request.world,
            decision_days=request.decision_days,
            cost_model=cost_model,
            return_days=request.return_days,
            cost_multiplier=multiplier,
            cache=request.cache,
            materialize_packet_at="screened",
            panel=request.panel,
            declared_parameters=declared_parameters,
            shared_panel=None if shared_panel is None else shared_panel.ref,
            day_chunks=day_chunks,
        )
    )


@dataclass(slots=True)
class _Ledger:
    """The campaign's running counts (the pipeline's own bookkeeping, not the budget's)."""

    programs: dict[str, CompiledProgram]
    proposals: dict[str, Proposal]
    evaluated: dict[str, EvaluationOutcome]
    unique_hashes: list[str]
    proposal_distinct: list[str]
    #: The declared parameter table each evaluated hash was walked under (see
    #: :func:`_declaration_conflict`): the reuse decision reads it, so a duplicate can never be
    #: served another declaration's value.
    declarations: dict[str, tuple[tuple[str, Fraction], ...]]
    #: The prior evaluations this campaign has already resolved, by canonical hash (§15): a
    #: repeated specification answers from here, so one resolution and one target serve every
    #: occurrence of it in the campaign (and the resolver is consulted once per hash).
    reused: dict[str, PriorEvaluation] = field(default_factory=dict)
    duplicates: int = 0
    failed_proposals: int = 0
    failed_neighborhood: int = 0
    pre_rejected: int = 0
    failure_reasons: list[str] = field(default_factory=list)
    neighborhood_evaluations: int = 0
    neighborhood_slots: int = 0
    neighborhood_rejected: int = 0


@dataclass(frozen=True, slots=True)
class _FailedEvaluation:
    """One evaluation that raised, as **data** — so one bad walk never loses its batch.

    ``typed`` keeps the serial distinction intact: a typed evaluator refusal records the
    exception's own name as the reason code, an unexpected crash records ``unexpected:<Name>``
    (§13.12), and the cost stage treats both as unexpected, exactly as the serial path did.
    """

    code: str
    detail: str
    typed: bool


#: One walk: the compiled program, its cost multiplier and the **declared parameter table** it is
#: evaluated under (the candidate's own proposal's ``Variant.declared_parameters``; ``()`` for the
#: certified units that read no symbol). The declaration travels with the item because it is an
#: input of that walk alone — one program text can be evaluated at several caps, and each walk uses
#: its own declared value ([G p.27]: "searching several caps creates several trials").
_Walk: TypeAlias = tuple[CompiledProgram, int, tuple[tuple[str, Fraction], ...]]

#: The request the forked workers evaluate against. The parent sets it before the fork and clears
#: it after, so the pool inherits the world **once** (copy-on-write) instead of pickling it per
#: item; that sharing is exactly why the pool must be a fork pool (``parallel.py``).
_WORKER_EVALUATION: CampaignRequest | None = None
#: The campaign's declared cost model, inherited by the workers with the request.
_WORKER_COST_MODEL: Any | None = None


def _evaluation_worker(item: _Walk) -> EvaluationOutcome | _FailedEvaluation:
    """One evaluation inside a worker process: one :data:`_Walk` -> outcome or failure.

    Module-level (the fork pool pickles the callable by name) and **pure**: it reads the inherited
    request (world, days, portfolio) and the walk's own declared inputs, returns the outcome — or
    the failure as data — and touches no ledger, budget, registry or file. A crash in a worker is
    therefore the parent's recorded ``evaluation_failed`` for that candidate ([G p.26]) and never a
    lost batch.
    """
    program, multiplier, declared = item
    request = _WORKER_EVALUATION
    cost_model = _WORKER_COST_MODEL
    if request is None or cost_model is None:  # pragma: no cover - the parent always sets them
        raise CampaignError(
            "the evaluation pool ran without its request (the parent sets it before the fork)",
            CampaignRefusal.CANDIDATE_NOT_COMPILED,
        )
    return _evaluate_one(
        request, program, multiplier=multiplier, cost_model=cost_model, declared_parameters=declared
    )


def _evaluate_one(
    request: CampaignRequest,
    program: CompiledProgram,
    *,
    multiplier: int,
    cost_model: Any,
    declared_parameters: tuple[tuple[str, Fraction], ...] = (),
    shared_panel: SharedPanel | None = None,
    day_chunks: int = 1,
) -> EvaluationOutcome | _FailedEvaluation:
    """The serial reference of one evaluation, with a raised exception captured as data."""
    try:
        if shared_panel is None:
            # the certified call shape: no extra keywords, so a caller's own wrapper of
            # ``_evaluate`` keeps working unchanged on every non-shared path
            return _evaluate(
                request,
                program,
                multiplier=multiplier,
                cost_model=cost_model,
                declared_parameters=declared_parameters,
            )
        return _evaluate(
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
            shared_panel=shared_panel,
            day_chunks=day_chunks,
        )
    except Exception as exc:  # a crash is a candidate-level outcome, never a death
        return _FailedEvaluation(
            code=type(exc).__name__, detail=str(exc), typed=isinstance(exc, EvaluationError)
        )


def _evaluate_batch(
    request: CampaignRequest,
    items: Sequence[_Walk],
    *,
    cost_model: Any,
    workers: int,
    shared_panel: SharedPanel | None = None,
    day_chunks: int = 1,
) -> tuple[tuple[EvaluationOutcome | _FailedEvaluation, ...], int, str | None, float | None, str]:
    """Run one batch of evaluations in declared order: the shared-panel plan, or the fork pool.

    The parent performs every ledger write (authorize before the batch, screen and record after it)
    in declared order; a worker only walks, so no worker ever touches the registry, the budget or a
    file (``parallel.py``'s rule 1).

    **The shared-panel path** (``shared_panel`` set and ``day_chunks > 1``) runs the batch's items
    **serially in the parent** and parallelizes **inside each evaluation**: the compiled
    expressions are split over contiguous day chunks and evaluated by spawned workers attached to
    the one shared panel (``specs/shared_eval_design.md``). No Python-object panel or world heap is
    inherited, so the worker count no longer scales memory; a single evaluation (a neighborhood
    slot, a cost scenario) gets the parallel speedup too. The fork pool is not used here.

    **The fork path** (no shared panel) is the certified reference: one call per item through
    :func:`~aiquant.campaigns.parallel.map_declared`, which inherits the loaded world copy-on-write.

    Returns:
        ``(results, workers_used, reason, seconds, mode)`` — the results in declared order, the
        **actual** worker count (the chunk count on the shared path), the reason the serial path
        was kept (``None`` when a parallel path ran), the batch's measured wall seconds (``None``
        when the request declares no timer: missing is never a zero, §16.4), and the mode word the
        progress report and the execution publish (``serial``, ``fork_pool`` or
        ``shared_panel_day_chunks``).
    """
    cap = worker_cap(workers)
    if shared_panel is not None and cap > 1 and day_chunks > 1 and len(items) > 0:
        started = None if request.timer is None else request.timer()
        results = tuple(
            _evaluate_one(
                request,
                program,
                multiplier=multiplier,
                cost_model=cost_model,
                declared_parameters=declared,
                shared_panel=shared_panel,
                day_chunks=day_chunks,
            )
            for program, multiplier, declared in items
        )
        seconds = None if started is None or request.timer is None else request.timer() - started
        return (results, day_chunks, None, seconds, "shared_panel_day_chunks")
    global _WORKER_EVALUATION, _WORKER_COST_MODEL  # noqa: PLW0603 - the fork inherits them
    if cap <= 1:
        reason = "worker_cap_is_one"
    elif len(items) <= 1:
        reason = "a_single_evaluation_has_no_pool"
    elif request.cache is not None:
        reason = "a_feature_cache_is_parent_state"
    else:
        reason = None
    if reason is not None:
        started = None if request.timer is None else request.timer()
        results = tuple(
            _evaluate_one(
                request,
                program,
                multiplier=multiplier,
                cost_model=cost_model,
                declared_parameters=declared,
            )
            for program, multiplier, declared in items
        )
        seconds = None if started is None or request.timer is None else request.timer() - started
        return (results, 1, reason, seconds, "serial")
    _WORKER_EVALUATION = request
    _WORKER_COST_MODEL = cost_model
    started = None if request.timer is None else request.timer()
    try:
        run = map_declared(_evaluation_worker, tuple(items), workers=cap)
    finally:
        _WORKER_EVALUATION = None
        _WORKER_COST_MODEL = None
    seconds = None if started is None or request.timer is None else request.timer() - started
    return (tuple(run.results), run.workers, None, seconds, "fork_pool")


def _merge_workers(
    workers_used: int, reason: str | None, batch_workers: int, batch_reason: str | None
) -> tuple[int, str | None]:
    """Fold one batch's actual workers and fallback reason into the campaign's own report.

    The campaign reports the largest parallelism it actually used; a reason is recorded only when
    **every** batch stayed serial, so a run that pooled some of its walks never reports the serial
    mode (and a run that pooled none never claims the pool).
    """
    if batch_reason is None:
        return max(workers_used, batch_workers), None
    if reason is not None:
        return workers_used, reason
    return workers_used, None


def _report_batch(
    sink: Callable[[str], None] | None,
    *,
    stage: str,
    size: int,
    workers: int,
    reason: str | None,
    seconds: float | None,
    mode: str | None = None,
) -> None:
    """One progress line for one finished evaluation batch (§19.4), or nothing when no sink is set.

    The line names the stage the batch belongs to (``evaluation`` for the 1x walks,
    ``cost_scenario`` for the PD42 2x/3x walks, ``neighborhood_slot`` for the PD52 slots), its
    size, the mode and worker count the batch **actually** ran with, and its measured seconds.
    ``mode`` is the path the batch used (``serial``, ``fork_pool`` or
    ``shared_panel_day_chunks``); ``None`` derives it from the reason exactly as before, so every
    caller that predates the shared panel reports the same line as it always did. A batch with no
    declared clock says ``unmeasured`` rather than a zero ([G p.7]: missing is never zero), and an
    **empty** batch writes nothing at all: a stage that evaluates nothing did no work, and a line
    for it would read as progress. This is operator evidence through the caller's own log sink: it
    is not written into the record, not part of any result, and never an input to a decision, so a
    campaign with no sink behaves exactly as before.
    """
    if sink is None or size == 0:
        return
    actual = mode if mode is not None else ("serial" if reason is not None else "fork_pool")
    measured = "unmeasured" if seconds is None else f"{seconds:.3f}"
    detail = "" if reason is None else f" reason={reason}"
    sink(
        f"progress: stage={stage} batch={size} mode={actual} workers={workers} "
        f"seconds={measured}{detail}"
    )


def _walk(ledger: _Ledger, digest: str, multiplier: int) -> _Walk:
    """One walk of an already-evaluated specification: its program, multiplier and declaration.

    The declaration is the one the specification's own 1x walk ran under
    (:attr:`_Ledger.declarations`) — so a PD42 cost scenario is the *same* specification at another
    multiplier, never a differently declared one. A neighborhood slot of a candidate that reads a
    symbol carries its owner's declaration for the same reason (the slot's own declared value is
    PD52's parameter step, which the neighborhood study declares as a source comment; the step's
    *binding* is a separate, escalated question and is not invented here).
    """
    return (ledger.programs[digest], multiplier, ledger.declarations[digest])


def _prior_evaluation(
    request: CampaignRequest, ledger: _Ledger, digest: str
) -> PriorEvaluation | None:
    """The registry's prior evaluation of one specification, when this campaign may reuse it (§15).

    The **parent** asks its resolver here, before anything is authorized or dispatched — a worker
    never touches the memory (``parallel.py``'s rule 1) — and the resolver is what holds the
    input-identity guard: it returns a prior attempt only when that attempt ran on this campaign's
    own inputs. A hash this campaign already resolved is answered from the campaign's own memory, so
    a specification that repeats inside the campaign keeps one target and buys nothing twice.
    """
    if request.prior_evaluations is None:
        return None
    known = ledger.reused.get(digest)
    if known is not None:
        return known
    resolved = request.prior_evaluations.resolve(digest)
    if resolved is not None:
        ledger.reused[digest] = resolved
    return resolved


def _candidate_hash(candidate: CandidateOutcome | None) -> str:
    """One candidate's canonical hash, refused when it cannot be addressed (never a blank key)."""
    if candidate is None or candidate.canonical_hash is None:  # pragma: no cover - built above
        raise CampaignError(
            "a cost-scenario batch item has no canonical hash",
            CampaignRefusal.CANDIDATE_NOT_COMPILED,
        )
    return candidate.canonical_hash


def execute_campaign(
    request: CampaignRequest,
    *,
    budget: BudgetAuthority,
    shared_panel: SharedPanel | None = None,
) -> CampaignExecution:
    """Run one campaign's stages 0-7 over the declared proposals.

    Args:
        request: everything the campaign is a pure function of.
        budget: the evaluation budget authority ([G p.28]).
        shared_panel: the panel published once for this campaign
            (``panel_sharing.SharedPanel``; ``specs/shared_eval_design.md``). When it is given,
            the request supplies the built panel and the capped workers exceed one, every
            evaluation batch uses the shared-panel day-chunk path; the pipeline never publishes a
            panel on its own, so a caller that does not pass one keeps the certified fork path.
            It is the caller's object and the caller closes it (``run_campaign`` builds it once).

    Raises:
        CampaignError: a boundary refusal; a proposal that does not compile is **recorded** with its
            refusal code rather than raised, and the budget ceiling raises
            ``BUDGET_CEILING_REACHED`` ([G p.28]).
    """
    cap = worker_cap(request.workers)
    if shared_panel is not None and request.panel is None:
        raise CampaignError(
            "a shared panel is published from the campaign's built panel, but this request "
            "carries none; pass CampaignRequest.panel alongside it",
            CampaignRefusal.CANDIDATE_NOT_COMPILED,
        )
    if shared_panel is not None and isinstance(request.panel, PanelBuild):
        reference = shared_panel.ref
        if reference.days != tuple(request.panel.days) or reference.assets != tuple(
            request.panel.panel.assets
        ):
            raise CampaignError(
                "the shared panel's rows or assets are not the campaign's built panel; no "
                "evaluation is dispatched against a mismatched panel",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
    shared_chunks = 0
    if shared_panel is not None and cap > 1:
        shared_chunks = min(cap, shared_panel.ref.row_count)
    batch_shared = shared_panel if shared_chunks > 1 else None
    batch_chunks = shared_chunks if batch_shared is not None else 1
    workers_strategy = "shared_panel_day_chunks" if batch_shared is not None else "fork_pool"
    _check_alignment(request)
    cost_model = evaluation_cost_model()
    ledger = _Ledger(
        programs={},
        proposals={},
        evaluated={},
        unique_hashes=[],
        proposal_distinct=[],
        declarations={},
    )
    feasibility_rejected = 0
    cost_rejected = 0
    # one slot per proposal, filled by index: the serial pass appended in this same order, so the
    # candidates, the exit map, the pass rates and the registry rows keep the declared order
    outcomes: list[CandidateOutcome | None] = [None] * len(request.proposals)
    history = _history_days(request.world, request.decision_days)
    workers_used = 1
    workers_reason: str | None = "worker_cap_is_one"
    # the evaluation timer's own accumulator (§16.4): ``None`` while no timer is declared, so a
    # campaign without one reports no measurement rather than a measured zero
    evaluation_seconds: float | None = None if request.timer is None else 0.0

    # ---- the 1x stage ------------------------------------------------------------------------
    # The parent decides and **authorizes** in declared order (compile, dedup, the C6-R10 field
    # check, then ``_authorize``), then one batch walks (serially or through the fork pool), then
    # the parent consumes the results in declared order. A repeat of a specification this round
    # already queued is decided by that evaluation's outcome: a duplicate when it succeeded, its
    # own attempt when it failed — which is exactly what the serial loop did, one round at a time.
    remaining: list[tuple[int, Proposal]] = list(enumerate(request.proposals))
    while remaining:
        batch: list[tuple[int, Proposal, CompiledProgram, str]] = []
        deferred: list[tuple[int, Proposal, str]] = []
        queued: set[str] = set()
        for index, proposal in remaining:
            try:
                program = compile_source(proposal.variant.source, limits=request.limits)
            except DslError as exc:
                # the refusal's evidence (§18.1): the exit map keeps the exception's own class as
                # its code (`compile_refused:DslRefusalError`, unchanged), and the candidate carries
                # the DSL's **own** typed refusal code and message beside it, so the record can name
                # what the grammar refused instead of only that something did
                outcomes[index] = CandidateOutcome(
                    attempt_id=proposal.attempt_id,
                    canonical_hash=None,
                    compiled=False,
                    refused_code=type(exc).__name__,
                    refused_detail=dsl_refusal_detail(exc),
                    refused_dsl_code=dsl_refusal_code(exc),
                    evaluation=None,
                    net_mean_1x=None,
                    net_mean_2x=None,
                    net_mean_3x=None,
                    feasibility=None,
                    cost=None,
                    neighborhood=None,
                    adjusted_p=None,
                    frozen_for_validation=False,
                    family=proposal.family,
                )
                continue
            digest = program.canonical_hash
            # PD52's slot cap is an admission rule ([G p.29]: choose neighborhoods before
            # evaluating them): an over-cap declared construction refuses this candidate before any
            # dedup decision or authorization, and the campaign continues with the rest.
            admission_refusal = _admission_refusal(request, program, proposal)
            if admission_refusal is not None:
                outcomes[index] = admission_refusal
                continue
            declaration = proposal.variant.declared_parameters
            ledger.programs[digest] = program
            ledger.proposals[digest] = proposal
            if digest in ledger.evaluated:
                conflict = _reuse_conflict(ledger, declaration, digest)
                if conflict is not None:
                    # a repeated specification that was denied the reuse: it is the dedup stage's
                    # own kind of attempt (no walk, no distinct specification — the stage counts,
                    # the budget and the runner's distinct count keep every pinned relation), and
                    # the candidate itself carries the refusal
                    ledger.duplicates += 1
                    outcomes[index] = _refused_redeclaration(proposal, digest, conflict)
                    continue
                ledger.duplicates += 1
                reused = ledger.evaluated[digest]
                outcomes[index] = CandidateOutcome(
                    attempt_id=proposal.attempt_id,
                    canonical_hash=digest,
                    compiled=True,
                    refused_code=None,
                    evaluation=reused,
                    net_mean_1x=reused.summary.daily_mean,
                    net_mean_2x=None,
                    net_mean_3x=None,
                    feasibility=None,
                    cost=None,
                    neighborhood=None,
                    adjusted_p=None,
                    frozen_for_validation=False,
                    duplicate_of=digest,
                    family=proposal.family,
                )
                continue
            # the campaign's own memory is empty for this hash, so ask the registry's: a prior
            # evaluation at THIS campaign's own inputs makes the candidate a duplicate too —
            # recorded, never walked, and charged to no budget ([G p.26] "Exact duplicates can
            # reuse a cached evaluation, but every attempt remains in the log"; §15). The
            # resolution happens here, in the parent, before the authorization and the dispatch
            # below, in the serial path and the fork path alike.
            prior = _prior_evaluation(request, ledger, digest)
            if prior is not None:
                ledger.duplicates += 1
                outcomes[index] = CandidateOutcome(
                    attempt_id=proposal.attempt_id,
                    canonical_hash=digest,
                    compiled=True,
                    refused_code=None,
                    # the evaluation itself lives in the prior campaign's stored arrays: this
                    # process holds no outcome for it, and the row claims no run
                    evaluation=None,
                    net_mean_1x=None,
                    net_mean_2x=None,
                    net_mean_3x=None,
                    feasibility=None,
                    cost=None,
                    neighborhood=None,
                    adjusted_p=None,
                    frozen_for_validation=False,
                    duplicate_of=digest,
                    family=proposal.family,
                    reused_prior=prior,
                )
                continue
            if digest in queued:
                # a repeat of a specification this round already queued: decided after the batch
                deferred.append((index, proposal, digest))
                continue
            ledger.proposal_distinct.append(digest)
            unavailable = sorted(set(program.dependency_graph.field_ids) - READABLE_FIELDS)
            if unavailable:
                ledger.pre_rejected += 1
                outcomes[index] = CandidateOutcome(
                    attempt_id=proposal.attempt_id,
                    canonical_hash=digest,
                    compiled=True,
                    refused_code="reliance_on_an_unavailable_input",
                    evaluation=None,
                    net_mean_1x=None,
                    net_mean_2x=None,
                    net_mean_3x=None,
                    feasibility=FeasibilityOutcome(
                        candidate=digest,
                        passed=False,
                        code="reliance_on_an_unavailable_input",
                        detail=(
                            f"the compiled program reads {unavailable}, which the evaluator's "
                            "decision panel does not carry"
                        ),
                    ),
                    cost=None,
                    neighborhood=None,
                    adjusted_p=None,
                    frozen_for_validation=False,
                    family=proposal.family,
                )
                continue
            _authorize(budget, digest, request)
            queued.add(digest)
            batch.append((index, proposal, program, digest))
        (
            results,
            batch_workers,
            batch_reason,
            batch_seconds,
            batch_mode,
        ) = _evaluate_batch(
            request,
            tuple(
                (program, 1, proposal.variant.declared_parameters)
                for _index, proposal, program, _digest in batch
            ),
            cost_model=cost_model,
            workers=request.workers,
            shared_panel=batch_shared,
            day_chunks=batch_chunks,
        )
        _report_batch(
            request.progress,
            stage="evaluation",
            size=len(batch),
            workers=batch_workers,
            reason=batch_reason,
            seconds=batch_seconds,
            mode=batch_mode,
        )
        if batch_seconds is not None and evaluation_seconds is not None:
            evaluation_seconds += batch_seconds
        workers_used, workers_reason = _merge_workers(
            workers_used, workers_reason, batch_workers, batch_reason
        )
        for (index, proposal, _program, digest), result in zip(batch, results, strict=True):
            if isinstance(result, _FailedEvaluation):
                # the evaluation ran (it was authorized and consumed a slot): it counts as a unique
                # evaluation used and carries no return vector ([G p.26]); a typed refusal keeps
                # its own code, an unexpected crash is recorded as such (§13.12)
                ledger.failed_proposals += 1
                ledger.failure_reasons.append(
                    result.code if result.typed else f"unexpected:{result.code}"
                )
                ledger.unique_hashes.append(digest)
                outcomes[index] = _failed_candidate(
                    proposal, digest, code=result.code, detail=result.detail
                )
                continue
            ledger.evaluated[digest] = result
            ledger.declarations[digest] = proposal.variant.declared_parameters
            ledger.unique_hashes.append(digest)
            feasible = feasibility_screen(
                candidate=digest,
                program=ledger.programs[digest],
                legs=result.legs,
                summary=result.summary,
                day_records=result.result.day_records,
                world=request.world,
                portfolio=request.portfolio,
                history_days_available=history,
                available_fields=READABLE_FIELDS,
            )
            outcomes[index] = CandidateOutcome(
                attempt_id=proposal.attempt_id,
                canonical_hash=digest,
                compiled=True,
                refused_code=None,
                evaluation=result,
                net_mean_1x=result.summary.daily_mean,
                net_mean_2x=None,
                net_mean_3x=None,
                feasibility=feasible,
                cost=None,
                neighborhood=None,
                adjusted_p=None,
                frozen_for_validation=False,
                family=proposal.family,
            )
        # the repeats: a duplicate of an evaluation that succeeded, or their own attempt
        next_round: list[tuple[int, Proposal]] = []
        for index, proposal, digest in deferred:
            reused_outcome = ledger.evaluated.get(digest)
            if reused_outcome is None:
                next_round.append((index, proposal))
                continue
            conflict = _reuse_conflict(ledger, proposal.variant.declared_parameters, digest)
            if conflict is not None:
                # the batch twin of the reuse gate above: this repeat is not the evaluated
                # specification's own walk either, so it is refused rather than handed its result
                # (counted exactly as its twin: a repeated specification, no walk)
                ledger.duplicates += 1
                outcomes[index] = _refused_redeclaration(proposal, digest, conflict)
                continue
            ledger.duplicates += 1
            outcomes[index] = CandidateOutcome(
                attempt_id=proposal.attempt_id,
                canonical_hash=digest,
                compiled=True,
                refused_code=None,
                evaluation=reused_outcome,
                net_mean_1x=reused_outcome.summary.daily_mean,
                net_mean_2x=None,
                net_mean_3x=None,
                feasibility=None,
                cost=None,
                neighborhood=None,
                adjusted_p=None,
                frozen_for_validation=False,
                duplicate_of=digest,
                family=proposal.family,
            )
        remaining = next_round

    # ---- the PD42 cost stage -----------------------------------------------------------------
    # One batch over every feasibility-passing candidate's 2x and 3x walks (PD42: computed and
    # reported, never switched), consumed in declared order. A crash in either scenario refuses
    # that candidate with the exception's own name and never touches another candidate.
    cost_batch: list[tuple[int, int]] = []
    for index, candidate in enumerate(outcomes):
        if candidate is None or candidate.evaluation is None or candidate.feasibility is None:
            continue
        if not candidate.feasibility.passed:
            feasibility_rejected += 1
            continue
        cost_batch.append((index, 2))
        cost_batch.append((index, 3))
    (
        cost_results,
        batch_workers,
        batch_reason,
        batch_seconds,
        batch_mode,
    ) = _evaluate_batch(
        request,
        tuple(
            _walk(ledger, _candidate_hash(outcomes[index]), multiplier)
            for index, multiplier in cost_batch
        ),
        cost_model=cost_model,
        workers=request.workers,
        shared_panel=batch_shared,
        day_chunks=batch_chunks,
    )
    _report_batch(
        request.progress,
        stage="cost_scenario",
        size=len(cost_batch),
        workers=batch_workers,
        reason=batch_reason,
        seconds=batch_seconds,
        mode=batch_mode,
    )
    if batch_seconds is not None and evaluation_seconds is not None:
        evaluation_seconds += batch_seconds
    workers_used, workers_reason = _merge_workers(
        workers_used, workers_reason, batch_workers, batch_reason
    )
    scenarios: dict[int, dict[int, EvaluationOutcome | _FailedEvaluation]] = {}
    for (index, multiplier), result in zip(cost_batch, cost_results, strict=True):
        scenarios.setdefault(index, {})[multiplier] = result
    for index in sorted(scenarios):
        candidate = outcomes[index]
        if candidate is None or candidate.evaluation is None:  # pragma: no cover - built above
            raise CampaignError(
                "a cost-scenario batch item has no completed 1x evaluation",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        digest = candidate.canonical_hash or ""
        two, three = scenarios[index][2], scenarios[index][3]
        cost: CostOutcome
        failure: _FailedEvaluation | None = None
        if isinstance(two, _FailedEvaluation):
            failure = two
        elif isinstance(three, _FailedEvaluation):
            failure = three
        if failure is not None:
            ledger.failure_reasons.append(f"unexpected:{failure.code}")
            cost_rejected += 1
            cost = CostOutcome(
                candidate=digest,
                net_mean_1x=candidate.evaluation.summary.daily_mean,
                net_mean_2x=None,
                net_mean_3x=None,
                passed=False,
                code=failure.code,
                detail=(
                    f"the cost-scenario evaluation raised {failure.code}; the candidate has no "
                    "2x/3x net mean to be screened on"
                ),
            )
        elif isinstance(two, EvaluationOutcome) and isinstance(three, EvaluationOutcome):
            cost = cost_screen(
                candidate=digest,
                net_mean_1x=candidate.evaluation.summary.daily_mean,
                net_mean_2x=two.summary.daily_mean,
                net_mean_3x=three.summary.daily_mean,
            )
            if not cost.passed:
                cost_rejected += 1
        else:  # pragma: no cover - the union has exactly three members
            raise CampaignError(
                "a cost-scenario batch item is neither an outcome nor a failure",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        outcomes[index] = candidate.with_values(
            net_mean_2x=cost.net_mean_2x,
            net_mean_3x=cost.net_mean_3x,
            cost=cost,
        )
    outcomes_all: list[CandidateOutcome] = [
        candidate for candidate in outcomes if candidate is not None
    ]
    if len(outcomes_all) != len(request.proposals):  # pragma: no cover - one outcome per proposal
        raise CampaignError(
            f"the campaign produced {len(outcomes_all)} outcomes for "
            f"{len(request.proposals)} proposals",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )

    survivors = [
        candidate
        for candidate in outcomes_all
        if candidate.compiled
        and candidate.duplicate_of is None
        and candidate.cost is not None
        and candidate.cost.passed
        and candidate.canonical_hash is not None
    ]
    updated: dict[str, CandidateOutcome] = {
        candidate.attempt_id: candidate for candidate in outcomes_all
    }
    primary_family: dict[str, tuple[Fraction, ...]] = {}
    neighborhood_evaluations = 0
    neighborhood_trials: list[NeighborhoodTrial] = []

    for survivor in survivors:
        survivor_hash = survivor.canonical_hash
        if survivor_hash is None:  # pragma: no cover - the selection above requires a hash
            raise CampaignError(
                "a surviving candidate carries no canonical hash",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        # the survivor's own hash (a new name: the loop above already binds ``digest``)
        candidate_digest: str = survivor_hash
        program = ledger.programs[candidate_digest]
        declared_slots = list(
            _declared_neighborhood_slots(
                program,
                ledger.proposals[candidate_digest],
                limits=request.limits,
            )
        )
        if len(declared_slots) > request.neighborhood_max_slots:
            # defence in depth: `_admission_refusal` refused every over-cap declaration before any
            # authorization, so an admitted survivor can never reach this branch. If a code path
            # ever slips through, the campaign still refuses rather than run a study above PD52's
            # cap (the measured P1-REAL-0035 failure is why this backstop stays).
            raise CampaignError(
                f"the neighborhood declares {len(declared_slots)} slots, above PD52's cap "
                f"{request.neighborhood_max_slots}",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        ledger.neighborhood_slots += len(declared_slots)
        hashed: list[str | None] = []
        means: dict[str, Fraction] = {
            candidate_digest: ledger.evaluated[candidate_digest].summary.daily_mean
        }
        # the owner's own declared table: the table this slot's walk would run under (``_walk``), so
        # it is the table the reuse gate compares against a colliding walk's own (§16.2)
        owner_declaration = ledger.declarations.get(candidate_digest)
        if owner_declaration is None:  # pragma: no cover - a survivor's own walk registers one
            raise CampaignError(
                f"the surviving candidate {candidate_digest} carries no recorded declared "
                "parameter table, so its neighborhood's slots cannot be proved to be its own "
                "(specs/p2_design.md section 16.2)",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        # the slots: **first** compiled and passed through the reuse gate (pure: no authorization,
        # no walk), then authorized and walked in declared order. The two passes are the §16.2 rule:
        # a refused study must leave no budget reservation behind, so nothing is authorized until
        # every slot's identity is settled.
        slot_batch: list[tuple[int, str, str, CompiledProgram]] = []
        slot_queued: set[str] = set()
        slot_conflict: str | None = None
        for slot_index, slot in enumerate(declared_slots):
            slot_text = slot.source
            if slot_text is None:
                # the declared step has no program at all: its own refusal reason travels with the
                # slot into the study's record (§16.7), never a bare gap
                hashed.append(None)
                continue
            try:
                slot_program = compile_source(slot_text, limits=request.limits)
            except DslError as error:
                # the step was built but the grammar refuses it: the DSL's own closed-list code and
                # detail are written onto the declared slot, so the study records **why**
                declared_slots[slot_index] = replace(
                    slot,
                    refused_code=dsl_refusal_code(error),
                    refused_detail=dsl_refusal_detail(error),
                )
                hashed.append(None)
                continue
            slot_digest = slot_program.canonical_hash
            hashed.append(slot_digest)
            if slot_conflict is not None:
                # the study is already refused: keep compiling (pure) so the refusal's outcome
                # reports **every** declared slot, and settle no further identity and authorize
                # nothing
                continue
            if slot_digest in means or slot_digest in slot_queued:
                continue
            if slot_digest in ledger.evaluated:
                # A slot whose canonical text was already walked reuses that walk's mean **only**
                # under the slot's own declared table (its owner's): a walk that ran under another
                # declaration is not this slot's own evaluation, and the reuse gate refuses it
                # (§16.2, the D155 §(2) commission — the twin of the candidate gate). The wider
                # question (whether the *slot* should instead be its own walk, i.e. that the
                # identity should carry the declared table) stays the escalated C6-R17 question.
                slot_conflict = _reuse_conflict(ledger, owner_declaration, slot_digest)
                if slot_conflict is not None:
                    continue
                means[slot_digest] = ledger.evaluated[slot_digest].summary.daily_mean
                continue
            slot_queued.add(slot_digest)
            slot_batch.append((slot_index, slot_text, slot_digest, slot_program))
        if slot_conflict is not None:
            # the study is refused before anything is authorized or walked: the candidate carries a
            # refused neighborhood (no median — missing is never zero), counted as a
            # neighborhood rejection and classified in the exits under the declaration code
            ledger.neighborhood_rejected += 1
            updated[survivor.attempt_id] = survivor.with_values(
                neighborhood=refused_neighborhood(
                    candidate=candidate_digest,
                    slots=declared_slots,
                    canonical_hashes=hashed,
                    selected_net_mean=means[candidate_digest],
                    code=DECLARATION_CONFLICT,
                )
            )
            continue
        if neighborhood_evaluations + len(slot_batch) >= request.neighborhood_max_evaluations:
            raise CampaignError(
                f"the neighborhood exceeds PD52's {request.neighborhood_max_evaluations} "
                "evaluations per campaign",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        for _slot_index, _slot, slot_digest, _slot_program in slot_batch:
            _authorize(budget, slot_digest, request)
        (
            slot_results,
            batch_workers,
            batch_reason,
            _batch_seconds,
            batch_mode,
        ) = _evaluate_batch(
            request,
            tuple(
                (slot_program, 1, owner_declaration)
                for _index, _slot, _digest, slot_program in slot_batch
            ),
            cost_model=cost_model,
            workers=request.workers,
            shared_panel=batch_shared,
            day_chunks=batch_chunks,
        )
        _report_batch(
            request.progress,
            stage="neighborhood_slot",
            size=len(slot_batch),
            workers=batch_workers,
            reason=batch_reason,
            seconds=_batch_seconds,
            mode=batch_mode,
        )
        if _batch_seconds is not None and evaluation_seconds is not None:
            evaluation_seconds += _batch_seconds
        workers_used, workers_reason = _merge_workers(
            workers_used, workers_reason, batch_workers, batch_reason
        )
        for (slot_index, slot_source, slot_digest, _slot_program), result in zip(
            slot_batch, slot_results, strict=True
        ):
            run_report = NeighborhoodTrial(
                owner_attempt_id=survivor.attempt_id,
                owner_canonical_hash=candidate_digest,
                owner_family=ledger.proposals[candidate_digest].family,
                slot_index=slot_index,
                source=slot_source,
                canonical_hash=slot_digest,
                evaluation=None if isinstance(result, _FailedEvaluation) else result,
                refused_code=result.code if isinstance(result, _FailedEvaluation) else None,
            )
            if isinstance(result, _FailedEvaluation):
                # a slot's failed evaluation is the same candidate-level outcome as a proposal's:
                # the variant is recorded as failed with the exception's own name, it counts as a
                # unique evaluation used (one accounting: the runner's count and C1's
                # authorizations agree, failures included) and the study carries on
                ledger.failed_neighborhood += 1
                ledger.failure_reasons.append(
                    f"neighborhood:{result.code}"
                    if result.typed
                    else f"unexpected:neighborhood:{result.code}"
                )
                ledger.unique_hashes.append(slot_digest)
                neighborhood_evaluations += 1
                neighborhood_trials.append(run_report)
                continue
            ledger.evaluated[slot_digest] = result
            # the walk's own declaration is registered like a proposal's (§16.2): the reuse gate
            # reads it, and a later collision is compared against the table this walk ran under
            ledger.declarations[slot_digest] = owner_declaration
            ledger.unique_hashes.append(slot_digest)
            means[slot_digest] = result.summary.daily_mean
            neighborhood_evaluations += 1
            neighborhood_trials.append(run_report)
        neighborhood = neighborhood_screen(
            candidate=candidate_digest,
            slots=declared_slots,
            canonical_hashes=hashed,
            selected_net_mean=means[candidate_digest],
            slot_net_means=means,
            max_slots=request.neighborhood_max_slots,
        )
        ledger.neighborhood_evaluations += neighborhood.evaluations_run
        updated[survivor.attempt_id] = survivor.with_values(neighborhood=neighborhood)
        if not neighborhood.passed:
            ledger.neighborhood_rejected += 1
            continue
        evaluation = survivor.evaluation
        if evaluation is None:  # pragma: no cover - a survivor always carries an evaluation
            raise CampaignError(
                f"the surviving candidate {digest} carries no evaluation",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        primary_family[candidate_digest] = tuple(evaluation.result.series.net_returns)

    report: PrimaryTestReport | None = None
    adjusted: dict[str, Fraction] = {}
    frozen: list[str] = []
    if primary_family:
        differential = {
            candidate: tuple(
                value - request.baseline_returns[index] for index, value in enumerate(returns)
            )
            for candidate, returns in primary_family.items()
        }
        report = primary_test(
            differential,
            block_length=min(request.block_length_days, len(request.return_days)),
            plan=SeededPlan(seed=request.bootstrap_seed, repetitions=request.bootstrap_repetitions),
            parameters=request.parameters,
            region=request.context.declared_region,
        )
        adjusted = {outcome.candidate: Fraction(outcome.adjusted) for outcome in report.outcomes}
        frozen = [
            outcome.candidate
            for outcome in report.outcomes
            if outcome.decision == DECISION_REJECTED
            and adjusted[outcome.candidate] <= request.parameters.alpha_one_sided
        ]

    frozen_families = sorted({ledger.proposals[digest].family for digest in frozen})
    held_families = tuple(frozen_families[request.shortlist_cap :])
    counted_frozen = [
        digest for digest in frozen if ledger.proposals[digest].family not in set(held_families)
    ]
    for attempt_id, candidate in list(updated.items()):
        candidate_hash = candidate.canonical_hash
        updated[attempt_id] = candidate.with_values(
            adjusted_p=None if candidate_hash is None else adjusted.get(candidate_hash),
            frozen_for_validation=candidate_hash is not None and candidate_hash in counted_frozen,
        )

    counts = StageCounts(
        proposals=len(request.proposals),
        attempts_logged=len(request.proposals),
        duplicate_attempts=ledger.duplicates,
        distinct_specifications=len(ledger.proposal_distinct),
        # The evaluation stage's own attempts and completions, plus the neighborhood's *failed*
        # evaluations (C6-R3: a failed evaluation is attempted-and-failed wherever it ran, and it
        # must not vanish from the record). The neighborhood's successful evaluations are reported
        # by the neighborhood stage (``neighborhood_evaluations``) and by the budget block's
        # ``unique_evaluations_used``, so they are not counted twice here. The identity
        # ``attempted - failed == completed`` holds, and the fixture's own chain
        # (``feasibility_screen.reaching == evaluations_completed``) is preserved.
        evaluations_attempted=(
            len(ledger.proposal_distinct) - ledger.pre_rejected + ledger.failed_neighborhood
        ),
        evaluations_completed=(
            len(ledger.proposal_distinct) - ledger.pre_rejected - ledger.failed_proposals
        ),
        evaluations_failed=ledger.failed_proposals + ledger.failed_neighborhood,
        failure_reasons=tuple(sorted(set(ledger.failure_reasons))),
        # the feasibility screen's denominator is every distinct candidate that produced a
        # specification and could be screened: the pre-rejected ones (a declared field the panel
        # does not carry) are rejected BY the screen, while a candidate that failed to produce a
        # return vector is stage 1's business and never reaches the screen (the fixture's rule)
        feasibility_reaching=len(ledger.proposal_distinct) - ledger.failed_proposals,
        feasibility_rejected=feasibility_rejected + ledger.pre_rejected,
        cost_reaching=(
            len(ledger.proposal_distinct)
            - ledger.failed_proposals
            - feasibility_rejected
            - ledger.pre_rejected
        ),
        cost_rejected=cost_rejected,
        neighborhood_reaching=len(survivors),
        neighborhood_variant_slots=ledger.neighborhood_slots if survivors else None,
        neighborhood_evaluations=ledger.neighborhood_evaluations,
        neighborhood_rejected=(ledger.neighborhood_rejected if survivors else None),
        primary_reaching=len(primary_family),
        primary_family_size=len(primary_family),
        primary_not_rejected=(None if not primary_family else len(primary_family) - len(frozen)),
        frozen_for_validation=len(counted_frozen),
        shortlist_reaching=len(counted_frozen),
        frozen_families=len({ledger.proposals[digest].family for digest in counted_frozen}),
        held_for_shortlist_cap=len(held_families),
        unique_evaluations_used=len(set(ledger.unique_hashes)),
        hypothesis_families=len({proposal.family for proposal in request.proposals}),
        declared_variants_per_family=_declared_variants_per_family(request),
        failures_reason=None if ledger.failure_reasons else "no_failure_in_this_campaign",
    )
    notes = (request.baseline_note,) if request.baseline_note else ()
    return CampaignExecution(
        campaign_id=request.campaign_id,
        candidates=tuple(updated.values()),
        counts=counts,
        primary=report,
        frozen_candidates=tuple(counted_frozen),
        frozen_families=tuple(
            family for family in frozen_families if family not in set(held_families)
        ),
        held_families=held_families,
        notes=notes,
        workers=workers_used,
        workers_reason=workers_reason,
        workers_strategy=workers_strategy,
        neighborhood_trials=tuple(neighborhood_trials),
        evaluated_hashes=tuple(ledger.unique_hashes),
        evaluation_seconds=evaluation_seconds,
        primary_reports=() if report is None else ((report, tuple(updated.values())),),
        # the pipeline saw exactly these proposals; the round driver replaces this with the wider
        # ceiling-admitted set (critic- and family-stop-refused proposals included) before closing
        # the round, because [G p.26]'s hypothesis row exists for every admitted proposal
        proposals=request.proposals,
    )


def _declared_variants_per_family(request: CampaignRequest) -> int:
    """The largest number of declared variants any one family contributed to this campaign."""
    counts: dict[str, int] = {}
    for proposal in request.proposals:
        counts[proposal.family] = counts.get(proposal.family, 0) + 1
    return max(counts.values(), default=1)


def _failed_candidate(
    proposal: Proposal, digest: str, *, code: str, detail: str | None = None
) -> CandidateOutcome:
    """One candidate whose evaluation did not complete: dropped with its reason code and message.

    ``code`` is the refusal's own name — a typed ``EvaluationError`` subclass, or the exception
    class an unexpected crash raised ([G p.26]: a failed contribution is counted to
    attempted-search accounting and carries no return vector; the candidate is dropped and the
    campaign carries on). ``detail`` is the exception's own message, which names what was missing
    (its instrument and day for a missing observation): the record publishes it so a reader never
    has to reproduce the run to learn *why* a candidate left the pipeline.
    """
    return CandidateOutcome(
        attempt_id=proposal.attempt_id,
        canonical_hash=digest,
        compiled=True,
        refused_code=code,
        refused_detail=detail,
        evaluation=None,
        net_mean_1x=None,
        net_mean_2x=None,
        net_mean_3x=None,
        feasibility=None,
        cost=None,
        neighborhood=None,
        adjusted_p=None,
        frozen_for_validation=False,
        family=proposal.family,
    )


def _authorize(budget: BudgetAuthority, digest: str, request: CampaignRequest) -> None:
    """Authorize one evaluation through the budget authority ([G p.28]: the scheduler refuses).

    Raises:
        CampaignError: the authority refused (the ceiling is exhausted).
    """
    try:
        budget.authorize(digest, code_commit=request.code_commit)
    except CampaignError:
        raise
    except Exception as exc:  # a foreign authority that refuses by raising: never a silent pass
        raise CampaignError(
            f"the budget authority refused evaluation of {digest}: {exc}",
            CampaignRefusal.BUDGET_CEILING_REACHED,
        ) from None
