"""The typed refusals of the Phase-1 LLM proposer and critic ([G p.28]; PD53-PD55).

Design: plan P1 (``docs/plan_phase1.md``) and the [G p.28] process contract in
``docs/search_protocol.md`` section 9. Every boundary this package refuses at is named here, so a
refusal is greppable and never a silent default: a model response that omits a required card field,
a verdict that omits one of the frozen checks, a provider transport failure, a timeout, a missing
key, and a payload that tries to carry validation/holdout content into the prompt builder.

A refusal is *typed*: :class:`ProposerError` carries the :class:`ProposerRefusal` code of the
boundary it refused at (the same shape as the C6 campaign path's
:class:`aiquant.campaigns.errors.CampaignError`), and a refusal is raised **before** any partial
record is written (PD53: the recorded fields of a failed call are the reason, never a half-record).
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["ProposerError", "ProposerRefusal"]


class ProposerRefusal(StrEnum):
    """The named refusals of the LLM proposer/critic path.

    ``CARD_FIELD_*`` are the [G p.28] hypothesis-card boundaries (a field may be null only with a
    declared reason, and a field that is *omitted* is a refusal, never a default); ``PROVIDER_*``
    are transport boundaries; ``PROMPT_*`` are the PD51/PD55 prompt-isolation boundaries;
    ``CAMPAIGN_SCOPE_*`` are the per-campaign provenance boundaries ([G p.25]: a record's prompt
    hash and cost belong to *its own* campaign, never to a proposer's whole history).
    """

    CARD_FIELD_MISSING = "CARD_FIELD_MISSING"
    CARD_FIELD_EMPTY = "CARD_FIELD_EMPTY"
    CARD_NULL_WITHOUT_REASON = "CARD_NULL_WITHOUT_REASON"
    CARD_REASON_WITHOUT_NULL = "CARD_REASON_WITHOUT_NULL"
    CRITIC_CHECK_MISSING = "CRITIC_CHECK_MISSING"
    RESPONSE_MALFORMED = "RESPONSE_MALFORMED"
    PROPOSAL_LIMIT_EXCEEDED = "PROPOSAL_LIMIT_EXCEEDED"
    VARIANT_LIMIT_EXCEEDED = "VARIANT_LIMIT_EXCEEDED"
    PROVIDER_KEY_MISSING = "PROVIDER_KEY_MISSING"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_HTTP_ERROR = "PROVIDER_HTTP_ERROR"
    PROVIDER_TRANSPORT_ERROR = "PROVIDER_TRANSPORT_ERROR"
    PROVIDER_RESPONSE_INVALID = "PROVIDER_RESPONSE_INVALID"
    PROMPT_CONTEXT_NOT_REDACTED = "PROMPT_CONTEXT_NOT_REDACTED"
    PROMPT_FEEDBACK_NOT_REDACTED = "PROMPT_FEEDBACK_NOT_REDACTED"
    SPEC_MISMATCH = "SPEC_MISMATCH"
    CRITIC_CHECK_UNKNOWN = "CRITIC_CHECK_UNKNOWN"
    MODEL_PRICE_MISSING = "MODEL_PRICE_MISSING"
    CAMPAIGN_SCOPE_MISSING = "CAMPAIGN_SCOPE_MISSING"
    CAMPAIGN_SCOPE_MISMATCH = "CAMPAIGN_SCOPE_MISMATCH"
    DRY_RUN_LIVE_PROVIDER_REFUSED = "DRY_RUN_LIVE_PROVIDER_REFUSED"


class ProposerError(Exception):
    """A proposer/critic-path refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: ProposerRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
