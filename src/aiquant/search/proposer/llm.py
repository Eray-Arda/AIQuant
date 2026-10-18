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

* **a call that did not return records nothing.** A transport failure or a timeout happens before
  the recorder is touched, so the recording stays exactly as it was - a half-record is never
  written. A *completed* call whose response the parser refuses is different: the model ran and
  the call was billed, so it is recorded with its ``refusal_code``, tokens and cost, and then it is
  re-asked or re-raised;
* **missing is never zero.** A provider that reports no usage, or a model with no declared price,
  yields ``None`` with a reason for the token counts and the cost estimate, never a 0 that would
  read as a measured value.

The **bounded re-ask policy** (2026-10-16) lives in :meth:`LlmProposer.propose`: a completed call
whose response the parser refuses with ``RESPONSE_MALFORMED`` or a ``CARD_*`` code is re-asked -
same prompt, same seed - up to :data:`MAX_PROPOSER_ATTEMPTS` calls per request, each attempt its
own recorded call in the open campaign scope. When every attempt is refused the last refusal is
re-raised: the policy spends and records, it never fabricates ([G p.25]: "Do not overwrite a
failed run with a successful retry. A retry links to its predecessor and declares whether inputs
changed" - the ``attempt_index`` is that link, and the identical ``prompt_hash`` and seed declare
that the inputs did not change).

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
    "MAX_PROPOSER_ATTEMPTS",
    "NO_SEED_REASON_PROVIDER_UNSUPPORTED",
    "PRICE_TABLE",
    "PROMPT_HASH_REASON_NO_CALL",
    "REASK_REFUSALS",
    "TOKENS_REASON_NOT_REPORTED",
    "CallRecord",
    "LlmProposer",
    "ProposerRecording",
    "cost_estimate",
]

#: The proposer's policy version, recorded in every campaign record ([G p.25], PD53). PD53: "a
#: prompt change is a new ``proposer_policy_version``, never a silent edit".
#: **v17 (2026-10-18)** change: one sentence states the PD52 neighborhood budget - each declared
#: window up to 2 slots, each parameter 2, one universe variant; at most 3 windows with no
#: parameters, 2 with one, 1 with two; a declaration constructing more than 8 slots is refused
#: before evaluation. Evidence: P1-REAL-0035's end-of-campaign refusal (a 9-slot neighborhood).
#: Prompt text only (docs/phase1_llm_proposer.md section 24; specs/lpr_design.md section 23).
#: **v16 (2026-10-18)** change: one sentence states the operand-type rule - a return combines only
#: with a return, a funding rate with neither, and rank/zscore/sign produce dimensionless scores
#: that combine only with other scores; the rewrite is to rank each side separately. Evidence:
#: P1-REAL-0032's two ``TYPE_INCOMPATIBLE_ADDITIVE`` refusals. Prompt text only
#: (docs/phase1_llm_proposer.md section 23; specs/lpr_design.md section 22).
#: **v15 (2026-10-18)** change: one sentence states the exact-surd boundary - ``volatility``,
#: ``trailing_sd`` and ``zscore`` may be ranked or compared to a literal (exact ordering) but never
#: used inside arithmetic; a division by ``volatility`` is refused at evaluation. Evidence:
#: P1-REAL-0029's three ``arithmetic on an exact surd`` failures. Prompt text only
#: (docs/phase1_llm_proposer.md section 22; specs/lpr_design.md section 21).
#: **v14 (2026-10-18)** change: one sentence states the frozen expression-depth limit (at most 4
#: nodes on any root-to-leaf path, leaf included) with two boundary examples and the rewrite
#: guidance. Evidence: P1-REAL-0028 recorded fourteen ``EXPRESSION_DEPTH_EXCEEDED`` refusals
#: (depth 5 or 6 > 4). Prompt text only; the limit check is untouched
#: (docs/phase1_llm_proposer.md section 21; specs/lpr_design.md section 20).
#: **v13 (2026-10-18)** change: one sentence states that ``gross_limit`` is a decimal literal
#: written in the source (never a declared symbol; a block key is a structural declaration) and
#: that a tunable threshold belongs in the mask or the score. Evidence: P1-REAL-0027 recorded
#: sixteen compile refusals of one shape, ``gross_limit must be a decimal literal, got 'cap'``
#: (the model declared ``cap: 49/50`` and wrote ``gross_limit: cap``). Prompt text only; the
#: grammar's deliberate refusal stays (docs/phase1_llm_proposer.md section 20; specs/lpr_design.md
#: section 19).
#: **v12 (2026-10-18)** change: one sentence states the rolling operators' calling conventions -
#: ``lag(x, n=<integer>)`` (never ``days``), ``trailing_mean(x, days=<n>)``, ``trailing_sd(x,
#: days=<n>)``, ``delta(x, days=<n>)`` - and that a rolling call without its window or with the
#: wrong argument name is refused before evaluation. Evidence: P1-REAL-0026 recorded ten compile
#: refusals of one shape, ``lag(close, days=2)`` (the v11 ``days=`` generalized to ``lag``). Prompt
#: text only; every earlier sentence byte-for-byte (docs/phase1_llm_proposer.md section 19;
#: specs/lpr_design.md section 18).
#: **v11 (2026-10-17)** change: one paragraph in the fixed text states the calling convention of
#: the two windowed fields - ``past_funding_sum(days=<n>)`` (the exact sum of ``funding_rate``
#: over the last n completed days) and ``volatility(days=<n>)`` (the trailing sample standard
#: deviation of ``ret_1d``), each read only with a grid day count - and the closed frozen operator
#: set (``lag``, ``trailing_mean``, ``trailing_sd``, ``delta``/``momentum``, ``rank``, ``zscore``,
#: ``sign``, ``clip``, the arithmetic, comparison and boolean operators), naming
#: ``past_funding_sum`` the only summing primitive. Evidence: P1-REAL-0022's re-run recorded three
#: compile refusals of six proposals - ``'sum' is not a frozen operator`` twice and a bare
#: ``past_funding_sum`` (``WINDOW_UNIT_NOT_EXPLICIT``) once: the request published the field names
#: and the grid but neither the calling convention nor the operator set. **Prompt text only**: the
#: request block and its schema stay v2, the response sketch, the parser, the compiler, the binding
#: guard, :data:`REASK_REFUSALS` and :data:`MAX_PROPOSER_ATTEMPTS` are untouched, and no record
#: field moves. The [G p.28] text, the v4 width nudge, the v5 scale sentence, the v6 either-or
#: rule, the v7 negation sentence, the v8 expressibility sentence, the v9 at-least-one-variant
#: sentence and the v10 declared-symbol sentence are carried byte-for-byte
#: (docs/phase1_llm_proposer.md section 18; specs/lpr_design.md section 17).
#: **v10 (2026-10-17)** change: the ``declared_parameters`` paragraph now states the converse rule
#: in one sentence - every symbol a ``source`` reads that is not a declared readable field or a
#: frozen operator must appear in ``declared_parameters`` with an exact numeric value; a variant
#: whose ``source`` reads an undeclared symbol is refused before or at evaluation, never defaulted
#: or read from the panel. Evidence: P1-REAL-0015 (A0008, ``funding_rate_30d``) and P1-REAL-0017
#: (A0008, ``funding_rate_lag``) each recorded ``evaluation_failed:EvaluationInputError`` from the
#: D155 binding guard; the fixed text stated only that a declared symbol must be one the source
#: uses, never the converse. **Prompt text only**: the request block and its schema stay v2, the
#: response sketch, the parser, the compiler, the binding guard, :data:`REASK_REFUSALS` and
#: :data:`MAX_PROPOSER_ATTEMPTS` are untouched, and no record field moves. The [G p.28] text, the
#: v4 width nudge, the v5 scale sentence, the v6 either-or rule, the v7 negation sentence, the v8
#: expressibility sentence and the v9 at-least-one-variant sentence are carried byte-for-byte
#: (docs/phase1_llm_proposer.md section 17; specs/lpr_design.md section 16).
#: **v9 (2026-10-17)** change: the fixed text states the at-least-one-variant rule in one sentence
#: after the seven-field card list - every hypothesis must declare at least one variant in its
#: ``variants`` list, and a hypothesis that declares none is refused and re-asked. Evidence:
#: P1-REAL-0014 ran round 1 fully and refused in round 2 with ``RESPONSE_MALFORMED:
#: hypotheses[3] declares no variants; a hypothesis declares at least one`` (RC=3); the parser has
#: always refused an empty ``variants`` list and ``RESPONSE_MALFORMED`` is in
#: :data:`REASK_REFUSALS`, so every re-ask returned the same shape. **Prompt text only**: the
#: request block and its schema stay v2, the response sketch, the parser, :data:`REASK_REFUSALS`
#: and :data:`MAX_PROPOSER_ATTEMPTS` are untouched, and the frozen C2 grammar/compiler is untouched
#: (``COMPILER_VERSION`` stays ``c2-dsl-1``); no record field moves. The [G p.28] text, the v4
#: width nudge, the v5 scale sentence, the v6 either-or rule, the v7 negation sentence and the v8
#: expressibility sentence are carried byte-for-byte (docs/phase1_llm_proposer.md section 16;
#: specs/lpr_design.md section 15).
#: **v7 (2026-10-17)**
#: change: the variant-source paragraph gains one sentence teaching the DSL's negation form - the
#: language has no unary minus, so a score is negated as ``0 - X`` or by multiplying by the literal
#: ``-1`` (inline example: ``rank(0 - momentum(close, days=2))``). Evidence: P1-REAL-0009's record
#: (D166) carried four compile refusals, all the reversal family, every one
#: ``UNRESTRICTED_CODE_EXECUTION: malformed expression: unexpected token '-'`` - the model wrote
#: ``rank(-momentum(close, days=2))``, and the same shape accounts for 4 of 8 proposals in
#: P1-REAL-0008 and -0009. **Prompt text only**: the request block stays schema v2 (no wire-shape
#: change), the response sketch, the parser, :data:`REASK_REFUSALS` and
#: :data:`MAX_PROPOSER_ATTEMPTS` are untouched, the frozen C2 grammar/compiler is untouched
#: (``COMPILER_VERSION`` stays ``c2-dsl-1``), and no record field moves
#: (docs/phase1_llm_proposer.md section 14; specs/lpr_design.md section 13).
#: **v8 (2026-10-17)** change: the fixed text states the expressibility constraint beside the
#: ``available_inputs`` paragraph - the block is the closed vocabulary a variant's ``source`` may
#: read; a start-list family whose mechanism requires an input outside that set cannot be turned
#: into a variant here, and a proposal naming such an input (or inventing an operator) is refused
#: before evaluation and spends draw budget for nothing. Evidence: P1-REAL-0011's two
#: ``past_funding_interaction`` compile refusals invented ``funding_rate_average``; P1-REAL-0010's
#: one funding proposal read ``funding_rate`` (refused ``reliance_on_an_unavailable_input``); the
#: family drew ~2 of every 8 proposals across 0008-0011 and evaluated none. **Prompt text only**:
#: the request block and its schema stay v2, ``limits.start_list_families`` still publishes the
#: frozen four [G p.28] families verbatim (D154), no family is forbidden, and the sentence explains
#: (never replaces) the v4 diversity clause (docs/phase1_llm_proposer.md section 15;
#: specs/lpr_design.md section 14).
#: **v7 (2026-10-17)** change: the variant-source paragraph states the DSL's negation form (``0 -
#: X`` or ``X * -1``; the frozen grammar has no unary minus), with one inline example. Evidence:
#: P1-REAL-0009's four compile refusals were all the reversal family's ``rank(-momentum(...))``.
#: **Prompt text only**: the grammar, compiler and parser are untouched, so the un-negated form
#: still refuses with the same code and detail (docs/phase1_llm_proposer.md section 14;
#: specs/lpr_design.md section 13).
#: **v6 (2026-10-17)** change: the card paragraph now states the either-or rule - each card field is
#: either a stated value with its ``null_reason`` null or omitted, or ``value: null`` with a
#: non-empty ``null_reason``, never both; a field that carries both, and an omitted field, are
#: refused and re-asked. It replaces the v5 sentence that stated only the null branch (the sentence
#: it supersedes is package-authored, not [G] text; every [G p.28] sentence, the v4 nudge paragraph
#: and the v5 scale sentence are byte-for-byte). Evidence: P1-REAL-0009's third attempt refused in
#: seconds with ``CARD_REASON_WITHOUT_NULL``
#: (``hypotheses[3].card.what_is_predicted states a value and a null_reason together``) after the
#: three declared attempts - the live model returned the same malformed card shape every time
#: because the prompt never said the two keys may not be populated together, while the answer
#: sketch beside it showed both (sampling-dependent: earlier v4/v5 campaigns parsed fine).
#: **Prompt text only**: the request block stays schema v2 (no wire-shape change), the response
#: sketch and the parser are untouched (a value beside a reason still refuses with the same code
#: and message), :data:`REASK_REFUSALS` and :data:`MAX_PROPOSER_ATTEMPTS` are untouched, and no
#: record field moves (docs/phase1_llm_proposer.md section 13; specs/lpr_design.md section 12).
#: **v5 (2026-10-16)** change: the worked example's mask is a liquidity **floor** on the panel's
#: scale
#: (``mask: eligible AND quote_volume > floor``, ``declared_parameters: [["floor", 1000000]]``,
#: ``trend_floor``), and the availability paragraph states ``quote_volume`` is a per-day
#: USD-notional measure (order 10^6 to 10^9 on this panel), so a mask threshold is chosen on that
#: scale - "a threshold like 0.01 is off-scale - it admits nothing that trades". Evidence: the v4
#: example (``quote_volume < cap`` with ``cap = 0.01``) admits nothing on the C3 fixture panel
#: (eligible volumes 12,000,000..28,800,000; every rebalance ``per_leg = 0``) and at most one
#: zero-volume cell on any real-panel day, and the live model copies the example's shape
#: (P1-REAL-0007's A0003 declared exactly this ``cap``). **Prompt text only**: the request block
#: stays schema v2 (no wire-shape change), the card contract, the parser, every ceiling and the
#: deterministic machinery are untouched (docs/phase1_llm_proposer.md section 11;
#: specs/lpr_design.md section 10). **v4** change: the system prompt's first paragraph anchors the
#: draw on the **request's own** ``limits`` keys and says the budget is there to be used - several
#: distinct, independently reasoned hypotheses are preferred to one, family diversity is encouraged
#: wherever the published ``available_inputs`` vocabulary can express it, and [G p.28]'s "not a
#: target to fill with duplicates" stays the quality bar. Evidence: the seven real campaigns
#: (``data/reports/phase1/P1-REAL-0001..0007``) drew 3 proposals per round in a single family
#: against ``search.hypotheses_max = 20``, and P1-REAL-0007 ended on
#: ``stopped_family_all_variants_failed`` with 2 unique evaluations of 1,000 (policy v4:
#: docs/phase1_llm_proposer.md section 10; specs/lpr_design.md section 9). **v3** change: the
#: system prompt states the availability rule
#: and points at the request's published input vocabularies (`prompt.SYSTEM_PROMPT`; P1-REAL-0001
#: ran zero evaluations without them) - `prompt.PROMPT_SCHEMA_VERSION` moved to v2 in the same
#: change, because the request block's wire shape changed too. **v2** changes: the
#: `declared_parameters` / `declared_windows_days` prompt clarification with the worked variant
#: example, and the bounded re-ask policy (:data:`MAX_PROPOSER_ATTEMPTS`,
#: :data:`REASK_REFUSALS`). v1 was the initial P1 build.
LLM_PROPOSER_POLICY_VERSION: Final = "llm-p1-proposer-v17"

#: The bounded re-ask policy's cap: **one first attempt plus two re-asks** per
#: :meth:`LlmProposer.propose` request. The controller specified the number (package brief
#: 2026-10-16); [G] states no retry count. It is a declared constant - not a CLI flag, not a
#: constructor argument and not a spec leaf - so every phase-1 caller runs the same policy, and a
#: change to it is a new ``proposer_policy_version``.
MAX_PROPOSER_ATTEMPTS: Final = 3

#: The refusals a completed live proposer call is re-asked after: the response did not parse
#: (``RESPONSE_MALFORMED``) or broke the card contract (``CARD_*``). Everything else propagates on
#: its first refusal: a ``PROVIDER_*`` failure never returned (nothing to re-ask), and a frozen
#: ceiling breach or a pre-call boundary is a deliberate refusal, not a fresh-draw shape error.
REASK_REFUSALS: Final[frozenset[ProposerRefusal]] = frozenset(
    {
        ProposerRefusal.RESPONSE_MALFORMED,
        ProposerRefusal.CARD_FIELD_MISSING,
        ProposerRefusal.CARD_FIELD_EMPTY,
        ProposerRefusal.CARD_NULL_WITHOUT_REASON,
        ProposerRefusal.CARD_REASON_WITHOUT_NULL,
    }
)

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
#: Why no reasoning effort was sent: the provider declares none (the parameter is not sent).
REASONING_EFFORT_REASON_NOT_SENT: Final = (
    "the provider declares no reasoning effort, so no reasoning_effort parameter was sent"
)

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
        prompt_usd_per_million="2.00",
        completion_usd_per_million="10.00",
        source=(
            "declared standard-tier list price for gpt-6.1-sol (OpenAI's published model page, "
            "read 2026-10-17: $2 / $10 per 1M prompt/completion tokens); the table models prompt "
            "and completion tokens only - cached-input and cache-write prices are not used by "
            "this cost path; never fetched at run time"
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

    ``attempt_index`` is the 1-based index of this call **within its request**, the link [G p.25]
    requires of a retry ("A retry links to its predecessor and declares whether inputs changed").
    ``1`` is a first attempt - and every critic call, because the critic has no re-ask policy -
    while a re-ask records ``2``, ``3``, …. It is a required field rather than a default so a row
    cannot silently claim to be a first attempt.

    A **billed call whose response was refused** is still a completed call: ``refusal_code`` names
    the parse refusal (``CARD_FIELD_MISSING``, ``PROPOSAL_LIMIT_EXCEEDED``, …) and the tokens and
    the cost are recorded as they were reported, because the model ran and the money was spent.
    Only a call that never returned (a transport failure, a timeout) records nothing.

    ``seed_capability_note`` is the provider's **declared** statement about honouring a seed. A
    vendor capability is an assumption until it is verified, and an ignored seed would overstate
    reproducibility, so the note travels with every row rather than living in a comment.
    """

    call_index: int
    attempt_index: int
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
    refusal_code: str | None = None
    seed_capability_note: str | None = None
    #: The reasoning effort the call was sent with, or None with ``reasoning_effort_reason`` (the
    #: either/or discipline the other optional cells follow): the effort shapes the response, so a
    #: reader of the record must see it.
    reasoning_effort: str | None = None
    #: The reason no effort is recorded, when none is: a row constructed without an effort states
    #: that none was sent rather than leaving both cells null (missing is never zero).
    reasoning_effort_reason: str | None = REASONING_EFFORT_REASON_NOT_SENT

    def __post_init__(self) -> None:
        if self.attempt_index < 1:
            raise ProposerError(
                f"the attempt index {self.attempt_index} counts from 1: a call is a first attempt "
                "or a numbered re-ask, never an unnumbered one",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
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
        if (self.reasoning_effort is None) == (self.reasoning_effort_reason is None):
            raise ProposerError(
                "a call records either its reasoning effort or the reason none was sent, never "
                "both and never neither (missing is never zero)",
                ProposerRefusal.RESPONSE_MALFORMED,
            )

    def to_mapping(self) -> dict[str, object]:
        """The call as the row a Phase-1 record publishes."""
        return {
            "call_index": self.call_index,
            "attempt_index": self.attempt_index,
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
            "refusal_code": self.refusal_code,
            "seed_capability_note": self.seed_capability_note,
            "reasoning_effort": self.reasoning_effort,
            "reasoning_effort_reason": self.reasoning_effort_reason,
        }


@dataclass(frozen=True, slots=True)
class ProposerRecording:
    """**One campaign's** completed calls, in order: that campaign's recorded provenance.

    A recording is scoped to one campaign by construction (:meth:`LlmProposer.start_campaign`): the
    ``prompt_hash`` a campaign record carries must regenerate from *that campaign's* inputs, and its
    cost line must be *that campaign's* spend - a proposer reused across a 400-campaign batch never
    blends two campaigns into one record.

    ``prompt_hash`` is one call's canonical hash, or - when a campaign needed several calls - the
    SHA-256 over the canonical JSON of their ordered hashes (the same recipe as
    :func:`aiquant.search.spec.canonical_json`), so a rebuilt run regenerates it. A campaign that
    recovered from a re-ask therefore records the digest over its attempts' hashes, repeated
    hashes included: two calls really did carry the same prompt. The token and cost totals are
    ``None`` with a reason when any call lacked that value: a partial total is never published as
    a total. ``refused_calls`` counts the billed calls whose response was refused: they are in the
    totals (the model ran and the money was spent) and they are named.

    ``policy_version`` names the proposer policy the calls were billed under (PD53), and
    :attr:`reattempts` is the campaign's attempt count - how many extra calls its requests needed
    (:data:`MAX_PROPOSER_ATTEMPTS` bounds each request). Both are evidence: a reader of the
    recording sees the policy and the re-ask effort without inferring either from elsewhere.
    """

    calls: tuple[CallRecord, ...] = ()
    #: The proposer policy the calls were billed under (PD53); a recording is self-describing.
    policy_version: str = LLM_PROPOSER_POLICY_VERSION

    @property
    def refused_calls(self) -> int:
        """How many of this campaign's billed calls had their response refused by the parser."""
        return sum(1 for call in self.calls if call.refusal_code is not None)

    @property
    def reattempts(self) -> int:
        """The campaign's re-ask count: how many of its calls were attempts after a first one.

        ``attempt_index`` counts from 1 within each request, so a call whose index exceeds 1 is
        exactly one re-ask: the count is the number of extra billed calls the policy caused - the
        attempt count the campaign's evidence publishes. (Within one request, the last call's
        ``attempt_index`` is how many attempts that request took.)
        """
        return sum(1 for call in self.calls if call.attempt_index > 1)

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
            "policy_version": self.policy_version,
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
            "refused_calls": self.refused_calls,
            "reattempts": self.reattempts,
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

    **Recording is campaign-scoped, never instance-scoped.** The proposer is reused across a
    campaign phase (one object, hundreds of campaigns, as C6's own phase code does for the scripted
    role), so :meth:`start_campaign` opens the scope each campaign's calls are recorded into, and
    :attr:`last_recording` / :attr:`prompt_hash` read **that scope only**. A proposal for another
    campaign without a fresh scope is a typed refusal (``CAMPAIGN_SCOPE_MISMATCH``), and a proposal
    before any scope is opened is ``CAMPAIGN_SCOPE_MISSING``: provenance never accumulates across
    campaigns by accident ([G p.25]: the record's prompt hash and cost are the campaign's own).

    **The bounded re-ask policy** lives in :meth:`propose`: a completed call whose response the
    parser refuses with :data:`REASK_REFUSALS` is re-asked - same prompt, same seed - up to
    :data:`MAX_PROPOSER_ATTEMPTS` calls per request, each attempt its own recorded call.
    """

    __slots__ = (
        "_last_response",
        "_limits",
        "_max_output_tokens",
        "_provider",
        "_scope_id",
        "_scope_records",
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
        #: The declared response ceiling. **16384 since the 2026-10-17 model change**: the wire
        #: parameter includes gpt-6.1-sol's reasoning tokens (the measured proposal used 1,023
        #: reasoning + ~4,500 answer tokens), so 4096 truncated the answer to an empty message.
        max_output_tokens: int = 16384,
    ) -> None:
        self._provider = provider
        self._limits = limits
        self._seed = seed
        self._summary = _summary_source(summary)
        self._scope_id: str | None = None
        self._scope_records: list[CallRecord] = []
        self._last_response: str | None = None
        self._max_output_tokens = max_output_tokens
        self.policy_version = policy_version

    @property
    def campaign_scope(self) -> str | None:
        """The campaign id of the open recording scope, or ``None`` before one is opened."""
        return self._scope_id

    def start_campaign(self, campaign_id: str) -> None:
        """Open the recording scope for one campaign (replacing any previous scope).

        The runner calls this before asking for proposals, so the campaign record's ``prompt_hash``
        and cost are read from this campaign's calls alone. Reusing a proposer for a second campaign
        is legitimate *through this method* and refused without it.
        """
        if not campaign_id.strip():
            raise ProposerError(
                "a recording scope needs a non-empty campaign id",
                ProposerRefusal.CAMPAIGN_SCOPE_MISSING,
            )
        self._scope_id = campaign_id
        self._scope_records = []
        self._last_response = None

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
        """The **open campaign's** completed calls, or ``None`` before its first completed call.

        The recording is scoped: a proposer that has already recorded campaign A's calls reports
        nothing for campaign B until ``start_campaign("B")`` opens B's scope, and never reports the
        two together. It carries the policy version the calls were billed under (PD53).
        """
        if not self._scope_records:
            return None
        return ProposerRecording(
            calls=tuple(self._scope_records), policy_version=self.policy_version
        )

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
        """One [G p.28] proposal set, recorded into the open campaign scope.

        The **request's** ceilings are the operative ones: the campaign's own budget is what the
        model is told to respect and what the response is validated against (the same reading the
        scripted proposer takes from ``request.max_hypotheses``/``max_variants_per_hypothesis``).
        The proposer's constructed :class:`ProposalLimits` remain the frozen reference for the card,
        the check list, the start list and the unique-evaluation ceiling.

        **The bounded re-ask policy.** A call that completed but whose response the parser refused
        with :data:`REASK_REFUSALS` (``RESPONSE_MALFORMED``/``CARD_*``) is re-asked with the *same*
        prompt and the *same* seed, up to :data:`MAX_PROPOSER_ATTEMPTS` calls per request; each
        attempt is its own recorded call, with its ``attempt_index`` and its refusal code ([G p.25]:
        nothing is overwritten, and a retry links to its predecessor). Every other refusal
        propagates on its first occurrence. When all attempts are refused, the last refusal is
        re-raised and the proposer never fabricates a proposal set.

        A **billed call whose response is refused** is still recorded (tokens, cost, the refusal
        code) before it is re-asked or re-raised: the model ran, so the cost evidence is complete
        rather than a lower bound. Only a call that never returned - a transport failure or a
        timeout - records nothing, and it is never re-asked.

        Raises:
            ProposerError: no scope is open (``CAMPAIGN_SCOPE_MISSING``) or the open scope is
                another campaign (``CAMPAIGN_SCOPE_MISMATCH``); the summary is not a redacted
                context (``PROMPT_CONTEXT_NOT_REDACTED``); the feedback payload names
                validation/holdout information (``PROMPT_FEEDBACK_NOT_REDACTED``); the provider
                failed (``PROVIDER_*``, nothing recorded, no re-ask); or the response broke the
                declared contract (``CARD_*``, ``RESPONSE_MALFORMED`` - recorded, then re-asked up
                to the cap and re-raised; ``PROPOSAL_LIMIT_EXCEEDED``,
                ``VARIANT_LIMIT_EXCEEDED`` - recorded, then re-raised on the first refusal).
        """
        if self._scope_id is None:
            raise ProposerError(
                f"no recording scope is open: call start_campaign({request.campaign_id!r}) before "
                "proposing, so the campaign's prompt hash and cost are its own ([G p.25])",
                ProposerRefusal.CAMPAIGN_SCOPE_MISSING,
            )
        if request.campaign_id != self._scope_id:
            raise ProposerError(
                f"the open recording scope is {self._scope_id!r} but the request is for "
                f"{request.campaign_id!r}: call start_campaign({request.campaign_id!r}) for the "
                "new campaign - a proposer never folds another campaign's calls into this one",
                ProposerRefusal.CAMPAIGN_SCOPE_MISMATCH,
            )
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
        attempt_index = 1
        while True:
            completion = self._provider.complete(
                CompletionRequest(
                    system=prompt.system,
                    user=prompt.user,
                    seed=self.proposer_seed,
                    max_output_tokens=self._max_output_tokens,
                )
            )
            try:
                proposals = parse_response(completion.text, request=request, limits=limits)
            except ProposerError as refusal:
                self._record_call(
                    request=request,
                    completion=completion,
                    prompt_hash=prompt_hash,
                    model_id=identity.model_id,
                    refusal_code=str(refusal.code),
                    attempt_index=attempt_index,
                )
                if refusal.code not in REASK_REFUSALS or attempt_index == MAX_PROPOSER_ATTEMPTS:
                    raise
                attempt_index += 1
                continue
            self._record_call(
                request=request,
                completion=completion,
                prompt_hash=prompt_hash,
                model_id=identity.model_id,
                refusal_code=None,
                attempt_index=attempt_index,
            )
            self._last_response = completion.text
            return proposals

    def _record_call(
        self,
        *,
        request: ProposerRequest,
        completion: Completion,
        prompt_hash: str,
        model_id: str,
        refusal_code: str | None,
        attempt_index: int,
    ) -> None:
        """Append one completed call to **the open campaign's** scope."""
        self._scope_records.append(
            self._call_record(
                request=request,
                completion=completion,
                prompt_hash=prompt_hash,
                model_id=model_id,
                refusal_code=refusal_code,
                attempt_index=attempt_index,
            )
        )

    def _call_record(
        self,
        *,
        request: ProposerRequest,
        completion: Completion,
        prompt_hash: str,
        model_id: str,
        refusal_code: str | None,
        attempt_index: int,
    ) -> CallRecord:
        """The record of one completed call (usage and cost null-with-reason when missing)."""
        usage = completion.usage
        effort: str | None = getattr(self._provider, "reasoning_effort", None)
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
            call_index=len(self._scope_records) + 1,
            attempt_index=attempt_index,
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
            refusal_code=refusal_code,
            seed_capability_note=self._provider.identity.seed_capability_note,
            reasoning_effort=effort,
            reasoning_effort_reason=(
                None if effort is not None else REASONING_EFFORT_REASON_NOT_SENT
            ),
        )
