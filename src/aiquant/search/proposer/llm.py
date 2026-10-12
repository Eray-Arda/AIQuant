"""The Phase-1 LLM proposer: the [G p.28] proposer role, an LLM behind the frozen interface.

Authority: [G p.28] (the proposer protocol and the hypothesis card), [G p.25] ("Record model
randomness, data-generator parameters and prompts as part of each campaign so repeated runs can be
assessed"; "Publish runtime and cost alongside error/power estimates"), [G p.32] ("Measure … model
cost per campaign") and PD53 (``docs/plan_phase1.md``): the 0C scripted proposer and this one sit
behind the same request/response contract, and swapping in the LLM changes no downstream code path.

:class:`LlmProposer` implements :class:`aiquant.campaigns.interfaces.Proposer` exactly
(``policy_version``, ``proposer_seed``, ``proposer_seed_reason``, ``propose``) and adds only
*recording*: for every call it stores the canonical ``prompt_hash``, the declared model id and the
model string that answered, the ``proposer_seed`` sent (or why none was), the reported token counts
and a cost estimate over a declared price table. The recording is evidence; it is never an input to
the frozen decision function.

Two disciplines are mechanical here:

* **a failed call records nothing.** The provider call and the response parse both complete before
  the recorder is touched, so a timeout, an HTTP error or a card refusal leaves the recording
  exactly as it was - a half-record is never written (PD53's recording is per *completed* call);
* **missing is never zero.** A provider that reports no usage, or a model with no declared price,
  yields ``None`` with a reason for the token counts and the cost estimate, never a 0 that would
  read as a measured value.

The prompt hash is over the exact two messages the model receives (:func:`canonical_prompt_hash`),
so a rebuilt prompt regenerates the recorded hash; a prompt change is a new
``proposer_policy_version`` (PD53), never a silent edit.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from aiquant.campaigns.interfaces import Proposal, ProposerRequest
from aiquant.holdout.seal import ProposerContext
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import (
    PromptEnvelope,
    ProposalLimits,
    build_prompt,
    canonical_prompt_hash,
    parse_response,
)
from aiquant.search.proposer.providers import (
    DEEPSEEK_MODEL_ID,
    FAKE_MODEL_ID,
    OPENAI_MODEL_ID,
    Completion,
    CompletionRequest,
    CompletionUsage,
    ModelPrice,
    Provider,
)
from aiquant.search.spec import canonical_json

__all__ = [
    "COST_REASON_NO_PRICE",
    "COST_REASON_NO_USAGE",
    "LLM_PROPOSER_POLICY_VERSION",
    "NO_SEED_REASON_PROVIDER_UNSUPPORTED",
    "PRICE_TABLE",
    "PROMPT_HASH_REASON_NO_CALL",
    "TOKENS_REASON_NOT_REPORTED",
    "CallRecord",
    "LlmProposer",
    "ProposerRecording",
    "cost_estimate",
]

#: The proposer's policy version, recorded in every campaign record ([G p.25], PD53).
LLM_PROPOSER_POLICY_VERSION: Final = "llm-p1-proposer-v1"

#: Why a campaign records no prompt hash: no call has completed yet.
PROMPT_HASH_REASON_NO_CALL: Final = "no_llm_call_recorded"
#: Why a campaign records no seed: the provider accepts no seed parameter.
NO_SEED_REASON_PROVIDER_UNSUPPORTED: Final = "provider_accepts_no_seed_parameter"
#: Why the token counts are null: the provider reported no usage for the call.
TOKENS_REASON_NOT_REPORTED: Final = "provider_reported_no_usage"
#: Why the cost estimate is null: no usage to price.
COST_REASON_NO_USAGE: Final = "no_reported_usage_to_price"
#: Why the cost estimate is null: the answering model has no declared price.
COST_REASON_NO_PRICE: Final = "no_declared_price_for_the_model"

#: The currency of every estimate (the price table is declared in US dollars).
CURRENCY: Final = "USD"

#: The cost estimate's quantum: 6 decimal places, half-even (the repo's rounding discipline).
COST_QUANTUM: Final = Decimal("0.000001")
_TOKENS_PER_MILLION: Final = Decimal(1_000_000)

#: The **declared** price table, US dollars per million tokens. These are declared inputs with a
#: source label, not measurements: the operator checks them against the vendor's published list
#: before the manual smoke procedure (``docs/phase1_llm_proposer.md``). A model with no entry here
#: records its cost as null with :data:`COST_REASON_NO_PRICE` instead of guessing.
PRICE_TABLE: Final[Mapping[str, ModelPrice]] = {
    FAKE_MODEL_ID: ModelPrice(
        prompt_usd_per_million="0.10",
        completion_usd_per_million="0.40",
        source=(
            "declared fixture price (the fake provider is free; the price exists so the cost "
            "arithmetic is exercised end to end without a network call)"
        ),
    ),
    OPENAI_MODEL_ID: ModelPrice(
        prompt_usd_per_million="0.40",
        completion_usd_per_million="1.60",
        source=(
            "declared list price for the dated OpenAI snapshot; check it against the vendor's "
            "published price list before a live smoke call (never fetched at run time)"
        ),
    ),
    DEEPSEEK_MODEL_ID: ModelPrice(
        prompt_usd_per_million="0.27",
        completion_usd_per_million="1.10",
        source=(
            "declared list price for deepseek-chat; check it against the vendor's published price "
            "list before a live smoke call (never fetched at run time)"
        ),
    ),
}


def cost_estimate(usage: CompletionUsage, price: ModelPrice) -> Decimal:
    """``(prompt_tokens x prompt_price + completion_tokens x completion_price) / 1e6``.

    Exact ``Decimal`` arithmetic over the declared price strings, quantized to
    :data:`COST_QUANTUM` with half-even rounding: the estimate is reproducible from the recorded
    token counts and the declared table alone ([G p.32]).
    """
    prompt_cost = Decimal(usage.prompt_tokens) * Decimal(price.prompt_usd_per_million)
    completion_cost = Decimal(usage.completion_tokens) * Decimal(price.completion_usd_per_million)
    return ((prompt_cost + completion_cost) / _TOKENS_PER_MILLION).quantize(
        COST_QUANTUM, rounding=ROUND_HALF_EVEN
    )


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One completed model call, as the campaign records it ([G p.25, 32]).

    ``model_id`` is the explicit id the call declared and ``model_version`` the model string the
    provider reported (a provider that reports none is recorded with the declared id, which the
    adapters document); ``prompt_hash`` is canonical over the exact two messages and
    ``response_sha256`` over the response text (the proposals themselves are recorded as proposals
    by the campaign path, so the digest completes the pair without duplicating the text). A null
    token count or cost carries its reason, never a zero.

    ``subject_id`` is what the call was *about*: the campaign id for a proposer call, the attempt
    id for a critic call - one record shape for both roles, so a record lists them side by side.
    """

    call_index: int
    subject_id: str
    prompt_hash: str
    response_sha256: str
    provider: str
    model_id: str
    model_version: str
    proposer_seed: int | None
    proposer_seed_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    tokens_reason: str | None
    cost_estimate: Decimal | None
    cost_reason: str | None
    currency: str = CURRENCY

    def __post_init__(self) -> None:
        if (self.proposer_seed is None) == (self.proposer_seed_reason is None):
            raise ProposerError(
                "a call records either a seed or the reason there is none, never both and never "
                "neither (missing is never zero)",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if (self.prompt_tokens is None) != (self.completion_tokens is None):
            raise ProposerError(
                "a call reports both token counts or neither, never one",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if (self.prompt_tokens is None) == (self.tokens_reason is None):
            raise ProposerError(
                "a call records either its token counts or the reason they are missing, never "
                "both and never neither (missing is never zero)",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if (self.cost_estimate is None) == (self.cost_reason is None):
            raise ProposerError(
                "a call records either a cost estimate or the reason there is none, never both "
                "and never neither",
                ProposerRefusal.RESPONSE_MALFORMED,
            )

    def to_mapping(self) -> dict[str, object]:
        """The call as the row a Phase-1 record publishes."""
        return {
            "call_index": self.call_index,
            "subject_id": self.subject_id,
            "prompt_hash": self.prompt_hash,
            "response_sha256": self.response_sha256,
            "provider": self.provider,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "proposer_seed": self.proposer_seed,
            "proposer_seed_reason": self.proposer_seed_reason,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens_reason": self.tokens_reason,
            "cost_estimate": None if self.cost_estimate is None else str(self.cost_estimate),
            "cost_reason": self.cost_reason,
            "currency": self.currency,
        }


@dataclass(frozen=True, slots=True)
class ProposerRecording:
    """Every completed call of a proposer, in order: the campaign's recorded provenance.

    ``prompt_hash`` is one call's canonical hash, or - when a campaign needed several calls - the
    SHA-256 over the canonical JSON of their ordered hashes (the same recipe as
    :func:`aiquant.search.spec.canonical_json`), so a rebuilt run regenerates it. The token and
    cost totals are ``None`` with a reason when any call lacked that value: a partial total is
    never published as a total.
    """

    calls: tuple[CallRecord, ...] = ()

    @property
    def prompt_hash(self) -> str | None:
        """The campaign's recorded ``prompt_hash`` (``None`` with :attr:`prompt_hash_reason`)."""
        if not self.calls:
            return None
        if len(self.calls) == 1:
            return self.calls[0].prompt_hash
        carries = {"call_prompt_hashes": [call.prompt_hash for call in self.calls]}
        return hashlib.sha256(canonical_json(carries).encode("ascii")).hexdigest()

    @property
    def prompt_hash_reason(self) -> str | None:
        """Why the campaign records no prompt hash, or ``None`` when it records one."""
        return None if self.calls else PROMPT_HASH_REASON_NO_CALL

    @property
    def model_id(self) -> str | None:
        """The declared model id of the campaign's calls (one model per campaign)."""
        return self.calls[0].model_id if self.calls else None

    @property
    def model_version(self) -> str | None:
        """The model string that answered, as the provider reported it."""
        return self.calls[0].model_version if self.calls else None

    @property
    def proposer_seed(self) -> int | None:
        """The seed sent to the model, or ``None`` with :attr:`proposer_seed_reason`."""
        return self.calls[0].proposer_seed if self.calls else None

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why no seed was sent (the provider accepts none), or ``None``."""
        return self.calls[0].proposer_seed_reason if self.calls else None

    @property
    def prompt_tokens(self) -> int | None:
        """The campaign's prompt tokens, or ``None`` when a call reported no usage."""
        return self._total(lambda call: call.prompt_tokens)

    @property
    def completion_tokens(self) -> int | None:
        """The campaign's completion tokens, or ``None`` when a call reported no usage."""
        return self._total(lambda call: call.completion_tokens)

    @property
    def tokens_reason(self) -> str | None:
        """Why the token counts are null, or ``None`` when they are complete."""
        if not self.calls:
            return PROMPT_HASH_REASON_NO_CALL
        if all(call.tokens_reason is None for call in self.calls):
            return None
        return TOKENS_REASON_NOT_REPORTED

    def _total(self, pick: Callable[[CallRecord], int | None]) -> int | None:
        values = [pick(call) for call in self.calls]
        if not values or any(value is None for value in values):
            return None
        return sum(value for value in values if value is not None)

    @property
    def cost_estimate(self) -> Decimal | None:
        """The campaign's model cost, or ``None`` with :attr:`cost_reason`."""
        prices = [call.cost_estimate for call in self.calls]
        if not prices or any(price is None for price in prices):
            return None
        return sum((price for price in prices if price is not None), Decimal(0))

    @property
    def cost_reason(self) -> str | None:
        """Why the cost is null, or ``None`` when it is estimated."""
        if not self.calls:
            return PROMPT_HASH_REASON_NO_CALL
        if all(call.cost_reason is None for call in self.calls):
            return None
        if any(call.tokens_reason is not None for call in self.calls):
            return COST_REASON_NO_USAGE
        return COST_REASON_NO_PRICE

    @property
    def model_cost_per_campaign(self) -> Decimal | None:
        """The [G p.32] ``model_cost_per_campaign`` measurement, or ``None`` with a reason."""
        return self.cost_estimate

    def to_mapping(self) -> dict[str, object]:
        """The recording as the mapping a Phase-1 record publishes."""
        return {
            "calls": [call.to_mapping() for call in self.calls],
            "call_count": len(self.calls),
            "prompt_hash": self.prompt_hash,
            "prompt_hash_reason": self.prompt_hash_reason,
            "provider": self.calls[0].provider if self.calls else None,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "proposer_seed": self.proposer_seed,
            "proposer_seed_reason": self.proposer_seed_reason,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens_reason": self.tokens_reason,
            "model_cost_per_campaign": (
                None if self.cost_estimate is None else str(self.cost_estimate)
            ),
            "cost_reason": self.cost_reason,
            "currency": CURRENCY,
        }


def _summary_source(
    summary: ProposerContext | Callable[[ProposerRequest], ProposerContext],
) -> Callable[[ProposerRequest], ProposerContext]:
    """Normalize the summary input: a fixed context, or a per-request builder."""
    if isinstance(summary, ProposerContext):
        fixed = summary

        def constant(_: ProposerRequest) -> ProposerContext:
            return fixed

        return constant
    return summary


class LlmProposer:
    """The [G p.28] proposer, answered by an LLM through a :class:`Provider`.

    The discovery-only summary is injected (the frozen :class:`ProposerRequest` carries the campaign
    identity, the budget and the recorded feedback payload - not the discovery numbers), either as
    one :class:`~aiquant.holdout.seal.ProposerContext` or as a builder the caller uses to read the
    discovery region through C1's role constructors. Both are typed: the prompt builder refuses
    anything that is not a redacted context.
    """

    __slots__ = (
        "_last_response",
        "_limits",
        "_max_output_tokens",
        "_provider",
        "_records",
        "_seed",
        "_summary",
        "policy_version",
    )

    def __init__(
        self,
        provider: Provider,
        limits: ProposalLimits,
        *,
        seed: int,
        summary: ProposerContext | Callable[[ProposerRequest], ProposerContext],
        policy_version: str = LLM_PROPOSER_POLICY_VERSION,
        max_output_tokens: int = 4096,
    ) -> None:
        self._provider = provider
        self._limits = limits
        self._seed = seed
        self._summary = _summary_source(summary)
        self._records: list[CallRecord] = []
        self._last_response: str | None = None
        self._max_output_tokens = max_output_tokens
        self.policy_version = policy_version

    @property
    def last_response(self) -> str | None:
        """The last completed response's text (the dry run prints it; records keep its digest)."""
        return self._last_response

    @property
    def provider(self) -> Provider:
        """The provider this proposer calls."""
        return self._provider

    @property
    def limits(self) -> ProposalLimits:
        """The frozen limits every response is validated against."""
        return self._limits

    @property
    def proposer_seed(self) -> int | None:
        """The recorded seed, or ``None`` with :attr:`proposer_seed_reason` ([G p.25]).

        A provider that accepts no ``seed`` parameter cannot fix the model's randomness, so the
        honest record is *no seed* with the reason - never a seed that was not sent.
        """
        return self._seed if self._provider.identity.seeds_supported else None

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why no seed is recorded, or ``None`` when one is."""
        if self._provider.identity.seeds_supported:
            return None
        return NO_SEED_REASON_PROVIDER_UNSUPPORTED

    @property
    def last_recording(self) -> ProposerRecording | None:
        """Every completed call so far, or ``None`` before the first completed call."""
        return ProposerRecording(tuple(self._records)) if self._records else None

    @property
    def prompt_hash(self) -> str | None:
        """The recorded canonical prompt hash ([G p.25]); the C6 record's live field."""
        recording = self.last_recording
        return None if recording is None else recording.prompt_hash

    @property
    def prompt_hash_reason(self) -> str | None:
        """Why the record carries no prompt hash, or ``None`` when it carries one."""
        recording = self.last_recording
        return PROMPT_HASH_REASON_NO_CALL if recording is None else recording.prompt_hash_reason

    def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
        """One [G p.28] proposal set, with its call recorded on success and nothing on failure.

        The **request's** ceilings are the operative ones: the campaign's own budget is what the
        model is told to respect and what the response is validated against (the same reading the
        scripted proposer takes from ``request.max_hypotheses``/``max_variants_per_hypothesis``).
        The proposer's constructed :class:`ProposalLimits` remain the frozen reference for the card,
        the check list, the start list and the unique-evaluation ceiling.

        Raises:
            ProposerError: the summary is not a redacted context
                (``PROMPT_CONTEXT_NOT_REDACTED``), the provider failed (``PROVIDER_*``), or the
                response broke the declared contract (``CARD_*``, ``RESPONSE_MALFORMED``,
                ``PROPOSAL_LIMIT_EXCEEDED``, ``VARIANT_LIMIT_EXCEEDED``). Nothing is recorded for
                a call that did not return.
        """
        summary = self._summary(request)
        if not isinstance(summary, ProposerContext):
            raise ProposerError(
                "the discovery summary source returned "
                f"{type(summary).__name__}, not a ProposerContext; the prompt input is typed "
                "redacted (PD51/PD55)",
                ProposerRefusal.PROMPT_CONTEXT_NOT_REDACTED,
            )
        limits = replace(
            self._limits,
            max_hypotheses=request.max_hypotheses,
            max_variants_per_hypothesis=request.max_variants_per_hypothesis,
        )
        envelope = PromptEnvelope.for_request(request, limits=limits, summary=summary)
        prompt = build_prompt(envelope)
        prompt_hash = canonical_prompt_hash(prompt)
        identity = self._provider.identity
        completion = self._provider.complete(
            CompletionRequest(
                system=prompt.system,
                user=prompt.user,
                seed=self.proposer_seed,
                max_output_tokens=self._max_output_tokens,
            )
        )
        proposals = parse_response(completion.text, request=request, limits=limits)
        self._records.append(
            self._call_record(
                request=request,
                completion=completion,
                prompt_hash=prompt_hash,
                model_id=identity.model_id,
            )
        )
        self._last_response = completion.text
        return proposals

    def _call_record(
        self,
        *,
        request: ProposerRequest,
        completion: Completion,
        prompt_hash: str,
        model_id: str,
    ) -> CallRecord:
        """The record of one completed call (usage and cost null-with-reason when missing)."""
        usage = completion.usage
        price = PRICE_TABLE.get(model_id)
        estimated: Decimal | None = None
        cost_reason: str | None = None
        if usage is None:
            cost_reason = COST_REASON_NO_USAGE
        elif price is None:
            cost_reason = COST_REASON_NO_PRICE
        else:
            estimated = cost_estimate(usage, price)
        return CallRecord(
            call_index=len(self._records) + 1,
            subject_id=request.campaign_id,
            prompt_hash=prompt_hash,
            response_sha256=hashlib.sha256(completion.text.encode("utf-8")).hexdigest(),
            provider=self._provider.identity.provider,
            model_id=model_id,
            model_version=completion.model_id,
            proposer_seed=self.proposer_seed,
            proposer_seed_reason=self.proposer_seed_reason,
            prompt_tokens=None if usage is None else usage.prompt_tokens,
            completion_tokens=None if usage is None else usage.completion_tokens,
            tokens_reason=None if usage is not None else TOKENS_REASON_NOT_REPORTED,
            cost_estimate=estimated,
            cost_reason=cost_reason,
        )
