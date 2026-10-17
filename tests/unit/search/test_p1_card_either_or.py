"""The card field's either-or rule (prompt policy v6): the text says it, the record keeps it.

P1-REAL-0009's third attempt refused in seconds:

    REFUSED: CARD_REASON_WITHOUT_NULL: hypotheses[3].card.what_is_predicted states a value and a
    null_reason together

The bounded re-ask policy worked exactly as declared (three billed attempts, every one refused
with the same code), so the live model returned the same malformed card shape every time. The
parser was right - a card field is either a stated value with no reason, or ``value: null`` with a
non-empty ``null_reason`` - but the fixed text never said so, while the answer sketch beside it
showed both keys. This module pins the fix and its boundary:

* **the prompt states the rule** (`test_the_fixed_text_states_the_either_or_rule`), states it
  before the answer sketch, and the ambiguous v5 sentence is gone, not shadowed;
* **the prompt's schema did not move**: the response sketch is unchanged, the request schema stays
  v2, the critic stays v2, and the re-ask sets and cap are untouched - the fix is text only;
* **the parser's behaviour is unchanged** (`test_a_value_with_a_reason_still_refuses_with_the_same_
  code`, `test_the_parser_accepts_both_legal_shapes`): a value beside a reason refuses with the
  same code and message, null without a reason refuses, and both legal shapes still parse;
* **the re-ask path end to end** (offline, stub provider, no live call): malformed twice then a
  valid response -> the third attempt is accepted and ``reattempts`` records 2; malformed three
  times -> the campaign-level call refuses with `CARD_REASON_WITHOUT_NULL` and every attempt is in
  the recording.

The existing re-ask tests (``test_p1_resilience.py``) cover a *different* malformed code recovering
after one re-ask and the cap on other codes; neither drives *this* card shape through two re-asks to
acceptance, nor through the campaign runner to the propagating refusal. The gap is real and this
module closes exactly it; no test here weakens or replaces an existing one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from proposer_support import (
    SEED,
    StubProvider,
    discovery_summary,
    limits_from_spec,
    proposal_limits,
    proposal_response,
    propose_for_campaign,
    proposer_request,
    run_fixture_campaign,
)

from aiquant.search.proposer import (
    CARD_FIELDS,
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    MAX_PROPOSER_ATTEMPTS,
    REASK_REFUSALS,
    LlmProposer,
    ProposalLimits,
    parse_response,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import PROMPT_SCHEMA_VERSION, SYSTEM_PROMPT

#: The v6 either-or rule, byte-for-byte as the fixed text carries it (the prompt's own voice).
EITHER_OR_RULE = (
    "Each card field is either a stated value with its `null_reason` null or omitted, or `value` "
    "null with a non-empty `null_reason` - never both; a field that carries a value and a "
    "`null_reason` together is refused and re-asked, and so is an omitted field."
)

#: The v5 sentence the rule replaces - the one that stated only the null branch and left the
#: both-populated reading open. It must not stand beside its own correction.
OLD_AMBIGUOUS_SENTENCE = (
    "A field you cannot state is null WITH a non-empty reason string; an omitted field is refused."
)


def complete_card() -> dict[str, object]:
    """A complete seven-field card in the legal value branch (``null_reason`` null)."""
    return {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}


def both_populated_card(field: str = "what_is_predicted") -> dict[str, object]:
    """The live malformed shape: one card field states a value AND a ``null_reason`` together."""
    card = complete_card()
    card[field] = {
        "value": f"{field} is stated",
        "null_reason": "an accompanying justification, as the sketch invites",
    }
    return card


def variant_row(*, name: str = "trend_w2") -> dict[str, object]:
    """One well-formed variant row (parses; these tests do not compile it)."""
    return {
        "name": name,
        "source": "rank(momentum(close, days=2d))",
        "declared_windows_days": [2],
        "declared_parameters": [],
    }


def response_with_card(card: dict[str, object]) -> str:
    """A one-hypothesis response carrying the declared card."""
    row: dict[str, object] = {
        "family": "trend",
        "card": card,
        "variants": [variant_row()],
    }
    return json.dumps({"hypotheses": [row]}, sort_keys=True)


# ------------------------------------------------------------- the fixed text states the rule
def test_the_fixed_text_states_the_either_or_rule() -> None:
    """Both sides of the rule, the exclusivity and the refusal are stated in the prompt itself."""
    assert EITHER_OR_RULE in SYSTEM_PROMPT
    assert "Each card field is either" in SYSTEM_PROMPT
    assert "with its `null_reason` null or omitted" in SYSTEM_PROMPT
    assert "`value` null with a non-empty `null_reason`" in SYSTEM_PROMPT
    assert "never both" in SYSTEM_PROMPT
    assert "refused and re-asked" in SYSTEM_PROMPT
    assert "and so is an omitted field" in SYSTEM_PROMPT


def test_the_old_ambiguous_wording_is_gone() -> None:
    """The v5 sentence that left the both-populated reading open is replaced, not shadowed."""
    assert OLD_AMBIGUOUS_SENTENCE not in SYSTEM_PROMPT
    assert "A field you cannot state" not in SYSTEM_PROMPT


def test_the_rule_is_stated_before_the_answer_sketch() -> None:
    """A reader meets the exclusivity before the sketch that shows both keys side by side."""
    presence = SYSTEM_PROMPT.index("Every card field must be present in your response.")
    rule = SYSTEM_PROMPT.index(EITHER_OR_RULE)
    sketch = SYSTEM_PROMPT.index("Answer with one JSON object")
    assert presence < rule < sketch, "the rule sits in the card paragraph, ahead of the sketch"


def test_the_response_sketch_and_the_reask_sets_are_unchanged() -> None:
    """The fix is text-only: the sketch still declares the two keys; the policy sets did not move.

    The exclusivity is stated in words, not encoded as a schema change - `PROMPT_SCHEMA_VERSION`
    stays v2 and the critic stays v2. The re-ask frozenset and cap are pinned in full by
    ``test_p1_resilience.py::test_the_cap_is_a_declared_constant_with_no_constructor_or_cli_knob``;
    here the same objects are asserted, so this module's end-to-end tests cannot silently rely on
    a widened policy.
    """
    assert '"card": {<card field>: {"value": str|null, ' in SYSTEM_PROMPT
    assert '"null_reason": str|null}, ...}' in SYSTEM_PROMPT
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
    )
    assert LLM_PROPOSER_POLICY_VERSION == "llm-p1-proposer-v11", (
        "the current policy is v11 (the windowed-field form and the closed operator set); it "
        "carries this module's "
        "v6 rule byte-for-byte"
    )
    assert PROMPT_SCHEMA_VERSION == "p1-proposal-request-v2"
    assert LLM_CRITIC_VERSION == "llm-p1-critic-v2"


# --------------------------------------------------------- the parser is the record: unchanged
def test_a_value_with_a_reason_still_refuses_with_the_same_code() -> None:
    """The recording stays literal: value + reason refuses with the same code and message."""
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    text = response_with_card(both_populated_card("what_is_predicted"))
    with pytest.raises(ProposerError) as excinfo:
        parse_response(text, request=request, limits=limits)
    assert excinfo.value.code is ProposerRefusal.CARD_REASON_WITHOUT_NULL
    assert str(excinfo.value) == (
        "CARD_REASON_WITHOUT_NULL: hypotheses[0].card.what_is_predicted states a value and a "
        "null_reason together"
    ), "the parser's own message is the live campaign's, verbatim"


def test_the_parser_accepts_both_legal_shapes() -> None:
    """Neither side of the either-or rule is over-refused: both legal branches still parse.

    A stated value with ``null_reason`` null, a stated value with the key omitted (the parser reads
    it with ``.get``), and ``value: null`` with a non-empty reason are the three legal entries; the
    card's null branch records the model's reason verbatim.
    """
    card = complete_card()
    card["why_it_survives_costs"] = {"value": "the cost screen already bounds turnover"}
    card["which_population"] = {
        "value": None,
        "null_reason": "the fixture declares one population only",
    }
    limits = proposal_limits()
    (proposal,) = parse_response(
        response_with_card(card), request=proposer_request(limits=limits), limits=limits
    )
    assert proposal.card.value("what_is_predicted") == "what_is_predicted is stated"
    assert proposal.card.reason("what_is_predicted") is None
    assert proposal.card.value("why_it_survives_costs") == "the cost screen already bounds turnover"
    assert proposal.card.reason("why_it_survives_costs") is None
    assert proposal.card.value("which_population") is None
    assert proposal.card.reason("which_population") == "the fixture declares one population only"


# ------------------------------------------------------------- the re-ask path, end to end
def proposer(provider: StubProvider, limits: ProposalLimits | None = None) -> LlmProposer:
    """An LLM proposer over the stub provider and the fixture summary."""
    return LlmProposer(
        provider,
        proposal_limits() if limits is None else limits,
        seed=SEED,
        summary=discovery_summary(),
    )


def test_two_malformed_card_attempts_are_reasked_and_the_third_is_accepted() -> None:
    """Malformed twice, valid third: the third attempt is accepted and ``reattempts`` records 2."""
    malformed = response_with_card(both_populated_card())
    provider = StubProvider([malformed, malformed, proposal_response()])
    llm = proposer(provider)
    limits = proposal_limits()
    proposals = propose_for_campaign(llm, proposer_request(limits=limits))
    assert len(proposals) == 1, "the third attempt's proposals are what the caller receives"
    recording = llm.last_recording
    assert recording is not None
    assert [call.attempt_index for call in recording.calls] == [1, 2, 3]
    assert [call.refusal_code for call in recording.calls] == [
        "CARD_REASON_WITHOUT_NULL",
        "CARD_REASON_WITHOUT_NULL",
        None,
    ]
    assert recording.reattempts == 2, "two extra billed calls, exactly as declared"
    assert recording.refused_calls == 2
    assert len({call.prompt_hash for call in recording.calls}) == 1, "the same prompt every time"
    assert provider.calls[0] == provider.calls[1] == provider.calls[2], "same prompt, same seed"
    assert provider.remaining == 0, "three attempts, no more"


def test_three_malformed_card_attempts_refuse_the_campaign_and_every_call_is_recorded(
    tmp_path: Path,
) -> None:
    """The cap is reached and the refusal propagates out of the campaign, nothing fabricated.

    This is the controller's measured path: the proposer's three attempts are billed and recorded,
    the third refusal is re-raised through ``run_campaign``, and the phase-1 CLI's ``ProposerError``
    handler is what prints ``REFUSED: CARD_REASON_WITHOUT_NULL: ...``. No campaign outcome is
    produced: the runner's loop never completes a round.
    """
    malformed = response_with_card(both_populated_card())
    provider = StubProvider([malformed, malformed, malformed])
    llm = LlmProposer(provider, limits_from_spec(), seed=SEED, summary=discovery_summary())
    with pytest.raises(ProposerError) as excinfo:
        run_fixture_campaign(tmp_path, llm, campaign_id="P1-LPR-EITHEROR")
    assert excinfo.value.code is ProposerRefusal.CARD_REASON_WITHOUT_NULL
    assert "hypotheses[0].card.what_is_predicted states a value and a null_reason together" in str(
        excinfo.value
    )
    assert len(provider.calls) == MAX_PROPOSER_ATTEMPTS, "the cap is reached, not exceeded"
    assert provider.remaining == 0
    recording = llm.last_recording
    assert recording is not None
    assert [call.attempt_index for call in recording.calls] == [1, 2, MAX_PROPOSER_ATTEMPTS]
    assert [call.refusal_code for call in recording.calls] == ["CARD_REASON_WITHOUT_NULL"] * 3
    assert recording.reattempts == MAX_PROPOSER_ATTEMPTS - 1
    assert recording.refused_calls == MAX_PROPOSER_ATTEMPTS
    assert len({call.prompt_hash for call in recording.calls}) == 1
