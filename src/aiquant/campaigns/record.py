"""The per-campaign record ([G p.25]; plan §6 C6's record bullet, field by field).

The field list is the fixture's ``record_field_list.rows`` (``tests/fixtures/hand/c6/
00_campaign_record.yaml``): campaign id, world and generator parameters, the campaign seed, the
proposer policy version and its seed (``None`` + reason: the scripted proposer runs no RNG),
the feedback exposed, ``prompt_hash`` (``None`` + reason ``no_llm_in_0c`` in 0C; the Phase-1 LLM
proposer's canonical hash with reason ``None``), the spec hash, the code
commit, the per-stage counts **including the number of candidates reaching each stage and the number
of campaigns that actually reached the primary test**, the hypothesis-family count and structure,
the campaign error event ``I_b = 1[R_b > 0]``, the candidate-level pass rates kept separate, the FDR
``V/max(R,1)`` where truth is known, and runtime/cost.

Two rules of [G p.25] are mechanical here:

* "report candidate-level pass rates at every gate, but do not confuse that denominator with
  campaign-level error" - the rates carry their own denominator and a rate over an **empty**
  denominator is ``None`` with a reason, never ``0/0`` and never 0;
* "In mixed worlds with known true and false candidates, the false discovery proportion is
  … Average that quantity over repeated campaigns to estimate FDR" - the estimator is the **average
  of the per-campaign quantities**, and the pooled ratio ``ΣV/max(ΣR, 1)`` is reported beside it as
  information that differs from it (the fixture's own worked example).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Final

from aiquant.campaigns.interfaces import Proposal
from aiquant.nulls.manifest import WorldIndexRow, WorldManifest

__all__ = [
    "CRITIC_NOT_RUN_REASON",
    "CRITIC_ROLE_PROPOSE_STAGE_FILTER",
    "CRITIC_VERSION_REASON_NO_EVIDENCE",
    "NO_CANDIDATE_REACHED",
    "PASS_RATE_GATES",
    "PROMOTION_REASON_FINAL_DECISION",
    "PROMPT_HASH_REASON_NO_LLM",
    "StageCounts",
    "campaign_aggregate",
    "campaign_record",
    "complete_null_fdp",
    "mixed_truth_fdp",
    "rate_or_null",
]

#: The reason ``prompt_hash`` is null in 0C: there is no model call to hash ([G p.25]; plan
#: ambiguity 9; ``specs/search_spec.yaml`` ``proposer.prompt_hash_0c``). Phase 1's LLM proposer
#: fills the field with its canonical prompt hash and this reason becomes ``None`` (PD53).
PROMPT_HASH_REASON_NO_LLM: Final = "no_llm_in_0c"

#: The critic's recorded role ([G p.28]'s propose-stage critique; reading C6-R15 in
#: ``specs/c6_design.md``): it reviews proposals **before** the pipeline and drops the refused ones.
CRITIC_ROLE_PROPOSE_STAGE_FILTER: Final = "propose_stage_filter"

#: Why a record's critic block carries no board: no critic was passed to the runner for this
#: campaign (missing is never zero - the version field still names the declared critic).
CRITIC_NOT_RUN_REASON: Final = "no_critic_passed_to_the_runner"

#: Why ``critic_version`` is a declaration rather than a reviewing critic's own evidence: no
#: critique object was recorded for the campaign (in 0C, and for any run where a critic reviewed
#: nothing). A version recorded *with* evidence carries ``None`` here (PD54).
CRITIC_VERSION_REASON_NO_EVIDENCE: Final = "no_critic_evidence_recorded"

#: The reason a rate has no denominator ([G p.23]: a missing result is never a passing probability).
NO_CANDIDATE_REACHED: Final = "no_candidate_reached_the_stage"

#: ``final_decision`` is Phase-1-only and never counted in 0C (PD49).
PROMOTION_REASON_FINAL_DECISION: Final = "final_decision_is_phase_1_only"

#: The gates the candidate-level pass rates are published at ([G p.25]: "at every gate").
PASS_RATE_GATES: Final[tuple[str, ...]] = (
    "feasibility_screen",
    "cost_screen",
    "neighborhood_study",
    "primary_test",
    "overall_promotion",
)


def rate_or_null(passed: int, reached: int) -> tuple[str | None, str | None]:
    """``(rate, null_reason)`` for one gate: an empty denominator is ``None`` + a reason.

    The rate is rendered as the literal ``"passed/reached"`` (the fixture's own strings: ``"4/9"``,
        ``"1/1"``, ``"0/2"``) so the denominator stays visible ([G p.25]: the candidate-level
    is the campaign's own candidates, never the campaign count).
    """
    if reached == 0:
        return (None, NO_CANDIDATE_REACHED)
    return (f"{passed}/{reached}", None)


@dataclass(frozen=True, slots=True)
class StageCounts:
    """Every raw count one campaign produces, before any rate or verdict is derived.

    A count that does not exist (a stage nobody reached, a failure that did not happen) is ``None``
    with an explicit reason field, never 0: the record's distinction between "0" and "no value" is
    made here, once.
    """

    proposals: int
    attempts_logged: int
    duplicate_attempts: int
    distinct_specifications: int
    evaluations_attempted: int
    evaluations_completed: int
    evaluations_failed: int
    failure_reasons: tuple[str, ...]
    feasibility_reaching: int
    feasibility_rejected: int
    cost_reaching: int
    cost_rejected: int
    neighborhood_reaching: int
    neighborhood_variant_slots: int | None
    neighborhood_evaluations: int
    neighborhood_rejected: int | None
    primary_reaching: int
    primary_family_size: int
    primary_not_rejected: int | None
    frozen_for_validation: int
    shortlist_reaching: int
    frozen_families: int
    held_for_shortlist_cap: int
    unique_evaluations_used: int
    hypothesis_families: int
    declared_variants_per_family: int
    failures_reason: str | None = None

    @property
    def reached_primary_test(self) -> bool:
        """Whether the campaign reached the primary test at all ([G p.25]: publish it, even 0)."""
        return self.primary_reaching > 0


def _stage_mappings(counts: StageCounts) -> tuple[dict[str, object], ...]:
    """The eight stage rows (0 admission … 7 shortlist cap), with nulls and their reasons."""
    return (
        {
            "stage": 0,
            "name": "admission",
            "reaching": counts.proposals,
            "rejected": counts.proposals - counts.attempts_logged,
            "passed_to_next": counts.attempts_logged,
            "note": "every proposal gets an attempt id before compilation [G p.26]",
        },
        {
            "stage": 0,
            "name": "dedup",
            "attempts_logged": counts.attempts_logged,
            "duplicate_attempts": counts.duplicate_attempts,
            "distinct_specifications": counts.distinct_specifications,
        },
        {
            "stage": 1,
            "name": "evaluation",
            "evaluations_attempted": counts.evaluations_attempted,
            "evaluations_completed": counts.evaluations_completed,
            "evaluations_failed": counts.evaluations_failed,
            "failure_reason": (counts.failure_reasons[0] if counts.failure_reasons else None),
            "failure_reason_reason": counts.failures_reason,
        },
        {
            "stage": 2,
            "name": "feasibility_screen",
            "order": 1,
            "reaching": counts.feasibility_reaching,
            "rejected": counts.feasibility_rejected,
            "passed": counts.feasibility_reaching - counts.feasibility_rejected,
        },
        {
            "stage": 3,
            "name": "cost_screen",
            "order": 2,
            "reaching": counts.cost_reaching,
            "rejected": counts.cost_rejected,
            "passed": counts.cost_reaching - counts.cost_rejected,
            "scenarios_reported": ["1x", "2x", "3x"],
            "decision_scenario": "1x",
        },
        {
            "stage": 4,
            "name": "neighborhood_study",
            "order": 3,
            "reaching": counts.neighborhood_reaching,
            "neighborhood_variant_slots": counts.neighborhood_variant_slots,
            "neighborhood_evaluations": counts.neighborhood_evaluations,
            "rejected": counts.neighborhood_rejected,
            "passed": counts.neighborhood_reaching - (counts.neighborhood_rejected or 0),
            "null_reasons": (
                {
                    "neighborhood_variant_slots": NO_CANDIDATE_REACHED,
                    "rejected": NO_CANDIDATE_REACHED,
                }
                if counts.neighborhood_reaching == 0
                else {}
            ),
        },
        {
            "stage": 5,
            "name": "primary_test",
            "order": 4,
            "reaching": counts.primary_reaching,
            "family_size_m": counts.primary_family_size,
            "one_sided_alpha": "1/20",
            "not_rejected": counts.primary_not_rejected,
            "frozen_for_validation": counts.frozen_for_validation,
            "null_reasons": (
                {
                    "candidate_p": NO_CANDIDATE_REACHED,
                    "holm_adjusted_p": NO_CANDIDATE_REACHED,
                    "not_rejected": NO_CANDIDATE_REACHED,
                }
                if counts.primary_reaching == 0
                else {}
            ),
        },
        {
            "stage": 6,
            "name": "freeze_rule",
            "order": 5,
            "reaching": counts.primary_reaching,
            "frozen_for_validation": counts.frozen_for_validation,
        },
        {
            "stage": 7,
            "name": "shortlist_cap",
            "order": 6,
            "reaching": counts.shortlist_reaching,
            "frozen_families": counts.frozen_families,
            "held_for_shortlist_cap": counts.held_for_shortlist_cap,
            "cap": 3,
        },
    )


def _candidate_level_pass_rates(counts: StageCounts) -> tuple[dict[str, object], ...]:
    """The five gate rates, each with its own denominator ([G p.25])."""
    per_gate: dict[str, tuple[int, int]] = {
        "feasibility_screen": (
            counts.feasibility_reaching,
            counts.feasibility_reaching - counts.feasibility_rejected,
        ),
        "cost_screen": (
            counts.cost_reaching,
            counts.cost_reaching - counts.cost_rejected,
        ),
        "neighborhood_study": (
            counts.neighborhood_reaching,
            counts.neighborhood_reaching - (counts.neighborhood_rejected or 0),
        ),
        "primary_test": (counts.primary_reaching, counts.frozen_for_validation),
        "overall_promotion": (counts.distinct_specifications, counts.frozen_for_validation),
    }
    rows: list[dict[str, object]] = []
    for gate in PASS_RATE_GATES:
        reached, passed = per_gate[gate]
        rate, reason = rate_or_null(passed, reached)
        row: dict[str, object] = {"gate": gate, "reached": reached, "passed": passed, "rate": rate}
        if reason is not None:
            row["null_reason"] = reason
        rows.append(row)
    return tuple(rows)


def _family_structure(proposals: Sequence[Proposal]) -> dict[str, object]:
    """The hypothesis-family count and structure ([G p.25]; the record publishes both)."""
    families: dict[str, int] = {}
    order: list[str] = []
    for proposal in proposals:
        if proposal.family not in families:
            families[proposal.family] = 0
            order.append(proposal.family)
        families[proposal.family] += 1
    return {
        "count": len(families),
        "declared_variants_per_family": (max(families.values()) if families else 0),
        "structure": [
            {"family": f"F{index + 1}", "name": family, "declared_variants": families[family]}
            for index, family in enumerate(order)
        ],
    }


def campaign_record(
    *,
    campaign_id: str,
    world: WorldManifest,
    row: WorldIndexRow,
    design: str,
    seed: int,
    proposals: Sequence[Proposal],
    counts: StageCounts,
    spec_path: str,
    spec_status_required: str,
    spec_sha256: str,
    code_commit: str,
    proposer_policy_version: str,
    proposer_seed: int | None,
    proposer_seed_reason: str | None,
    critic_version: str,
    feedback: Mapping[str, object],
    critic: Mapping[str, object] | None = None,
    runtime_cost: Mapping[str, object] | None = None,
    scale: str = "frozen",
    prompt_hash: str | None = None,
    prompt_hash_reason: str | None = PROMPT_HASH_REASON_NO_LLM,
    critic_version_reason: str | None = None,
) -> dict[str, Any]:
    """Build one campaign's record (every fixture field, with the derived values exact).

    ``prompt_hash`` is the [G p.25] model-provenance field: null with reason
    :data:`PROMPT_HASH_REASON_NO_LLM` while the proposer records no call (0C), and the Phase-1
    proposer's canonical hash with reason ``None`` when it does (PD53). The pair is checked, so a
    record never carries a hash without provenance or a null without a reason.

    ``critic`` is the propose-stage filter's own block (reading C6-R15): the review counts, the
    per-check refusal counts and one board row per reviewed proposal. ``None`` records the counts
    as null with :data:`CRITIC_NOT_RUN_REASON` - no critic was passed to the runner, which is not
    the same as a critic that reviewed nothing.

    ``critic_version`` names the critic that reviewed the campaign, and ``critic_version_reason``
    carries :data:`CRITIC_VERSION_REASON_NO_EVIDENCE` when that version is a *declaration* rather
    than a reviewing critic's own recorded evidence (PD54); when the caller passes the critic's
    evidence object, the runner derives the version from it and the reason is ``None``.
    """
    if (prompt_hash is not None) == (prompt_hash_reason is not None):
        raise ValueError(
            "a record carries either a prompt_hash or the reason it has none (missing is never an "
            "empty hash): got "
            f"prompt_hash={prompt_hash!r}, prompt_hash_reason={prompt_hash_reason!r}"
        )
    families = _family_structure(proposals)
    promotion_r_b = counts.frozen_for_validation
    record: dict[str, Any] = {
        "campaign_id": campaign_id,
        "world": world.world_id,
        "design": design,
        "design_role": str(row.design_role),
        "scale": scale,
        "generator_parameters": {
            "values": dict(world.generator_parameters),
            "moment_vector_fitted": dict(world.moment_vector),
            "moment_vector_measured": None,
            "null_reasons": {
                "moment_vector_measured": world.moment_vector_null_reason,
            },
            "tables_hash": world.tables_hash,
            "manifest_sha256": world.sha256(),
        },
        "campaign_seed": seed,
        "proposer_policy_version": proposer_policy_version,
        "proposer_seed": proposer_seed,
        "proposer_seed_reason": proposer_seed_reason,
        "critic_version": critic_version,
        "critic": _critic_block(critic),
        "critic_version_reason": critic_version_reason,
        "feedback_exposed": dict(feedback),
        "prompt_hash": prompt_hash,
        "prompt_hash_reason": prompt_hash_reason,
        "spec_path": spec_path,
        "spec_status_required": spec_status_required,
        "spec_sha256": spec_sha256,
        "code_commit": code_commit,
        "hypothesis_families": families,
        "budget": {
            "hypothesis_proposals": counts.proposals,
            "unique_evaluations_used": counts.unique_evaluations_used,
            "scheduler_ceiling_respected": True,
        },
        "stages": list(_stage_mappings(counts)),
        "promotion": {
            "R_b": promotion_r_b,
            "I_b": 1 if promotion_r_b > 0 else 0,
            "final_decision": None,
            "final_decision_reason": PROMOTION_REASON_FINAL_DECISION,
        },
        "candidate_level_pass_rates": list(_candidate_level_pass_rates(counts)),
        "reached_primary_test": counts.reached_primary_test,
        "runtime_cost": dict(runtime_cost) if runtime_cost is not None else None,
    }
    return record


def _critic_block(critic: Mapping[str, object] | None) -> dict[str, object]:
    """The record's ``critic`` block: the propose-stage filter's review, or null with its reason.

    The block always names the role and PD54's ``overrides_promotion: False``; the review counts
    and the board are ``None`` with :data:`CRITIC_NOT_RUN_REASON` when no critic was passed to the
    runner, never a zero that would read as "a critic reviewed nothing".
    """
    if critic is None:
        return {
            "role": CRITIC_ROLE_PROPOSE_STAGE_FILTER,
            "overrides_promotion": False,
            "reviewed": None,
            "reviewed_reason": CRITIC_NOT_RUN_REASON,
            "accepted": None,
            "refused": None,
            "refused_per_check": None,
            "board": None,
        }
    block: dict[str, object] = {
        "role": CRITIC_ROLE_PROPOSE_STAGE_FILTER,
        "overrides_promotion": False,
    }
    block.update(critic)
    return block


def campaign_aggregate(records: Sequence[Mapping[str, Any]]) -> dict[str, object]:
    """The aggregate the Gate C record carries: campaigns, promotions and the error-event count."""
    campaigns = len(records)
    reaching = sum(1 for record in records if record["reached_primary_test"])
    promotions = sum(int(record["promotion"]["R_b"]) for record in records)
    events = sum(int(record["promotion"]["I_b"]) for record in records)
    return {
        "campaigns": campaigns,
        "campaigns_reaching_primary_test": reaching,
        "promotions_R": promotions,
        "campaign_error_events_I": events,
        "mean_I": str(Fraction(events, campaigns)) if campaigns else None,
        "mean_I_reason": None if campaigns else "no_campaign_ran",
    }


def complete_null_fdp(
    promotions_per_campaign: Sequence[int],
) -> dict[str, object]:
    """The complete-null FDP/FDR block: under a complete null every promotion is false ([G p.3]).

    ``V = R`` per campaign, ``fdp = V/max(R,1)`` (the ``max(R,1)`` denominator is exactly what keeps
    a zero-promotion campaign defined instead of ``0/0``), and the [G p.25] estimator is the
    **average** of the per-campaign quantities; the pooled ratio is reported beside it.
    """
    per_campaign = [
        Fraction(promotions, max(promotions, 1)) for promotions in promotions_per_campaign
    ]
    total_promotions = sum(promotions_per_campaign)
    average = sum(per_campaign, Fraction(0)) / len(per_campaign) if per_campaign else None
    return {
        # the literal V/max(R,1) rendering (the fixture's own strings: "1/1", "0/1")
        "per_campaign_fdp": [
            f"{promotions}/{max(promotions, 1)}" for promotions in promotions_per_campaign
        ],
        "fdr_average_of_fdp": None if average is None else str(average),
        "pooled_V_over_max_R_1": f"{total_promotions}/{max(total_promotions, 1)}",
        "estimator": "the [G p.25] estimator is the average of the per-campaign quantities",
    }


def mixed_truth_fdp(
    campaigns: Sequence[Mapping[str, int]],
) -> dict[str, object]:
    """The mixed-truth FDR block from a **declared per-candidate truth vector** (reading C6-R2).

    Each campaign carries ``R`` (promotions), ``V`` (false promotions) and ``T`` (true promotions);
    the truth label is a declared input because the only mixed world of C5 (planted edge) declares a
    plant, not a per-candidate truth vector.
    """
    per_campaign = [
        Fraction(int(campaign["V"]), max(int(campaign["R"]), 1)) for campaign in campaigns
    ]
    average = sum(per_campaign, Fraction(0)) / len(per_campaign) if per_campaign else None
    total_v = sum(int(campaign["V"]) for campaign in campaigns)
    total_r = sum(int(campaign["R"]) for campaign in campaigns)
    recovered = sum(int(campaign["T"]) for campaign in campaigns)
    return {
        "campaigns": [dict(campaign) for campaign in campaigns],
        "fdr_average_of_fdp": None if average is None else str(average),
        "pooled_V_over_max_R_1": f"{total_v}/{max(total_r, 1)}",
        "recovered_true_promotions": recovered,
        "truth_vector": "declared per-candidate truth labels (reading C6-R2)",
    }


def record_sha256(record: Mapping[str, Any]) -> str:
    """SHA-256 over the record's canonical JSON (two runs on identical inputs must agree)."""
    text = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
