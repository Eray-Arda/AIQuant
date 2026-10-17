"""The expression-depth limit (prompt policy v14).

P1-REAL-0028 recorded fourteen compile refusals of one shape: ``EXPRESSION_DEPTH_EXCEEDED``,
depth 5 or 6 against the frozen limit of 4 (paths such as ``AND -> == -> sign -> trailing_mean ->
ret_1d`` and ``rank -> / -> * -> trailing_mean -> quote_volume``). The depth is the number of nodes
on any root-to-leaf path, leaf included (``compiler._max_depth`` / ``_path_depth``); the frozen
spec fixes the limit (``search.expression_depth_max``) and the fixed text stated neither the value
nor the counting rule. Policy v14 adds one sentence with the rule and two boundary examples; the
limit check is untouched (D165's precedent).

This module pins the properties the ruling makes testable:

* **the fixed text states the limit and the counting rule**
  (``::test_the_fixed_text_states_the_depth_rule``) and **sits after the gross-limit sentence**
  (``::test_the_sentence_follows_the_gross_limit_rule``);
* **the stated number is the frozen spec's own**
  (``::test_the_stated_number_is_the_spec_s``);
* **the claims are the machinery's**: the depth-3 and depth-4 examples compile and the depth-5
  mask path refuses with the recorded detail
  (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v13 sentence is carried byte-for-byte** and **only the policy axis moved**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``,
  ``::test_the_version_axes_moved_to_v14_and_the_request_did_not``).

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
#: rolling-signature sentence, v13 the gross-limit literal sentence and v14 this expression-depth
#: paragraph; every earlier pin is carried forward, never weakened.
POLICY_V14 = "llm-p1-proposer-v14"

REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The depth sentence, byte-for-byte as the fixed text carries it.
DEPTH_RULE = (
    "Every source expression stays within the frozen depth limit: at most 4 nodes on any "
    "root-to-leaf path, counting the leaf. `rank(trailing_mean(ret_1d, days=7))` is depth 3 and "
    "`rank(0 - lag(close, n=2))` is depth 4; `AND -> == -> sign -> trailing_mean -> ret_1d` is "
    "depth 5 and is refused - split a deep condition into separate conjuncts or drop a wrapper."
)

#: The v13 gross-limit sentence it follows, byte-for-byte.
GROSS_LIMIT_RULE = (
    "`gross_limit` is written as a decimal literal in the source itself (for example "
    "`gross_limit: 0.98`), never as a declared symbol: a block key is a structural declaration, a "
    "symbol there is refused before evaluation, and a tunable threshold belongs in the mask or the "
    "score (for example `mask: eligible AND quote_volume > floor` with `floor` declared)."
)


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_depth_rule() -> None:
    """The limit, the counting rule and both examples are stated."""
    assert DEPTH_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(DEPTH_RULE) == 1
    assert "at most 4 nodes on any root-to-leaf path" in DEPTH_RULE
    assert "counting the leaf" in DEPTH_RULE


def test_the_stated_number_is_the_spec_s(real_limits) -> None:  # type: ignore[no-untyped-def]
    """The sentence's 4 is the frozen spec's own ``search.expression_depth_max``."""
    assert real_limits.expression_depth_max == 4
    assert f"at most {real_limits.expression_depth_max} nodes" in DEPTH_RULE


def test_the_sentence_follows_the_gross_limit_rule() -> None:
    """Placement: after the v13 gross-limit sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(GROSS_LIMIT_RULE) < SYSTEM_PROMPT.index(DEPTH_RULE)
    assert SYSTEM_PROMPT.index(DEPTH_RULE) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """The depth-3 and depth-4 examples compile; the depth-5 mask path refuses as recorded."""
    for source in (
        "score: rank(trailing_mean(ret_1d, days=7))",
        "score: rank(0 - lag(close, n=2))",
    ):
        assert compile_source(source, limits=real_limits) is not None, source

    mask = (
        "mask: eligible AND quote_volume > 1000000 AND "
        "sign(trailing_mean(ret_1d, days=7)) == sign(trailing_mean(ret_1d, days=30))"
    )
    with pytest.raises(DslRefusalError) as excinfo:
        compile_source(mask, limits=real_limits)
    refusal = excinfo.value.refusal
    assert refusal.code is RefusalCode.EXPRESSION_DEPTH_EXCEEDED
    assert (
        refusal.detail
        == "depth 5 > 4 along AND -> == -> sign -> trailing_mean -> ret_1d "
        "([G p.35] expression_depth_max)"
    )


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v13 gross-limit sentence is still present, once."""
    assert GROSS_LIMIT_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(GROSS_LIMIT_RULE) == 1


def test_the_version_axes_moved_to_v14_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v14; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V14
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
