"""The proposal-width nudge: the prompt asks for the draw the [G p.28] budget already allows.

The seven real Phase-1 campaigns (P1-REAL-0001..0007, ``data/reports/phase1/``, read-only) drew 3
proposals per round, all in the single family ``trend``, against ``search.hypotheses_max = 20`` -
and P1-REAL-0007 ended on ``stopped_family_all_variants_failed`` with 2 unique evaluations of
1,000. The system prompt's fixed text (policy **v4**, untouched by the later v5 scale-aware example
of ``test_p1_request_vocabularies.py``, the v6 card either-or rule of
``test_p1_card_either_or.py``, the v7 negation sentence of ``test_p1_negation_form.py``, the v8
expressibility sentence of ``test_p1_expressibility.py``, the v9 at-least-one-variant rule of
``test_p1_at_least_one_variant.py``, the v10 declared-symbol converse rule of
``test_p1_declared_symbols.py``, the v11 windowed-field and operator-set paragraph and the v12
rolling-signature sentence) anchors
the draw on the **request's own**
``limits`` keys and says the budget is there to be used, keeping [G p.28]'s quality bar ("not a
target to fill with duplicates"); the nudge paragraph is byte-for-byte what v4 shipped.

What these tests pin:

* the fixed text names the declared limits *keys* and refers to the declared start list, and
  **carries none of their values** - no ceiling and no start-list fragment is baked in, so the nudge
  cannot go stale beside the request block it is sent with;
* the values and the list reach the model only through the canonical request block, which every
  rendered prompt (and every prompt a provider actually receives) carries;
* the version axes move independently: the prompt *text* moved to policy v12 (the
  rolling-signature sentence; v11 was the windowed-field and operator-set paragraph;
  windowed-field form and the closed operator set; v10 was the declared-symbol converse rule of
  ``test_p1_declared_symbols.py``; v9 was the at-least-one-variant
  rule of ``test_p1_at_least_one_variant.py``, v8 the expressibility
  sentence of ``test_p1_expressibility.py``, v7 the negation-form sentence of
  ``test_p1_negation_form.py``, v6 the card either-or rule) while the request block's *wire shape*
  stayed schema v2, and the critic's own version follows *its* prompt change (the section-12
  polarity fix moved `llm-p1-critic-v1` -> `llm-p1-critic-v2`) - never this file's proposer delta
  (PD53).

No test here makes a live call, reads ``data/`` or runs a campaign; the fake provider reads the
request block only, which is why the dry run is unaffected by a prompt-text change.
"""

from __future__ import annotations

import json

import pytest
from proposer_support import (
    SEED,
    discovery_summary,
    limits_from_spec,
    proposal_limits,
    propose_for_campaign,
    proposer_request,
)

from aiquant.search.proposer import (
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    START_LIST_FAMILIES,
    FakeProvider,
    LlmProposer,
    ProposalLimits,
)
from aiquant.search.proposer.prompt import (
    PROMPT_SCHEMA_VERSION,
    SYSTEM_PROMPT,
    Prompt,
    PromptEnvelope,
    build_prompt,
)

#: The policy version the fixed text stands at (PD53: a prompt change is a new version): v5 was
#: the scale-aware worked example (``test_p1_request_vocabularies.py``), v6 the card either-or
#: rule (``test_p1_card_either_or.py``), v7 the negation-form sentence
#: (``test_p1_negation_form.py``), v8 the expressibility sentence
#: (``test_p1_expressibility.py``), v9 the at-least-one-variant rule
#: (``test_p1_at_least_one_variant.py``), v10 the declared-symbol converse rule
#: (``test_p1_declared_symbols.py``), v11 the windowed-field and operator-set paragraph and v12
#: the rolling-signature sentence; the
#: nudge text this file pins is v4's, byte-for-byte.
POLICY_V12 = "llm-p1-proposer-v12"

#: The request block's schema, unchanged by a prompt-text change (the two axes are independent).
REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"

#: The family names the fixed text's worked example legitimately carries (its own variant name and
#: strategy line, ``trend_floor`` / ``trend_v1``): the example is not the start list.
EXAMPLE_NAMES = frozenset({"trend"})

#: The v4 nudge paragraph, byte-for-byte (the line pieces are the constant's own). Policies
#: v5-v12 changed other parts of the text, not the nudge; this pin carries the v4 text forward.
WIDTH_NUDGE = (
    "The request's `limits` declare this request's budget: up to `max_hypotheses` distinct "
    "hypotheses, each with up to `max_variants_per_hypothesis` declared variants (the [G p.28] "
    "pilot ceilings). Use that budget: proposing several distinct, independently reasoned "
    "hypotheses is preferred to one, and diversity across the declared start-list families is "
    "encouraged wherever the published `available_inputs` vocabulary can express them. Those "
    "ceilings are a suggested pilot ceiling, not a target to fill with duplicates ([G p.28]): "
    "every hypothesis still carries its own reasoning."
)


def render(limits: ProposalLimits) -> Prompt:
    """The prompt one envelope renders at the declared limits (the deterministic builder)."""
    request = proposer_request(limits=limits)
    return build_prompt(
        PromptEnvelope.for_request(request, limits=limits, summary=discovery_summary())
    )


# --------------------------------------------------------------- the nudge is in the fixed text
def test_the_prompt_uses_the_budget_and_keeps_the_quality_bar() -> None:
    """The draw instruction, the diversity clause and [G p.28]'s own qualifier are stated.

    The wording is pinned as a reader would check it: the nudge exists (the budget is to be used,
    several distinct hypotheses are preferred to one), it is qualified by what the published
    vocabulary can express (the funding family is not expressible in the current panel), and it
    never becomes an instruction to fill the ceiling - [G p.28]: "This is a suggested pilot
    ceiling, not a target to fill with duplicates."
    """
    for phrase in (
        "`max_hypotheses`",
        "`max_variants_per_hypothesis`",
        "preferred to one",
        "start-list families",
        "`available_inputs`",
        "not a target to fill with duplicates",
    ):
        assert phrase in SYSTEM_PROMPT, f"the nudge's {phrase!r} is missing from the policy text"


def test_the_old_ceiling_only_sentence_is_gone() -> None:
    """The sentence that read as a licence to draw small is replaced, not left beside the nudge."""
    assert "Propose at most the declared number of hypotheses." not in SYSTEM_PROMPT


def test_the_v4_width_nudge_is_carried_byte_for_byte_into_v12() -> None:
    """Policies v5-v12 changed other text, not the nudge: the v4 paragraph is present."""
    assert WIDTH_NUDGE in SYSTEM_PROMPT


# ------------------------------------------------- the nudge is anchored to the declared numbers
@pytest.mark.parametrize("max_hypotheses", [1, 6, 20])
def test_the_declared_ceiling_is_rendered_into_the_request_not_the_fixed_text(
    max_hypotheses: int,
) -> None:
    """A declared ceiling reaches the model through ``limits``; the fixed text carries no value."""
    limits = proposal_limits(max_hypotheses=max_hypotheses)
    prompt = render(limits)
    assert prompt.system == SYSTEM_PROMPT
    assert f'"max_hypotheses":{max_hypotheses}' in prompt.user, (
        "the declared ceiling is published in the request block"
    )
    assert str(limits_from_spec().max_hypotheses) not in SYSTEM_PROMPT, (
        "the spec's ceiling must not be baked into fixed prompt text: it would go stale the day "
        "the spec moves and could contradict the request block sent beside it"
    )


def test_one_fixed_text_and_three_different_declared_ceilings() -> None:
    """Non-vacuity: the system message is invariant while the request block follows the ceiling.

    Rendering the same envelope shape at three declared ceilings must produce **one** system
    message (the text names the keys, not the numbers) and three different user messages.
    """
    prompts = [render(proposal_limits(max_hypotheses=value)) for value in (1, 6, 20)]
    assert len({prompt.system for prompt in prompts}) == 1, "the fixed text must not vary"
    assert len({prompt.user for prompt in prompts}) == 3, "the declared ceilings must differ"
    assert '"max_hypotheses":1' in prompts[0].user
    assert '"max_hypotheses":6' in prompts[1].user
    assert '"max_hypotheses":20' in prompts[2].user


def test_the_declared_ceiling_and_the_start_list_reach_the_model_in_the_request() -> None:
    """The list itself is published in the block; the fixed text only refers to it.

    The worked example's own variant name carries ``trend`` (``trend_floor`` / ``trend_v1``), so
    the pin is on the list's *key* and on the families the example does not use: the declared start
    list is read from the request block, never baked into fixed policy text.
    """
    prompt = render(proposal_limits())
    fragment = json.dumps(list(START_LIST_FAMILIES), separators=(",", ":"))
    assert f'"start_list_families":{fragment}' in prompt.user
    assert '"max_hypotheses":20' in prompt.user
    assert "start_list_families" not in SYSTEM_PROMPT
    for name in sorted(set(START_LIST_FAMILIES) - EXAMPLE_NAMES):
        assert name not in SYSTEM_PROMPT, (
            f"the start-list family {name!r} must be read from the request block, never baked into "
            "the fixed policy text"
        )


def test_the_live_proposer_sends_the_nudge_and_the_declared_ceiling() -> None:
    """What the provider receives: the nudged system message and the block's declared ceilings."""
    provider = FakeProvider()
    limits = limits_from_spec()
    llm = LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())
    propose_for_campaign(llm, proposer_request(limits=limits))
    sent = provider.calls[0]
    assert sent.system == SYSTEM_PROMPT
    assert "preferred to one" in sent.system
    assert f'"max_hypotheses":{limits.max_hypotheses}' in sent.user
    assert f'"max_variants_per_hypothesis":{limits.max_variants_per_hypothesis}' in sent.user


# --------------------------------------------------------------------------- the version axes
def test_the_policy_version_moved_to_v12_and_the_request_schema_did_not() -> None:
    """PD53's two axes: the prompt text is a new policy version; the wire shape is untouched.

    The same rule the section-9 delta followed in the other direction: there the request block's
    shape changed (schema v1 -> v2) and the text followed in the same change; here only the text
    changed (eight times: v4's nudge, v5's scale-aware example, v6's card either-or rule, v7's
    negation sentence, v8's expressibility sentence, v9's at-least-one-variant rule, v10's
    declared-symbol converse rule, v11's windowed-field and operator-set paragraph, then v12's
    rolling-signature sentence), so the
    schema stays v2. The critic's
    version is its own axis: section 12's polarity fix changed *the critic's* prompt, so
    ``LLM_CRITIC_VERSION`` moved to v2 there - not here, and not because of v5-v11.
    """
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V12
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == "llm-p1-critic-v3"


def test_the_rendered_block_still_declares_schema_v2() -> None:
    """A prompt-text change never silently moves the request block's declared schema."""
    prompt = render(proposal_limits())
    assert f'"schema_version":"{REQUEST_SCHEMA_V2}"' in prompt.user
