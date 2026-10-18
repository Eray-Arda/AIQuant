"""The rolling operators' calling conventions (prompt policy v12).

P1-REAL-0026, the first campaign on gpt-6.1-sol, recorded ten compile refusals of one shape.
Every one is ``lag needs a non-negative integer shift, got None`` from a source that wrote the
v11 paragraph's ``days=`` on ``lag``:

    score: rank(lag(close, days=2) / lag(close, days=30) - 1)

The model generalized the windowed fields' convention correctly and applied it to an operator that
takes its shift as ``n=``. The refusal is correct and the draw is wasted. Policy v12 adds one
sentence stating the four rolling signatures; the grammar, compiler and binding guard are
untouched (D165's precedent: teach the model, keep the refusals literal).

This module pins the properties the ruling makes testable:

* **the fixed text states the signatures** (``::test_the_fixed_text_states_the_rolling_signatures``)
  and **sits after the v11 operator-set paragraph**
  (``::test_the_sentence_follows_the_operator_set_paragraph``);
* **the claims are the machinery's**: ``lag(close, n=2)`` compiles while ``lag(close, days=2)``
  refuses with the recorded code and detail, and the three ``days=`` rolling operators compile
  (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v11 sentence is carried byte-for-byte** and **only the policy axis moved**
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
from aiquant.search.proposer import LLM_CRITIC_VERSION, LLM_PROPOSER_POLICY_VERSION
from aiquant.search.proposer.prompt import PROMPT_SCHEMA_VERSION, SYSTEM_PROMPT

#: The policy version the fixed text stands at (PD53: a prompt change is a new version). v4 was
#: the width nudge, v5 the scale-aware example, v6 the card either-or rule, v7 the negation
#: sentence, v8 the expressibility sentence, v9 the at-least-one-variant rule, v10 the
#: declared-symbol converse rule, v11 the windowed-field and operator-set paragraph, v12 the
#: rolling-signature sentence, v13 the gross-limit literal sentence, v14 the
#: expression-depth paragraph, v15 the surd-boundary sentence, v16 the operand-type sentence
#: and v17 the neighborhood-budget sentence; every earlier pin is carried forward, never
#: weakened.
POLICY_V17 = "llm-p1-proposer-v17"

REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The rolling-signature sentence, byte-for-byte as the fixed text carries it.
ROLLING_SIGNATURES = (
    "The rolling operators take their arguments explicitly: `lag(x, n=<integer>)` shifts a series "
    "by a whole number of decisions (its argument is `n`, never `days`), and "
    "`trailing_mean(x, days=<n>)`, `trailing_sd(x, days=<n>)` and `delta(x, days=<n>)` take a grid "
    "window as `days`; a rolling call without its window or with the wrong argument name is "
    "refused before evaluation."
)

#: The v11 operator-set sentence it follows, byte-for-byte.
OPERATOR_SET_RULE = (
    "The frozen operator set is closed: `lag`, `trailing_mean`, `trailing_sd`, `delta` (also "
    "written `momentum`), `rank`, `zscore`, `sign`, `clip`, the arithmetic operators + - * /, the "
    "comparisons < <= > >= ==, and AND, OR, NOT; a call to any other name - `sum`, `mean`, `std`, "
    "`min`, `max` included - is not an operator and is refused, and `past_funding_sum(days=<n>)` "
    "is the only summing primitive."
)


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rules
def test_the_fixed_text_states_the_rolling_signatures() -> None:
    """Every signature is stated, and the refusal consequence is stated."""
    assert ROLLING_SIGNATURES in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(ROLLING_SIGNATURES) == 1
    assert "`lag(x, n=<integer>)`" in ROLLING_SIGNATURES
    assert "its argument is `n`, never `days`" in ROLLING_SIGNATURES
    for name in ("trailing_mean", "trailing_sd", "delta"):
        assert f"`{name}(x, days=<n>)`" in ROLLING_SIGNATURES


def test_the_sentence_follows_the_operator_set_paragraph() -> None:
    """Placement: after the v11 operator-set sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(OPERATOR_SET_RULE) < SYSTEM_PROMPT.index(ROLLING_SIGNATURES)
    assert SYSTEM_PROMPT.index(ROLLING_SIGNATURES) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """``lag`` takes ``n=``; ``days=`` on lag refuses; the three days-operators compile."""
    program = compile_source("score: rank(lag(close, n=2))", limits=real_limits)
    assert program is not None

    with pytest.raises(DslRefusalError) as excinfo:
        compile_source("score: rank(lag(close, days=2))", limits=real_limits)
    refusal = excinfo.value.refusal
    assert refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert refusal.detail == "lag needs a non-negative integer shift, got None"

    for source in (
        "score: rank(trailing_mean(close, days=7))",
        "score: rank(trailing_sd(close, days=7))",
        "score: rank(delta(close, days=7))",
        "score: rank(momentum(close, days=7))",
    ):
        assert compile_source(source, limits=real_limits) is not None, source


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v11 operator-set sentence is still present, once."""
    assert OPERATOR_SET_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(OPERATOR_SET_RULE) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
