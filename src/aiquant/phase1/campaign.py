"""The P2 campaign entry: the frozen runner, the Phase-1 roles, the registry accounting.

Design: ``specs/p2_design.md`` sections 5, 6, 7 and 11. Authority: ``docs/plan_phase1.md`` P2
(FROZEN, D147); PD53/PD54 (the roles sit behind the frozen protocols); PD55/[G p.28] (the proposer
sees discovery-only summaries and the recorded feedback payload); [G p.25] ("Record model
randomness,
data-generator parameters and prompts as part of each campaign"); [G p.26]/PD36 (the registry is the
research memory: attempts, trials, the counts reported separately, the reproducibility receipt);
[G p.32] ("Measure ... model cost per campaign").

This module **drives** ``aiquant.campaigns.runner.run_campaign`` — it does not re-implement it: the
frozen decision function, the budget ceiling, the refusal boundaries, the campaign record and the
propose-stage critic filter are the runner's. What this module adds:

* the two Phase-1 roles built from one :class:`~aiquant.search.proposer.providers.Provider`
  (:class:`~aiquant.search.proposer.llm.LlmProposer` and
  :class:`~aiquant.search.proposer.critic.LlmCritic`), with a **cost plan printed before the first
  call** and before every review call;
* the discovery-only summary a real panel can honestly supply (panel shape, missingness by reason
  code, the frozen portfolio and budget leaves — never a score, because no score exists before the
  campaign);
* C1's registry wiring: the campaign row, the ledger budget, the attempt/trial rows and the two
  return arrays per evaluated candidate, the [G p.26] counts, the reproducibility receipt, and the
  **accounting check** (the runner's own unique-evaluation count must equal the registry's);
* the campaign **grid** the run is handed (the declared baseline's covered days when one is passed,
  §13.3) and the record's ``limits`` block: the controller's accepted, bounded deviations
  (E-P2-4 terminated instruments, E-P2-6 no measured slice, E-P2-7 the evaluator's declared sizing
  terms), each stated with its reason and read from the run's own objects.

No live call is made here unless a caller passes a live provider. The ``aiquant.campaigns`` code the
controller's rulings changed for this package is the runner's declared-baseline parameter, the
record's ``baseline.declared`` block (``specs/p2_design.md`` §13.2) and the runner's ``rounds``
option with the record's ``rounds`` block (§14, E-P2-9: this entry passes the declared
``campaign_rounds`` and prints a round's priced plan before each of its proposer calls); the
decision function, the budget ceiling and every other refusal boundary are the runner's own,
unchanged.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Final, Protocol

from aiquant.campaigns.budget import InMemoryBudget, RegistryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import (
    Critic,
    CritiqueOutcome,
    FeedbackPayload,
    Proposal,
    ProposerRequest,
)
from aiquant.campaigns.parallel import MAX_WORKERS, worker_cap
from aiquant.campaigns.pipeline import (
    NEIGHBORHOOD_SIZE_EXCEEDED,
    BudgetAuthority,
    CampaignExecution,
    CandidateOutcome,
    NeighborhoodTrial,
    PriorEvaluation,
)
from aiquant.campaigns.record import PASS_RATE_GATES
from aiquant.campaigns.rounds import HYPOTHESIS_CEILING_REACHED
from aiquant.campaigns.runner import (
    CampaignOutcome,
    CampaignSettings,
    declared_feedback,
    run_campaign,
)
from aiquant.campaigns.screen import FEASIBILITY_REJECTIONS
from aiquant.holdout.seal import AccessContext, ProposerContext, build_proposer_context
from aiquant.nulls.manifest import WorldManifest
from aiquant.nulls.tables import M2_HEADERS
from aiquant.phase1.benchmark import DeclaredVenueBaseline
from aiquant.phase1.site import P2Site, PanelAccounting
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import (
    AttemptRecord,
    CampaignReceipt,
    Counts,
    HypothesisRecord,
    ResultArrayStore,
    TrialSpecificationRecord,
    canonical_mapping_sha256,
    get_campaign_receipt,
    record_attempt,
    record_campaign,
    record_campaign_receipt,
    record_hypothesis,
    record_trial_specification,
    uv_lock_sha256,
)
from aiquant.registry.trials import (
    counts as registry_counts,
)
from aiquant.runs.numbers import fraction_text
from aiquant.search.eval import frozen_portfolio_specification
from aiquant.search.eval.panel_sharing import SharedPanel
from aiquant.search.eval.panelcache import PanelCache
from aiquant.search.eval.result import store_series
from aiquant.search.eval.world import WorldTables
from aiquant.search.proposer.critic import CRITIC_SYSTEM_PROMPT, MAX_CRITIC_ATTEMPTS, LlmCritic
from aiquant.search.proposer.llm import (
    COST_QUANTUM,
    COST_REASON_NO_PRICE,
    CURRENCY,
    MAX_PROPOSER_ATTEMPTS,
    PRICE_TABLE,
    LlmProposer,
)
from aiquant.search.proposer.prompt import Prompt, PromptEnvelope, ProposalLimits, build_prompt
from aiquant.search.proposer.providers import ModelPrice, Provider
from aiquant.search.spec import SearchSpec, canonical_json
from aiquant.search.stats.primary import DECISION_REJECTED

__all__ = [
    "ACCOUNTING_MISMATCH_REASON",
    "COST_ASSUMPTION",
    "CRITIC_ATTEMPTS",
    "EXECUTION_TERMS_REASON",
    "EXECUTION_TERMS_SOURCE",
    "EXIT_STAGES",
    "MEASURED_SLICE_REASON",
    "MISS_REASONS",
    "NOT_MEASURED_BY_THIS_PATH",
    "NO_EVALUATION_MEASURED",
    "NO_PRIOR_ATTEMPT",
    "NO_ROUND_WAS_PRICED",
    "PRIOR_ATTEMPT_AT_OTHER_INPUTS",
    "PRIOR_ATTEMPT_NOT_SUCCESSFULLY_EVALUATED",
    "PROPOSER_ATTEMPTS",
    "PROPOSER_MAX_OUTPUT_TOKENS",
    "RECORD_FILE",
    "SECONDS_DECIMAL_PLACES",
    "TERMINATED_READING",
    "TERMINATED_REASON_CODE",
    "WORLD_ROOT_NAME",
    "CampaignIdentity",
    "P2CampaignConfig",
    "P2CampaignResult",
    "P2SiteLike",
    "RegistryPriorEvaluations",
    "TrialRecording",
    "campaign_cost_plan",
    "campaign_directory",
    "campaign_identity",
    "campaign_limits",
    "campaign_receipt",
    "compile_refusals",
    "discovery_summary",
    "evaluation_failures",
    "feasibility_refusals",
    "open_registry",
    "panel_cache_block",
    "pipeline_exits",
    "planned_proposer_prompt",
    "primary_test_evidence",
    "register_campaign",
    "require_registry_counts",
    "run_p2_campaign",
    "runtime_cost_block",
    "upper_bound_usd",
    "workers_block",
    "write_campaign_receipt",
    "write_campaign_record",
]

#: The proposer's declared response ceiling, passed to the constructor **and** the cost plan (one
#: declaration: the two cannot drift). **16384 since 2026-10-17 (the model change to gpt-6.1-sol)**:
#: the wire parameter ``max_completion_tokens`` includes the reasoning tokens, so a 4096 cap can be
#: consumed before the JSON answer starts (the first smoke returned an empty message). The cap is
#: the priced upper bound's completion term, not a prediction - measured spend stays far below it.
PROPOSER_MAX_OUTPUT_TOKENS: Final = 16384

#: The roles' declared attempt caps. Every printed bound prices the **cap**, never the typical one
#: call: a response the parser refuses (``RESPONSE_MALFORMED``/``CRITIC_CHECK_MISSING``) is
#: re-asked up to the role's cap, and every attempt is its own billed call
#: (``aiquant.search.proposer.llm.MAX_PROPOSER_ATTEMPTS``,
#: ``aiquant.search.proposer.critic.MAX_CRITIC_ATTEMPTS``). A printed plan that priced one call
#: per role would be a floor, not a bound.
PROPOSER_ATTEMPTS: Final = MAX_PROPOSER_ATTEMPTS
CRITIC_ATTEMPTS: Final = MAX_CRITIC_ATTEMPTS

#: The assumption every printed bound rests on (a real inequality, never a prediction).
COST_ASSUMPTION: Final = (
    "upper bound: every token is at least one byte, so prompt bytes bound the prompt tokens; the "
    "completion is bounded by the declared max_output_tokens; prices are the declared PRICE_TABLE; "
    "and each role's declared re-ask cap is priced in (a bounded re-ask is up to "
    f"{MAX_PROPOSER_ATTEMPTS} proposer / {MAX_CRITIC_ATTEMPTS} critic calls per request)"
)
#: Why the runner's counts and the registry's disagree (PD36: the headline N is the registry's).
ACCOUNTING_MISMATCH_REASON: Final = (
    "the runner's unique-evaluation count and the registry's own count disagree: the campaign's "
    "headline N (PD36) is read from the registry, so the two must be the same number"
)

# ------------------------------------------------------- the reuse misses' three reasons (§16.5)
#: The registry's attempt ledger holds no row of this canonical hash at all: the specification is
#: new ground, and a fresh walk is the only possible answer.
NO_PRIOR_ATTEMPT: Final = "no_prior_attempt_of_this_specification"
#: Rows of the hash exist, but none ran at this campaign's own inputs (a different tape, spec hash
#: or world): the [G p.26] reuse is not valid there, and a fresh evaluation is correct — a miss,
#: never a refusal (§15's input-identity guard).
PRIOR_ATTEMPT_AT_OTHER_INPUTS: Final = "prior_attempt_at_other_inputs"
#: A prior attempt ran at these inputs but is not a seed: ``return_vector = 0`` (a failed or
#: invalid attempt, re-tryable — P1-REAL-0005's lesson) or a prior ``duplicate`` whose evaluation
#: lives in the attempt it points at.
PRIOR_ATTEMPT_NOT_SUCCESSFULLY_EVALUATED: Final = "prior_attempt_not_successfully_evaluated"
#: The three miss reasons, in the order the record publishes them (the resolver's whole vocabulary
#: of ``None`` answers).
MISS_REASONS: Final[tuple[str, ...]] = (
    NO_PRIOR_ATTEMPT,
    PRIOR_ATTEMPT_AT_OTHER_INPUTS,
    PRIOR_ATTEMPT_NOT_SUCCESSFULLY_EVALUATED,
)


def require_registry_counts(*, registry_count: int, runner_count: int) -> None:
    """PD36: the registry's attempted unique-evaluation count must be the runner's own.

    Both numbers count the same thing — the distinct specifications **handed to the evaluator**,
    the failed ones included ([G p.26]: a failed contribution counts to attempted-search
    accounting but carries no return vector; C6-R3's one accounting) — so this is a like-for-like
    comparison of the registry's attempt ledger against the runner's ledger, and it is what catches
    a specification that ran without being recorded (the neighborhood variants of §13.10 were
    exactly that: authorized and evaluated, in no attempt row).

    Raises:
        CampaignError: the two counts differ; the message names both, so a reader can tell which
            side is short.
    """
    if registry_count != runner_count:
        raise CampaignError(
            f"{ACCOUNTING_MISMATCH_REASON}: the registry's unique evaluations that ran "
            f"(attempt ledger) are {registry_count} specifications and the runner attempted "
            f"{runner_count}",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )


# ------------------------------------------------- the accepted deviations (the record's limits)
#: E-P2-4, accepted by the controller as a bounded, recorded deviation.
TERMINATED_REASON_CODE: Final = "outage"
TERMINATED_READING: Final = (
    "the M2 daily contract carries no termination cell, so a delisted instrument's post-listing "
    "gap reads as the world's own code for a gap inside the panel (E-P2-4, accepted); a "
    "per-instrument termination marker is a C3 table-contract change, not a P2 edit"
)
#: E-P2-6, accepted: [G p.32]'s slice measurement has not been made, and none is invented.
MEASURED_SLICE_REASON: Final = (
    "no_measured_slice_exists: [G p.32] asks for a measurement on a slice before a full run and no "
    "real build has been executed yet; the first `--mode campaign` run prints its measured wall "
    "clock beside the counts for the record (E-P2-6, accepted)"
)
#: E-P2-7: where the sizing terms come from (and why they are the evaluator's, not the venue's).
EXECUTION_TERMS_SOURCE: Final = (
    "the certified evaluator's own declared construction constants (search/eval/world.py "
    "`_instruments`, the same declared block `evaluate.py` digests into every feature-cache key): "
    "the M2 tables carry no venue metadata, so a real campaign cannot supply per-instrument lot "
    "steps through the frozen path (E-P2-7, accepted)"
)
EXECUTION_TERMS_REASON: Final = (
    "orders are lot-rounded to the declared step, so a real-panel campaign's fills differ from the "
    "venue's by at most one lot step per order; changing these constants is a recertification "
    "matter ([G p.25]: the certified procedures), not a P2 edit (E-P2-7, accepted)"
)


class P2SiteLike(Protocol):
    """What the campaign entry needs of a site (``CampaignSite`` and ``P2Site`` both satisfy it)."""

    @property
    def world_id(self) -> str: ...

    @property
    def design(self) -> str: ...

    @property
    def manifest(self) -> WorldManifest: ...

    @property
    def decisions(self) -> tuple[str, ...]: ...

    @property
    def return_days(self) -> tuple[str, ...]: ...

    @property
    def root(self) -> Path: ...

    def world(self) -> WorldTables: ...


@dataclass(frozen=True, slots=True)
class P2CampaignConfig:
    """The declarations one P2 campaign carries (its identity, seed, block and note)."""

    campaign_id: str
    seed: int
    expected_block: str
    declared_baseline_note: str = ""
    calendar_version: str = ""


@dataclass(frozen=True, slots=True)
class TrialRecording:
    """What the registry received for one campaign (the [G p.26] counts, published separately)."""

    attempt_rows: int
    array_pointers: int
    counts: Counts

    def as_mapping(self) -> Mapping[str, object]:
        """The recording as the mapping a Phase-1 record publishes."""
        return {
            "attempt_rows": self.attempt_rows,
            "array_pointers": self.array_pointers,
            "attempts": self.counts.attempts,
            "unique_evaluated_specifications": self.counts.unique_evaluated_specifications,
            "statistically_analyzable_trials": self.counts.statistically_analyzable_trials,
            "campaigns": self.counts.campaigns,
            "evaluation_runs": self.counts.evaluation_runs,
        }


@dataclass(frozen=True, slots=True)
class P2CampaignResult:
    """One P2 campaign's outcome, its registry accounting and its persisted record."""

    outcome: CampaignOutcome
    budget_authorized: int
    registry: TrialRecording | None
    model_cost_per_campaign: Decimal | None = None
    cost_reason: str | None = None
    record_path: Path | None = None
    record_sha256: str | None = None

    @property
    def unique_evaluations_used(self) -> int:
        """The runner's own unique-evaluation count (the campaign's headline N, PD36)."""
        return self.outcome.execution.counts.unique_evaluations_used

    @property
    def exits(self) -> Mapping[str, int]:
        """Why every proposal left the pipeline (``stage:code`` -> count; see pipeline_exits)."""
        return pipeline_exits(self.outcome.execution)

    @property
    def failures(self) -> tuple[Mapping[str, str | None], ...]:
        """What every failed evaluation said (see :func:`evaluation_failures`)."""
        return evaluation_failures(self.outcome.execution)

    @property
    def compile_refusals(self) -> tuple[Mapping[str, str | None], ...]:
        """What every program the grammar refused said (see :func:`compile_refusals`)."""
        return compile_refusals(self.outcome.execution)

    @property
    def feasibility_refusals(self) -> tuple[Mapping[str, str | None], ...]:
        """What every candidate the feasibility screen refused said (its own code and detail)."""
        return feasibility_refusals(self.outcome.execution)

    @property
    def primary_test_evidence(self) -> tuple[Mapping[str, object], ...]:
        """The primary test's per-candidate numbers (see :func:`primary_test_evidence`)."""
        return primary_test_evidence(self.outcome.execution)

    @property
    def workers_block(self) -> Mapping[str, object]:
        """How the evaluations ran: the workers used, the mode and the reason ([G p.32])."""
        return workers_block(self.outcome.execution)

    def as_mapping(self) -> Mapping[str, object]:
        """The accounting block the CLI prints and a record carries."""
        mapping: dict[str, object] = {
            "campaign_id": self.outcome.record.get("campaign_id"),
            "unique_evaluations_used": self.unique_evaluations_used,
            "budget_authorized": self.budget_authorized,
            "registry": None if self.registry is None else self.registry.as_mapping(),
            "model_cost_per_campaign": (
                None if self.model_cost_per_campaign is None else str(self.model_cost_per_campaign)
            ),
            "cost_reason": self.cost_reason,
            "record_path": None if self.record_path is None else str(self.record_path),
            "record_sha256": self.record_sha256,
            "pipeline_exits": dict(self.exits),
            "evaluation_failures": [dict(row) for row in self.failures],
            "workers": dict(self.workers_block),
        }
        # the refusal evidence mirrors the record's own rule (§18.1): present only when it fired
        if self.compile_refusals:
            mapping["compile_refusals"] = [dict(row) for row in self.compile_refusals]
        if self.feasibility_refusals:
            mapping["feasibility_refusals"] = [dict(row) for row in self.feasibility_refusals]
        # the primary test's evidence follows the same presence rule (§21)
        if self.primary_test_evidence:
            mapping["primary_test_evidence"] = [dict(row) for row in self.primary_test_evidence]
        return mapping


# ----------------------------------------------------------------------- the discovery summary
def discovery_summary(
    *,
    spec: SearchSpec,
    accounting: PanelAccounting,
    world_id: str,
    limits: ProposalLimits,
) -> ProposerContext:
    """The discovery-only summary a real panel gives the proposer ([G p.28], PD55).

    Every value is a **count the site's own build produced** or a **declared** frozen value: the
    panel's shape, the missingness by reason code, the frozen portfolio specification, the frozen
    cost block and the budget leaves. A dry run or a first campaign has no score yet, so the block
    says so rather than inventing one — and no validation or holdout quantity can be represented at
    all (C1's typed redaction refuses the words themselves).

    The context's field set is **closed** (``missingness``, ``exposure``, ``costs``, ``scorecard``,
    ``rejection_reasons``), so the panel's own shape travels inside ``missingness`` beside its
    reason-coded counts — there is no free-form block a caller could stuff a metric into.

    Raises:
        SealedAccessError: a value names validation/holdout information
            (``build_proposer_context``).
    """
    portfolio = frozen_portfolio_specification()
    scenarios = [str(item) for item in spec.value("costs.all_scenarios_reported")]
    return build_proposer_context(
        {
            "missingness": {
                "declared_source": (
                    "the locked discovery region's PB2 gate ledger and its PB5/PB1 archives, read "
                    "through the site's own build accounting (reason codes of the [G p.7] list)"
                ),
                "panel_world_id": world_id,
                "panel_span_first": accounting.span_first,
                "panel_span_last": accounting.span_last,
                "panel_decisions": accounting.decisions,
                "panel_decision_first": accounting.decision_first,
                "panel_decision_last": accounting.decision_last,
                "panel_instruments_ranked": accounting.instruments_ranked,
                "panel_instruments_eligible": accounting.instruments_eligible,
                "ledger_rows_in_region": accounting.ledger_rows_in_region,
                "ledger_rows_published": accounting.ledger_rows_published,
                "ledger_rows_dropped": accounting.ledger_rows_dropped,
                "ledger_dropped_by_reason": dict(accounting.ledger_dropped_by_reason),
                "bars_usable_days": accounting.bars_usable_days,
                "bars_stale_no_trade_days": accounting.bars_stale_no_trade_days,
                "bars_incomplete_outage_days": accounting.bars_incomplete_outage_days,
                "settlements": accounting.settlements,
                "settlements_without_mark": accounting.holes_without_mark,
            },
            "exposure": {
                "declared_source": "the C3 frozen portfolio specification (a declared value)",
                "portfolio": portfolio.portfolio,
                "leg_rule": portfolio.leg_rule,
                "gross_limit": str(portfolio.gross_limit),
            },
            "costs": {
                "declared_source": "specs/search_spec.yaml costs.*",
                "decision_scenario": str(spec.value("costs.decision_scenario")),
                "scenarios_reported": scenarios,
            },
            "scorecard": {
                "declared_source": (
                    "the C6 record's gate list and the frozen budget/stopping leaves [G p.25, 28]"
                ),
                "pass_rate_gates": list(PASS_RATE_GATES),
                "feasibility_rejection_vocabulary": list(FEASIBILITY_REJECTIONS),
                "hypotheses_max": limits.max_hypotheses,
                "variants_per_hypothesis_max": limits.max_variants_per_hypothesis,
                "unique_evaluations_max": limits.unique_evaluations_max,
                "stopping_rules": [str(rule) for rule in spec.value("proposer.stopping_rules")],
            },
            "rejection_reasons": (),
        }
    )


# --------------------------------------------------------------------------------- the cost plan
def upper_bound_usd(
    *, prompt_bytes: int, completion_tokens: int, price: ModelPrice, calls: int = 1
) -> Decimal:
    """An upper bound (USD) for one call shape, rounded **up** to :data:`COST_QUANTUM`.

    ``prompt_bytes`` bounds the prompt tokens (every token is at least one byte), the completion
    is bounded by the declared ``max_output_tokens`` and the prices are the declared
    ``PRICE_TABLE`` entries: the arithmetic is exact ``Decimal`` and the result is never
    presented as a prediction ([G p.32]: the measured cost is read from the provider's reported
    usage after the call).
    """
    prompt_cost = Decimal(prompt_bytes) * Decimal(price.prompt_usd_per_million)
    completion_cost = Decimal(completion_tokens) * Decimal(price.completion_usd_per_million)
    total = (prompt_cost + completion_cost) / Decimal(1_000_000) * calls
    return total.quantize(COST_QUANTUM, rounding=ROUND_CEILING)


@dataclass(frozen=True, slots=True)
class CostPlanLine:
    """One role's call plan: its call count, its prompt size and the priced upper bound."""

    role: str
    calls: int
    prompt_bytes: int | None
    completion_tokens: int
    upper_bound_usd: Decimal | None
    reason: str | None = None

    def text(self) -> str:
        """The line an operator reads (a missing bound carries its reason, never a zero)."""
        if self.upper_bound_usd is None:
            return f"  {self.role}: calls={self.calls} upper_bound=null reason={self.reason}"
        return (
            f"  {self.role}: calls={self.calls} prompt_bytes={self.prompt_bytes} "
            f"completion_tokens<={self.completion_tokens} "
            f"upper_bound={self.upper_bound_usd} {CURRENCY}"
        )


@dataclass(frozen=True, slots=True)
class CostPlan:
    """The pre-call cost plan of one campaign (printed before the first call)."""

    model_id: str
    lines: tuple[CostPlanLine, ...]
    upper_bound_usd: Decimal | None
    reason: str | None
    assumption: str = COST_ASSUMPTION

    def text(self) -> str:
        """The plan as the printed block (the model, the lines and the declared assumption)."""
        lines = [
            f"cost plan (model={self.model_id}, declared prices; an upper bound, "
            "not a prediction):",
            *[line.text() for line in self.lines],
        ]
        if self.upper_bound_usd is None:
            lines.append(f"  total upper bound: null reason={self.reason}")
        else:
            lines.append(f"  total upper bound so far: {self.upper_bound_usd} {CURRENCY}")
        lines.append(f"  assumption: {self.assumption}")
        return "\n".join(lines)


def planned_proposer_prompt(
    *, limits: ProposalLimits, request: ProposerRequest, summary: ProposerContext
) -> Prompt:
    """The exact prompt the proposer will send (built before the call, so the plan is exact).

    The proposer builds its envelope from the request's own ceilings, which this call mirrors; the
    campaign entry asserts that the hash the proposer records equals this prompt's
    (``canonical_prompt_hash``), so a drift between the two is a test failure rather than a silent
    cost misstatement.
    """
    envelope = PromptEnvelope.for_request(
        request,
        limits=replace(
            limits,
            max_hypotheses=request.max_hypotheses,
            max_variants_per_hypothesis=request.max_variants_per_hypothesis,
        ),
        summary=summary,
    )
    return build_prompt(envelope)


def campaign_cost_plan(
    *,
    provider: Provider,
    proposer_prompt: Prompt,
    proposer_completion_tokens: int,
    critic_calls: int,
    critic_prompt_bytes: int | None = None,
    critic_completion_tokens: int = 0,
) -> CostPlan:
    """The priced plan of one campaign's calls, before any of them is made.

    The proposer line is exact (its prompt exists) and carries the proposer's declared attempt cap
    as its call count. The critic line carries the **calls** a campaign can make (at most the
    declared hypothesis ceiling, times the critic's attempt cap) and, once the proposals exist,
    their exact prompt bytes; before the proposer answers, that part of the bound is not computable
    and the line says so (``critic_prompt_bytes=None``) — a missing term is never a zero, and a
    priced line is a bound rather than a floor.
    """
    price = PRICE_TABLE.get(provider.identity.model_id)
    if price is None:
        return CostPlan(
            model_id=provider.identity.model_id,
            lines=(
                CostPlanLine(
                    role="proposer",
                    calls=PROPOSER_ATTEMPTS,
                    prompt_bytes=len(proposer_prompt.system) + len(proposer_prompt.user),
                    completion_tokens=proposer_completion_tokens,
                    upper_bound_usd=None,
                    reason=COST_REASON_NO_PRICE,
                ),
                CostPlanLine(
                    role="critic",
                    calls=critic_calls,
                    prompt_bytes=critic_prompt_bytes,
                    completion_tokens=critic_completion_tokens,
                    upper_bound_usd=None,
                    reason=COST_REASON_NO_PRICE,
                ),
            ),
            upper_bound_usd=None,
            reason=COST_REASON_NO_PRICE,
        )
    proposer_bytes = len(proposer_prompt.system) + len(proposer_prompt.user)
    proposer_bound = upper_bound_usd(
        prompt_bytes=proposer_bytes,
        completion_tokens=proposer_completion_tokens,
        price=price,
        calls=PROPOSER_ATTEMPTS,
    )
    critic_bound: Decimal | None = None
    reason: str | None = "critic_prompt_unknown_until_the_proposals_exist"
    if critic_prompt_bytes is not None:
        critic_bound = upper_bound_usd(
            prompt_bytes=len(CRITIC_SYSTEM_PROMPT) + critic_prompt_bytes,
            completion_tokens=critic_completion_tokens,
            price=price,
            calls=critic_calls,
        )
        reason = None
    return CostPlan(
        model_id=provider.identity.model_id,
        lines=(
            CostPlanLine(
                role="proposer",
                calls=PROPOSER_ATTEMPTS,
                prompt_bytes=proposer_bytes,
                completion_tokens=proposer_completion_tokens,
                upper_bound_usd=proposer_bound,
            ),
            CostPlanLine(
                role="critic",
                calls=critic_calls,
                prompt_bytes=critic_prompt_bytes,
                completion_tokens=critic_completion_tokens,
                upper_bound_usd=critic_bound,
                reason=reason,
            ),
        ),
        upper_bound_usd=None if critic_bound is None else proposer_bound + critic_bound,
        reason=reason,
    )


# ------------------------------------------------------------------------------- the entry
def run_p2_campaign(
    *,
    settings: CampaignSettings,
    site: P2SiteLike,
    config: P2CampaignConfig,
    provider: Provider,
    summary: ProposerContext,
    registry: Registry | None = None,
    arrays_root: Path | None = None,
    seed_manifest: Any | None = None,
    cost_log: Callable[[str], None] | None = None,
    declared: DeclaredVenueBaseline | None = None,
    workers: int = 1,
    cache_dir: Path | None = None,
    campaign_rounds: int = 1,
    reuse_prior_evaluations: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> P2CampaignResult:
    """Run the one bounded campaign through the frozen runner, with the Phase-1 roles.

    Args:
        settings: the frozen settings (spec, code commit, limits, portfolio).
        site: the campaign's world (a real :class:`~aiquant.phase1.site.P2Site`, or a C5
            ``CampaignSite`` for a fixture-scale run).
        config: the campaign's identity, seed, declared seed block and baseline note.
        provider: the model provider; ``FakeProvider`` for every offline run, a live vendor only
            behind the CLI's explicit flag (the P1 discipline).
        summary: the discovery-only summary the proposer receives ([G p.28], PD55).
        registry: the open C1 registry: the campaign row must already exist (``register_campaign``),
            the budget is C1's ledger and the attempts/arrays are written here. Each round's
            attempts and arrays are written **as that round closes** (§22), so a later round's
            refusal leaves every completed round's rows in the log ([G p.26]); the campaign row is
            registered once, before the run. ``None`` runs the campaign unrecorded with a pure
            counter (fixture-scale runs and tests).
        arrays_root: where the per-attempt return arrays are written (required with ``registry``).
        seed_manifest: the frozen 0C manifest, when the seed is claimed to belong to its block.
        cost_log: a sink for the printed cost plan **and** for the one-line-per-evaluation-batch
            progress report (§19.4: the stage, the batch size, the mode and workers actually used
            and the batch's measured seconds — operator evidence, never a record field). The CLI
            passes its stdout; ``None`` is silent.
        cache_dir: the versioned on-disk cache of the world's decision panel ([G p.32]): ``None``
            keeps the cache in-process (the parent builds it once and the fork inherits it), a
            directory persists it for later campaigns on the same world. A hit is byte-identical to
            a cold build; a version, world-digest or payload-digest mismatch rebuilds.
        workers: the requested evaluation workers ([G p.32]: capped by
            ``aiquant.campaigns.parallel.MAX_WORKERS``). The walks are CPU-bound pure Python, so
            ``workers > 1`` publishes the decision panel **once** to shared memory and each
            evaluation's compiled expressions are evaluated over contiguous day chunks in spawned
            workers attached read-only (``specs/shared_eval_design.md``); no Python-object panel or
            world heap is inherited, so memory does not scale with the worker count. Every ledger,
            budget and registry write stays in the parent, in declared order, and the record
            publishes the workers actually used and why (never the requested count alone).
            ``--workers 1`` is the serial reference path.
        declared: the D148 declared venue baseline (the frozen PB5 artefact, built by
            :func:`aiquant.phase1.benchmark.declared_venue_baseline`) **with the grid it covers**.
            The entry hands the series to the runner's ``declared_baseline`` parameter and runs the
            campaign on the covered grid (§13.3), so the declared series takes precedence over the
            in-world construction and the day the artefact does not cover is dropped and recorded
            rather than trimmed inside the runner. ``None`` is the fixture-scale path, where C6-R8's
            in-world series covers the site's own grid.
        campaign_rounds: how many proposal rounds the campaign may run (E-P2-9; §14). One round is
            one proposer call — the same request every round, no mid-campaign feedback — and the
            loop stops on its own rules (the fixed budget, a family whose variants all failed the
            screens, two consecutive empty rounds) before the declared count is spent; the record's
            ``rounds`` block names the rounds that ran and the rule that stopped the campaign. The
            default is ``1``: the one-round path is the certified one, and the caller declares the
            campaign's shape rather than inheriting a bigger number.
        reuse_prior_evaluations: whether a re-drawn specification whose canonical hash the registry
            already holds an evaluation of — at this campaign's own inputs — is recorded as a
            ``duplicate`` reusing that evaluation instead of being walked again (§15; [G p.26]
            "Exact duplicates can reuse a cached evaluation"; [G p.28]'s inherited selection
            history; PD36's like-for-like counting). Default off: the certified path never reuses,
            and the record gains its ``reuse`` block only when the caller declares the option. It
            needs the registry (the memory it consults) and the site's own accounting (the
            campaign's input identity: :func:`campaign_identity`), and it refuses rather than doing
            nothing when either is absent.
        clock: the **declared** wall-clock the runtime/cost actuals are measured with (§16.4;
            [G p.25] "Publish runtime and cost alongside error/power estimates"). Defaults to
            ``time.monotonic``; the repo's own injection pattern (``adapters/http.py``), so a
            measured record is reproducible given its declared clock and a test can assert the
            arithmetic exactly. It is read in the parent only: the proposer/critic wrapper calls,
            the panel build, the campaign's own bounds, and the evaluation batches (passed to the
            runner as its declared timer), never inside a forked worker.

    Raises:
        CampaignError: any runner refusal, ``CAMPAIGN_COUNT_MISMATCH`` when the registry's counts
            disagree with the runner's (PD36: the headline N is read from the registry), or
            ``REUSE_PRIOR_EVALUATIONS_MISSING`` when the reuse option is declared without the
            registry and the identity it must resolve against (§15).
    """
    settings.require_frozen()
    limits = ProposalLimits.from_spec(settings.spec)
    request = ProposerRequest(
        campaign_id=config.campaign_id,
        world_id=site.world_id,
        seed=config.seed,
        max_hypotheses=settings.max_hypotheses,
        max_variants_per_hypothesis=settings.max_variants_per_hypothesis,
        feedback=_feedback(settings.spec),
    )
    prompt = planned_proposer_prompt(limits=limits, request=request, summary=summary)
    proposer = LlmProposer(
        provider,
        limits,
        seed=config.seed,
        summary=summary,
        max_output_tokens=PROPOSER_MAX_OUTPUT_TOKENS,
    )
    # the critic judges `dependent_on_unavailable_inputs` against the same declared vocabularies
    # the proposer's request publishes (critique request schema v2; the polarity/vocabulary fix,
    # `docs/phase1_llm_proposer.md` section 12)
    critic = LlmCritic(
        provider,
        checks=limits.critic_checks,
        seed=config.seed,
        readable_fields=limits.readable_fields,
        window_grid_days=limits.window_grid_days,
    )
    registry_budget: RegistryBudget | None = (
        None
        if registry is None
        else RegistryBudget.open(registry, config.campaign_id, settings.spec)
    )
    budget: BudgetAuthority = (
        InMemoryBudget(ceiling=settings.unique_evaluations_max)
        if registry_budget is None
        else registry_budget
    )
    # §15: the prior-evaluation memory. It is built here — before the campaign — because the
    # identity it compares against is the campaign's own (the same cells the receipt will carry) and
    # because every resolution must happen in the parent, before a batch is dispatched. Declaring
    # the option without a registry, or on a site that carries no panel accounting, refuses: an
    # option that cannot do what it declares is never silently dropped.
    prior_evaluations: RegistryPriorEvaluations | None = None
    if reuse_prior_evaluations:
        if registry is None:
            raise CampaignError(
                "reuse_prior_evaluations needs the registry: the prior evaluations it reuses are "
                "C1's attempt ledger and its campaign receipts, so without one there is no memory "
                "to resolve against (specs/p2_design.md section 15; [G p.26])",
                CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING,
            )
        if not isinstance(site, P2Site):
            raise CampaignError(
                "reuse_prior_evaluations needs the site's own panel accounting: the input "
                "identity the guard compares (the pinned sources, the five release digests, the "
                "world id and hash) is read from it, so a fixture-scale site that carries none "
                "cannot prove a like-for-like prior evaluation (specs/p2_design.md section 15)",
                CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING,
            )
        prior_evaluations = RegistryPriorEvaluations(
            registry,
            campaign_identity(site=site, spec=settings.spec, spec_path=settings.spec_path),
        )

    def round_plan(round_index: int) -> CostPlan:
        """One round's priced plan ([G p.29]: the licence to spend is priced before it is spent).

        Built before **that round's** proposer call (§14), so an operator watching a multi-round
        campaign sees what each round may cost before it is asked for. The proposer line is exact
        (its prompt exists) and the critic line carries the reviews a round can make — the
        hypothesis ceiling times the critic's re-ask cap, its prompt bytes unknown until the
        proposals exist.
        """
        return campaign_cost_plan(
            provider=provider,
            proposer_prompt=prompt,
            proposer_completion_tokens=PROPOSER_MAX_OUTPUT_TOKENS,
            # the ceiling a campaign round can spend on reviews: the hypothesis ceiling times the
            # critic's re-ask cap ([G p.28]'s ceiling is the reviews; every attempt is a call)
            critic_calls=settings.max_hypotheses * CRITIC_ATTEMPTS,
            critic_completion_tokens=critic.max_output_tokens,
        )

    def round_note(round_index: int) -> str:
        """The printed round marker: which round this plan is, and what the budget reports now."""
        return f"round {round_index} of {campaign_rounds}: {_budget_line(budget)}"

    logged_critic = _LoggedCritic(critic, log=cost_log, provider=provider)
    logged_proposer = _LoggedProposer(
        proposer,
        log=cost_log,
        plan=round_plan,
        note=round_note,
        clock=clock,
        # how many reviews have completed when a round's call happens: the review bounds are priced
        # as the reviews occur, in round order, and this is what attributes them to their round
        reviews=lambda: len(logged_critic.upper_bounds),
    )
    logged: Critic = logged_critic
    # the campaign's grid: the site's own decisions, or the declared baseline's covered days
    grid = site.decisions if declared is None else declared.decisions
    world = site.world()
    # the candidate-independent primitive, built once for this world ([G p.32]): the fork pool
    # inherits it, later campaigns on the same world reuse it from disk, and the record publishes
    # what was reused (never a stale hit: a version/world/payload mismatch rebuilds)
    panel_cache = PanelCache(cache_dir=cache_dir)
    panel_started = clock()
    panel = panel_cache.load_or_build(world)
    panel_seconds = clock() - panel_started
    # §22: each completed round's attempts and arrays are written **as that round closes**, not
    # once after the loop. A later round's refusal (the measured P1-REAL-0014) must not discard a
    # completed round's rows: [G p.26] "every attempt remains in the log". The runner hands each
    # round's execution to this callback before the next round's proposer call, so the rows survive
    # the refusal; nothing is written twice (the success path has no second, aggregate write).
    round_recordings: list[TrialRecording] = []
    round_recorder: Callable[[CampaignExecution], None] | None = None
    if registry is not None and registry_budget is not None:
        if arrays_root is None:
            raise CampaignError(
                "a recorded campaign writes its evaluated candidates' return arrays, so "
                "arrays_root is required with a registry (C6-R11: the caller records the attempts)",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        # bound to locals: the closure writes through the same registry and root the campaign uses
        recorded_registry: Registry = registry
        arrays_path: Path = arrays_root

        def _record_round(execution: CampaignExecution) -> None:
            """Write one completed round's attempt rows, lifecycle events and return arrays."""
            round_recordings.append(
                record_campaign_trials(
                    registry=recorded_registry,
                    execution=execution,
                    context=world.context,
                    settings=settings,
                    arrays_root=arrays_path,
                    calendar_version=config.calendar_version,
                )
            )

        round_recorder = _record_round
    campaign_started = clock()
    # The panel is published **once** for this campaign (specs/shared_eval_design.md §3): its exact
    # columns become one shared block, and every evaluation's day chunks attach read-only. Spawned
    # workers inherit no Python panel or world heap, so the worker count no longer scales memory
    # ([G p.32]). ``--workers 1`` publishes nothing: the serial reference path runs unchanged.
    shared_panel: SharedPanel | None = None
    if worker_cap(workers) > 1:
        shared_panel = SharedPanel.from_build(panel)
    try:
        outcome = run_campaign(
            settings=settings,
            campaign_id=config.campaign_id,
            seed=config.seed,
            expected_block=config.expected_block,
            design=site.design,
            world=world,
            manifest=site.manifest,
            world_root=site.root,
            decisions=grid,
            return_days=grid,
            proposer=logged_proposer,
            budget=budget,
            seed_manifest=seed_manifest,
            declared_baseline=None if declared is None else declared.baseline,
            declared_baseline_note=config.declared_baseline_note,
            critic=logged,
            critic_evidence=_CriticEvidence(critic, config.campaign_id),
            workers=workers,
            panel=panel,
            rounds=campaign_rounds,
            reuse_prior_evaluations=reuse_prior_evaluations,
            prior_evaluations=prior_evaluations,
            timer=clock,
            # the operator's batch progress lines go through the same sink as the cost plan (§19.4):
            # evidence only, never a record field, so the record's bytes do not depend on this sink
            progress=cost_log,
            round_recorder=round_recorder,
            shared_panel=shared_panel,
        )
    finally:
        if shared_panel is not None:
            shared_panel.close()
    campaign_finished = clock()
    campaign_seconds = campaign_finished - campaign_started
    _record_grid_and_limits(
        outcome.record,
        world=world,
        site_decisions=site.decisions,
        grid=grid,
        declared=declared,
    )
    # why every proposal left the pipeline, in the record the operator's decision will cite: a
    # campaign whose candidates never reached an evaluation says so with its codes, not with zeros
    outcome.record["pipeline_exits"] = dict(pipeline_exits(outcome.execution))
    # and what every failed evaluation said (its instrument/day for a missing observation): the
    # exit map names the class, this names the evidence
    outcome.record["evaluation_failures"] = [
        dict(row) for row in evaluation_failures(outcome.execution)
    ]
    # the refusal evidence, one list per stage (§18.1): the exit map names the class, these name
    # what the grammar refused (its own typed code and detail) and what the feasibility screen
    # refused (its code and its instrument-and-day detail). Each key is written **only when a
    # refusal fired**: a campaign that refused nothing keeps the certified record's key set, byte
    # for byte (the D158 precedent).
    refusals = compile_refusals(outcome.execution)
    if refusals:
        outcome.record["compile_refusals"] = [dict(row) for row in refusals]
    screen_refusals = feasibility_refusals(outcome.execution)
    if screen_refusals:
        outcome.record["feasibility_refusals"] = [dict(row) for row in screen_refusals]
    # the primary test's own evidence (§21; [G p.23] "report all gate outcomes"; [G p.36] "every
    # reported return must connect to ... a recorded selection history"): the numbers behind the
    # stage's counts. Written **only by this entry** and only when a candidate reached the test -
    # the runner writes nothing, so the certified fixture and phase records stay byte-identical
    # (the §18.1 pattern, and the reason the gate is the caller's supply, never `reaching > 0`).
    primary_evidence = primary_test_evidence(outcome.execution)
    if primary_evidence:
        outcome.record["primary_test_evidence"] = [dict(row) for row in primary_evidence]
    # how the evaluations ran ([G p.32]): the workers actually used, the mode and the reason —
    # never a requested parallelism dressed up as an exercised one
    workers_evidence = dict(workers_block(outcome.execution))
    outcome.record["workers"] = dict(workers_evidence)
    outcome.record["cache"] = dict(panel_cache_block(panel_cache, world))
    # the measured runtime and cost, beside the error/power estimates (§16.4; [G p.25] "Publish
    # runtime and cost alongside error/power estimates"; [G p.32]'s measurement list). Only values
    # change: the record's key set is what the runner wrote (`runtime_cost` was null there).
    model_cost, cost_reason = _combined_cost(proposer, critic)
    outcome.record["runtime_cost"] = runtime_cost_block(
        execution=outcome.execution,
        campaign_seconds=campaign_seconds,
        per_round_seconds=_round_seconds(logged_proposer, campaign_finished),
        panel_seconds=panel_seconds,
        proposer_prompt_bytes=len(prompt.system) + len(prompt.user),
        proposer_recording=proposer.last_recording,
        critic=critic,
        critic_prompt_bytes=logged_critic.prompt_bytes,
        critic_upper_bounds=logged_critic.upper_bounds,
        critic_reasons=logged_critic.reasons,
        plans=logged_proposer.plans,
        reviews_before=logged_proposer.reviews_before,
        model_cost=model_cost,
        cost_reason=cost_reason,
        workers=workers_evidence,
    )
    # the reuse declaration's own evidence (§15): the runner wrote the block (what was reused and
    # where the evidence lives); the phase-1 entry adds the resolver's own **miss breakdown** after
    # the run (§16.5) — the three reasons zero reuse could not tell apart before.
    if reuse_prior_evaluations and prior_evaluations is not None:
        reuse_evidence = outcome.record.get("reuse")
        if isinstance(reuse_evidence, dict):
            reuse_evidence["misses"] = dict(prior_evaluations.misses())
    record_path, record_sha256 = write_campaign_record(
        outcome.record, directory=campaign_directory(site.root)
    )
    recording: TrialRecording | None = None
    if registry is not None and registry_budget is not None:
        # §22: the rounds were written as they closed; the success path writes nothing again. Each
        # recording is exactly one round's, so the totals are their sum — and the check below is the
        # accounting's own: no completed round may be missing from the log, and none is written
        # twice. A single-round campaign's aggregate is that round's own object field for field, so
        # the comparison covers both shapes (``round_executions`` is filled only for several
        # rounds).
        runner_rounds = outcome.execution.round_executions or (outcome.execution,)
        if len(round_recordings) != len(runner_rounds):
            raise CampaignError(
                f"{ACCOUNTING_MISMATCH_REASON}: the runner completed {len(runner_rounds)} rounds "
                f"and the registry received {len(round_recordings)} round recordings; every "
                "completed round's attempts must remain in the log ([G p.26])",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        recording = TrialRecording(
            attempt_rows=sum(item.attempt_rows for item in round_recordings),
            array_pointers=sum(item.array_pointers for item in round_recordings),
            # the campaign's counts read once from the registry after its last round — the same
            # read the single-shot path made after its one write
            counts=registry_counts(registry, config.campaign_id),
        )
        # like with like: the runner's count is the distinct specifications it handed to the
        # evaluator -- failed ones included ([G p.26]/C6-R3) -- and the registry's own
        # `unique_evaluated_specifications` is the same thing read back from the attempt ledger
        # (distinct canonical hashes that recorded a `running` transition). The comparison is what
        # catches a specification that ran but was never recorded (§13.10's neighborhood defect).
        require_registry_counts(
            registry_count=recording.counts.unique_evaluated_specifications,
            runner_count=outcome.execution.counts.unique_evaluations_used,
        )
    cost, cost_reason = _combined_cost(proposer, critic)
    return P2CampaignResult(
        outcome=outcome,
        budget_authorized=0 if registry_budget is None else int(registry_budget.authorized),
        registry=recording,
        model_cost_per_campaign=cost,
        cost_reason=cost_reason,
        record_path=record_path,
        record_sha256=record_sha256,
    )


#: The record's file name inside the campaign's own directory (beside ``world/``).
RECORD_FILE: Final = "record.json"
#: The real site's world root's name: the record lands in its parent (the campaign's directory).
WORLD_ROOT_NAME: Final = "world"
#: The stage labels of :func:`pipeline_exits` (the pipeline's exits, in the order it reaches them).
#: ``hypothesis_ceiling_refused`` is the driver's own first refusal (§16.1; [G p.28]'s hard total
#: ceiling): the round's draw admitted only its remaining room and refused the tail before the
#: critic, so the tail is classified here rather than silently missing from the map.
EXIT_STAGES: Final[tuple[str, ...]] = (
    "hypothesis_ceiling_refused",
    "compile_refused",
    "admission",
    "duplicate",
    "pre_evaluation_refused",
    "evaluation_failed",
    "feasibility_screen",
    "cost_screen",
    "neighborhood_screen",
    "kept",
)


def pipeline_exits(execution: CampaignExecution) -> Mapping[str, int]:
    """Every proposal's exit from the frozen pipeline, counted by ``stage:code``.

    The [G p.28] stopping rules and the [G p.26] counts say *how many* candidates left; this says
    **why**, one classification per proposal, from the pipeline's own outcomes — so an operator
    staring at a campaign with zero evaluations sees which gate refused the candidates (the declared
    hypothesis ceiling before anything else, a compile refusal, the propose-stage critic, the PD52
    slot cap at admission, the C6-R10 pre-evaluation check, a raised evaluation, or a screen's
    reason code). Every proposal that reached the pipeline is classified exactly once, and the
    proposals the **declared hypothesis ceiling** refused are classified beside them under
    ``hypothesis_ceiling_refused`` (§16.1) — so the map's total is the pipeline's own proposal count
    plus the ceiling's refusals, and the critic stage's and the family stop's refusals (which never
    reach the pipeline) are counted in the record's ``critic`` block and the round rows. A code the
    pipeline did not record is named ``code_not_recorded`` rather than silently folded into a zero.
    """
    counts: dict[str, int] = {}

    def bump(stage: str, code: str | None) -> None:
        key = f"{stage}:{code or 'code_not_recorded'}"
        counts[key] = counts.get(key, 0) + 1

    for _attempt_id in execution.ceiling_refused:
        bump("hypothesis_ceiling_refused", HYPOTHESIS_CEILING_REACHED)
    for candidate in execution.candidates:
        if not candidate.compiled:
            bump("compile_refused", candidate.refused_code)
        elif candidate.duplicate_of is not None:
            bump("duplicate", "reused_an_evaluated_specification")
        elif candidate.evaluation is None:
            if candidate.feasibility is not None and not candidate.feasibility.passed:
                # PD52's slot cap is an admission rule (specs/p2_design.md section 24): an over-cap
                # declaration is refused before any authorization, so it gets its own stage rather
                # than being folded into the screen's pre-evaluation exits
                if candidate.feasibility.code == NEIGHBORHOOD_SIZE_EXCEEDED:
                    bump("admission", candidate.feasibility.code)
                else:
                    bump("pre_evaluation_refused", candidate.feasibility.code)
            else:
                bump("evaluation_failed", candidate.refused_code)
        elif candidate.feasibility is not None and not candidate.feasibility.passed:
            bump("feasibility_screen", candidate.feasibility.code)
        elif candidate.cost is not None and not candidate.cost.passed:
            bump("cost_screen", candidate.cost.code)
        elif candidate.neighborhood is not None and not candidate.neighborhood.passed:
            bump("neighborhood_screen", candidate.neighborhood.code)
        else:
            bump(
                "kept",
                "frozen_for_validation"
                if candidate.frozen_for_validation
                else ("reached_the_primary_test" if candidate.adjusted_p is not None else None),
            )
    return counts


def panel_cache_block(cache: PanelCache, world: Any) -> Mapping[str, object]:
    """The decision-panel cache's provenance for one run (see :class:`PanelCache`)."""
    return dict(cache.block(world))


def workers_block(execution: CampaignExecution) -> Mapping[str, object]:
    """How one campaign's evaluations ran: the workers used, the mode and the reason ([G p.32]).

    ``workers`` is the largest evaluation parallelism that actually ran (the day-chunk count on
    the shared-panel path, the fork pool's size on the reference path), ``mode`` is
    ``shared_panel_day_chunks`` when the shared panel's day chunks ran and ``fork_pool`` when the
    C6 pool did, and ``reason`` names why the serial reference path was kept
    (``worker_cap_is_one``, ``a_single_evaluation_has_no_pool`` or
    ``a_feature_cache_is_parent_state``). The cap is the declared host-local ceiling, published so
    a reader sees the bound the count sits under.
    """
    return {
        "workers": execution.workers,
        "mode": execution.workers_mode,
        "reason": execution.workers_reason,
        "cap": MAX_WORKERS,
    }


def evaluation_failures(
    execution: CampaignExecution,
) -> tuple[Mapping[str, str | None], ...]:
    """What every failed evaluation said, one row per candidate that did not complete.

    ``pipeline_exits`` names the exit's **class** (``evaluation_failed:MissingObservationError``);
    this names the **evidence**: the raised evaluation's own message, which says what was missing
    (its instrument and day) or which rule refused it — the P1-REAL-0003 lesson, where the record
    could say only that two candidates died of a missing observation, not of what. Rows are sorted
    by attempt id, and a candidate that completed carries no row (its evidence is its result).

    Only an attempt that **ran and did not complete** carries failure evidence: a candidate that
    failed to compile is ``compile_refused`` in the exits and carries its own evidence row in
    :func:`compile_refusals` (its code is the compiler's, not an evaluation's), a candidate the
    feasibility screen refused carries :func:`feasibility_refusals`'s row, and a duplicate — an
    in-campaign one reusing its first instance's evaluation, or a specification whose prior
    evaluation a reuse-enabled campaign took (§15) — ran nothing at all, so it must not be published
    as a failed evaluation with no code and no detail.
    """
    rows = [
        {
            "attempt_id": candidate.attempt_id,
            "family": candidate.family,
            "canonical_hash": candidate.canonical_hash,
            "code": candidate.refused_code,
            "detail": candidate.refused_detail,
        }
        for candidate in execution.candidates
        if candidate.compiled
        and candidate.duplicate_of is None
        and candidate.evaluation is None
        and _reached_the_evaluator(candidate)
    ]
    return tuple(sorted(rows, key=lambda row: str(row["attempt_id"])))


def compile_refusals(
    execution: CampaignExecution,
) -> tuple[Mapping[str, str | None], ...]:
    """What every program the grammar refused said, one row per refused proposal.

    ``pipeline_exits`` names the exit's class (``compile_refused:DslRefusalError``); this names the
    **evidence**: the DSL's own typed refusal code where the compiler exposes one
    (``screen.dsl_refusal_code``: a ``DslRefusalError``'s frozen ``RefusalCode``, else the
    exception's own class name) and the refusal's own message (``screen.dsl_refusal_detail``) — the
    P1-REAL-0008 lesson, where four of eight proposals failed to compile and the record could say
    only that four did, naming neither the grammar's code nor the detail (§18.1). Rows are sorted
    by attempt id; a candidate that compiled carries no row.

    The exit map is deliberately untouched: its ``compile_refused:<code>`` key keeps the exception
    class name the frozen pipeline always published, and the grammar's own code travels here.
    """
    rows = [
        {
            "attempt_id": candidate.attempt_id,
            "family": candidate.family,
            "code": candidate.refused_dsl_code or candidate.refused_code,
            "detail": candidate.refused_detail,
        }
        for candidate in execution.candidates
        if not candidate.compiled
    ]
    return tuple(sorted(rows, key=lambda row: str(row["attempt_id"])))


def feasibility_refusals(
    execution: CampaignExecution,
) -> tuple[Mapping[str, str | None], ...]:
    """What every candidate the feasibility screen refused said, one row per candidate.

    [G p.29]'s reject list (insufficient valid history, impossible orders, unidentified return
    sources, unresolved terminal positions, excessive concentration, reliance on an unavailable
    input) is applied by ``campaigns.screen.feasibility_screen``, whose own ``detail`` names what
    the screen saw — for ``unresolved_terminal_positions`` the held instruments **and the day** each
    was held unpriced (the §18.2 extension). The exits map distinguishes the two places the screen
    runs (``pre_evaluation_refused:<code>`` before a walk, ``feasibility_screen:<code>`` after one);
    this list publishes the screen's own code and detail for both, so a reader never has to rebuild
    a campaign's world by hand to learn *why* its candidates were refused — the P1-REAL-0008 chain,
    where every evaluated candidate died on ``unresolved_terminal_positions`` with no evidence in
    the record.

    The list also carries the **admission** refusal (§24): a candidate whose declared PD52
    neighborhood exceeds ``neighborhood_max_slots`` is refused before any evaluation, and its
    ``feasibility`` outcome holds the deterministic detail (the declared windows and parameters, the
    constructed count and the cap). It is a pre-evaluation refusal of the same shape — ``proposed ->
    invalid`` with its canonical hash — so it belongs in the same evidence list; only the exit map
    separates it (``admission:neighborhood_size_exceeded``). Rows are sorted by attempt id; a
    candidate the screen passed carries no row.
    """
    rows = [
        {
            "attempt_id": candidate.attempt_id,
            "family": candidate.family,
            "code": None if candidate.feasibility is None else candidate.feasibility.code,
            "detail": None if candidate.feasibility is None else candidate.feasibility.detail,
        }
        for candidate in execution.candidates
        if candidate.feasibility is not None and not candidate.feasibility.passed
    ]
    return tuple(sorted(rows, key=lambda row: str(row["attempt_id"])))


#: The primary test's two decisions in the record's own vocabulary (the two count keys the stage
#: row publishes): a Holm rejection freezes the candidate for validation, everything else is
#: ``not_rejected`` ([G p.23]'s one declared family-wise test; §21).
PRIMARY_DECISION_NOT_REJECTED: Final = "not_rejected"
PRIMARY_DECISION_FROZEN_FOR_VALIDATION: Final = "frozen_for_validation"


def primary_test_evidence(
    execution: CampaignExecution,
) -> tuple[Mapping[str, object], ...]:
    """The declared primary test's own numbers, one row per candidate that reached it.

    The record's ``stages`` row names the counts (``reaching``, ``family_size_m``,
    ``not_rejected``, ``frozen_for_validation``) and ``candidate_level_pass_rates`` names the rate,
    but neither carries the values behind them: P1-REAL-0009's ``0/3`` says three candidates
    reached the test and none survived, and cannot say **how close** any came ([G p.23] "report all
    gate outcomes"; [G p.36] "every reported return must connect to a known data version, a
    permitted decision, an actual simulated holding and a recorded selection history"). This list is
    that evidence, shaped like the refusal lists of §18.1: one row per candidate, sorted by
    ``attempt_id``, each row carrying the candidate's identity (``attempt_id``, ``family``,
    ``canonical_hash``), the **raw** one-sided p-value and the **Holm-adjusted** p-value — the
    decision function's own exact rationals, rendered by :func:`aiquant.runs.numbers.fraction_text`,
    the record's ``"1/20"`` form — the decision in the stage's vocabulary, and the family size ``m``
    the correction was computed over.

    The p-values are the report's own objects (:class:`~aiquant.search.stats.primary.HolmOutcome`),
    never re-derived here: the raw p is ``p_value`` and the adjusted p is ``adjusted``. The decision
    mirrors the pipeline's own freeze rule exactly (a rejection **and** an adjusted p at or below
    the declared one-sided alpha). The decision is the **test's** verdict: the shortlist cap
    (stage 7) is a later stage and may hold a frozen candidate, exactly as the existing stage counts
    already record. A campaign whose candidates never reached the test has no report, so this
    returns ``()`` and the caller writes no key (presence is the evidence).

    Each pipeline call's report is joined to **that call's own** candidates
    (``execution.primary_reports``), so a multi-round campaign records every round that reached the
    test -- the shape P1-REAL-0009 ran (three rounds, the test in the first) and the reason a join
    by hash against the aggregate candidate tuple would not do: a fresh round's ledger can evaluate
    a specification an earlier round already tested, and the two attempts are two rows. Within one
    report a canonical hash names exactly one tested candidate (the evaluated, non-duplicate
    occurrence); a hash the report does not name carries no row.

    Raises:
        CampaignError: the report names a candidate the call's candidates do not carry
            (``CAMPAIGN_COUNT_MISMATCH``): the evidence would otherwise silently drop a tested
            hypothesis.
    """
    rows: list[dict[str, object]] = []
    for report, candidates in execution.primary_reports:
        by_hash = {
            candidate.canonical_hash: candidate
            for candidate in candidates
            if candidate.canonical_hash is not None
            and candidate.duplicate_of is None
            and candidate.evaluation is not None
        }
        for outcome in report.outcomes:
            candidate = by_hash.get(outcome.candidate)
            if candidate is None:  # pragma: no cover - the report names its own tested family
                raise CampaignError(
                    f"the primary test's report names {outcome.candidate}, which the campaign's "
                    "execution does not carry: the evidence and the counts would disagree",
                    CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
                )
            adjusted = Fraction(outcome.adjusted)
            frozen = outcome.decision == DECISION_REJECTED and adjusted <= report.alpha
            rows.append(
                {
                    "attempt_id": candidate.attempt_id,
                    "family": candidate.family,
                    "canonical_hash": outcome.candidate,
                    "p_value": fraction_text(Fraction(outcome.p_value)),
                    "holm_adjusted_p": fraction_text(adjusted),
                    "decision": (
                        PRIMARY_DECISION_FROZEN_FOR_VALIDATION
                        if frozen
                        else PRIMARY_DECISION_NOT_REJECTED
                    ),
                    "family_size_m": report.family_size,
                }
            )
    return tuple(sorted(rows, key=lambda row: str(row["attempt_id"])))


def write_campaign_record(record: Mapping[str, Any], *, directory: Path) -> tuple[Path, str]:
    """Write the campaign record into ``directory`` and return ``(path, sha256)``.

    The [G p.26] reproducibility receipt is the registry's half of the evidence; this is the
    campaign's own half, and the caller places it beside the world the campaign ran on (the real
    site writes ``data/reports/phase1/<campaign_id>/record.json`` next to ``world/``;
    :func:`campaign_directory` resolves that for either site shape). The bytes written are the
    record's canonical JSON — **exactly** the bytes the printed SHA-256 is taken over — so a reader
    can re-hash the file and compare it with what the operator saw, and the record's own
    ``world_root``/``tables_hash`` link it to the tables and to the receipt's decision table.
    """
    text = canonical_json(dict(record))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / RECORD_FILE
    path.write_text(text, encoding="ascii")
    return path, hashlib.sha256(text.encode("ascii")).hexdigest()


def campaign_directory(root: Path) -> Path:
    """The campaign's own directory for a site whose tables live at ``root``.

    The real P2 site's root is ``<out_dir>/<campaign_id>/world``, so the record lands in
    ``<out_dir>/<campaign_id>`` — beside ``world/``, which is what the evidence artifact is. A
    fixture-scale site keeps its tables directly in its root, so the record lands there, with the
    world it describes.
    """
    return root.parent if root.name == WORLD_ROOT_NAME else root


# ------------------------------------------------------------------- the grid and the limits
def _record_grid_and_limits(
    record: dict[str, Any],
    *,
    world: WorldTables,
    site_decisions: tuple[str, ...],
    grid: tuple[str, ...],
    declared: DeclaredVenueBaseline | None,
) -> None:
    """Write the record's ``baseline.grid`` and ``limits`` blocks (one source, no drift).

    The grid block is the declared baseline's own deviation record (the covered intersection and
    the days the ruling drops, §13.3) or, with no declared series, the statement that the in-world
    series covers the campaign's own grid — ``None`` with a reason, never an empty grid. The limits
    block carries the controller's accepted, bounded deviations (E-P2-4, E-P2-6, E-P2-7) beside a
    reference to that same grid block, so the two can never disagree.
    """
    grid_block: Mapping[str, object] = (
        {
            "rule": "the campaign's own decision grid (the in-world C6-R8 series covers it)",
            "decision_grid_days": len(site_decisions),
            "campaign_return_days": len(grid),
            "dropped_days": [],
            "dropped_reason": None,
            "artefact_grid": None,
            "artefact_items": None,
            "declared_baseline": None,
            "declared_baseline_reason": (
                "no_declared_series_was_passed: the fixture-scale path uses C6-R8's in-world "
                "series, which is defined on the campaign's own grid"
            ),
        }
        if declared is None
        else {
            **declared.grid_mapping(decision_grid_days=len(site_decisions)),
            "declared_baseline": declared.baseline.source,
            "declared_baseline_reason": None,
        }
    )
    record["baseline"]["grid"] = dict(grid_block)
    record["limits"] = campaign_limits(world=world, grid_block=grid_block)


def campaign_limits(*, world: WorldTables, grid_block: Mapping[str, object]) -> dict[str, object]:
    """The record's ``limits`` block: the deviations the controller accepted as bounded.

    Each is a *recorded* deviation, not a licence: the term rows say what the code does, why, and
    what changing it would take. The execution terms are **read from the loaded world**
    (``WorldTables.terms``, the certified construction's own declared constants), never restated as
    literals, and a value that does not exist is ``None`` with its reason.
    """
    names = world.instrument_ids()
    if names:
        terms = world.terms(names[0])
        terms_block: Mapping[str, object] = {
            "instrument": terms.instrument_id,
            "lot_step": str(terms.lot_step),
            "tick_size": str(terms.tick_size),
            "min_notional": str(terms.min_notional),
            "funding_interval_hours": terms.funding_interval_hours,
            "source": EXECUTION_TERMS_SOURCE,
            "reason": EXECUTION_TERMS_REASON,
        }
    else:  # pragma: no cover - a campaign's world always declares at least one instrument
        terms_block = {
            "instrument": None,
            "lot_step": None,
            "tick_size": None,
            "min_notional": None,
            "funding_interval_hours": None,
            "source": EXECUTION_TERMS_SOURCE,
            "reason": "the_world_declares_no_instrument_to_size",
        }
    return {
        "terminated_instruments": {
            "reason_code": TERMINATED_REASON_CODE,
            "accepted": True,
            "reading": TERMINATED_READING,
        },
        "measured_slice": {
            "value": None,
            "reason": MEASURED_SLICE_REASON,
        },
        "execution_terms": terms_block,
        "baseline_grid": dict(grid_block),
    }


def _combined_cost(proposer: LlmProposer, critic: LlmCritic) -> tuple[Decimal | None, str | None]:
    """Both roles' measured model cost, or ``None`` with the reason one of them is unknown.

    The total is the [G p.32] ``model_cost_per_campaign``: a **measured** value (the providers'
    reported usage priced by the declared table), never the pre-call bound. A partial total is never
    published as a total, so one unknown role makes the whole value null with the reason that role
    recorded.
    """
    recording = proposer.last_recording
    proposer_cost = None if recording is None else recording.cost_estimate
    proposer_reason = None if recording is None else recording.cost_reason
    critic_cost = critic.ledger.cost_estimate
    critic_reason = critic.ledger.cost_reason
    if proposer_cost is None or critic_cost is None:
        return None, proposer_reason or critic_reason
    return proposer_cost + critic_cost, None


def _feedback(spec: SearchSpec) -> FeedbackPayload:
    """The runner's own recorded feedback payload (never a second, drifting declaration)."""
    recorded = declared_feedback(spec)
    raw_content = recorded["content"]
    content = tuple(str(item) for item in raw_content) if isinstance(raw_content, Sequence) else ()
    return FeedbackPayload(
        frequency=str(recorded["frequency"]),
        content=content,
        validation_feedback_to_proposer=str(recorded["validation_feedback_to_proposer"]),
    )


# ------------------------------------------------------------------- the runtime/cost actuals
#: Why a [G p.32] term has no value in the runtime/cost block: this campaign path does not measure
#: it (a term that cannot be measured is omitted with its reason, never filled with a zero, §16.4).
NOT_MEASURED_BY_THIS_PATH: Final = "this_campaign_path_does_not_measure_this_term"
#: Why ``seconds_per_evaluation`` has no value: the campaign evaluated nothing, so the denominator
#: the [G p.32] second is defined per does not exist (an empty denominator is never zero).
NO_EVALUATION_MEASURED: Final = "no_evaluation_ran_so_there_is_no_per_evaluation_second"
#: Why the USD upper bound has no total: no round was priced at all (a campaign always makes at
#: least one proposer call before a record is built, so this is a guard rather than a case; a null
#: total never stands without its reason).
NO_ROUND_WAS_PRICED: Final = "no_round_was_priced"
#: How wall seconds are rendered: a decimal string at six places (a measurement, not a float repr).
SECONDS_DECIMAL_PLACES: Final = 6


def _seconds(value: float) -> str:
    """One measured wall time as the block's own rendering (six decimal places, never a repr)."""
    return f"{value:.{SECONDS_DECIMAL_PLACES}f}"


def _round_seconds(logged: _LoggedProposer, campaign_finished: float) -> tuple[float, ...]:
    """The per-round wall intervals of one campaign (§16.4).

    A round's interval runs from its own proposer call to the next round's call; the last round's
    ends at the campaign's end. All the boundaries are **readings of the same declared clock**
    (``called_at`` are absolute readings, and ``campaign_finished`` is the closing one), so every
    interval is a difference of two readings. The intervals therefore start after the pre-loop work
    (the declared baseline's resolution, the panel) and do not sum to the campaign's elapsed seconds
    — both numbers are published and neither is presented as the other.
    """
    if not logged.called_at:
        return ()
    boundaries = [*logged.called_at, campaign_finished]
    return tuple(
        boundaries[index + 1] - boundaries[index] for index in range(len(logged.called_at))
    )


def _role_block(
    *,
    calls: int,
    prompt_bytes: int | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    tokens_reason: str | None,
    reattempts: int,
    refused_calls: int | None,
    usd: Decimal | None,
    usd_reason: str | None,
) -> dict[str, object]:
    """One role's measured call block (counts, exact prompt bytes, reported usage and its cost).

    Every nullable term travels with its own reason (the record's ``prompt_hash``/
    ``prompt_hash_reason`` pattern): a provider that reported no usage, or a model with no declared
    price, is recorded as such and never as a zero.
    """
    return {
        "calls": calls,
        "prompt_bytes": prompt_bytes,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "tokens_reason": tokens_reason,
        "reattempts": reattempts,
        "refused_calls": refused_calls,
        "usd_measured": None if usd is None else str(usd),
        "usd_reason": usd_reason,
    }


def runtime_cost_block(
    *,
    execution: CampaignExecution,
    campaign_seconds: float,
    per_round_seconds: Sequence[float],
    panel_seconds: float,
    proposer_prompt_bytes: int,
    proposer_recording: Any | None,
    critic: LlmCritic,
    critic_prompt_bytes: Sequence[int | None],
    critic_upper_bounds: Sequence[Decimal | None],
    critic_reasons: Sequence[str | None],
    plans: Sequence[CostPlan],
    reviews_before: Sequence[int],
    model_cost: Decimal | None,
    cost_reason: str | None,
    workers: Mapping[str, object],
) -> dict[str, object]:
    """The record's ``runtime_cost`` block: the measured terms, and only measured terms (§16.4).

    [G p.25]: "Publish runtime and cost alongside error/power estimates"; [G p.32]: "Measure
    evaluation seconds, memory peak, failed-job rate and model cost per campaign". Every value here
    is read from the run's own objects — the declared clock's readings, the roles' recorded calls
    and reported usage, the printed plans' own upper bounds, the execution's counts and its measured
    evaluation seconds — so a term this path does not measure is ``null`` with its reason and never
    a zero. The evaluation ceiling and the budget authority are *not* duplicated here; the
    campaign's own `budget` block is their record.

    The USD upper bound is the sum of the **plans' own numbers**: each round's proposer line bound
    (the plan's exact line, priced over the role's declared re-ask cap) plus each review's critic
    bound, attributed to its round by the review count at that round's call. A round whose bound is
    not computable (no declared price) is ``null`` with the plan's own reason, and the total is
    ``null`` with that reason too — a partial total is never published as a total.

    Args:
        execution: the campaign's aggregate execution (the counts and the measured seconds).
        campaign_seconds: the campaign's elapsed seconds, ``run_campaign``'s closing reading minus
            its opening one.
        per_round_seconds: the rounds' intervals (see :func:`_round_seconds`), differences of the
            same clock's absolute readings.
        panel_seconds: the panel build/load's own measured seconds.
        proposer_prompt_bytes: the exact bytes of the prompt every round sent (one prompt, PD55).
        proposer_recording: the proposer's campaign-scoped recording, or ``None`` when it made no
            call at all (the campaign refused before the first proposal).
        critic: the critic whose ledger carries the reviews' billed calls.
        critic_prompt_bytes: each review's exact prompt bytes, in review order.
        critic_upper_bounds: each review's priced upper bound, in review order.
        critic_reasons: each review plan's own reason (``None`` where a bound was computed).
        plans: each round's :class:`CostPlan`, in call order.
        reviews_before: how many reviews had completed before each round's call.
        model_cost: the measured total (both roles priced), or ``None`` with ``cost_reason``.
        cost_reason: why the measured model cost is unknown.
        workers: the run's own workers block (count, mode, reason): how the measured time was
            produced. The panel cache's own hits/misses are **not** duplicated here — the record's
            `cache` block is their one source (read in the same call).
    """
    recording = proposer_recording
    proposer_block = _role_block(
        calls=0 if recording is None else len(recording.calls),
        prompt_bytes=proposer_prompt_bytes,
        prompt_tokens=None if recording is None else recording.prompt_tokens,
        completion_tokens=None if recording is None else recording.completion_tokens,
        tokens_reason=None if recording is None else recording.tokens_reason,
        reattempts=0 if recording is None else recording.reattempts,
        # no recording means no call completed, so no call was refused: a known zero, not an
        # unknown (a call that never returned records nothing either, and is not a refused call)
        refused_calls=0 if recording is None else recording.refused_calls,
        usd=None if recording is None else recording.cost_estimate,
        usd_reason=None if recording is None else recording.cost_reason,
    )
    ledger = critic.ledger
    critic_block = _role_block(
        calls=len(ledger.calls),
        prompt_bytes=(
            None
            if not critic_prompt_bytes or any(byte is None for byte in critic_prompt_bytes)
            else sum(byte for byte in critic_prompt_bytes if byte is not None)
        ),
        prompt_tokens=(
            None
            if not ledger.calls or any(call.prompt_tokens is None for call in ledger.calls)
            else sum(call.prompt_tokens for call in ledger.calls if call.prompt_tokens is not None)
        ),
        completion_tokens=(
            None
            if not ledger.calls or any(call.completion_tokens is None for call in ledger.calls)
            else sum(
                call.completion_tokens
                for call in ledger.calls
                if call.completion_tokens is not None
            )
        ),
        tokens_reason=next(
            (call.tokens_reason for call in ledger.calls if call.tokens_reason is not None), None
        ),
        reattempts=ledger.reattempts,
        refused_calls=sum(1 for call in ledger.calls if call.refusal_code is not None),
        usd=ledger.cost_estimate,
        usd_reason=ledger.cost_reason,
    )
    # the USD upper bounds: the plans' own lines, the reviews attributed to their round
    snapshots = list(reviews_before)
    per_round_bounds: list[str | None] = []
    reasons: list[str] = []
    for index, plan in enumerate(plans):
        proposer_bound = plan.lines[0].upper_bound_usd
        start = snapshots[index] if index < len(snapshots) else len(critic_upper_bounds)
        end = snapshots[index + 1] if index + 1 < len(snapshots) else len(critic_upper_bounds)
        review_bounds = [bound for bound in critic_upper_bounds[start:end] if bound is not None]
        reviews_complete = len(review_bounds) == len(critic_upper_bounds[start:end])
        if proposer_bound is None:
            per_round_bounds.append(None)
            reasons.append(plan.lines[0].reason or COST_REASON_NO_PRICE)
        elif not reviews_complete:
            per_round_bounds.append(None)
            recorded = [reason for reason in critic_reasons[start:end] if reason is not None]
            reasons.append(
                recorded[0] if recorded else (plan.lines[1].reason or COST_REASON_NO_PRICE)
            )
        else:
            per_round_bounds.append(str(proposer_bound + sum(review_bounds, Decimal(0))))
    counts = execution.counts
    evaluation_seconds = execution.evaluation_seconds
    per_evaluation: str | None = None
    per_evaluation_reason: str | None = None
    if evaluation_seconds is None:
        per_evaluation_reason = NOT_MEASURED_BY_THIS_PATH
    elif counts.unique_evaluations_used <= 0:
        per_evaluation_reason = NO_EVALUATION_MEASURED
    else:
        per_evaluation = str(
            (Decimal(str(evaluation_seconds)) / Decimal(counts.unique_evaluations_used)).quantize(
                Decimal(1).scaleb(-SECONDS_DECIMAL_PLACES)
            )
        )
    if counts.evaluations_attempted <= 0:
        failed_job_rate: str | None = None
        failed_job_reason: str | None = NO_EVALUATION_MEASURED
    else:
        failed_job_rate = f"{counts.evaluations_failed}/{counts.evaluations_attempted}"
        failed_job_reason = None
    return {
        "measured": True,
        "clock": "the declared clock argument (wall seconds, rendered at six decimal places)",
        "campaign_seconds": _seconds(campaign_seconds),
        "per_round_seconds": [_seconds(value) for value in per_round_seconds],
        "panel_seconds": _seconds(panel_seconds),
        "evaluation_seconds": (
            None if evaluation_seconds is None else _seconds(evaluation_seconds)
        ),
        "evaluation_seconds_reason": (
            None if evaluation_seconds is not None else NOT_MEASURED_BY_THIS_PATH
        ),
        "seconds_per_evaluation": per_evaluation,
        "seconds_per_evaluation_reason": per_evaluation_reason,
        "failed_job_rate": failed_job_rate,
        "failed_job_rate_reason": failed_job_reason,
        "model_calls": {"proposer": proposer_block, "critic": critic_block},
        "usd_upper_bounds": {
            "per_round": per_round_bounds,
            "total": (
                None
                if any(bound is None for bound in per_round_bounds) or not per_round_bounds
                else str(sum((Decimal(bound) for bound in per_round_bounds if bound), Decimal(0)))
            ),
            "reason": (
                reasons[0] if reasons else (None if per_round_bounds else NO_ROUND_WAS_PRICED)
            ),
            "assumption": COST_ASSUMPTION,
        },
        "model_cost_per_campaign": None if model_cost is None else str(model_cost),
        "model_cost_reason": cost_reason,
        # how the measured time was produced (a wall time without the parallelism it ran under is
        # uninterpretable, [G p.32] "cap concurrent workers"), read from the same object the
        # record's own `workers` block is built from so the two cannot drift
        "workers": dict(workers),
        "memory_peak_mib": None,
        "memory_peak_mib_reason": NOT_MEASURED_BY_THIS_PATH,
        "host_cost": None,
        "host_cost_reason": NOT_MEASURED_BY_THIS_PATH,
    }


class _LoggedCritic:
    """The critic with a per-review cost bound printed **before** the review, and recorded.

    Every review is at least one billed call ([G p.32]'s ``model_cost_per_campaign``) and up to the
    critic's declared re-ask cap, so the printed line prices ``CRITIC_ATTEMPTS`` calls: the bound is
    exact rather than assumed, because once the proposals exist the critic prompt is a pure function
    of the proposal and the declared selection history (``LlmCritic.build_prompt``) — and a bounded
    re-ask cannot spend past the cap the line names.

    The wrapper also records each review's exact prompt bytes and its priced bound (§16.4): the
    campaign's USD upper bound is the sum of the *plans' own* numbers, so it can never drift from
    what the operator saw printed.
    """

    def __init__(
        self,
        inner: Critic,
        *,
        log: Callable[[str], None] | None,
        provider: Provider,
    ) -> None:
        self._inner = inner
        self._log = log
        self._provider = provider
        #: Each review's exact prompt bytes (``None`` when the delegate cannot build its prompt).
        self.prompt_bytes: list[int | None] = []
        #: Each review's priced upper bound (``None`` with the plan's own reason).
        self.upper_bounds: list[Decimal | None] = []
        self.reasons: list[str | None] = []

    @property
    def version(self) -> str:
        """The wrapped critic's version (the record names the critic that reviewed)."""
        return self._inner.version

    def review(self, proposal: Proposal) -> CritiqueOutcome:
        """Print this review's bound, record it, then delegate."""
        builder = getattr(self._inner, "build_prompt", None)
        prompt_bytes = len(str(builder(proposal))) if callable(builder) else None
        completion = int(getattr(self._inner, "max_output_tokens", 0))
        plan = campaign_cost_plan(
            provider=self._provider,
            proposer_prompt=Prompt(system="", user=""),
            proposer_completion_tokens=0,
            critic_calls=CRITIC_ATTEMPTS,
            critic_prompt_bytes=prompt_bytes,
            critic_completion_tokens=completion,
        )
        self.prompt_bytes.append(prompt_bytes)
        self.upper_bounds.append(plan.lines[1].upper_bound_usd)
        self.reasons.append(plan.lines[1].reason)
        if self._log is not None:
            self._log(plan.lines[1].text())
        return self._inner.review(proposal)

    def accept(self, proposal: Proposal) -> _LoggedCritic:
        """The advanced copy (the selection history accumulates in the delegate, as it must)."""
        successor = _LoggedCritic(
            self._inner.accept(proposal), log=self._log, provider=self._provider
        )
        # the accumulated evidence travels with the successor: a later round's reviews are the same
        # critic's, and this package prices and counts them as one campaign's
        successor.prompt_bytes = self.prompt_bytes
        successor.upper_bounds = self.upper_bounds
        successor.reasons = self.reasons
        return successor


def _budget_line(budget: BudgetAuthority) -> str:
    """What the spend authority reports before a round's call (never a guessed count).

    Both authorities the campaign path builds expose their own count — C1's ledger its authorized
    distinct hashes, the pure counter its used set — so the line is read, not computed. A foreign
    authority that exposes neither is reported as such rather than as a zero (missing is never
    zero).
    """
    tail = "unique evaluations authorized before this round's call"
    if isinstance(budget, RegistryBudget):
        return f"authorized={budget.authorized}/{budget.ceiling} {tail}"
    if isinstance(budget, InMemoryBudget):
        return f"authorized={len(budget.used)}/{budget.ceiling} {tail}"
    return f"the budget authority reports no count ({tail})"


class _LoggedProposer:
    """The proposer with the priced plan of each round printed **before** that round's call.

    ``specs/p2_design.md`` §14: "The per-round cost plan is printed before each round's proposer
    call (the pattern the campaign plan already uses: [G p.29]'s licence to spend is priced before
    it is spent)". The runner's loop calls ``propose`` once per round, so wrapping the proposer puts
    the plan exactly where the design puts it — before every call, the first one included — without
    the frozen runner knowing anything about prices or prompts.

    The wrapper is transparent otherwise: ``policy_version``, the recorded seed and the [G p.25]
    provenance are the wrapped proposer's own, so the record and the runner's provenance read the
    same values with or without the log.

    It is also the campaign's run recorder (§16.4): each round's :class:`CostPlan` and the declared
    clock's reading at that round's call, plus — at that same moment — how many reviews have already
    happened, which is what attributes a round's review bounds to it. ``log`` is ``None`` when the
    caller asked for no printed plan; the recording happens either way, so the record's measured
    terms never depend on whether an operator watched the run.
    """

    def __init__(
        self,
        inner: LlmProposer,
        *,
        log: Callable[[str], None] | None,
        plan: Callable[[int], CostPlan],
        note: Callable[[int], str],
        clock: Callable[[], float],
        reviews: Callable[[], int] | None = None,
    ) -> None:
        self._inner = inner
        self._log = log
        self._plan = plan
        self._note = note
        self._clock = clock
        self._reviews = reviews
        self._calls = 0
        #: Each round's priced plan, in call order (the [G p.32] USD upper bounds' own source).
        self.plans: list[CostPlan] = []
        #: The declared clock at each round's proposer call (the per-round wall intervals).
        self.called_at: list[float] = []
        #: How many reviews had completed before each round's call (their bound attribution).
        self.reviews_before: list[int] = []

    @property
    def policy_version(self) -> str:
        """The wrapped proposer's policy version (PD53: the record names the policy)."""
        return self._inner.policy_version

    @property
    def proposer_seed(self) -> int | None:
        """The wrapped proposer's recorded model seed ([G p.25])."""
        return self._inner.proposer_seed

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why the wrapped proposer records no seed, or ``None`` when it records one."""
        return self._inner.proposer_seed_reason

    def start_campaign(self, campaign_id: str) -> None:
        """Open the recording scope on the wrapped proposer ([G p.25]: one campaign's own calls)."""
        self._inner.start_campaign(campaign_id)

    @property
    def prompt_hash(self) -> str | None:
        """The wrapped proposer's recorded prompt hash (over its calls, rounds included)."""
        return self._inner.prompt_hash

    @property
    def prompt_hash_reason(self) -> str | None:
        """Why the wrapped proposer records no prompt hash, or ``None`` when it records one."""
        return self._inner.prompt_hash_reason

    def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
        """Print this round's priced plan, record it with the clock, then delegate the call."""
        self._calls += 1
        plan = self._plan(self._calls)
        self.plans.append(plan)
        self.called_at.append(self._clock())
        self.reviews_before.append(0 if self._reviews is None else self._reviews())
        if self._log is not None:
            self._log(f"{plan.text()}\n  {self._note(self._calls)}")
        return self._inner.propose(request)


@dataclass(frozen=True, slots=True)
class _CriticEvidence:
    """The critic's evidence for one campaign, read from the shared ledger when the record is built.

    The runner reads ``critic_evidence.campaign_id``/``version``/``verdict_count`` **after** the
    campaign ran (``_recorded_critic`` is called once the pipeline returned), so the evidence is
    derived from the verdicts the critic actually recorded rather than assembled before them: a
    campaign whose critic recorded nothing says so (``verdict_count`` 0) and the runner refuses
    (``CAMPAIGN_COUNT_MISMATCH``: evidence of nothing is not evidence).
    """

    critic: LlmCritic
    campaign_id: str

    @property
    def version(self) -> str:
        """The critic version that produced the verdicts."""
        return self.critic.version

    @property
    def verdict_count(self) -> int:
        """How many verdicts this campaign's critique carries (0 when the critic recorded none)."""
        try:
            return self.critic.campaign_evidence(self.campaign_id).verdict_count
        except Exception:  # the critic's own typed refusal: no verdict carries this campaign id
            return 0


# --------------------------------------------------------------------------- the registry side
def open_registry(path: Path) -> Registry:
    """Open (or create) the registry at ``path`` (the caller closes it)."""
    return Registry(path)


def register_campaign(registry: Registry, *, campaign_id: str, code_commit: str) -> int:
    """Record the campaign row before any of its attempts ([G p.26]: "a campaign_id above the
    search")."""
    return record_campaign(registry, campaign_id=campaign_id, code_commit=code_commit)


def record_campaign_trials(
    *,
    registry: Registry,
    execution: CampaignExecution,
    context: AccessContext,
    settings: CampaignSettings,
    arrays_root: Path,
    calendar_version: str,
) -> TrialRecording:
    """Write one attempt row per candidate (and per neighborhood variant it ran) plus the arrays.

    The [G p.26] state vocabulary predates the C6 pipeline's stages, so the mapping is declared
    (``specs/p2_design.md`` section 5): a compilation failure is ``invalid`` without a hash; a
    duplicate is ``duplicate`` reusing its cached evaluation; a candidate the feasibility screen
    refuses **before any evaluation** is ``invalid`` with its hash (the specification is not
    executable by this pipeline, and no ``running`` transition is claimed for it); an evaluation
    that raised is ``failed`` — ``proposed -> queued -> running -> failed``, because it *did* run
    and consumed the ledger's authorization, so the registry's own unique-evaluation count is the
    runner's attempted count ([G p.26]/C6-R3; P1-REAL-0003 exposed the omission); a completed
    evaluation that was screened is ``screened``, and one the frozen decision function held or
    refused is ``rejected`` (``completed -> rejected``) or ``frozen_for_validation``.

    PD52's neighborhood variants are distinct executable specifications the campaign **ran**
    (``execution.neighborhood_trials``): each gets its own attempt row and, when it completed, its
    own return arrays — [G p.26] gives every distinct executable specification a ``trial_id`` and a
    canonical hash, and only recording them makes the registry's unique-evaluation count the
    runner's own (the headline N, PD36) instead of the proposals' alone.

    Returns:
        The recording: how many attempt rows and array pointers were written, and the [G p.26]
        counts recomputed from the registry alone.
    """
    store = ResultArrayStore(registry, arrays_root)
    rows = pointers = 0
    proposals_by_attempt = {proposal.attempt_id: proposal for proposal in execution.proposals}
    candidates_by_attempt = {candidate.attempt_id: candidate for candidate in execution.candidates}
    # [G p.26] group 1: one identity/rationale row per **admitted** proposal. The card, family and
    # declared variant exist only on the proposal object the runner hands over; a critic- or
    # family-stop-refused proposal is still an admitted hypothesis the campaign spent its ceiling
    # on, so its row is written too (it has no attempt row because it never entered the pipeline).
    for proposal in execution.proposals:
        candidate = candidates_by_attempt.get(proposal.attempt_id)
        record_hypothesis(
            registry,
            _hypothesis_record(
                proposal,
                campaign_id=execution.campaign_id,
                trial_id=None if candidate is None else _candidate_trial_id(candidate),
            ),
            code_commit=settings.code_commit,
        )
    for candidate in execution.candidates:
        candidate_proposal = proposals_by_attempt.get(candidate.attempt_id)
        if candidate_proposal is not None:
            # [G p.26] group 2: the source verbatim, for every candidate that has one - compiled,
            # duplicate and compile-refused alike. A caller whose execution carries no proposals
            # (the pre-D180 shape) has no source to record and writes no specification row.
            record_trial_specification(
                registry,
                _specification_record(
                    candidate, candidate_proposal, campaign_id=execution.campaign_id
                ),
                code_commit=settings.code_commit,
            )
        record = _attempt_record(candidate, campaign_id=execution.campaign_id)
        rows += 1
        record_attempt(
            registry,
            record,
            state_sequence=_state_sequence(candidate),
            code_commit=settings.code_commit,
        )
        if candidate.evaluation is not None and record.return_vector and record.trial_id:
            store_series(
                store,
                candidate.evaluation.result,
                context=context,
                attempt_id=candidate.attempt_id,
                trial_id=record.trial_id,
                campaign_id=execution.campaign_id,
                calendar_version=calendar_version,
                code_commit=settings.code_commit,
            )
            pointers += 2
    for trial in execution.neighborhood_trials:
        owner = proposals_by_attempt.get(trial.owner_attempt_id)
        if owner is None:
            raise CampaignError(
                f"{trial.attempt_id}: the neighborhood variant's owner proposal "
                f"{trial.owner_attempt_id!r} is not attached to the round execution, so its "
                "declared values cannot be recorded (missing is never invented)",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        record_trial_specification(
            registry,
            _neighborhood_specification_record(trial, owner, campaign_id=execution.campaign_id),
            code_commit=settings.code_commit,
        )
        record = _neighborhood_attempt(trial, campaign_id=execution.campaign_id)
        rows += 1
        record_attempt(
            registry,
            record,
            state_sequence=(
                ("proposed", "queued", "running", "completed", "screened")
                if trial.evaluation is not None
                else ("proposed", "queued", "running", "failed")
            ),
            code_commit=settings.code_commit,
        )
        if trial.evaluation is not None and record.trial_id:
            store_series(
                store,
                trial.evaluation.result,
                context=context,
                attempt_id=trial.attempt_id,
                trial_id=record.trial_id,
                campaign_id=execution.campaign_id,
                calendar_version=calendar_version,
                code_commit=settings.code_commit,
            )
            pointers += 2
    return TrialRecording(
        attempt_rows=rows,
        array_pointers=pointers,
        counts=registry_counts(registry, execution.campaign_id),
    )


def _neighborhood_attempt(trial: NeighborhoodTrial, *, campaign_id: str) -> AttemptRecord:
    """One neighborhood variant's attempt row (a distinct executable specification that ran)."""
    digest = registry_digest(trial.canonical_hash)
    if digest is None:  # pragma: no cover - a ran variant always carries its digest
        raise CampaignError(
            f"{trial.attempt_id}: a neighborhood variant carries no canonical hash",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    return AttemptRecord(
        attempt_id=trial.attempt_id,
        hypothesis_id=f"HYP-{trial.owner_family}",
        campaign_id=campaign_id,
        outcome="screened" if trial.evaluation is not None else "failed",
        canonical_hash=digest,
        trial_id=_trial_id_of(digest),
        return_vector=trial.evaluation is not None,
    )


def registry_digest(canonical_hash: str | None) -> str | None:
    """One canonical hash in C1's stored form: the **bare** 64-hex digest (C2 writes a prefix).

    ``aiquant.search.dsl`` writes a canonical hash as ``sha256:<64 hex>`` while the registry's
    ``canonical_hash`` column is exactly 64 characters (C1's frozen schema). The conversion is
    one-way and typed: an unprefixed digest stays as it is, and anything that is not a 64-hex digest
    after the prefix is stripped is refused rather than stored.

    Raises:
        CampaignError: the hash is neither ``sha256:<64 hex>`` nor ``<64 hex>``.
    """
    if canonical_hash is None:
        return None
    bare = canonical_hash.removeprefix("sha256:")
    if len(bare) != 64 or any(character not in "0123456789abcdef" for character in bare):
        raise CampaignError(
            f"the canonical hash {canonical_hash!r} is not a 'sha256:<64 hex>' or '<64 hex>' "
            "digest; the registry stores the bare form (C1's frozen schema)",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    return bare


def _trial_id_of(digest: str) -> str:
    """The deterministic trial id of one evaluated specification ([G p.26]'s identity link)."""
    return f"TR-{digest[:16]}"


def _attempt_record(candidate: CandidateOutcome, *, campaign_id: str) -> AttemptRecord:
    """One candidate's attempt row (the mapping of ``specs/p2_design.md`` section 5)."""
    evaluation = candidate.evaluation
    if not candidate.compiled:
        return AttemptRecord(
            attempt_id=candidate.attempt_id,
            hypothesis_id=f"HYP-{candidate.family}",
            campaign_id=campaign_id,
            outcome="invalid",
            canonical_hash=None,
            canonical_hash_reason_code="compilation_failed",
            trial_id=None,
            return_vector=False,
        )
    digest = registry_digest(candidate.canonical_hash)
    if digest is None:  # pragma: no cover - a compiled candidate always carries its digest
        raise CampaignError(
            f"{candidate.attempt_id}: a compiled candidate carries no canonical hash",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    trial_id = _trial_id_of(digest)
    if candidate.duplicate_of is not None:
        # the reuse target: the prior attempt's own trial id for a cross-campaign reuse (§15: read
        # from the registry row that ran the walk), the specification's own trial id for an
        # in-campaign duplicate (its target is this campaign's first attempt of the same hash)
        return AttemptRecord(
            attempt_id=candidate.attempt_id,
            hypothesis_id=f"HYP-{candidate.family}",
            campaign_id=campaign_id,
            outcome="duplicate",
            canonical_hash=digest,
            trial_id=trial_id,
            return_vector=False,
            evaluation_reused=True,
            reuses_evaluation_of=(
                candidate.reused_prior.trial_id
                if candidate.reused_prior is not None
                else _trial_id_of(registry_digest(candidate.duplicate_of) or "")
            ),
        )
    if evaluation is None and not _reached_the_evaluator(candidate):
        # the feasibility screen refused the program before any evaluation: no run is claimed
        return AttemptRecord(
            attempt_id=candidate.attempt_id,
            hypothesis_id=f"HYP-{candidate.family}",
            campaign_id=campaign_id,
            outcome="invalid",
            canonical_hash=digest,
            trial_id=trial_id,
            return_vector=False,
        )
    if evaluation is None or candidate.refused_code is not None:
        # the evaluation ran and did not complete (a raised evaluation -- typed or unexpected): the
        # attempt is `failed` and carries no return vector ([G p.26]); it is the run the ledger
        # authorized, so the registry's own unique-evaluation count sees it
        return AttemptRecord(
            attempt_id=candidate.attempt_id,
            hypothesis_id=f"HYP-{candidate.family}",
            campaign_id=campaign_id,
            outcome="failed",
            canonical_hash=digest,
            trial_id=trial_id,
            return_vector=False,
        )
    return AttemptRecord(
        attempt_id=candidate.attempt_id,
        hypothesis_id=f"HYP-{candidate.family}",
        campaign_id=campaign_id,
        outcome="frozen_for_validation"
        if candidate.frozen_for_validation
        else ("screened" if _screened(candidate) else "rejected"),
        canonical_hash=digest,
        trial_id=trial_id,
        return_vector=True,
    )


def _screened(candidate: CandidateOutcome) -> bool:
    """Whether a completed evaluation passed every screen (PD52's feasibility and cost stages)."""
    if candidate.feasibility is not None and not candidate.feasibility.passed:
        return False
    return not (candidate.cost is not None and not candidate.cost.passed)


def _state_sequence(candidate: CandidateOutcome) -> tuple[str, ...]:
    """The lifecycle the attempt row claims (only transitions the pipeline actually passed)."""
    if not candidate.compiled:
        return ("proposed", "invalid")
    if candidate.duplicate_of is not None:
        return ("proposed", "duplicate")
    if candidate.evaluation is None:
        # an evaluation that did not complete: one that RAN and raised claims its run
        # (proposed -> queued -> running -> failed, [G p.26]); a candidate the feasibility screen
        # refused before any evaluation claims no run at all
        return (
            ("proposed", "queued", "running", "failed")
            if _reached_the_evaluator(candidate)
            else ("proposed", "invalid")
        )
    if candidate.refused_code is not None:
        return ("proposed", "queued", "running", "failed")
    if candidate.frozen_for_validation:
        return ("proposed", "queued", "running", "completed", "screened", "frozen_for_validation")
    return (
        ("proposed", "queued", "running", "completed", "screened")
        if _screened(candidate)
        else ("proposed", "queued", "running", "completed", "rejected")
    )


def _candidate_trial_id(candidate: CandidateOutcome) -> str | None:
    """The candidate's trial id when it compiled, else ``None`` (a failed compilation has none)."""
    digest = registry_digest(candidate.canonical_hash)
    return None if digest is None else _trial_id_of(digest)


def _declared_parameters_text(
    proposal: Proposal,
) -> dict[str, str]:
    """The declared parameters as exact fraction text (`fraction_text`: ``"n/d"``, no float)."""
    return {name: fraction_text(value) for name, value in proposal.variant.declared_parameters}


def _hypothesis_record(
    proposal: Proposal, *, campaign_id: str, trial_id: str | None
) -> HypothesisRecord:
    """One admitted proposal's [G p.26] identity row: family, card, variant and declarations."""
    row: dict[str, object] = {
        "attempt_id": proposal.attempt_id,
        "campaign_id": campaign_id,
        "hypothesis_id": f"HYP-{proposal.family}",
        "family": proposal.family,
        "variant_name": proposal.variant.name,
        "card": proposal.card.as_mapping(),
        "declared_windows_days": list(proposal.variant.declared_windows_days),
        "declared_parameters": _declared_parameters_text(proposal),
    }
    null_reasons: dict[str, str] = {}
    for field, value in proposal.card.fields:
        if value is not None:
            continue
        reason = proposal.card.reason(field)
        if reason is None:
            raise CampaignError(
                f"{proposal.attempt_id}: the card field {field!r} is null without a reason "
                "(missing is never zero and never silent)",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        null_reasons[f"card.{field}.value"] = reason
    return HypothesisRecord(
        attempt_id=proposal.attempt_id,
        hypothesis_id=f"HYP-{proposal.family}",
        campaign_id=campaign_id,
        trial_id=trial_id,
        row_json=row,
        null_reasons_json=null_reasons,
    )


def _specification_record(
    candidate: CandidateOutcome, proposal: Proposal, *, campaign_id: str
) -> TrialSpecificationRecord:
    """One candidate's [G p.26] specification row: the proposal's source, verbatim.

    A compiled candidate (duplicates included) carries its bare canonical hash and trial id; a
    compile refusal carries a null hash and the refusal code that explains it in ``row_json``.
    """
    digest = registry_digest(candidate.canonical_hash)
    row: dict[str, object] = {
        "attempt_id": candidate.attempt_id,
        "campaign_id": campaign_id,
        "family": proposal.family,
        "variant_name": proposal.variant.name,
        "canonical_dsl": proposal.variant.source,
        "original_proposal": proposal.variant.source,
        "declared_windows_days": list(proposal.variant.declared_windows_days),
        "declared_parameters": _declared_parameters_text(proposal),
        "compiled": candidate.compiled,
    }
    if candidate.compiled:
        if digest is None:  # pragma: no cover - a compiled candidate always carries its digest
            raise CampaignError(
                f"{candidate.attempt_id}: a compiled candidate carries no canonical hash",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        trial_id: str | None = _trial_id_of(digest)
    else:
        refusal_code = candidate.refused_dsl_code or candidate.refused_code
        if refusal_code is None:  # pragma: no cover - a compile refusal always names its code
            raise CampaignError(
                f"{candidate.attempt_id}: the compile refusal carries no code, so the null "
                "canonical hash would be unexplained",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        row["refusal_code"] = refusal_code
        trial_id = None
    return TrialSpecificationRecord(
        attempt_id=candidate.attempt_id,
        campaign_id=campaign_id,
        canonical_hash=digest,
        trial_id=trial_id,
        row_json=row,
        null_reasons_json={},
    )


def _neighborhood_specification_record(
    trial: NeighborhoodTrial, owner: Proposal, *, campaign_id: str
) -> TrialSpecificationRecord:
    """One neighborhood variant's specification row: its own source and canonical hash.

    The variant is a perturbation of the owner's declared values, so it records the owner's
    declarations (the values the neighborhood was built from) and its own verbatim source. The
    variant name says which slot of the owner it is; no value is invented.
    """
    digest = registry_digest(trial.canonical_hash)
    if digest is None:  # pragma: no cover - a ran variant always carries its digest
        raise CampaignError(
            f"{trial.attempt_id}: a neighborhood variant carries no canonical hash",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    row: dict[str, object] = {
        "attempt_id": trial.attempt_id,
        "campaign_id": campaign_id,
        "family": trial.owner_family,
        "variant_name": f"{owner.variant.name}::neighborhood-{trial.slot_index:02d}",
        "canonical_dsl": trial.source,
        "original_proposal": trial.source,
        "declared_windows_days": list(owner.variant.declared_windows_days),
        "declared_parameters": _declared_parameters_text(owner),
        "compiled": True,
    }
    return TrialSpecificationRecord(
        attempt_id=trial.attempt_id,
        campaign_id=campaign_id,
        canonical_hash=digest,
        trial_id=_trial_id_of(digest),
        row_json=row,
        null_reasons_json={},
    )


def _reached_the_evaluator(candidate: CandidateOutcome) -> bool:
    """Whether the candidate was handed to the evaluator (its run consumed an authorization).

    Two ways a candidate can end with no evaluation, and only one of them ran: the
    **pre-evaluation refusal** is the pipeline's own check before ``_authorize`` — the C6-R10 field
    availability check, PD52's admission slot cap (§24) and the [G p.29] screen's own first pass —
    and it builds a ``CandidateOutcome`` carrying a failed ``feasibility`` outcome; a **raised
    evaluation** leaves the candidate without any feasibility outcome (the screen needs a completed
    evaluation's summary), its ``refused_code`` holding the exception's own name. The second one
    consumed the ledger's authorization and must count in the registry's unique-evaluation count
    ([G p.26]: a failed contribution counts to attempted-search accounting but carries no return
    vector, C6-R3).
    """
    return candidate.feasibility is None or candidate.feasibility.passed


@dataclass(frozen=True, slots=True)
class CampaignIdentity:
    """The **input identity** of one campaign: the cells a like-for-like comparison needs (§15).

    It is the [G p.26] receipt's own dependency cells, projected to what makes two evaluations the
    same experiment rather than two runs of it: the digest-pinned source files and the five tables'
    release digests (the data), the spec's canonical hash (the parameter set, the filter, the cost
    model and the portfolio construction — pinned by the frozen spec file the ``spec_sha256``
    names), and the decision table's world id and world hash (the constructed world). Two campaigns
    with the same identity and the same canonical specification evaluate the **same experiment**,
    which is exactly when a prior evaluation may stand in for a new walk; anything else is a fresh
    evaluation. The receipt's other cells (the uv lock, the calendar version, the code commit) are
    not part of it: they identify the software and the recording, not the experiment.
    """

    snapshot_ids: tuple[str, ...]
    release_ids: tuple[str, ...]
    spec_sha256: str
    world_id: str
    world_hash: str

    @classmethod
    def read(cls, receipt: CampaignReceipt | None) -> CampaignIdentity | None:
        """The identity a recorded receipt states, or ``None`` when it states none.

        ``None`` (no receipt, or a decision table without a readable world id/hash) is "this prior
        attempt proves no identity", never a match: the guard fails closed into a fresh evaluation.
        """
        if receipt is None:
            return None
        world_id = receipt.decision_table.get("world_id")
        world_hash = receipt.decision_table.get("world_hash")
        if not isinstance(world_id, str) or not isinstance(world_hash, str):
            return None
        return cls(
            snapshot_ids=receipt.snapshot_ids,
            release_ids=receipt.release_ids,
            spec_sha256=receipt.spec_sha256,
            world_id=world_id,
            world_hash=world_hash,
        )

    def matches(self, other: CampaignIdentity) -> bool:
        """Whether another identity names the same inputs (cell for cell, none skipped)."""
        return (
            self.snapshot_ids == other.snapshot_ids
            and self.release_ids == other.release_ids
            and self.spec_sha256 == other.spec_sha256
            and self.world_id == other.world_id
            and self.world_hash == other.world_hash
        )


def campaign_identity(*, site: P2Site, spec: SearchSpec, spec_path: str) -> CampaignIdentity:
    """One campaign's own input identity, from the site's accounting and the spec's hash (§15).

    Exactly the cells :func:`campaign_receipt` writes, computed the same way — the receipt is built
    from this object, so the recorded identity and the compared identity cannot drift.
    """
    accounting = site.panel.accounting
    return CampaignIdentity(
        snapshot_ids=(
            *(f"{digest}:{name}" for name, digest in accounting.source_digests),
            f"{accounting.spec_sha256}:{Path(spec_path).name}",
        ),
        release_ids=tuple(f"{name}:{digest}" for name, digest in accounting.table_sha256),
        spec_sha256=spec.sha256,
        world_id=site.world_id,
        world_hash=accounting.world_hash,
    )


def campaign_receipt(
    *,
    campaign_id: str,
    site: P2Site,
    spec: SearchSpec,
    spec_path: str,
    code_commit: str,
    uv_lock_path: Path,
    calendar_version: str,
) -> CampaignReceipt:
    """One campaign's [G p.26] reproducibility receipt, resolved from the site's own accounting.

    The receipt's ``snapshot_ids`` name the **digest-pinned source files** (the PB2 log and the
    three manifests) rather than the ~25,000 individual archive snapshots they list and pin: the
    manifest's digest identifies every archive id and byte hash below it, so the receipt stays a
    dependency record instead of a data dump. ``release_ids`` carry the five tables' own digests,
    so the world the campaign read is pinned cell-for-cell by its hashes. The identity cells are
    read through :func:`campaign_identity`, so the receipt and the reuse guard state the same
    identity.
    """
    identity = campaign_identity(site=site, spec=spec, spec_path=spec_path)
    accounting = site.panel.accounting
    return CampaignReceipt(
        campaign_id=campaign_id,
        snapshot_ids=identity.snapshot_ids,
        release_ids=identity.release_ids,
        uv_lock_sha256=uv_lock_sha256(uv_lock_path),
        calendar_version=calendar_version,
        schema_mappings_sha256=canonical_mapping_sha256(
            {name: list(header) for name, header in M2_HEADERS.items()}
        ),
        spec_sha256=identity.spec_sha256,
        code_commit=code_commit,
        decision_table={
            "region": "discovery",
            "world_id": identity.world_id,
            "span": [accounting.span_first, accounting.span_last],
            "decision_first": accounting.decision_first,
            "decision_last": accounting.decision_last,
            "decisions": accounting.decisions,
            "instruments_ranked": accounting.instruments_ranked,
            "instruments_eligible": accounting.instruments_eligible,
            "world_hash": identity.world_hash,
            "table_rows": dict(accounting.table_rows),
        },
    )


class RegistryPriorEvaluations:
    """The registry's memory of prior evaluations, resolved by the parent before dispatch (§15).

    [G p.26]: "Exact duplicates can reuse a cached evaluation, but every attempt remains in the
    log." The memory answers one question per compiled specification: does C1's attempt ledger hold
    an attempt of this canonical hash that **actually ran** (``return_vector = 1``) and whose
    campaign receipt states this campaign's own input identity (:class:`CampaignIdentity`: the
    pinned sources, the five release digests, the spec's canonical hash, the world id and the world
    hash)? A prior attempt must prove all of that; anything short of it is a miss — a fresh walk —
    never a guess.

    * Only **successful** rows seed a reuse: ``return_vector = 1`` excludes ``failed`` and
      ``invalid`` rows (an infrastructure failure stays re-tryable, P1-REAL-0005's class-7 lesson),
      and ``evaluation_reused = 0`` excludes a prior ``duplicate``, whose own evaluation lives in
      the evaluated attempt it points at — which, in this codebase's recording, always carries the
      same canonical hash (a duplicate reuses a specification it is identical to), so resolving by
      hash resolves the chain's root too.
    * The newest matching attempt wins (``created_at_utc`` then ``attempt_id``): deterministic for
      a fixed registry, and the recorded target is the specification's *trial id*
      (``_trial_id_of``), which every attempt of the hash shares.
    * The resolver reads the registry and writes nothing; it is the **parent's** object, consulted
      before a batch is authorized or dispatched, and it is never handed to a worker.
    * Every ``resolve`` that answers ``None`` is tallied **by reason** (:meth:`misses`, §16.5): zero
      reuse says whether the specification is new ground, whether its prior attempt ran at other
      inputs, or whether it exists but never succeeded — the three facts the record's single
      ``NO_PRIOR_EVALUATION_MATCHED`` string could not tell apart. The protocol the runner sees
      (``resolve``) is unchanged.
    """

    def __init__(self, registry: Registry, identity: CampaignIdentity) -> None:
        self._registry = registry
        self._identity = identity
        self._resolved = 0
        self._reused = 0
        self._misses: dict[str, int] = dict.fromkeys(MISS_REASONS, 0)

    def resolve(self, canonical_hash: str) -> PriorEvaluation | None:
        """The prior evaluation of this specification at this campaign's inputs, or ``None``.

        Raises:
            CampaignError: the canonical hash is not a 64-hex digest (C1's frozen column).
        """
        digest = registry_digest(canonical_hash)
        if digest is None:  # pragma: no cover - a compiled program always carries its digest
            raise CampaignError(
                f"{canonical_hash!r}: a compiled specification carries a canonical hash",
                CampaignRefusal.CANDIDATE_NOT_COMPILED,
            )
        rows = self._registry._conn.execute(
            "SELECT attempt_id, trial_id, campaign_id, return_vector, evaluation_reused "
            "FROM trial_attempt "
            "WHERE canonical_hash = ? "
            "ORDER BY created_at_utc DESC, attempt_id DESC",
            (digest,),
        ).fetchall()
        self._resolved += 1
        at_these_inputs = False
        for row in rows:
            receipt = get_campaign_receipt(self._registry, str(row["campaign_id"]))
            prior = CampaignIdentity.read(receipt)
            if prior is None or not prior.matches(self._identity):
                continue
            at_these_inputs = True
            if (
                int(row["return_vector"]) == 1
                and int(row["evaluation_reused"]) == 0
                and row["trial_id"] is not None
            ):
                self._reused += 1
                return PriorEvaluation(
                    trial_id=str(row["trial_id"]),
                    attempt_id=str(row["attempt_id"]),
                    campaign_id=str(row["campaign_id"]),
                )
        reason = _miss_reason(rows, at_these_inputs=at_these_inputs)
        self._misses[reason] += 1
        return None

    def misses(self) -> Mapping[str, int]:
        """The resolver's own counts: every resolution it was asked for, and why the misses missed.

        ``resolutions == reused + the three miss counts`` holds exactly: every ``resolve`` call is
        either a reuse or one of the three miss reasons. ``resolutions`` counts **calls**, one per
        compiled specification the parent asked about — a multi-round campaign asks once per round,
        because each round's pipeline carries its own ledger (``specs/p2_rounds_design.md`` §10 E1),
        while a repeat inside one round is answered from that round's own ledger and never reaches
        the resolver. The block is a plain count map, so a reader reconciles it directly.
        """
        block: dict[str, int] = {
            "resolutions": self._resolved,
            "reused": self._reused,
        }
        block.update(self._misses)
        return block


def _miss_reason(rows: Sequence[Any], *, at_these_inputs: bool) -> str:
    """The one reason a resolved miss missed (§16.5): a new specification, other inputs, or a
    prior attempt that never succeeded.

    * no row of the hash at all -> :data:`NO_PRIOR_ATTEMPT`;
    * rows exist but none matches this campaign's identity -> :data:`PRIOR_ATTEMPT_AT_OTHER_INPUTS`
      (a **miss, not a refusal**: a fresh walk is the correct answer, §15);
    * a row at these inputs exists but is not a seed (``return_vector = 0`` — a failed or
      invalid attempt, re-tryable — or a prior ``duplicate`` whose evaluation lives elsewhere) ->
      :data:`PRIOR_ATTEMPT_NOT_SUCCESSFULLY_EVALUATED`.
    """
    if not rows:
        return NO_PRIOR_ATTEMPT
    if not at_these_inputs:
        return PRIOR_ATTEMPT_AT_OTHER_INPUTS
    return PRIOR_ATTEMPT_NOT_SUCCESSFULLY_EVALUATED


def write_campaign_receipt(
    registry: Registry, receipt: CampaignReceipt, *, code_commit: str
) -> str:
    """Record the receipt and return its manifest digest ([G p.26]: one receipt per campaign)."""
    return record_campaign_receipt(registry, receipt, code_commit=code_commit)
