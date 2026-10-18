"""The at-least-one-variant rule (prompt policy v9): the fixed text states the parser's minimum.

P1-REAL-0014 ran round 1 fully and then refused in round 2:

    RESPONSE_MALFORMED: hypotheses[3] declares no variants; a hypothesis declares at least one

(RC=3; the campaign's completed round was discarded - a separate fix in flight, outside this
package's files). The fixed text's sentence said a hypothesis "declares its variants" but never
stated the minimum; ``parse_response`` has always refused an empty ``variants`` list with
``RESPONSE_MALFORMED``, and that code is in ``REASK_REFUSALS``, so every re-ask returned the same
malformed shape. Policy v9 adds one sentence after the seven-field card list: every hypothesis must
declare at least one variant in its ``variants`` list, and a hypothesis that declares none is
refused and re-asked. The parser, the response sketch, the re-ask sets and the cap are untouched
(D165's precedent: fix the prompt, keep the recording literal).

This module pins the properties the ruling makes testable:

* **the fixed text states the rule** (``test_the_fixed_text_states_the_at_least_one_variant_rule``)
  and **sits where the variants are declared**
  (``::test_the_sentence_sits_beside_the_variant_declaration``);
* **the parser still refuses an empty variant list** with the same code and message
  (``::test_the_parser_refuses_an_empty_variant_list_with_the_same_code_and_message``);
* **the empty shape is re-asked within the unchanged policy**: twice, then a valid response is
  accepted with ``reattempts == 2``
  (``::test_an_empty_variant_shape_twice_then_a_valid_response_is_accepted``);
* **the response sketch and the re-ask sets are untouched**
  (``::test_the_response_sketch_and_the_reask_sets_are_unchanged``);
* **every carried sentence is byte-for-byte**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``) and **only the policy axis moved**
  (``::test_the_version_axes_moved_to_v17_and_the_request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

import json

import pytest
from proposer_support import (
    SEED,
    StubProvider,
    discovery_summary,
    proposal_limits,
    proposal_response,
    propose_for_campaign,
    proposer_request,
)

from aiquant.search.dsl import COMPILER_VERSION
from aiquant.search.proposer import (
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    MAX_PROPOSER_ATTEMPTS,
    REASK_REFUSALS,
    LlmProposer,
    parse_response,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import (
    CARD_FIELDS,
    PROMPT_SCHEMA_VERSION,
    SYSTEM_PROMPT,
)

#: The policy version the fixed text stands at (PD53: a prompt change is a new version). v4 was
#: the width nudge, v5 the scale-aware example, v6 the card either-or rule, v7 the negation
#: sentence, v8 the expressibility sentence, v9 the at-least-one-variant rule, v10 the
#: declared-symbol converse rule, v11 the windowed-field and operator-set paragraph, v12 the
#: rolling-signature sentence, v13 the gross-limit literal sentence, v14 the
#: expression-depth paragraph, v15 the surd-boundary sentence, v16 the operand-type sentence
#: and v17 the neighborhood-budget sentence; every earlier pin is carried forward, never
#: weakened.
POLICY_V17 = "llm-p1-proposer-v17"

#: The independent axes: a prompt-text change never moves the request's wire shape or the critic.
REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The v9 sentence, byte-for-byte as the fixed text carries it (the prompt's own voice).
AT_LEAST_ONE_RULE = (
    "Every hypothesis must declare at least one variant in its `variants` list; a hypothesis that "
    "declares none is refused and re-asked."
)

#: The hypothesis-card sentence the new sentence follows, byte-for-byte ([G p.28] text).
START_LIST_SENTENCE = (
    "Each hypothesis names one family from the declared start list, declares its variants, and "
    "carries the seven-field hypothesis card:"
)
CARD_LIST_TAIL = "which_known_factor_could_explain_it."
CARD_PRESENCE_SENTENCE = "Every card field must be present in your response."

#: The [G p.28] protocol sentences the fixed text carries, byte-for-byte.
QUALITY_BAR = "not a target to fill with duplicates ([G p.28])"
STORY_SENTENCE = "A story written after seeing a winning chart is not a rationale ([G p.28])."

#: The variant-source paragraph's sentences, byte-for-byte (v7 appends the negation sentence).
VARIANT_SOURCE_SENTENCES = (
    "Each variant carries a DSL source built only from the declared primitives, and declares its "
    "windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation "
    "([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model "
    "invents a result ([G p.28])."
)

#: The v4 width-nudge paragraph, byte-for-byte (carried by v5-v9).
WIDTH_NUDGE = (
    "The request's `limits` declare this request's budget: up to `max_hypotheses` distinct "
    "hypotheses, each with up to `max_variants_per_hypothesis` declared variants (the [G p.28] "
    "pilot ceilings). Use that budget: proposing several distinct, independently reasoned "
    "hypotheses is preferred to one, and diversity across the declared start-list families is "
    "encouraged wherever the published `available_inputs` vocabulary can express them. Those "
    "ceilings are a suggested pilot ceiling, not a target to fill with duplicates ([G p.28]): "
    "every hypothesis still carries its own reasoning."
)

#: The availability sentence, byte-for-byte (prompt schema v2).
AVAILABILITY_SENTENCE = (
    "The request's `available_inputs` declares the readable fields and the frozen window grid: a "
    "`source` may read only those fields, and every window it declares must be a grid day count - "
    "anything else is refused before evaluation ([G p.27, 29])."
)

#: The v5 scale sentence, byte-for-byte.
SCALE_SENTENCE = (
    "`quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a "
    "mask threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - "
    "it admits nothing that trades."
)

#: The v6 either-or rule, byte-for-byte.
EITHER_OR_RULE = (
    "Each card field is either a stated value with its `null_reason` null or omitted, or `value` "
    "null with a non-empty `null_reason` - never both; a field that carries a value and a "
    "`null_reason` together is refused and re-asked, and so is an omitted field."
)

#: The v7 negation sentence, byte-for-byte.
NEGATION_RULE = (
    "The DSL has no unary minus: to negate a score, write `0 - X` or multiply by the literal "
    "`-1`, e.g. `rank(0 - momentum(close, days=2))`."
)

#: The v8 expressibility sentence, byte-for-byte.
EXPRESSIBILITY_RULE = (
    "The request's `available_inputs` block is the closed vocabulary a variant's `source` may "
    "read: a start-list family whose mechanism requires an input outside that set cannot be turned "
    "into a variant here, and a proposal that names such an input - or invents an operator - is "
    "refused before evaluation and spends draw budget for nothing."
)


def complete_card() -> dict[str, object]:
    """A complete seven-field card (the response's required shape)."""
    return {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}


def empty_variant_response() -> str:
    """The live refusal shape: one hypothesis whose ``variants`` list is empty."""
    return json.dumps(
        {"hypotheses": [{"family": "trend", "card": complete_card(), "variants": []}]},
        sort_keys=True,
    )


# ------------------------------------------------------ the fixed text states the rule (v9)
def test_the_fixed_text_states_the_at_least_one_variant_rule() -> None:
    """The sentence is in the prompt, states the minimum and the refusal/re-ask outcome."""
    assert AT_LEAST_ONE_RULE in SYSTEM_PROMPT
    assert "at least one variant" in AT_LEAST_ONE_RULE
    assert "in its `variants` list" in AT_LEAST_ONE_RULE
    assert "declares none is refused and re-asked" in AT_LEAST_ONE_RULE
    assert SYSTEM_PROMPT.count(AT_LEAST_ONE_RULE) == 1, "the rule is stated once, in one place"


def test_the_sentence_sits_beside_the_variant_declaration() -> None:
    """It follows the card list and precedes the card-presence sentence, example and sketch."""
    start_list = SYSTEM_PROMPT.index(START_LIST_SENTENCE)
    card_tail = SYSTEM_PROMPT.index(CARD_LIST_TAIL)
    rule = SYSTEM_PROMPT.index(AT_LEAST_ONE_RULE)
    presence = SYSTEM_PROMPT.index(CARD_PRESENCE_SENTENCE)
    example = SYSTEM_PROMPT.index("Example variant:")
    sketch = SYSTEM_PROMPT.index("Answer with one JSON object")
    assert start_list < card_tail < rule < presence < example < sketch, (
        "the at-least-one-variant sentence belongs to the hypothesis-card paragraph, right after "
        "the card list and ahead of the worked example and the answer sketch"
    )


# ------------------------------------------------------- the parser is the record: unchanged
def test_the_parser_refuses_an_empty_variant_list_with_the_same_code_and_message() -> None:
    """The recording stays literal: an empty variant list refuses with the same code and message."""
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    with pytest.raises(ProposerError) as excinfo:
        parse_response(empty_variant_response(), request=request, limits=limits)
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED
    assert str(excinfo.value) == (
        "RESPONSE_MALFORMED: hypotheses[0] declares no variants; a hypothesis declares at least one"
    ), "the recorded refusal is byte-for-byte the one P1-REAL-0014 hit"


def test_the_response_sketch_and_the_reask_sets_are_unchanged() -> None:
    """The sketch still requires a variant list; the re-ask set and the cap are the same objects."""
    assert '"variants": [{"name": str, "source": str, ' in SYSTEM_PROMPT
    assert MAX_PROPOSER_ATTEMPTS == 3
    assert (
        frozenset(
            {
                ProposerRefusal.RESPONSE_MALFORMED,
                ProposerRefusal.CARD_FIELD_MISSING,
                ProposerRefusal.CARD_FIELD_EMPTY,
                ProposerRefusal.CARD_NULL_WITHOUT_REASON,
                ProposerRefusal.CARD_REASON_WITHOUT_NULL,
            }
        )
        == REASK_REFUSALS
    ), "v9 adds no re-ask code and removes none: RESPONSE_MALFORMED was already re-askable"
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2, "the wire shape did not change"


# ------------------------------------------------------------ the re-ask path (empty variants)
def test_an_empty_variant_shape_twice_then_a_valid_response_is_accepted() -> None:
    """Two refusals then a valid answer: accepted, three calls, ``reattempts == 2``."""
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    provider = StubProvider(
        [empty_variant_response(), empty_variant_response(), proposal_response()]
    )
    llm = LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())
    proposals = propose_for_campaign(llm, request)
    assert len(proposals) == 1, "the third attempt's proposals are what the caller receives"
    assert proposals[0].attempt_id == f"{request.campaign_id}-A0001"
    assert len(provider.calls) == 3, "the bounded policy spent exactly one re-ask per refusal"
    recording = llm.last_recording
    assert recording is not None
    assert len(recording.calls) == 3
    assert [call.attempt_index for call in recording.calls] == [1, 2, 3]
    assert [call.refusal_code for call in recording.calls] == [
        "RESPONSE_MALFORMED",
        "RESPONSE_MALFORMED",
        None,
    ]
    assert recording.reattempts == 2
    assert recording.refused_calls == 2
    assert len({call.prompt_hash for call in recording.calls}) == 1, (
        "every attempt carried the same prompt"
    )
    assert provider.calls[0] == provider.calls[1] == provider.calls[2], (
        "same prompt, same seed, same decoding"
    )


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """Every sentence the earlier policies pinned (and the [G p.28] text) is still present."""
    for carried in (
        START_LIST_SENTENCE,
        QUALITY_BAR,
        STORY_SENTENCE,
        VARIANT_SOURCE_SENTENCES,
        NEGATION_RULE,
        WIDTH_NUDGE,
        AVAILABILITY_SENTENCE,
        EXPRESSIBILITY_RULE,
        SCALE_SENTENCE,
        EITHER_OR_RULE,
    ):
        assert carried in SYSTEM_PROMPT, f"the carried sentence {carried[:60]!r} moved"
    assert SYSTEM_PROMPT.index(START_LIST_SENTENCE) < SYSTEM_PROMPT.index(AT_LEAST_ONE_RULE)
    assert SYSTEM_PROMPT.index(AT_LEAST_ONE_RULE) < SYSTEM_PROMPT.index(CARD_PRESENCE_SENTENCE)
    assert SYSTEM_PROMPT.index(VARIANT_SOURCE_SENTENCES) < SYSTEM_PROMPT.index(NEGATION_RULE)
    assert SYSTEM_PROMPT.index(AVAILABILITY_SENTENCE) < SYSTEM_PROMPT.index(EXPRESSIBILITY_RULE)
    assert SYSTEM_PROMPT.index(EXPRESSIBILITY_RULE) < SYSTEM_PROMPT.index(SCALE_SENTENCE)
    assert SYSTEM_PROMPT.index(EITHER_OR_RULE) < SYSTEM_PROMPT.index("Answer with one JSON object")


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
