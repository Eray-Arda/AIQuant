"""Phase 1 (P1): the LLM proposer and the LLM critic behind the [G p.28] process contract.

Authority: [G p.28] (the proposer/critic roles and the hypothesis card), [G p.25] ("Record model
randomness, data-generator parameters and prompts as part of each campaign"; "Publish runtime and
cost alongside error/power estimates"), [G p.32] ("Measure … model cost per campaign"; real
discovery performance is Phase 1's, and a dry run views none of it) and PD53-PD55 of
``docs/plan_phase1.md``.

The 0C scripted proposer and critic (:mod:`aiquant.campaigns.proposer`,
:mod:`aiquant.campaigns.critic`) stay the reference implementations of the frozen interfaces in
:mod:`aiquant.campaigns.interfaces`; this package implements the *same* protocols with a model in
the loop, so the campaign pipeline needs no change when the roles are swapped (PD53). What changes
is what gets **recorded**: the campaign record's ``prompt_hash`` (null with reason ``no_llm_in_0c``
in 0C) becomes live, and the [G p.32] ``model_cost_per_campaign`` measurement gains a value where
the C6 runtime module publishes it.

Public surface::

    from aiquant.search.proposer import (
        FakeProvider, LlmCritic, LlmProposer, ProposalLimits, build_prompt,
    )

    limits = ProposalLimits.from_spec(spec)                 # the frozen ceilings
    proposer = LlmProposer(provider, limits, seed=seed, summary=proposer_context)
    proposals = proposer.propose(request)                   # the [G p.28] Proposer protocol
    critic = LlmCritic(provider)
    outcomes = [critic.review(proposal) for proposal in proposals]
    proposer.last_recording.to_mapping()                    # prompt hash, model, tokens, cost

Every test and the ``--dry-run`` CLI use :class:`~aiquant.search.proposer.providers.FakeProvider`:
no network call, no key, byte-identical across runs. The live providers are opt-in and are never
exercised by the test suite (``docs/phase1_llm_proposer.md`` carries the manual smoke procedure).
"""

from __future__ import annotations

from aiquant.search.proposer.critic import (
    CRITIC_REASK_REFUSALS,
    CRITIC_SYSTEM_PROMPT,
    CRITIQUE_SCHEMA_VERSION,
    LLM_CRITIC_VERSION,
    MAX_CRITIC_ATTEMPTS,
    CriticLedger,
    LlmCritic,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.llm import (
    LLM_PROPOSER_POLICY_VERSION,
    MAX_PROPOSER_ATTEMPTS,
    PRICE_TABLE,
    REASK_REFUSALS,
    CallRecord,
    LlmProposer,
    ProposerRecording,
    cost_estimate,
)
from aiquant.search.proposer.prompt import (
    CARD_FIELDS,
    CRITIC_CHECKS_DECLARED,
    START_LIST_FAMILIES,
    Prompt,
    PromptEnvelope,
    ProposalLimits,
    build_prompt,
    canonical_prompt_hash,
    parse_response,
)
from aiquant.search.proposer.providers import (
    DEEPSEEK_ENDPOINT,
    DEEPSEEK_MODEL_ID,
    FAKE_MODEL_ID,
    OPENAI_ENDPOINT,
    OPENAI_MODEL_ID,
    ChatCompletionsProvider,
    Completion,
    CompletionRequest,
    CompletionUsage,
    Endpoint,
    FakeProvider,
    HttpConfig,
    HttpJsonClient,
    ModelIdentity,
    ModelPrice,
    Provider,
    ProviderKey,
    deepseek_provider,
    openai_provider,
)

__all__ = [
    "CARD_FIELDS",
    "CRITIC_CHECKS_DECLARED",
    "CRITIC_REASK_REFUSALS",
    "CRITIC_SYSTEM_PROMPT",
    "CRITIQUE_SCHEMA_VERSION",
    "DEEPSEEK_ENDPOINT",
    "DEEPSEEK_MODEL_ID",
    "FAKE_MODEL_ID",
    "LLM_CRITIC_VERSION",
    "LLM_PROPOSER_POLICY_VERSION",
    "MAX_CRITIC_ATTEMPTS",
    "MAX_PROPOSER_ATTEMPTS",
    "OPENAI_ENDPOINT",
    "OPENAI_MODEL_ID",
    "PRICE_TABLE",
    "REASK_REFUSALS",
    "START_LIST_FAMILIES",
    "CallRecord",
    "ChatCompletionsProvider",
    "Completion",
    "CompletionRequest",
    "CompletionUsage",
    "CriticLedger",
    "Endpoint",
    "FakeProvider",
    "HttpConfig",
    "HttpJsonClient",
    "LlmCritic",
    "LlmProposer",
    "ModelIdentity",
    "ModelPrice",
    "Prompt",
    "PromptEnvelope",
    "ProposalLimits",
    "ProposerError",
    "ProposerRecording",
    "ProposerRefusal",
    "Provider",
    "ProviderKey",
    "build_prompt",
    "canonical_prompt_hash",
    "cost_estimate",
    "deepseek_provider",
    "openai_provider",
    "parse_response",
]
