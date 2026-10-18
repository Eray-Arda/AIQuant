"""The exact-surd boundary (prompt policy v15).

P1-REAL-0029 recorded three evaluation failures of one shape:
``ValueError: arithmetic on an exact surd is not used by the reference library`` - sources such as
``trailing_mean(ret_1d, days=7) / volatility(days=7)`` (risk-scaled momentum). The library's truth:
``volatility(days=<n>)``, ``trailing_sd`` and ``zscore`` return ``ExactRoot`` values that may be
irrational; D193's fix made them *orderable* exactly (rank, comparisons, the evaluator's cross
section), while arithmetic on them stays refused. The fixed text stated neither half, so the model
kept writing divisions by volatility. Policy v15 adds one sentence stating the boundary; the
library is untouched.

This module pins the properties the ruling makes testable:

* **the fixed text states the boundary** (``::test_the_fixed_text_states_the_surd_boundary``) and
  **sits after the depth sentence** (``::test_the_sentence_follows_the_depth_rule``);
* **the claims are the machinery's**: ``rank(volatility(days=7))`` evaluates and a division by
  ``volatility`` refuses with the recorded message
  (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v14 sentence is carried byte-for-byte** and **only the policy axis moved**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``,
  ``::test_the_version_axes_moved_to_v17_and_the_request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

import pytest
from eval_support import fixture_world, walk
from proposer_support import REPO

from aiquant.search.dsl import (
    COMPILER_VERSION,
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
#: paragraph and v15 this surd-boundary sentence; every earlier pin is carried forward.
POLICY_V17 = "llm-p1-proposer-v17"

REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The surd-boundary sentence, byte-for-byte as the fixed text carries it.
SURD_BOUNDARY = (
    "`volatility(days=<n>)`, `trailing_sd(x, days=<n>)` and `zscore(x)` are exact values that may "
    "be irrational: rank them or compare them to a literal (their ordering is exact), but never "
    "use them inside arithmetic (+ - * /) - `trailing_mean(...) / volatility(...)` is refused at "
    "evaluation; rank the raw series instead."
)

#: The v14 depth sentence it follows, byte-for-byte.
DEPTH_RULE = (
    "Every source expression stays within the frozen depth limit: at most 4 nodes on any "
    "root-to-leaf path, counting the leaf. `rank(trailing_mean(ret_1d, days=7))` is depth 3 and "
    "`rank(0 - lag(close, n=2))` is depth 4; `AND -> == -> sign -> trailing_mean -> ret_1d` is "
    "depth 5 and is refused - split a deep condition into separate conjuncts or drop a wrapper."
)


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_surd_boundary() -> None:
    """Both halves are stated: exact ordering is allowed, arithmetic is refused."""
    assert SURD_BOUNDARY in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(SURD_BOUNDARY) == 1
    assert "rank them or compare them to a literal" in SURD_BOUNDARY
    assert "never use them inside arithmetic" in SURD_BOUNDARY


def test_the_sentence_follows_the_depth_rule() -> None:
    """Placement: after the v14 depth sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(DEPTH_RULE) < SYSTEM_PROMPT.index(SURD_BOUNDARY)
    assert SYSTEM_PROMPT.index(SURD_BOUNDARY) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """Ranking a surd evaluates (D193's ordering fix); arithmetic on it refuses as recorded."""
    program = compile_source("score: rank(volatility(days=7))", limits=real_limits)
    outcome = walk(program, fixture_world())
    assert outcome is not None

    program = compile_source(
        "score: rank(trailing_mean(ret_1d, days=7) / volatility(days=7))", limits=real_limits
    )
    with pytest.raises(ValueError, match="arithmetic on an exact surd is not used"):
        walk(program, fixture_world())


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v14 depth sentence is still present, once."""
    assert DEPTH_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(DEPTH_RULE) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
