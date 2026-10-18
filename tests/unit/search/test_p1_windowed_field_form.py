"""The windowed-field form and the closed operator set (prompt policy v11).

P1-REAL-0022's re-run (2026-10-17) drew the funding family under the widened, recertified
vocabulary and recorded three compile refusals of six proposals:

* ``'sum' is not a frozen operator ([G p.27])`` twice (the cross_sectional_momentum and
  reversal_with_cost_limit families);
* a bare ``past_funding_sum`` once - ``WINDOW_UNIT_NOT_EXPLICIT``: "write
  ``past_funding_sum(days=<n>)`` so the window is explicit".

The request's ``available_inputs`` block publishes the readable-field *names* and the window grid,
but the fixed text stated neither the calling convention of the two windowed fields
(``past_funding_sum``, ``volatility``) nor the closed operator set - so the model could not know
either rule, and the draw budget was spent on refusals. Policy v11 adds one paragraph stating
both; the grammar, the compiler, the binding guard, the response sketch and the re-ask sets are
untouched (D165's precedent: teach the model, keep the recording literal).

This module pins the properties the ruling makes testable:

* **the fixed text states both rules** (``::test_the_fixed_text_states_the_windowed_form`` and
  ``::test_the_fixed_text_states_the_closed_operator_set``);
* **the paragraph sits where the inputs are described** - after the ``quote_volume`` scale
  sentence, before the ``declared_windows_days`` paragraph
  (``::test_the_paragraph_sits_after_the_scale_sentence``);
* **the claims are the machinery's**: the grammar refuses a bare windowed field with
  ``WINDOW_UNIT_NOT_EXPLICIT`` and the message the sentence paraphrases, refuses ``sum(...)`` with
  the recorded code and detail, and compiles ``past_funding_sum(days=<n>)`` /
  ``volatility(days=<n>)`` (``::test_the_sentence_is_factual_about_the_machinery``);
* **the operator set the sentence enumerates is the grammar's own tuple**
  (``::test_the_enumerated_operator_set_is_the_grammar_s``);
* **the earlier sentences are byte-for-byte** and **only the policy axis moved**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``,
  ``::test_the_version_axes_moved_to_v17_and_the_request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

import pytest
from proposer_support import REPO

from aiquant.search.dsl import (
    COMPILER_VERSION,
    DslRefusalError,
    RefusalCode,
    compile_source,
    load_limits,
)
from aiquant.search.dsl.grammar import FROZEN_OPERATORS, OPERATOR_ALIASES, WINDOWED_FIELDS
from aiquant.search.proposer import LLM_CRITIC_VERSION, LLM_PROPOSER_POLICY_VERSION
from aiquant.search.proposer.prompt import (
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

#: The windowed-form sentence, byte-for-byte as the fixed text carries it.
WINDOWED_FORM_RULE = (
    "Two published fields carry a trailing window and are written with it explicitly: "
    "`past_funding_sum(days=<n>)` is the exact sum of `funding_rate` over the n completed days "
    "before the decision, and `volatility(days=<n>)` is the trailing sample standard deviation of "
    "`ret_1d` over that window; both are read only with a grid day count, and a bare mention of "
    "either is refused before evaluation because the window would be implicit."
)

#: The closed-operator-set sentence, byte-for-byte as the fixed text carries it.
OPERATOR_SET_RULE = (
    "The frozen operator set is closed: `lag`, `trailing_mean`, `trailing_sd`, `delta` (also "
    "written `momentum`), `rank`, `zscore`, `sign`, `clip`, the arithmetic operators + - * /, the "
    "comparisons < <= > >= ==, and AND, OR, NOT; a call to any other name - `sum`, `mean`, `std`, "
    "`min`, `max` included - is not an operator and is refused, and `past_funding_sum(days=<n>)` "
    "is the only summing primitive."
)

#: The v5 scale sentence the paragraph follows, byte-for-byte.
SCALE_SENTENCE = (
    "`quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a "
    "mask threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - "
    "it admits nothing that trades."
)

#: The v10 declared-symbol sentence, carried byte-for-byte.
UNDECLARED_SYMBOL_RULE = (
    "Every symbol a `source` reads that is not a declared readable "
    "field or a frozen operator must appear in `declared_parameters` with an exact numeric "
    "value; a variant whose `source` reads an undeclared symbol is refused before or at "
    "evaluation, never defaulted or read from the panel."
)


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rules
def test_the_fixed_text_states_the_windowed_form() -> None:
    """The calling convention of both windowed fields is stated, with the refusal consequence."""
    assert WINDOWED_FORM_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(WINDOWED_FORM_RULE) == 1
    for field_name in WINDOWED_FIELDS:
        assert f"`{field_name}(days=<n>)`" in WINDOWED_FORM_RULE


def test_the_fixed_text_states_the_closed_operator_set() -> None:
    """The operator set is enumerated and the invented-aggregate refusal is stated."""
    assert OPERATOR_SET_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(OPERATOR_SET_RULE) == 1
    assert "is not an operator and is refused" in OPERATOR_SET_RULE
    assert "`past_funding_sum(days=<n>)` is the only summing primitive" in OPERATOR_SET_RULE


def test_the_paragraph_sits_after_the_scale_sentence() -> None:
    """Placement: after the quote_volume scale sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(SCALE_SENTENCE) < SYSTEM_PROMPT.index(WINDOWED_FORM_RULE)
    assert SYSTEM_PROMPT.index(WINDOWED_FORM_RULE) < SYSTEM_PROMPT.index(OPERATOR_SET_RULE)
    assert SYSTEM_PROMPT.index(OPERATOR_SET_RULE) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """Both windowed forms compile; the bare forms and ``sum`` refuse with the stated codes."""
    for source in ("score: rank(past_funding_sum(days=7))", "score: volatility(days=7)"):
        program = compile_source(source, limits=real_limits)
        assert program is not None, source

    for field_name in WINDOWED_FIELDS:
        with pytest.raises(DslRefusalError) as excinfo:
            compile_source(f"score: {field_name}", limits=real_limits)
        refusal = excinfo.value.refusal
        assert refusal.code is RefusalCode.WINDOW_UNIT_NOT_EXPLICIT
        assert f"write {field_name}(days=<n>) so the window is explicit" in refusal.detail

    with pytest.raises(DslRefusalError) as excinfo:
        compile_source("score: sum(close, days=7)", limits=real_limits)
    refused = excinfo.value.refusal
    assert refused.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert refused.detail == "'sum' is not a frozen operator ([G p.27])"


def test_the_enumerated_operator_set_is_the_grammar_s() -> None:
    """Every name the sentence enumerates is the grammar's; nothing is invented or omitted."""
    assert set(FROZEN_OPERATORS) == {
        "lag",
        "trailing_mean",
        "trailing_sd",
        "delta",
        "rank",
        "zscore",
        "sign",
        "clip",
        "+",
        "-",
        "*",
        "/",
        "<",
        "<=",
        ">",
        ">=",
        "==",
        "AND",
        "OR",
        "NOT",
    }
    assert OPERATOR_ALIASES == {"momentum": "delta"}
    assert tuple(WINDOWED_FIELDS) == ("past_funding_sum", "volatility")
    for absent in ("sum", "mean", "std", "min", "max"):
        assert absent not in FROZEN_OPERATORS
        assert absent not in WINDOWED_FIELDS


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v10 sentence and the v5 sentence it follows are still present, once each."""
    assert UNDECLARED_SYMBOL_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(UNDECLARED_SYMBOL_RULE) == 1
    assert SCALE_SENTENCE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(SCALE_SENTENCE) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
