"""The gross-limit literal rule (prompt policy v13).

P1-REAL-0027, the first campaign on policy v12, recorded sixteen compile refusals of one shape:

    gross_limit must be a decimal literal, got 'cap'

Every source declared ``cap: 49/50`` in ``declared_parameters`` and wrote ``gross_limit: cap``. A
block key is a structural declaration, not an expression: ``_check_declaration`` refuses a symbol
there (C2's deliberate reading, ``specs/c2_design.md`` FR-6), and the draw was wasted sixteen times
in one campaign. The guide's tunable is the mask's threshold (``quote_volume > floor``), not the
gross limit; the prompt's worked example already writes ``gross_limit: 0.98``, but no sentence says
the value must be a literal. Policy v13 adds one; the grammar is untouched (D165's precedent).

This module pins the properties the ruling makes testable:

* **the fixed text states the rule** (``::test_the_fixed_text_states_the_gross_limit_rule``) and
  **sits after the rolling-signatures sentence**
  (``::test_the_sentence_follows_the_rolling_signatures``);
* **the claims are the machinery's**: ``gross_limit: cap`` refuses with the recorded code and
  detail while ``gross_limit: 0.98`` compiles, and a mask threshold declared as a parameter
  compiles (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v12 sentence is carried byte-for-byte** and **only the policy axis moved**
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
    parameter_symbols,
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

#: The gross-limit sentence, byte-for-byte as the fixed text carries it.
GROSS_LIMIT_RULE = (
    "`gross_limit` is written as a decimal literal in the source itself (for example "
    "`gross_limit: 0.98`), never as a declared symbol: a block key is a structural declaration, a "
    "symbol there is refused before evaluation, and a tunable threshold belongs in the mask or the "
    "score (for example `mask: eligible AND quote_volume > floor` with `floor` declared)."
)

#: The rolling-signatures sentence it follows, byte-for-byte.
ROLLING_SIGNATURES = (
    "The rolling operators take their arguments explicitly: `lag(x, n=<integer>)` shifts a series "
    "by a whole number of decisions (its argument is `n`, never `days`), and "
    "`trailing_mean(x, days=<n>)`, `trailing_sd(x, days=<n>)` and `delta(x, days=<n>)` take a grid "
    "window as `days`; a rolling call without its window or with the wrong argument name is "
    "refused before evaluation."
)


def _block(gross_limit: str, mask: str = "eligible AND quote_volume > floor") -> str:
    return (
        "strategy: gross_limit_probe\n"
        "score: rank(lag(close, n=2))\n"
        f"mask: {mask}\n"
        "portfolio: top_bottom_quintile\n"
        f"gross_limit: {gross_limit}\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_gross_limit_rule() -> None:
    """The literal rule and the tunable-placement rule are stated."""
    assert GROSS_LIMIT_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(GROSS_LIMIT_RULE) == 1
    assert "`gross_limit: 0.98`" in GROSS_LIMIT_RULE
    assert "never as a declared symbol" in GROSS_LIMIT_RULE


def test_the_sentence_follows_the_rolling_signatures() -> None:
    """Placement: after the v12 rolling-signatures sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(ROLLING_SIGNATURES) < SYSTEM_PROMPT.index(GROSS_LIMIT_RULE)
    assert SYSTEM_PROMPT.index(GROSS_LIMIT_RULE) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """A symbol gross_limit refuses with the recorded detail; a literal compiles."""
    with pytest.raises(DslRefusalError) as excinfo:
        compile_source(_block("cap"), limits=real_limits)
    refusal = excinfo.value.refusal
    assert refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert refusal.detail == "gross_limit must be a decimal literal, got 'cap'"

    program = compile_source(_block("0.98"), limits=real_limits)
    assert parameter_symbols(program.expression("mask")) == ("floor",)
    assert program.parameter_count == 1


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v12 rolling-signatures sentence is still present, once."""
    assert ROLLING_SIGNATURES in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(ROLLING_SIGNATURES) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
