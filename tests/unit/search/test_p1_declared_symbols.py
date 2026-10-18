"""The declared-symbol converse rule (prompt policy v10): every symbol a source reads is declared.

Two real campaigns record the same failure class, ``evaluation_failed:EvaluationInputError``:

* P1-REAL-0015, attempt ``P1-REAL-0015-A0008``: the compiled program read ``funding_rate_30d``
  and the variant never declared it;
* P1-REAL-0017, attempt ``P1-REAL-0017-A0008``: the same, with ``funding_rate_lag``.

The D155 binding guard refused both at the walk - correctly, and the draw was wasted. The fixed
text's ``declared_parameters`` paragraph was one-directional: it said a declared symbol must be one
the source uses, never that every symbol the source reads outside the declared readable fields and
the frozen operator set **must** be declared. Policy v10 adds one sentence completing the rule:
such a symbol must appear in ``declared_parameters`` with an exact numeric value, and a variant
whose ``source`` reads an undeclared symbol is refused before or at evaluation, never defaulted or
read from the panel. The parser, the compiler and the binding guard are untouched (D165's
precedent: fix the prompt, keep the recording literal).

This module pins the properties the ruling makes testable:

* **the fixed text states the rule** (``test_the_fixed_text_states_the_undeclared_symbol_rule``)
  and **sits where the symbols are declared**
  (``::test_the_sentence_completes_the_declared_parameters_rule``);
* **the binding guard still refuses an undeclared symbol** with the recorded
  ``EvaluationInputError`` detail, byte-for-byte
  (``::test_the_binding_guard_refuses_an_undeclared_symbol_with_the_recorded_message``; the D155
  module ``test_c3_declared_parameters.py`` already covers the guard's own semantics, so it is
  reused unchanged, not extended);
* **the full path works both ways**: a variant parsed from a response whose source reads
  ``funding_rate_30d`` and whose ``declared_parameters`` carries it compiles and evaluates on the
  C3 fixture world; the same source with an empty declaration compiles identically and refuses at
  the walk (``::test_a_declared_symbol_evaluates_and_the_undeclared_one_refuses``);
* **the response sketch and the re-ask sets are untouched**
  (``::test_the_response_sketch_and_the_reask_sets_are_unchanged``);
* **every carried sentence is byte-for-byte**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``) and **only the policy axis moved**
  (``::test_the_version_axes_moved_to_v17_and_the_request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

import json
from fractions import Fraction

import pytest
from eval_support import DAYS, fixture_world, walk
from proposer_support import proposal_limits, proposer_request

from aiquant.search.dsl import (
    COMPILER_VERSION,
    compile_source,
    load_limits,
    parameter_symbols,
)
from aiquant.search.eval import EvaluationInputError
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer import (
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    MAX_PROPOSER_ATTEMPTS,
    REASK_REFUSALS,
    parse_response,
)
from aiquant.search.proposer.errors import ProposerRefusal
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

#: The v10 sentence, byte-for-byte as the fixed text carries it (the prompt's own voice).
UNDECLARED_SYMBOL_RULE = (
    "Every symbol a `source` reads that is not a declared readable "
    "field or a frozen operator must appear in `declared_parameters` with an exact numeric "
    "value; a variant whose `source` reads an undeclared symbol is refused before or at "
    "evaluation, never defaulted or read from the panel."
)

#: The one-directional `declared_parameters` sentence the new sentence completes, byte-for-byte.
DECLARED_PARAMETERS_SENTENCE = (
    "`declared_parameters` carries the variant's tunable symbols and nothing else, each as "
    "[symbol, value] with an exact numeric value (a JSON number like 0.01, or a decimal string "
    'like "0.01"); the symbol is one the variant\'s `source` uses.'
)

#: The block-keys sentence that follows the new sentence (its start, byte-for-byte).
BLOCK_KEYS_START = "The block keys (strategy, score, mask, portfolio, gross_limit, decision, "

#: The hypothesis-card sentence the v9 sentence follows, byte-for-byte ([G p.28] text).
START_LIST_SENTENCE = (
    "Each hypothesis names one family from the declared start list, declares its variants, and "
    "carries the seven-field hypothesis card:"
)
CARD_LIST_TAIL = "which_known_factor_could_explain_it."
CARD_PRESENCE_SENTENCE = "Every card field must be present in your response."

#: The v9 at-least-one-variant sentence, byte-for-byte.
AT_LEAST_ONE_RULE = (
    "Every hypothesis must declare at least one variant in its `variants` list; a hypothesis that "
    "declares none is refused and re-asked."
)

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

#: The v4 width-nudge paragraph, byte-for-byte (carried by v5-v10).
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

#: The two symbols the real records read without declaring (P1-REAL-0015 / P1-REAL-0017).
RECORDED_SYMBOLS = ("funding_rate_30d", "funding_rate_lag")


def _source(symbol: str) -> str:
    """The [G p.27] block shape whose mask reads ``symbol`` (a declared-parameter reference)."""
    return (
        "strategy: past_funding_rule_v1\n"
        "score: rank(momentum(close, days=2d))\n"
        f"mask: eligible AND {symbol} > 0\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )


def _complete_card() -> dict[str, object]:
    """A complete seven-field card (the response's required shape)."""
    return {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}


def _response(*, symbol: str = "funding_rate_30d", declared_parameters: list[list[object]]) -> str:
    """One model response whose variant reads ``symbol`` and declares the given table."""
    return json.dumps(
        {
            "hypotheses": [
                {
                    "family": "past_funding_interaction",
                    "card": _complete_card(),
                    "variants": [
                        {
                            "name": "past_funding_rule",
                            "source": _source(symbol),
                            "declared_windows_days": [2],
                            "declared_parameters": declared_parameters,
                        }
                    ],
                }
            ]
        },
        sort_keys=True,
    )


def _recorded_detail(symbol: str) -> str:
    """The binding guard's detail, byte-for-byte as P1-REAL-0015/0017 recorded it."""
    return (
        f"the compiled program reads the declared parameter(s) ['{symbol}'], which this "
        "evaluation does not declare; the funding cap has to be declared before evaluation "
        "([G p.27]) and is never read from the panel, defaulted or invented"
    )


# ------------------------------------------------------ the fixed text states the rule (v10)
def test_the_fixed_text_states_the_undeclared_symbol_rule() -> None:
    """The sentence is in the prompt, states both directions and the refusal outcome."""
    assert UNDECLARED_SYMBOL_RULE in SYSTEM_PROMPT
    assert "a declared readable field or a frozen operator" in UNDECLARED_SYMBOL_RULE
    assert "must appear in `declared_parameters` with an exact numeric value" in (
        UNDECLARED_SYMBOL_RULE
    )
    assert "reads an undeclared symbol is refused before or at evaluation" in (
        UNDECLARED_SYMBOL_RULE
    )
    assert "never defaulted or read from the panel" in UNDECLARED_SYMBOL_RULE
    assert SYSTEM_PROMPT.count(UNDECLARED_SYMBOL_RULE) == 1, "the rule is stated once, in one place"


def test_the_sentence_completes_the_declared_parameters_rule() -> None:
    """It follows the one-directional sentence and precedes the block-keys sentence and example."""
    declared = SYSTEM_PROMPT.index(DECLARED_PARAMETERS_SENTENCE)
    rule = SYSTEM_PROMPT.index(UNDECLARED_SYMBOL_RULE)
    block_keys = SYSTEM_PROMPT.index(BLOCK_KEYS_START)
    example = SYSTEM_PROMPT.index("Example variant:")
    sketch = SYSTEM_PROMPT.index("Answer with one JSON object")
    assert declared < rule < block_keys < example < sketch, (
        "the converse sentence completes the `declared_parameters` rule, ahead of the worked "
        "example and the answer sketch"
    )


# ------------------------------------------------------- the parser is the record: unchanged
def test_the_response_sketch_and_the_reask_sets_are_unchanged() -> None:
    """The sketch still requires the declaration keys; the re-ask set and the cap are unchanged."""
    assert '"declared_windows_days": [int]' in SYSTEM_PROMPT
    assert '"declared_parameters": [[str, number]]' in SYSTEM_PROMPT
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
    ), "v10 adds no re-ask code and removes none: an evaluation refusal was never re-askable"
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2, "the wire shape did not change"


# --------------------------------------------------- the binding guard keeps its teeth (D155)
@pytest.mark.parametrize("symbol", RECORDED_SYMBOLS)
def test_the_binding_guard_refuses_an_undeclared_symbol_with_the_recorded_message(
    symbol: str,
) -> None:
    """The recording stays literal: the exact recorded detail, for both campaigns' symbols.

    The guard is not a panel lookup that could have succeeded: neither symbol is a readable field,
    and the compiler classifies each as a declared-parameter symbol. A declaration of another name
    does not excuse it; only the symbol's own declaration does (the next test).
    """
    assert symbol not in PANEL_FIELDS, (
        "the symbol must not be a readable field, or the case is fake"
    )
    program = compile_source(_source(symbol), limits=load_limits())
    assert parameter_symbols(program.expression("mask")) == (symbol,)
    assert program.parameter_count == 1

    world = fixture_world()
    with pytest.raises(EvaluationInputError) as excinfo:
        walk(program, world)
    assert str(excinfo.value) == _recorded_detail(symbol)

    with pytest.raises(EvaluationInputError) as other:
        walk(program, world, declared=(("another_symbol", Fraction(1, 100)),))
    assert str(other.value) == _recorded_detail(symbol)


# ------------------------------------------------------------------ the full path, both ways
def test_a_declared_symbol_evaluates_and_the_undeclared_one_refuses() -> None:
    """Parse -> compile -> evaluate: the declaration changes the outcome, never the canonical text.

    The same source is used in both responses; only ``declared_parameters`` differs. With the
    declaration the variant compiles and evaluates on the C3 fixture world; without it the same
    compiled program refuses at the walk, so the declaration is the value's only source.
    """
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    symbol = "funding_rate_30d"
    world = fixture_world()

    declared = parse_response(
        _response(symbol=symbol, declared_parameters=[[symbol, "0.01"]]),
        request=request,
        limits=limits,
    )
    assert len(declared) == 1
    declared_variant = declared[0].variant
    assert declared_variant.declared_parameters == ((symbol, Fraction(1, 100)),)
    declared_program = compile_source(declared_variant.source, limits=load_limits())
    outcome = walk(declared_program, world, declared=declared_variant.declared_parameters)
    assert len(outcome.result.series.days) == len(DAYS)
    assert outcome.summary.daily_mean is not None

    undeclared = parse_response(
        _response(symbol=symbol, declared_parameters=[]), request=request, limits=limits
    )
    assert len(undeclared) == 1
    undeclared_variant = undeclared[0].variant
    assert undeclared_variant.source == declared_variant.source
    assert undeclared_variant.declared_parameters == ()
    undeclared_program = compile_source(undeclared_variant.source, limits=load_limits())
    assert undeclared_program.canonical_hash == declared_program.canonical_hash, (
        "the declaration is an evaluation input, not part of the canonical text (CR4)"
    )
    with pytest.raises(EvaluationInputError) as excinfo:
        walk(undeclared_program, world, declared=undeclared_variant.declared_parameters)
    assert str(excinfo.value) == _recorded_detail(symbol)


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """Every sentence the earlier policies pinned (and the [G p.28] text) is still present."""
    for carried in (
        START_LIST_SENTENCE,
        AT_LEAST_ONE_RULE,
        QUALITY_BAR,
        STORY_SENTENCE,
        VARIANT_SOURCE_SENTENCES,
        NEGATION_RULE,
        WIDTH_NUDGE,
        AVAILABILITY_SENTENCE,
        EXPRESSIBILITY_RULE,
        SCALE_SENTENCE,
        EITHER_OR_RULE,
        DECLARED_PARAMETERS_SENTENCE,
    ):
        assert carried in SYSTEM_PROMPT, f"the carried sentence {carried[:60]!r} moved"
    assert SYSTEM_PROMPT.index(START_LIST_SENTENCE) < SYSTEM_PROMPT.index(CARD_LIST_TAIL)
    assert SYSTEM_PROMPT.index(CARD_LIST_TAIL) < SYSTEM_PROMPT.index(AT_LEAST_ONE_RULE)
    assert SYSTEM_PROMPT.index(AT_LEAST_ONE_RULE) < SYSTEM_PROMPT.index(CARD_PRESENCE_SENTENCE)
    assert SYSTEM_PROMPT.index(VARIANT_SOURCE_SENTENCES) < SYSTEM_PROMPT.index(NEGATION_RULE)
    assert SYSTEM_PROMPT.index(AVAILABILITY_SENTENCE) < SYSTEM_PROMPT.index(EXPRESSIBILITY_RULE)
    assert SYSTEM_PROMPT.index(EXPRESSIBILITY_RULE) < SYSTEM_PROMPT.index(SCALE_SENTENCE)
    assert SYSTEM_PROMPT.index(EITHER_OR_RULE) < SYSTEM_PROMPT.index("Answer with one JSON object")
    assert SYSTEM_PROMPT.index(DECLARED_PARAMETERS_SENTENCE) < SYSTEM_PROMPT.index(
        UNDECLARED_SYMBOL_RULE
    )


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
