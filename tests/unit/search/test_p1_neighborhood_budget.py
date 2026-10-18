"""The PD52 neighborhood budget (prompt policy v17).

P1-REAL-0035 refused at the end of a 75-minute campaign with
``CAMPAIGN_COUNT_MISMATCH: the neighborhood declares 9 slots, above PD52's cap 8``: one candidate
declared two interior windows and two parameters, and the construction gives 2 + 2 + 2 + 2 + 1 = 9
slots (each declared window contributes its grid neighbours, each parameter two steps, plus one
universe variant). The model could not know the budget - the fixed text never stated it. Policy v17
adds one sentence with the construction and the practical maxima; the construction and the cap are
untouched (the admission-time candidate refusal is a separate code fix).

This module pins the properties the ruling makes testable:

* **the fixed text states the budget** (``::test_the_fixed_text_states_the_budget``) and **sits
  after the operand-type sentence** (``::test_the_sentence_follows_the_type_rule``);
* **the stated cap is the frozen spec's own** (``::test_the_stated_cap_is_the_spec_s``);
* **the claims are the machinery's**: the two-window/two-parameter declaration constructs 9 slots
  and a one-window/two-parameter declaration 7
  (``::test_the_sentence_is_factual_about_the_machinery``);
* **the v16 sentence is carried byte-for-byte** and **only the policy axis moved**
  (``::test_the_carried_text_is_byte_for_byte_unchanged``,
  ``::test_the_version_axes_moved_to_v17_and_the_request_did_not``).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
from proposer_support import REPO

from aiquant.campaigns.screen import neighborhood_slots
from aiquant.search.dsl import COMPILER_VERSION, load_limits
from aiquant.search.proposer import LLM_CRITIC_VERSION, LLM_PROPOSER_POLICY_VERSION
from aiquant.search.proposer.prompt import PROMPT_SCHEMA_VERSION, SYSTEM_PROMPT
from aiquant.search.spec import load_search_spec

#: The policy version the fixed text stands at (PD53: a prompt change is a new version). v4 was
#: the width nudge, v5 the scale-aware example, v6 the card either-or rule, v7 the negation
#: sentence, v8 the expressibility sentence, v9 the at-least-one-variant rule, v10 the
#: declared-symbol converse rule, v11 the windowed-field and operator-set paragraph, v12 the
#: rolling-signature sentence, v13 the gross-limit literal sentence, v14 the expression-depth
#: paragraph, v15 the surd-boundary sentence, v16 the operand-type sentence and v17 this
#: neighborhood-budget sentence; every earlier pin is carried forward.
POLICY_V17 = "llm-p1-proposer-v17"

REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"
CRITIC_V3 = "llm-p1-critic-v3"
COMPILER_V1 = "c2-dsl-1"

#: The neighborhood-budget sentence, byte-for-byte as the fixed text carries it.
BUDGET_RULE = (
    "The PD52 neighborhood must stay within 8 slots: each declared window contributes up to 2 "
    "slots (its grid neighbours), each declared parameter 2, and one universe variant is added - "
    "so declare at most 3 windows with no parameters, 2 with one parameter, and 1 with two; a "
    "declaration that constructs more than 8 slots is refused before evaluation."
)

#: The v16 operand-type sentence it follows, byte-for-byte.
TYPE_RULE = (
    "Arithmetic requires operands of the same unit: a return combines only with a return (a "
    "funding rate is neither), and `rank`, `zscore` and `sign` produce dimensionless scores that "
    "combine only with other scores. To combine a funding rate with a return, rank each side "
    "separately - `rank(0 - past_funding_sum(days=7)) - rank(ret_1d)` - never add a raw funding "
    "rate to a return."
)


def _source(windows: str, parameters: str) -> str:
    return (
        "strategy: budget_probe\n"
        f"score: rank({windows})\n"
        f"mask: eligible AND quote_volume > floor{parameters}\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )


@pytest.fixture(scope="module")
def real_limits():  # type: ignore[no-untyped-def]
    """The real compiler's limits, read from the frozen spec (the only file the DSL reads)."""
    return load_limits(REPO / "specs" / "search_spec.yaml")


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_budget() -> None:
    """The construction and the practical maxima are stated."""
    assert BUDGET_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(BUDGET_RULE) == 1
    assert "stay within 8 slots" in BUDGET_RULE
    assert "3 windows with no parameters, 2 with one parameter, and 1 with two" in BUDGET_RULE


def test_the_stated_cap_is_the_spec_s() -> None:
    """The sentence's 8 is the frozen spec's ``neighborhood.variants_per_candidate_max``."""
    spec = load_search_spec(REPO / "specs" / "search_spec.yaml")
    assert int(spec.value("neighborhood.variants_per_candidate_max")) == 8
    assert "within 8 slots" in BUDGET_RULE


def test_the_sentence_follows_the_type_rule() -> None:
    """Placement: after the v16 operand-type sentence, before the declarations paragraph."""
    assert SYSTEM_PROMPT.index(TYPE_RULE) < SYSTEM_PROMPT.index(BUDGET_RULE)
    assert SYSTEM_PROMPT.index(BUDGET_RULE) < SYSTEM_PROMPT.index(
        "`declared_windows_days` is a list of whole day counts"
    )


# ------------------------------------------------------- the sentences are the machinery's
def test_the_sentence_is_factual_about_the_machinery(real_limits) -> None:  # type: ignore[no-untyped-def]
    """Two windows plus two parameters construct 9 slots; one window plus two constructs 7."""
    two = neighborhood_slots(
        source=_source(
            "trailing_mean(ret_1d, days=7d) / trailing_mean(ret_1d, days=30d)",
            " AND quote_volume < cap",
        ),
        declared_windows_days=(7, 30),
        declared_parameters=(("floor", Fraction(1000000)), ("cap", Fraction(9000000))),
        limits=real_limits,
    )
    assert len(two) == 9

    one = neighborhood_slots(
        source=_source("trailing_mean(ret_1d, days=7d)", " AND quote_volume < cap"),
        declared_windows_days=(7,),
        declared_parameters=(("floor", Fraction(1000000)), ("cap", Fraction(9000000))),
        limits=real_limits,
    )
    assert len(one) == 7


# ------------------------------------------------------------------ the carried text and versions
def test_the_carried_text_is_byte_for_byte_unchanged() -> None:
    """The v16 operand-type sentence is still present, once."""
    assert TYPE_RULE in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.count(TYPE_RULE) == 1


def test_the_version_axes_moved_to_v17_and_the_request_did_not() -> None:
    """PD53's independent axes: the prompt text is policy v17; schema, critic and compiler stay."""
    assert LLM_PROPOSER_POLICY_VERSION == POLICY_V17
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert LLM_CRITIC_VERSION == CRITIC_V3
    assert COMPILER_VERSION == COMPILER_V1
