"""The campaign's proposal rounds (E-P2-9): the loop's vocabulary, its stops and its totals.

Design: ``specs/p2_design.md`` §14 (the ratified driver delta: the loop, the stop rules, the record
and the scope guarantee) and ``specs/p2_rounds_design.md`` (this package's own design: the totals
table, the recorded readings and the escalations). Authority: [G p.28] — "Stop the campaign at its
fixed budget or on an infrastructure/data defect. Stop a family if all fixed variants fail the cost
or feasibility screen" — and the frozen ``proposer.stopping_rules`` of ``specs/search_spec.yaml``.

A **round** is one proposer call (C6-R15's ratified reading): the proposer proposes, the critic
reviews all of the round's proposals against the state the round starts with, the accepted ones
enter the frozen pipeline, and the round closes when the critic's successor state is threaded into
the next round. :mod:`aiquant.campaigns.runner` owns that loop; this module owns everything the loop
bookkeeps:

* the **stop-reason vocabulary** (:data:`ROUNDS_EXHAUSTED`, :data:`FIXED_BUDGET_REACHED`,
  :data:`STOPPED_FAMILY_ALL_VARIANTS_FAILED`, :data:`NO_PROGRESS_TWO_EMPTY_ROUNDS`) and the
  no-progress default :data:`NO_PROGRESS_ROUNDS_K` (the controller's ratification of 2026-10-16);
* **the family-stop criterion** (:func:`stopped_families`): a family whose variants the screens
  have judged and none of which ever passed the cost screen ([G p.28]);
* **the cross-round attempt numbering** (:func:`round_numbering`): [G p.26] gives every proposal an
  ``attempt_id`` before compilation, and the parser numbers each *response* from ``A0001``, so the
  driver numbers the campaign's attempts over the campaign;
* **the totals** (:func:`campaign_totals`, :func:`campaign_execution`,
  :func:`campaign_critic_block`) — the per-round counts summed and the hash-identity counts taken
  over the campaign's own sets
  ([G p.26]: a duplicate consumes no new unique evaluation; PD36's headline N is that same count).

Everything here is **pure**: no proposer, no critic, no clock, no registry, no file. The runner
passes in what the rounds produced and reads back data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from aiquant.campaigns.interfaces import Proposal
from aiquant.campaigns.pipeline import CampaignExecution, CandidateOutcome
from aiquant.campaigns.record import StageCounts

if TYPE_CHECKING:  # the round carries the runner's own review type: no import cycle at run time
    from aiquant.campaigns.runner import CriticReview

__all__ = [
    "FIXED_BUDGET_REACHED",
    "HYPOTHESIS_CEILING_REACHED",
    "MULTI_ROUND_PRIMARY_NOTE",
    "NO_PROGRESS_ROUNDS_K",
    "NO_PROGRESS_TWO_EMPTY_ROUNDS",
    "ROUNDS_EXHAUSTED",
    "STOPPED_FAMILY_ALL_VARIANTS_FAILED",
    "STOP_REASONS",
    "CampaignRound",
    "HypothesisAccounting",
    "admit_to_the_ceiling",
    "budget_reached",
    "campaign_critic_block",
    "campaign_execution",
    "campaign_totals",
    "hypothesis_accounting",
    "round_numbering",
    "stop_after",
    "stopped_families",
]

#: The loop ran the caller's declared round count without another rule firing (the ``rounds=1``
#: default's own reason: the campaign was asked for one round and proposed one round).
ROUNDS_EXHAUSTED: Final = "requested_rounds_completed"

#: The refusal code of a proposal the declared hypothesis ceiling refused (§16.1): the model drew
#: it, the campaign admitted only the first ``remaining`` of the round's declared order, and this
#: one was refused **before the critic**, never evaluated, never authorized. It is recorded in the
#: round's ``rejected_per_check`` and (through ``CampaignExecution.ceiling_refused``) in the
#: campaign's exits under the stage ``hypothesis_ceiling_refused``.
HYPOTHESIS_CEILING_REACHED: Final = "hypothesis_ceiling_reached"

#: The campaign has already reached a declared ceiling and no further round is authorized ([G p.28]
#: "Stop the campaign at its fixed budget"; the ceilings are ``search.hypotheses_max`` and
#: ``search.unique_evaluations_max``, [G p.35]: the driver never authorizes a round it cannot pay
#: for).
FIXED_BUDGET_REACHED: Final = "fixed_budget_reached"

#: The family stop ended the campaign: the rounds' proposals all belonged to families whose fixed
#: variants the screens have judged and none of which passed ([G p.28] "Stop a family if all fixed
#: variants fail the cost or feasibility screen"; §14's own name for the recorded code).
STOPPED_FAMILY_ALL_VARIANTS_FAILED: Final = "stopped_family_all_variants_failed"

#: The no-progress stop (a **driver default**: the frozen spec carries no such leaf; §14 proposed
#: it and the controller ratified K = 2 on 2026-10-16): two consecutive rounds with zero
#: accepted-and-evaluable proposals that the family stop does not explain.
NO_PROGRESS_TWO_EMPTY_ROUNDS: Final = "no_progress_two_empty_rounds"

#: K: how many consecutive empty rounds end a campaign (the ratified driver default).
NO_PROGRESS_ROUNDS_K: Final = 2

#: Every reason a campaign's loop can end with (the infrastructure/data-defect stop raises, so it
#: writes no record and is not listed).
STOP_REASONS: Final[tuple[str, ...]] = (
    ROUNDS_EXHAUSTED,
    FIXED_BUDGET_REACHED,
    STOPPED_FAMILY_ALL_VARIANTS_FAILED,
    NO_PROGRESS_TWO_EMPTY_ROUNDS,
)

#: The aggregate execution's note when a campaign ran more than one round: the [G p.23] primary
#: test runs **per round** over that round's own family (the frozen decision function is not
#: re-run in the driver), and its counts are the campaign totals — so there is no single report
#: object to carry, and the aggregate publishes ``primary=None`` with this reason rather than one
#: round's report dressed up as the campaign's (missing is never a stand-in).
MULTI_ROUND_PRIMARY_NOTE: Final = (
    "the primary test ran per round (one report per round, over that round's own family; the "
    "campaign totals are its counts summed, specs/p2_design.md section 14): a multi-round campaign "
    "has no single report object"
)

#: The pipeline's own reason a campaign recorded no failure at all (kept identical here so the
#: aggregated record reads exactly as a one-round record does).
NO_FAILURE_REASON: Final = "no_failure_in_this_campaign"


@dataclass(frozen=True, slots=True)
class CampaignRound:
    """One round of one campaign: what was proposed, what the critic said, what the pipeline did.

    ``proposed`` is the proposer's whole offer for the round (the model's own draw, re-identified
    over the campaign), ``entering`` is what the critic accepted and the family stop did not refuse
    — exactly the proposals the frozen pipeline saw — and ``stopped_families`` counts the accepted
    proposals the driver refused because their family was stopped (§3.2 of the design).

    ``refused_by_ceiling`` is the tail of a draw the **declared hypothesis ceiling** refused
    (§16.1): the proposals beyond the round's remaining room, in declared order, which never reached
    the critic, the pipeline or the budget. ``admitted`` is the complement — what the round's
    offer contributed to the campaign's declared hypothesis count — so
    ``len(proposed) == admitted + len(refused_by_ceiling)`` always holds.
    """

    index: int
    proposed: tuple[Proposal, ...]
    entering: tuple[Proposal, ...]
    critic: CriticReview | None
    stopped_families: int
    execution: CampaignExecution
    refused_by_ceiling: tuple[Proposal, ...] = ()

    @property
    def empty(self) -> bool:
        """Whether zero accepted-and-evaluable proposals entered the pipeline this round."""
        return not self.entering

    @property
    def drawn(self) -> int:
        """The draw the round's proposer call returned (the reconciliation's left side)."""
        return len(self.proposed)

    @property
    def admitted(self) -> int:
        """The proposals the declared hypothesis ceiling admitted (the campaign's own count)."""
        return len(self.proposed) - len(self.refused_by_ceiling)

    def to_mapping(self) -> dict[str, object]:
        """The round's own evidence (§14's ``per_round`` row: the round's counts, named once)."""
        counts = self.execution.counts
        review = self.critic
        refused_per_check = {} if review is None else dict(review.refused_per_check())
        if self.refused_by_ceiling:
            # the round's refusals by code, one map: the critic's own checks and the ceiling's
            # refusal (§16.1). A round that refused nothing by ceiling adds no key, so the code's
            # presence IS the evidence (the count is ``refused_by_ceiling`` beside it).
            refused_per_check[HYPOTHESIS_CEILING_REACHED] = len(self.refused_by_ceiling)
        return {
            "index": self.index,
            "proposed": len(self.proposed),
            "drawn": self.drawn,
            "admitted": self.admitted,
            "refused_by_ceiling": len(self.refused_by_ceiling),
            "reviewed": None if review is None else review.reviewed,
            "accepted": None if review is None else len(review.accepted),
            "refused": None if review is None else review.refused,
            "rejected_per_check": (
                None if review is None and not self.refused_by_ceiling else refused_per_check
            ),
            "evaluated": counts.evaluations_completed,
            "failed": counts.evaluations_failed,
            "screened": (
                counts.feasibility_rejected
                + counts.cost_rejected
                + (counts.neighborhood_rejected or 0)
            ),
            "kept": counts.frozen_for_validation,
            "repeated_specifications": counts.duplicate_attempts,
            "stopped_families": self.stopped_families,
        }


def admit_to_the_ceiling(
    proposals: Sequence[Proposal], *, already_admitted: int, max_hypotheses: int
) -> tuple[tuple[Proposal, ...], tuple[Proposal, ...]]:
    """One round's draw under the declared hypothesis ceiling (§16.1; [G p.28]).

    A campaign never exceeds ``search.hypotheses_max`` ("a hard total ceiling", [G p.28]): the
    round **admits the first ``remaining`` proposals in the model's declared order** and refuses the
    tail, which is then recorded (``refused_by_ceiling``, the ``hypothesis_ceiling_reached`` code in
    the round's ``rejected_per_check`` and the campaign's exits) and never evaluated. The response
    itself is still parsed in full — [G p.28]'s "refused, never truncated" is the parser's rule, and
    the campaign's refusal is the driver's, typed and counted.

    Args:
        proposals: the round's draw, in the model's declared order (already re-identified over the
            campaign, so a refused proposal still has the attempt id it was given).
        already_admitted: the campaign's admitted proposals so far (the round's own admission is
            added to this by the caller after the round).
        max_hypotheses: the frozen ``search.hypotheses_max`` (a spec value, never a runtime
            argument).

    Returns:
        ``(admitted, refused)`` in declared order, with ``len(admitted) + len(refused) ==
        len(proposals)`` (the exact reconciliation the record publishes).
    """
    remaining = max(max_hypotheses - already_admitted, 0)
    if len(proposals) <= remaining:
        return (tuple(proposals), ())
    return (tuple(proposals[:remaining]), tuple(proposals[remaining:]))


@dataclass(frozen=True, slots=True)
class HypothesisAccounting:
    """The campaign's declared-hypothesis accounting over its rounds (§16.1, §16.3).

    ``drawn`` is what the proposer calls returned, ``admitted`` what the declared ceiling let into
    the campaign, ``refused_by_ceiling`` the complement — with ``drawn == admitted +
    refused_by_ceiling`` exactly, and ``admitted <= max_hypotheses`` by construction.
    """

    drawn: int
    admitted: int
    refused_by_ceiling: int
    max_hypotheses: int

    @property
    def reconciles(self) -> bool:
        """Whether the counts add up exactly (a record whose counts did not would be a bug)."""
        return self.drawn == self.admitted + self.refused_by_ceiling

    def to_mapping(self) -> dict[str, int]:
        """The accounting as the budget block's own keys."""
        return {
            "hypothesis_proposals_drawn": self.drawn,
            "hypothesis_proposals_admitted": self.admitted,
            "hypothesis_proposals_refused_by_ceiling": self.refused_by_ceiling,
        }


def hypothesis_accounting(
    rounds: Sequence[CampaignRound], *, max_hypotheses: int
) -> HypothesisAccounting:
    """The campaign's hypothesis accounting, summed over the rounds it ran (§16.1)."""
    drawn = sum(round_.drawn for round_ in rounds)
    admitted = sum(round_.admitted for round_ in rounds)
    return HypothesisAccounting(
        drawn=drawn,
        admitted=admitted,
        refused_by_ceiling=drawn - admitted,
        max_hypotheses=max_hypotheses,
    )


def round_numbering(
    proposals: Sequence[Proposal], *, campaign_id: str, emitted_before: int
) -> tuple[Proposal, ...]:
    """The campaign's attempt ids, counted over the campaign ([G p.26]: every proposal gets one).

    The parser numbers one *response* from ``A0001`` (and so does the scripted proposer), so a
    second round of the same campaign would write ids the first round already wrote — into the
    critic's board, the exit evidence and the registry's ``trial_attempt`` primary key. Round 1 is
    returned **unchanged** (the certified one-round path writes exactly the ids it always wrote);
    every later round is re-identified as ``f"{campaign_id}-A{n:04d}"`` counted from the campaign's
    emitted total. Nothing but the identity changes: the family, the variant and the card are the
    proposer's own objects.
    """
    if emitted_before == 0:
        return tuple(proposals)
    return tuple(
        replace(proposal, attempt_id=f"{campaign_id}-A{emitted_before + offset:04d}")
        for offset, proposal in enumerate(proposals, start=1)
    )


def budget_reached(
    rounds: Sequence[CampaignRound], *, max_hypotheses: int, unique_evaluations_max: int
) -> bool:
    """Whether the campaign has already reached a declared ceiling ([G p.28, 35]).

    Read from the campaign's **realized totals**: the proposals the declared hypothesis ceiling
    **admitted** (the ceiling's own unit, §16.1: a draw the ceiling truncated contributes only what
    it admitted, and a refusal is never charged against the ceiling) and the distinct specifications
    whose evaluation ran (the rounds' reported evaluated hashes — the same set the budget authority
    charges for, [G p.26]: a duplicate consumes no new unique evaluation). Called before a round is
    authorized: the driver never makes a proposer call whose admission capacity is already spent.
    """
    admitted = sum(round_.admitted for round_ in rounds)
    evaluations = len({digest for round_ in rounds for digest in round_.execution.evaluated_hashes})
    return admitted >= max_hypotheses or evaluations >= unique_evaluations_max


def _passed_the_screens(candidate: CandidateOutcome) -> bool:
    """Whether the candidate passed both [G p.29] screens (feasibility and cost)."""
    return candidate.cost is not None and candidate.cost.passed


def _screen_refused(candidate: CandidateOutcome) -> bool:
    """Whether a screen judged the candidate and refused it (the feasibility or the cost screen)."""
    if candidate.feasibility is not None and not candidate.feasibility.passed:
        return True
    return candidate.cost is not None and not candidate.cost.passed


def stopped_families(executions: Sequence[CampaignExecution]) -> frozenset[str]:
    """The families this campaign's screens have stopped ([G p.28]; §3.2 of the design).

    [G p.28]: "Stop a family if all fixed variants fail the cost or feasibility screen". A family is
    stopped once a screen has judged at least one of its variants and **no variant of it has ever
    passed the cost screen**: the criterion is the screen's own verdict, which is why a family whose
    proposals the critic refused before any screen is *not* stopped here (nothing was screened; the
    critic refuses those proposals in every round, and the ratified no-progress rule covers that
    loop — see the design's §3.2 and its escalation E2).

    A duplicate candidate carries no screen of its own (it reuses its first instance's evaluation):
    neither helper counts it, so a family's verdict is the verdict of the specification that ran.
    """
    broken: set[str] = set()
    passing: set[str] = set()
    for execution in executions:
        for candidate in execution.candidates:
            if _passed_the_screens(candidate):
                passing.add(candidate.family)
            elif _screen_refused(candidate):
                broken.add(candidate.family)
    return frozenset(broken - passing)


def _family_caused(round_: CampaignRound, stopped: frozenset[str]) -> bool:
    """Whether one empty round is fully explained by families the campaign had already stopped.

    Every proposal the round emitted belongs to a stopped family: the model offered nothing the
    campaign could still work on, which is the family stop's own doing (§3.3).
    """
    return bool(round_.proposed) and all(proposal.family in stopped for proposal in round_.proposed)


def stop_after(rounds: Sequence[CampaignRound]) -> str | None:
    """The stop reason the campaign's completed rounds justify, or ``None`` for another round.

    The no-progress rule is the only **post-round** rule (K = :data:`NO_PROGRESS_ROUNDS_K`
    consecutive empty rounds end the campaign). Its label distinguishes the cause: a streak whose
    empty rounds were all explained by already-stopped families names the family stop
    (:data:`STOPPED_FAMILY_ALL_VARIANTS_FAILED`), anything else names the model's own draws failing
    the same gates again (:data:`NO_PROGRESS_TWO_EMPTY_ROUNDS`). The campaign stops at the same K
    either way; only the recorded rule differs.
    """
    empty: list[bool] = []
    for index, round_ in enumerate(rounds):
        if not round_.empty:
            empty = []
            continue
        stopped = stopped_families([earlier.execution for earlier in rounds[:index]])
        empty.append(_family_caused(round_, stopped))
    if len(empty) < NO_PROGRESS_ROUNDS_K:
        return None
    return (
        STOPPED_FAMILY_ALL_VARIANTS_FAILED
        if all(empty[-NO_PROGRESS_ROUNDS_K:])
        else NO_PROGRESS_TWO_EMPTY_ROUNDS
    )


def _nullable_sum(values: Sequence[int | None]) -> int | None:
    """The sum of the values that exist, or ``None`` when every round carried none (never zero)."""
    present = [value for value in values if value is not None]
    if not present:
        return None
    return sum(present)


def _summed_seconds(rounds: Sequence[CampaignRound]) -> float | None:
    """The rounds' measured evaluation seconds, or ``None`` when any round has no measurement.

    A partial total is never published as a total (the role recordings' own rule): with the
    evaluation timer declared every round reports one and the aggregate is their sum; without it
    every round reports ``None`` and so does the campaign. A mixed sequence is not a total either —
    the missing term is never a zero.
    """
    values = [round_.execution.evaluation_seconds for round_ in rounds]
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def campaign_totals(rounds: Sequence[CampaignRound]) -> StageCounts:
    """The campaign's own counts: the per-round ``StageCounts`` summed, with their own rules.

    Every additive count is the sum of the rounds'. The counts whose *identity* is the campaign's
    are not: ``unique_evaluations_used`` is the number of **distinct** canonical hashes whose
    evaluation ran ([G p.26]: a duplicate consumes no new unique evaluation; PD36's headline N and
    [G p.28]'s 1,000-evaluation ceiling count the same thing), the family counts are the campaign's
    own sets ([G p.25] "number of hypothesis families"), ``failure_reasons`` is the sorted union,
    ``declared_variants_per_family`` is the maximum the pipeline's own rule defines, and a count
    that exists in no round stays ``None`` (missing is never zero). The rule table is
    ``specs/p2_rounds_design.md`` §4; with one round every rule reproduces that round's own value.
    """
    counts = [round_.execution.counts for round_ in rounds]
    candidates = [candidate for round_ in rounds for candidate in round_.execution.candidates]
    frozen = {digest for round_ in rounds for digest in round_.execution.frozen_candidates}
    evaluated = {digest for round_ in rounds for digest in round_.execution.evaluated_hashes}
    held = {family for round_ in rounds for family in round_.execution.held_families}
    return StageCounts(
        proposals=sum(count.proposals for count in counts),
        attempts_logged=sum(count.attempts_logged for count in counts),
        duplicate_attempts=sum(count.duplicate_attempts for count in counts),
        distinct_specifications=sum(count.distinct_specifications for count in counts),
        evaluations_attempted=sum(count.evaluations_attempted for count in counts),
        evaluations_completed=sum(count.evaluations_completed for count in counts),
        evaluations_failed=sum(count.evaluations_failed for count in counts),
        failure_reasons=tuple(
            sorted({reason for count in counts for reason in count.failure_reasons})
        ),
        feasibility_reaching=sum(count.feasibility_reaching for count in counts),
        feasibility_rejected=sum(count.feasibility_rejected for count in counts),
        cost_reaching=sum(count.cost_reaching for count in counts),
        cost_rejected=sum(count.cost_rejected for count in counts),
        neighborhood_reaching=sum(count.neighborhood_reaching for count in counts),
        neighborhood_variant_slots=_nullable_sum(
            [count.neighborhood_variant_slots for count in counts]
        ),
        neighborhood_evaluations=sum(count.neighborhood_evaluations for count in counts),
        neighborhood_rejected=_nullable_sum([count.neighborhood_rejected for count in counts]),
        primary_reaching=sum(count.primary_reaching for count in counts),
        primary_family_size=sum(count.primary_family_size for count in counts),
        primary_not_rejected=_nullable_sum([count.primary_not_rejected for count in counts]),
        frozen_for_validation=sum(count.frozen_for_validation for count in counts),
        shortlist_reaching=sum(count.shortlist_reaching for count in counts),
        frozen_families=len(
            {candidate.family for candidate in candidates if candidate.canonical_hash in frozen}
        ),
        held_for_shortlist_cap=len(held),
        unique_evaluations_used=len(evaluated),
        hypothesis_families=len({candidate.family for candidate in candidates}),
        declared_variants_per_family=max(
            (count.declared_variants_per_family for count in counts), default=0
        ),
        failures_reason=(
            None if any(count.failures_reason is None for count in counts) else NO_FAILURE_REASON
        ),
    )


def _campaign_workers(rounds: Sequence[CampaignRound]) -> tuple[int, str | None]:
    """The campaign's actual workers and the reason the serial path was kept (the pipeline's rule).

    The same fold the pipeline applies to its own batches (``pipeline._merge_workers``: the largest
    parallelism actually used counts, and the reason a serial path was kept survives only while
    **every** round stayed serial), applied across the campaign's rounds instead of one round's
    batches. A round that pooled clears the reason and raises the reported worker count.
    """
    workers: int = 1
    reason: str | None = "worker_cap_is_one"
    for round_ in rounds:
        if round_.execution.workers_reason is None:
            workers, reason = max(workers, round_.execution.workers), None
    return (workers, reason)


def _campaign_strategy(rounds: Sequence[CampaignRound]) -> str:
    """The parallel strategy the campaign actually used: the first round that pooled names it.

    Every round of one campaign is executed by the same configured path, so this fold reports the
    shared-panel day-chunk path when any round used it and ``fork_pool`` otherwise (the default that
    keeps every pre-shared-panel caller byte-identical).
    """
    for round_ in rounds:
        if round_.execution.workers_reason is None and round_.execution.workers > 1:
            return round_.execution.workers_strategy
    return "fork_pool"


def campaign_execution(rounds: Sequence[CampaignRound], *, campaign_id: str) -> CampaignExecution:
    """The campaign's aggregate execution: everything the record and a phase driver read.

    The rounds' candidates, neighborhood trials, frozen candidates, frozen/held families and notes
    are concatenated **in round order** (so a one-round campaign's aggregate is that round's own
    object, field for field), the counts are :func:`campaign_totals`, the workers are the merge of
    :func:`_campaign_workers`, ``ceiling_refused`` is the rounds' refused-by-ceiling attempt ids in
    round order (§16.1: the campaign's exits classify them), and ``primary`` is the single round's
    report when there is exactly one round — with several rounds it is ``None`` with
    :data:`MULTI_ROUND_PRIMARY_NOTE`, because each round's own report belongs to that round's
    family. ``round_executions`` carries the per-round executions in round order when several
    rounds ran (empty for one round, which keeps the one-round aggregate equal to that round's own
    object field for field); it is what a driver records round by round (§22).
    """
    notes = tuple(note for round_ in rounds for note in round_.execution.notes)
    if len(rounds) > 1:
        notes = (*notes, MULTI_ROUND_PRIMARY_NOTE)
    workers, workers_reason = _campaign_workers(rounds)
    return CampaignExecution(
        campaign_id=campaign_id,
        candidates=tuple(
            candidate for round_ in rounds for candidate in round_.execution.candidates
        ),
        counts=campaign_totals(rounds),
        primary=rounds[0].execution.primary if len(rounds) == 1 else None,
        frozen_candidates=tuple(
            digest for round_ in rounds for digest in round_.execution.frozen_candidates
        ),
        frozen_families=tuple(
            family for round_ in rounds for family in round_.execution.frozen_families
        ),
        held_families=tuple(
            family for round_ in rounds for family in round_.execution.held_families
        ),
        notes=notes,
        neighborhood_trials=tuple(
            trial for round_ in rounds for trial in round_.execution.neighborhood_trials
        ),
        workers=workers,
        workers_reason=workers_reason,
        workers_strategy=_campaign_strategy(rounds),
        evaluated_hashes=tuple(
            digest for round_ in rounds for digest in round_.execution.evaluated_hashes
        ),
        ceiling_refused=tuple(
            proposal.attempt_id for round_ in rounds for proposal in round_.refused_by_ceiling
        ),
        evaluation_seconds=_summed_seconds(rounds),
        primary_reports=tuple(
            entry for round_ in rounds for entry in round_.execution.primary_reports
        ),
        round_executions=(tuple(round_.execution for round_ in rounds) if len(rounds) > 1 else ()),
        # every round's admitted proposals, in round order: the aggregate a caller records once
        # (the D170 single-shot baseline) carries the same set the per-round writes saw
        proposals=tuple(proposal for round_ in rounds for proposal in round_.execution.proposals),
    )


def campaign_critic_block(rounds: Sequence[CampaignRound]) -> Mapping[str, object]:
    """The campaign-level critic block: the rounds' reviews concatenated ([G p.28]; C6-R15).

    The same mapping ``CriticReview.to_mapping`` builds for one round — the review counts, the
    per-check refusal counts and one board row per reviewed proposal — over **all** rounds, in round
    order. With one round it is that round's own block, byte for byte; the caller reads it only when
    a critic was passed (a campaign with no critic keeps the null-with-reason block).
    """
    reviews = [round_.critic for round_ in rounds if round_.critic is not None]
    reviewed = sum(review.reviewed for review in reviews)
    accepted = [proposal for review in reviews for proposal in review.accepted]
    board = [row for review in reviews for row in review.board]
    refused_per_check: dict[str, int] = {}
    for review in reviews:
        for check, count in review.refused_per_check().items():
            refused_per_check[check] = refused_per_check.get(check, 0) + count
    return {
        "reviewed": reviewed,
        "reviewed_reason": None,
        "accepted": len(accepted),
        "refused": reviewed - len(accepted),
        "refused_per_check": refused_per_check,
        "board": [row.to_mapping() for row in board],
    }
