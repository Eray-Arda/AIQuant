"""The operand-type rule (prompt policy v16).

P1-REAL-0032 recorded two compile refusals of one shape:
``TYPE_INCOMPATIBLE_ADDITIVE`` - ``- requires identical operand types (T2): return vs
dimensionless_score`` - from a source that subtracted a dimensionless score from a raw return. The
type system has always required identical units in arithmetic: a return combines only with a
return, a funding rate (``funding_rate``/``past_funding_sum``) combines with neither, and ``rank``,
``zscore`` and ``sign`` yield dimensionless scores that combine only with other scores. The fixed
text never stated it. Policy v16 adds one sentence with the rule and the rank-each-side rewrite;
the grammar and compiler are untouched (D165's precedent).

This module pins the properties the ruling makes testable:

* **the fixed text states the type rule** (``::test_the_fixed_text_states_the_type_rule``) and
  **sits after the surd boundary** (``::test_the_sentence_follows_the_surd_boundary``);
* **the claims are the machinery's**: return + rank refuses with the recorded code and detail,
  return + lagged return compiles, a rate-minus-return refuses, and the rank-each-side rewrite
  compiles (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v15 sentence is carried byte-for-byte** and **only the policy axis moved**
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
#: rolling-signature sentence, v13 the gross-limit literal sentence, v14 the expression-depth
#: paragraph, v15 the surd-boundary sentence and v16 this operand-type sentence; every earlier pin
#: is carried forward.
POLICY_V17 = "llm-p1-proposer-v17"

REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The operand-type sentence, byte-for-byte as the fixed text carries it.
TYPE_RULE = (
    "Arithmetic requires operands of the same unit: a return combines only with a return (a "
    "funding rate is neither), and `rank`, `zscore` and `sign` produce dimensionless scores that "
    "combine only with other scores. To combine a funding rate with a return, rank each side "
    "separately - `rank(0 - past_funding_sum(days=7)) - rank(ret_1d)` - never add a raw funding "
    "rate to a return."
)

#: The v15 surd sentence it follows, byte-for-byte.
SURD_BOUNDARY = (
    "`volatility(days=<n>)`, `trailing_sd(x, days=<n>)` and `zscore(x)` are exact values that may "
    "be irrational: rank them or compare them to a literal (their ordering is exact), but never "
    "use them inside arithmetic (+ - * /) - `trailing_mean(...) / volatility(...)` is refused at "
    "evaluation; rank the raw series instead."
)


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_type_rule() -> None:
    """The same-unit rule and the rank-each-side rewrite are stated."""
    assert TYPE_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(TYPE_RULE) == 1
    assert "a return combines only with a return" in TYPE_RULE
    assert "rank each side separately" in TYPE_RULE


def test_the_sentence_follows_the_surd_boundary() -> None:
    """Placement: after the v15 surd sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(SURD_BOUNDARY) < SYSTEM_PROMPT.index(TYPE_RULE)
    assert SYSTEM_PROMPT.index(TYPE_RULE) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """The refusals and the allowed combinations are the type system's own."""
    with pytest.raises(DslRefusalError) as excinfo:
        compile_source("score: rank(ret_1d + rank(close))", limits=real_limits)
    refusal = excinfo.value.refusal
    assert refusal.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE
    assert (
        refusal.detail == "+ requires identical operand types (T2): dimensionless_score vs return"
    )

    assert compile_source("score: rank(ret_1d + lag(ret_1d, n=1))", limits=real_limits) is not None

    with pytest.raises(DslRefusalError) as excinfo:
        compile_source("score: rank(past_funding_sum(days=7) - ret_1d)", limits=real_limits)
    assert excinfo.value.refusal.code is RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH

    assert (
        compile_source(
            "score: rank(0 - past_funding_sum(days=7)) - rank(ret_1d)", limits=real_limits
        )
        is not None
    )


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v15 surd sentence is still present, once."""
    assert SURD_BOUNDARY in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(SURD_BOUNDARY) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
