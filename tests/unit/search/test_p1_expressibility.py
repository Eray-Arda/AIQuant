"""The expressibility constraint (prompt policy v8): the text explains the closed vocabulary.

The real chain's 2026-10 campaigns showed one [G p.28] start-list family consuming draw budget and
producing **zero** evaluations. P1-REAL-0011's record carries two compile refusals, both
``past_funding_interaction``, both ``UNRESTRICTED_CODE_EXECUTION`` with detail
``'funding_rate_average' is not a frozen operator ([G p.27])`` - the model invented an operator
name. P1-REAL-0010's record carries one feasibility refusal, ``past_funding_interaction``,
``reliance_on_an_unavailable_input``, detail ``the compiled program reads ['funding_rate'], which
the evaluator's decision panel does not carry``. P1-REAL-0009's record attributes two of its four
compile refusals to the same family (the other two are the reversal family's unary minus, fixed by
v7); P1-REAL-0008's ``pipeline_exits`` records four compile refusals of eight without per-refusal
detail. At that time the panel's readable vocabulary was ``close``/``eligible``/``quote_volume``.

**The funding panel (2026-10-17) closes the data half of that gap**: the panel now carries
``funding_rate`` and ``ret_1d`` and publishes the windowed fields ``past_funding_sum`` and
``volatility`` with them (``specs/funding_panel_design.md``). The v8 text itself is unchanged and
still true - the block remains the closed vocabulary, an input outside it is still refused, and an
invented operator still refuses at compile - but the funding family's canonical expression is now
**inside** the set, so the sentence truthfully admits it. The one grammar field still outside the
vocabulary is ``dollar_volume`` (the panel carries its source column as ``quote_volume``).

D154 keeps the **frozen four-family [G p.28] start list published verbatim** in the request - the
start list is the protocol's declaration, and hiding a data limitation inside it would be wrong.
Policy v8 adds one factual sentence to the fixed text, beside the ``available_inputs`` paragraph:
the block is the closed vocabulary a variant's ``source`` may read; a start-list family whose
mechanism requires an input outside that set cannot be turned into a variant here; and a proposal
that names such an input (or invents an operator) is refused before evaluation and spends draw
budget for nothing. The sentence names no family and forbids none; it explains the v4 diversity
clause ("encouraged wherever the published ``available_inputs`` vocabulary can express them")
rather than replacing it.

This module pins the properties the ruling makes testable:

* **the fixed text states the constraint** (``test_the_fixed_text_states_the_expressibility_
  constraint``) and **sits beside the availability sentence**, before the v5 scale sentence, the
  worked example and the answer sketch (``::test_the_sentence_sits_beside_the_available_inputs_
  paragraph``);
* **it informs and forbids no family** (``::test_the_sentence_informs_and_forbids_no_family``) and
  the **start-list publication is untouched** (``::test_the_start_list_publication_is_untouched``:
  the frozen four, verbatim, in the rendered request; schema v2);
* **its claims are the machinery's own** (``::test_the_sentence_is_factual_about_the_machinery``):
  the funding family's canonical expression compiles and clears the availability step (it now
  evaluates), while an input outside the published set (``dollar_volume``) is still refused by that
  screen before evaluation, and ``funding_rate_average`` still refuses at compile with
  P1-REAL-0011's exact code and detail;
* **every carried sentence is byte-for-byte** (``::test_the_carried_text_is_byte_for_byte_
  unchanged``) and **only the policy axis moved** (``::test_the_version_axes_moved_to_v17_and_the_
  request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from proposer_support import (
    REPO,
    discovery_summary,
    proposal_limits,
    proposer_request,
)

from aiquant.campaigns.pipeline import READABLE_FIELDS as PIPELINE_READABLE_FIELDS
from aiquant.campaigns.screen import feasibility_screen
from aiquant.search.dsl import (
    COMPILER_VERSION,
    DslLimits,
    DslRefusalError,
    RefusalCode,
    compile_source,
    field_spec,
    load_limits,
)
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer import (
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    START_LIST_FAMILIES,
)
from aiquant.search.proposer.prompt import (
    PROMPT_SCHEMA_VERSION,
    REQUEST_CLOSE,
    REQUEST_OPEN,
    SYSTEM_PROMPT,
    PromptEnvelope,
    build_prompt,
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

#: The v8 sentence, byte-for-byte as the fixed text carries it (the prompt's own voice).
EXPRESSIBILITY_RULE = (
    "The request's `available_inputs` block is the closed vocabulary a variant's `source` may "
    "read: a start-list family whose mechanism requires an input outside that set cannot be turned "
    "into a variant here, and a proposal that names such an input - or invents an operator - is "
    "refused before evaluation and spends draw budget for nothing."
)

#: The availability sentence the new sentence follows, byte-for-byte (prompt schema v2).
AVAILABILITY_SENTENCE = (
    "The request's `available_inputs` declares the readable fields and the frozen window grid: a "
    "`source` may read only those fields, and every window it declares must be a grid day count - "
    "anything else is refused before evaluation ([G p.27, 29])."
)

#: The [G p.28] protocol sentences the fixed text carries, byte-for-byte.
START_LIST_SENTENCE = (
    "Each hypothesis names one family from the declared start list, declares its variants, and "
    "carries the seven-field hypothesis card:"
)
QUALITY_BAR = "not a target to fill with duplicates ([G p.28])"
STORY_SENTENCE = "A story written after seeing a winning chart is not a rationale ([G p.28])."

#: The variant-source paragraph's sentences, byte-for-byte (v7 appends the negation sentence).
VARIANT_SOURCE_SENTENCES = (
    "Each variant carries a DSL source built only from the declared primitives, and declares its "
    "windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation "
    "([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model "
    "invents a result ([G p.28])."
)

#: The v4 width-nudge paragraph, byte-for-byte (carried by v5-v8).
WIDTH_NUDGE = (
    "The request's `limits` declare this request's budget: up to `max_hypotheses` distinct "
    "hypotheses, each with up to `max_variants_per_hypothesis` declared variants (the [G p.28] "
    "pilot ceilings). Use that budget: proposing several distinct, independently reasoned "
    "hypotheses is preferred to one, and diversity across the declared start-list families is "
    "encouraged wherever the published `available_inputs` vocabulary can express them. Those "
    "ceilings are a suggested pilot ceiling, not a target to fill with duplicates ([G p.28]): "
    "every hypothesis still carries its own reasoning."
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

#: The frozen four [G p.28] start-list families, in the protocol's order ("Start with trend,
#: cross-sectional momentum, reversal with cost limits, and past-funding interactions").
FROZEN_START_LIST = (
    "trend",
    "cross_sectional_momentum",
    "reversal_with_cost_limit",
    "past_funding_interaction",
)


def _block(prompt_text: str) -> dict[str, Any]:
    """The canonical request block of a rendered prompt, decoded."""
    start = prompt_text.find(REQUEST_OPEN)
    end = prompt_text.find(REQUEST_CLOSE)
    assert start != -1
    assert end > start
    decoded = json.loads(prompt_text[start + len(REQUEST_OPEN) : end].strip())
    assert isinstance(decoded, dict)
    return decoded


def _request_block() -> dict[str, Any]:
    """The request block one fixture-scale envelope renders."""
    limits = proposal_limits()
    prompt = build_prompt(
        PromptEnvelope.for_request(
            proposer_request(limits=limits), limits=limits, summary=discovery_summary()
        )
    )
    return _block(prompt.user)


@pytest.fixture(scope="module")
def real_limits() -> DslLimits:
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_expressibility_constraint() -> None:
    """The sentence is in the prompt, with the closed-vocabulary and refusal claims intact."""
    assert EXPRESSIBILITY_RULE in SYSTEM_PROMPT
    assert "closed vocabulary" in EXPRESSIBILITY_RULE
    assert "a variant's `source` may read" in EXPRESSIBILITY_RULE
    assert "cannot be turned into a variant" in EXPRESSIBILITY_RULE
    assert "invents an operator" in EXPRESSIBILITY_RULE
    assert "refused before evaluation" in EXPRESSIBILITY_RULE
    assert "spends draw budget for nothing" in EXPRESSIBILITY_RULE


def test_the_sentence_sits_beside_the_available_inputs_paragraph() -> None:
    """It follows the availability sentence and precedes the scale sentence, example and sketch."""
    availability = SYSTEM_PROMPT.index(AVAILABILITY_SENTENCE)
    rule = SYSTEM_PROMPT.index(EXPRESSIBILITY_RULE)
    scale = SYSTEM_PROMPT.index(SCALE_SENTENCE)
    example = SYSTEM_PROMPT.index("Example variant:")
    sketch = SYSTEM_PROMPT.index("Answer with one JSON object")
    assert availability < rule < scale < example < sketch, (
        "the expressibility sentence belongs to the `available_inputs` paragraph, ahead of the "
        "worked example and the answer sketch"
    )


# ---------------------------------------------------- it informs and forbids no family (D154)
def test_the_sentence_informs_and_forbids_no_family() -> None:
    """A consequence is stated, not a prohibition; no family name enters the fixed text.

    D154's ruling is the guard: the frozen four families stay published, and the diversity clause
    keeps its "wherever the published `available_inputs` vocabulary can express them" qualifier -
    the new sentence explains that qualifier. The fixed text never says a family may not be
    proposed, and no family name (other than the worked example's own ``trend``) is baked in.
    """
    assert "cannot be turned into a variant here" in SYSTEM_PROMPT
    for prohibition in ("do not propose", "must not propose", "never propose", "avoid proposing"):
        assert prohibition not in SYSTEM_PROMPT, (
            f"the expressibility sentence must inform, not forbid; found {prohibition!r}"
        )
    assert (
        "diversity across the declared start-list families is encouraged wherever the published "
        "`available_inputs` vocabulary can express them" in SYSTEM_PROMPT
    ), "the v4 diversity clause must be explained, never replaced"
    for family in START_LIST_FAMILIES:
        if family == "trend":  # the worked example's own name (trend_floor / trend_v1)
            continue
        assert family not in SYSTEM_PROMPT, (
            f"the start-list family {family!r} must be read from the request block, never baked "
            "into the fixed policy text"
        )


def test_the_start_list_publication_is_untouched() -> None:
    """D154: `limits.start_list_families` is still the frozen four, verbatim, in protocol order.

    The request block is the publication; the new sentence neither removes a family nor reorders
    the list, and the wire shape stays schema v2.
    """
    assert START_LIST_FAMILIES == FROZEN_START_LIST
    assert proposal_limits().start_list_families == FROZEN_START_LIST
    block = _request_block()
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert block["schema_version"] == REQUEST_SCHEMA_V2
    assert block["limits"]["start_list_families"] == list(FROZEN_START_LIST)
    assert block["available_inputs"]["readable_fields"] == list(PANEL_FIELDS)


def test_the_request_block_shape_is_untouched() -> None:
    """The prompt change is text-only: no request key is added, removed or renamed."""
    block = _request_block()
    assert set(block) == {
        "schema_version",
        "campaign",
        "limits",
        "available_inputs",
        "discovery_summary",
        "feedback",
    }
    assert set(block["limits"]) == {
        "max_hypotheses",
        "max_variants_per_hypothesis",
        "unique_evaluations_max",
        "card_fields",
        "start_list_families",
    }
    assert set(block["available_inputs"]) == {"readable_fields", "window_grid_days"}


# --------------------------------------------------- the sentence's claims are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits: DslLimits) -> None:
    """The funding family is inside the published set; a field outside it is refused.

    The two refusal shapes the sentence describes are re-derived from the real code paths: a
    grammar-accepted source reading an unpublished input is refused by the pipeline's availability
    screen (``reliance_on_an_unavailable_input``), and an invented operator is refused at compile
    with P1-REAL-0011's exact code and detail. Both precede evaluation - the sentence is factual,
    not aspirational. And the family the sentence used to exclude is now admitted: the panel carries
    the columns and publishes the windowed fields (``specs/funding_panel_design.md``).
    """
    assert tuple(PANEL_FIELDS) == (
        "close",
        "eligible",
        "quote_volume",
        "funding_rate",
        "ret_1d",
        "past_funding_sum",
        "volatility",
    )
    assert set(PANEL_FIELDS) == PIPELINE_READABLE_FIELDS
    assert field_spec("funding_rate") is not None
    assert field_spec("past_funding_sum") is not None
    assert field_spec("volatility") is not None

    funding_program = compile_source("score: rank(past_funding_sum(days=7))", limits=real_limits)
    assert funding_program.dependency_graph.field_ids == ("past_funding_sum",)
    funding_outcome = feasibility_screen(
        candidate=funding_program.canonical_hash,
        program=funding_program,
        legs=(),
        summary=None,  # read only after the availability step (reached: the field is available)
        day_records=(),
        world=None,
        portfolio=None,
        history_days_available=funding_program.max_lookback_days,
        available_fields=PIPELINE_READABLE_FIELDS,
    )
    assert funding_outcome.code == "impossible_orders", (
        "the funding source must clear the availability step; the empty legs of this probe are "
        f"what refuses it next, not {funding_outcome.code!r}"
    )

    unreadable = compile_source("score: dollar_volume", limits=real_limits)
    assert unreadable.dependency_graph.field_ids == ("dollar_volume",)
    outcome = feasibility_screen(
        candidate=unreadable.canonical_hash,
        program=unreadable,
        legs=(),
        summary=None,  # read only after the availability step (never reached here)
        day_records=(),
        world=None,  # read only after the availability and legs steps
        portfolio=None,  # read only after the legs step
        history_days_available=unreadable.max_lookback_days,
        available_fields=PIPELINE_READABLE_FIELDS,
    )
    assert outcome.passed is False
    assert outcome.code == "reliance_on_an_unavailable_input"
    assert "dollar_volume" in outcome.detail

    with pytest.raises(DslRefusalError) as excinfo:
        compile_source("score: funding_rate_average(close, days=2)", limits=real_limits)
    refusal = excinfo.value.refusal
    assert refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert refusal.detail == "'funding_rate_average' is not a frozen operator ([G p.27])"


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
    assert SYSTEM_PROMPT.count(EXPRESSIBILITY_RULE) == 1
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
