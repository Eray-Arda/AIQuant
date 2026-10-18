"""The negation form (prompt policy v7): the text teaches it, the frozen grammar stays literal.

P1-REAL-0009 - the first campaign to complete and reach the primary test - recorded four compile
refusals, **all of them the reversal family**, every one with the same typed code and detail (the
evidence D160's ``compile_refusals`` added):

    UNRESTRICTED_CODE_EXECUTION: malformed expression: unexpected token '-'

The model wrote ``score: rank(-momentum(close, days=2))`` and the frozen grammar refused it: the
DSL has **no unary minus** (``-`` is a binary operator; a minus attached to a digit is a literal
sign). The same shape accounts for 4 of 8 proposals in P1-REAL-0008 and -0009. D166's ruling is the
D165 precedent: teach the form in the fixed text, never change the frozen grammar.

This module pins the three properties the ruling makes testable:

* **the fixed text states the rule** (``test_the_fixed_text_states_the_negation_form``): no unary
  minus, both accepted spellings, one inline example - stated in the variant-source paragraph,
  ahead of the availability paragraph and the answer sketch;
* **the example is the prompt's own text, and it works** (``test_the_negation_example_is_the_prompt_
  own_text``, ``test_the_prompt_negation_example_compiles_through_the_real_compiler``): the string
  is extracted from ``SYSTEM_PROMPT`` itself, parsed, compiled with the **real** limits
  (``load_limits('specs/search_spec.yaml')``) and accepted for evaluation; one fixture-scale walk
  shows it evaluates, and the second taught form is value-identical on the same world;
* **the recording stays literal** (``test_the_unary_minus_form_is_still_refused_by_the_frozen_
  grammar``, ``test_the_frozen_grammar_is_the_certified_one``): the un-negated form still refuses
  with the same code and detail, ``COMPILER_VERSION`` is unchanged and ``-`` remains the frozen
  grammar's binary operator. Nothing under ``src/aiquant/search/dsl/`` is edited by this delta.

Every existing sentence of the fixed text is carried byte-for-byte
(``test_the_carried_text_is_byte_for_byte_unchanged``): the [G p.28] text, the v4 width nudge, the
v5 scale sentence and the v6 either-or rule. This module makes no live call, reads no ``data/`` and
runs no campaign.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from eval_support import fixture_world, walk

from aiquant.search.dsl import (
    COMPILER_VERSION,
    FROZEN_OPERATORS,
    DslLimits,
    DslRefusalError,
    RefusalCode,
    accept_for_evaluation,
    compile_source,
    load_limits,
    parse_expression,
)
from aiquant.search.proposer import LLM_CRITIC_VERSION, LLM_PROPOSER_POLICY_VERSION
from aiquant.search.proposer.prompt import PROMPT_SCHEMA_VERSION, SYSTEM_PROMPT

REPO = Path(__file__).resolve().parents[3]
REAL_SPEC = REPO / "specs" / "search_spec.yaml"

#: The policy version the fixed text stands at (PD53: a prompt change is a new version). v4 was
#: the width nudge, v5 the scale-aware example, v6 the card either-or rule, v7 the negation
#: sentence, v8 the expressibility sentence, v9 the at-least-one-variant rule, v10 the
#: declared-symbol converse rule, v11 the windowed-field and operator-set paragraph, v12 the
#: rolling-signature sentence, v13 the gross-limit literal sentence, v14 the
#: expression-depth paragraph, v15 the surd-boundary sentence, v16 the operand-type sentence
#: and v17 the neighborhood-budget sentence; every earlier pin is carried forward, never
#: weakened.
POLICY_V17 = "llm-p1-proposer-v17"

#: The request block's schema and the critic's version: neither moved for a prompt-text change.
REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"

#: The v7 sentence, byte-for-byte as the fixed text carries it (the prompt's own voice).
NEGATION_RULE = (
    "The DSL has no unary minus: to negate a score, write `0 - X` or multiply by the literal "
    "`-1`, e.g. `rank(0 - momentum(close, days=2))`."
)

#: The inline example the fixed text teaches - the string this module extracts and compiles.
NEGATION_EXAMPLE = "rank(0 - momentum(close, days=2))"

#: The variant-source paragraph's four existing sentences, byte-for-byte. The v7 sentence is
#: **appended**; unlike the v6 replacement there is no superseded sentence to remove.
VARIANT_SOURCE_SENTENCES = (
    "Each variant carries a DSL source built only from the declared primitives, and declares its "
    "windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation "
    "([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model "
    "invents a result ([G p.28])."
)

#: The v4 width-nudge paragraph, byte-for-byte (carried by v5, v6 and now v7).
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


@pytest.fixture(scope="module")
def real_limits() -> DslLimits:
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REAL_SPEC)


def negation_example_from_prompt() -> str:
    """The inline example, extracted from the fixed text itself (never hard-coded beside it).

    The anchor is the rule sentence; the first ``e.g. `...` `` after it is the example the model
    reads. A fixed text that moved or reworded the example fails the extraction, which is the
    point: the test compiles what the prompt actually says, not a copy of it.
    """
    anchor = SYSTEM_PROMPT.index("The DSL has no unary minus")
    marker = "e.g. `"
    start = SYSTEM_PROMPT.index(marker, anchor) + len(marker)
    end = SYSTEM_PROMPT.index("`", start)
    return SYSTEM_PROMPT[start:end]


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_negation_form() -> None:
    """The rule, both accepted spellings and the inline example are stated in the prompt itself."""
    assert NEGATION_RULE in SYSTEM_PROMPT
    assert "no unary minus" in SYSTEM_PROMPT
    assert "write `0 - X`" in SYSTEM_PROMPT
    assert "multiply by the literal `-1`" in SYSTEM_PROMPT
    assert "e.g. `rank(0 - momentum(close, days=2))`" in SYSTEM_PROMPT


def test_the_rule_sits_where_the_source_is_discussed() -> None:
    """The rule follows the variant-source sentences and precedes the availability paragraph."""
    paragraph = SYSTEM_PROMPT.index(VARIANT_SOURCE_SENTENCES)
    rule = SYSTEM_PROMPT.index(NEGATION_RULE)
    availability = SYSTEM_PROMPT.index("The request's `available_inputs` declares")
    example = SYSTEM_PROMPT.index("Example variant:")
    sketch = SYSTEM_PROMPT.index("Answer with one JSON object")
    assert paragraph < rule < availability < example < sketch, (
        "the negation rule belongs to the variant-source paragraph, before the availability "
        "paragraph, the worked example and the answer sketch"
    )


def test_the_negation_example_is_the_prompt_own_text() -> None:
    """The example is extracted from `SYSTEM_PROMPT`, unambiguous, and equals the taught form."""
    assert NEGATION_EXAMPLE in NEGATION_RULE
    assert negation_example_from_prompt() == NEGATION_EXAMPLE
    assert SYSTEM_PROMPT.count(NEGATION_EXAMPLE) == 1, (
        "the example must appear once: an extraction that could match a second copy would not "
        "prove which text the model reads"
    )
    assert "-momentum" not in SYSTEM_PROMPT, (
        "the fixed text must not show the refused unary-minus spelling beside the accepted one"
    )


# --------------------------------------------------- the taught form works through the machinery
def test_the_prompt_negation_example_compiles_through_the_real_compiler(
    real_limits: DslLimits,
) -> None:
    """Parse -> compile with the real limits -> the evaluator's acceptance clause, end to end.

    The DSL ``parse_expression`` is called explicitly first (the parse stage the refusal comes
    from), then the real ``compile_source`` reads the same frozen limits the campaign compiler
    reads. The compiled program is a score line whose only field is ``close`` and whose lookback is
    the example's declared two days; ``momentum`` canonicalises to its alias ``delta``.
    """
    example = negation_example_from_prompt()
    parsed = parse_expression(example)
    assert parsed.kind.value == "call"
    assert parsed.name == "rank"

    program = compile_source(f"score: {example}", limits=real_limits)
    assert accept_for_evaluation(program) is program
    assert program.dependency_graph.field_ids == ("close",)
    assert program.max_lookback_days == 2
    assert program.parameter_count == 0
    assert program.canonical_text == "score: rank(0 - delta(close, days=2d), universe=eligible)"


def test_the_taught_forms_compile_under_the_real_limits(real_limits: DslLimits) -> None:
    """Both spellings the sentence teaches, plus the controller's third form, are accepted."""
    for expression in (
        "rank(0 - momentum(close, days=2))",
        "rank(momentum(close, days=2) * -1)",
        "rank(-1 * momentum(close, days=2))",
    ):
        program = compile_source(f"score: {expression}", limits=real_limits)
        assert program.dependency_graph.field_ids == ("close",), expression


def test_the_prompt_negation_example_evaluates_on_the_fixture_world(
    real_limits: DslLimits,
) -> None:
    """One fixture-scale walk: the taught example is not merely parseable, it evaluates cleanly."""
    example = negation_example_from_prompt()
    program = compile_source(f"score: {example}", limits=real_limits)
    outcome = walk(program, fixture_world())
    assert outcome.result.summary.days == 5, "the C3 fixture world's five decision days"
    assert outcome.result.summary.max_identity_residual == Fraction(0), (
        "the account identity holds exactly (exact-rational walk)"
    )
    assert outcome.result.result_hash().startswith("sha256:")
    assert all(leg.available for leg in outcome.legs)


def test_the_taught_forms_are_value_identical_on_the_fixture_world(
    real_limits: DslLimits,
) -> None:
    """`0 - X` and `X * -1` are the same negation: different sources, identical evaluated values.

    The canonical hashes must differ (the source text differs and CR3 does not rewrite `-`), so
    the equality below is a statement about the walk's values, not a shared cache key.
    """
    world = fixture_world()
    subtraction = walk(
        compile_source("score: rank(0 - momentum(close, days=2))", limits=real_limits), world
    )
    product = walk(
        compile_source("score: rank(momentum(close, days=2) * -1)", limits=real_limits), world
    )
    assert subtraction.result.program_canonical_hash != product.result.program_canonical_hash, (
        "the two taught spellings are distinct sources"
    )
    assert subtraction.result.series == product.result.series
    assert subtraction.result.summary == product.result.summary
    assert subtraction.legs == product.legs


# ------------------------------------------------ the recording stays literal, the grammar frozen
def test_the_unary_minus_form_is_still_refused_by_the_frozen_grammar(
    real_limits: DslLimits,
) -> None:
    """The grammar is untouched: the live model's exact shape still refuses with its own detail.

    ``rank(-momentum(...))`` is P1-REAL-0009's recorded shape; ``-momentum(...)`` is the bare
    expression the same token reaches. Both refuse at the parse stage - proving the fix is in the
    prompt, not in the language.
    """
    for source in (
        "score: rank(-momentum(close, days=2))",
        "score: -momentum(close, days=2)",
    ):
        with pytest.raises(DslRefusalError) as excinfo:
            compile_source(source, limits=real_limits)
        refusal = excinfo.value.refusal
        assert refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
        assert refusal.detail == "malformed expression: unexpected token '-'"


def test_the_frozen_grammar_is_the_certified_one() -> None:
    """The compiler version and the frozen operator set are the certified C2 surface.

    ``-`` appears once, as the binary operator (the arithmetic operator list); a unary-minus
    production would move the parser and the compiler version, and needs its own design and
    certification analysis (D166). The committed-tree diff is the second half of this proof: no
    file under ``src/aiquant/search/dsl/`` changes in this delta.
    """
    assert COMPILER_VERSION == "c2-dsl-1"
    assert FROZEN_OPERATORS.count("-") == 1
    assert FROZEN_OPERATORS.index("-") > FROZEN_OPERATORS.index("clip"), (
        "'-' belongs to the arithmetic operators after the declared library list, exactly where "
        "the frozen grammar's binary production reads it"
    )


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """Every existing sentence the earlier policies pinned is still present, verbatim."""
    assert VARIANT_SOURCE_SENTENCES in SYSTEM_PROMPT
    assert WIDTH_NUDGE in SYSTEM_PROMPT
    assert SCALE_SENTENCE in SYSTEM_PROMPT
    assert EITHER_OR_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.index(VARIANT_SOURCE_SENTENCES) < SYSTEM_PROMPT.index(NEGATION_RULE), (
        "the new sentence is appended after the paragraph's existing sentences"
    )


def test_the_version_axes_moved_to_v17_and_the_grammar_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == "c2-dsl-1"
