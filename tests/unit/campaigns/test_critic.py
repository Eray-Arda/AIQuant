"""The scripted [G p.28] critic, and the self-consistency of the 0C proposer/critic pair.

The defect this file pins (found while building Phase 1's dry run,
``docs/phase1_llm_proposer.md`` section 6): ``dependent_on_unavailable_inputs`` tokenised the raw
source text, its separator list omitted ``:``, and it had no notion of a declared value - so the
scripted proposer's **own** sources were refused wholesale (``strategy:``, ``score:``, ... and the
strategy name ``trend_v1`` read as unavailable inputs). A critic that refuses every proposal makes a
certification's "0 promotions" trivially true: the campaign-error estimate, and with it the whole
Gate C bound, would say nothing about the search.

The check now reads what the source **references**, extracted by the frozen C2 parse
(:func:`aiquant.search.dsl.referenced_inputs`): the [G p.27] block keys and their declared values
are declarations, an operator name is the grammar's own vocabulary, and a source outside the
grammar fails closed. These tests hold both ends of that property: the scripted proposer's every
declared proposal passes all four checks, and a source that names an input the pipeline does not
have is still refused by the same check with a comparable message.
"""

from __future__ import annotations

from fractions import Fraction

from aiquant.campaigns.critic import (
    CRITIC_CHECKS,
    ScriptedCritic,
    depends_on_unavailable_inputs,
)
from aiquant.campaigns.interfaces import (
    CARD_NULL_REASON_NO_LLM,
    HypothesisCard,
    Proposal,
    ProposerRequest,
    Variant,
)
from aiquant.campaigns.proposer import (
    FAMILY_NAMES,
    ScriptedProposer,
    declared_variants,
    hypothesis_card,
)

#: The fixture-scale world id the scripted proposer is asked for (it is world-independent).
FIXTURE_WORLD = "W-ZE"

#: The declared requests the campaign path issues: the [G p.28] fixture shape (20 x 5), the
#: one-variant power-phase shape, and a few seeds (the seed picks the drawn variant when a request
#: asks for fewer variants than the family declares).
REQUESTS: tuple[tuple[str, ProposerRequest], ...] = tuple(
    (
        f"seed{seed}-variants{variants_per_family}",
        ProposerRequest(
            campaign_id=f"SELF-{seed}-{variants_per_family}",
            world_id=FIXTURE_WORLD,
            seed=seed,
            max_hypotheses=20,
            max_variants_per_hypothesis=variants_per_family,
        ),
    )
    for seed in (0, 1, 2, 200000)
    for variants_per_family in (1, 3, 5)
)


def _proposal(
    source: str,
    *,
    family: str = "trend",
    name: str = "trend_w1",
    card: HypothesisCard | None = None,
    declared_parameters: tuple[tuple[str, Fraction], ...] = (),
) -> Proposal:
    """One proposal with a declared card and its declared parameters (R20; empty by default)."""
    return Proposal(
        attempt_id="C-1",
        family=family,
        variant=Variant(
            family=family,
            name=name,
            source=source,
            declared_windows_days=(1,),
            declared_parameters=declared_parameters,
        ),
        card=hypothesis_card(family) if card is None else card,
    )


def _card(family: str, **overrides: str | None) -> HypothesisCard:
    """The family's card with named fields replaced (``None`` = null with the 0C reason)."""
    base = hypothesis_card(family)
    fields = tuple((field, overrides.get(field, value)) for field, value in base.fields)
    return HypothesisCard(
        fields=fields,
        null_reasons=tuple((f, CARD_NULL_REASON_NO_LLM) for f, value in fields if value is None),
    )


# --------------------------------------------------------------- self-consistency (the fix)
def test_the_declared_checks_are_the_frozen_four() -> None:
    """The check names, in the frozen order (``proposer.critic_checks``; [G p.28])."""
    assert CRITIC_CHECKS == (
        "mechanism_coherence",
        "already_represented",
        "dependent_on_unavailable_inputs",
        "falsifiability",
    )


def test_every_declared_variant_passes_every_scripted_check() -> None:
    """All families x all declared variants: the critic accepts its own proposer's work."""
    reviewed = 0
    for family in FAMILY_NAMES:
        for variant in declared_variants(family):
            outcome = ScriptedCritic().review(
                Proposal(
                    attempt_id=f"C-{variant.name}",
                    family=family,
                    variant=variant,
                    card=hypothesis_card(family),
                )
            )
            reviewed += 1
            assert outcome.accepted is True, (variant.name, outcome.detail)
            assert outcome.code is None
            assert outcome.detail == "every check passed"
            assert [name for name, _ in outcome.checks] == list(CRITIC_CHECKS)
            assert all(passed for _, passed in outcome.checks), variant.name
    assert reviewed == len(FAMILY_NAMES) * 3, "every family declares its three variants"


def test_every_proposal_the_scripted_proposer_emits_passes_all_four_checks() -> None:
    """The self-consistency property over every request shape the campaign path issues."""
    for label, request in REQUESTS:
        for variants_per_family in (1, 3):
            proposals = ScriptedProposer(variants_per_family=variants_per_family).propose(request)
            assert {proposal.family for proposal in proposals} == set(FAMILY_NAMES), label
            for proposal in proposals:
                outcome = ScriptedCritic().review(proposal)
                assert outcome.accepted is True, (label, proposal.attempt_id, outcome.detail)
                assert outcome.failed_checks == (), (label, proposal.attempt_id)
                assert all(passed for _, passed in outcome.checks)


def test_the_self_consistency_is_not_a_critic_that_accepts_everything() -> None:
    """The refusing twin: the same critic, the same shapes, one unavailable name spliced in."""
    accepting = ScriptedCritic()
    good = declared_variants("trend")[0]
    assert accepting.review(_proposal(good.source)).accepted is True
    spliced = good.source.replace("score: rank(", "score: rank(text_sentiment(")
    assert spliced != good.source
    refused = accepting.review(_proposal(spliced))
    assert refused.accepted is False
    assert refused.failed_checks == ("dependent_on_unavailable_inputs",)
    assert refused.code == "CRITIC_REJECTED"
    assert "the proposal names unavailable inputs" in refused.detail
    # a bare undeclared field name is refused too (a declared symbol must be a declared input)
    bare = accepting.review(_proposal("score: rank(news_sentiment_score, days=3d)"))
    assert bare.accepted is False
    assert bare.failed_checks == ("dependent_on_unavailable_inputs",)
    assert "['news_sentiment_score']" in bare.detail


def test_no_scripted_variant_declares_a_parameter() -> None:
    """The neutrality premise of the declared-parameter ruling: 0C declares none.

    Every scripted source is therefore judged by exactly the rule it was judged by before (a
    declared symbol never occurs), and the acceptance path the ruling adds is exercised only by the
    declared cases above. The LLM fake echoes these very variants (``providers._proposals``), so the
    premise carries to the Phase-1 mirror; the conformance suite pins the agreement with a declared
    parameter in play.
    """
    for family in FAMILY_NAMES:
        for variant in declared_variants(family):
            assert variant.declared_parameters == (), variant.name
    for _, request in REQUESTS:
        for proposal in ScriptedProposer().propose(request):
            assert proposal.variant.declared_parameters == ()


# --------------------------------------------------- declared parameters (the controller ruling)
#: [G p.27]'s own illustrative block: the mask compares against ``cap``, the guide's tunable
#: economic parameter ("The funding cap has to be declared before evaluation").
_CAP_BLOCK = (
    "strategy: trend_v1\n"
    "score: rank(momentum(close, days=1d))\n"
    "mask: eligible AND past_funding_sum(days=7d) < cap\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)

#: The declaration that makes ``cap`` a declared parameter (R20; exact value, declared not fitted).
_CAP_DECLARED: tuple[tuple[str, Fraction], ...] = (("cap", Fraction(1, 100)),)


def test_a_declared_parameter_symbol_is_a_declaration_and_is_accepted() -> None:
    """[G p.27]'s ``cap``: the DSL classifies it as a symbol (R20); the variant's declaration
    makes the check accept it, exactly as a block key is accepted."""
    undeclared = _proposal(_CAP_BLOCK)
    passed, detail = depends_on_unavailable_inputs(undeclared)
    assert (passed, detail) == (False, "the proposal names unavailable inputs: ['cap']")
    declared = _proposal(_CAP_BLOCK, declared_parameters=_CAP_DECLARED)
    assert depends_on_unavailable_inputs(declared)[0] is True
    outcome = ScriptedCritic().review(declared)
    assert outcome.accepted is True
    assert outcome.detail == "every check passed"
    # a declaration of a *different* name does not excuse the symbol
    other = _proposal(_CAP_BLOCK, declared_parameters=(("floor", Fraction(1, 10)),))
    assert depends_on_unavailable_inputs(other) == (
        False,
        "the proposal names unavailable inputs: ['cap']",
    )
    # and the symbol is only a symbol where the DSL says so: a call is not a parameter reference
    called = _proposal("score: rank(cap(close, days=3d))", declared_parameters=_CAP_DECLARED)
    assert depends_on_unavailable_inputs(called)[0] is False
    assert "not a frozen operator" in depends_on_unavailable_inputs(called)[1]


def test_an_undeclared_symbol_is_refused_however_it_is_spelled() -> None:
    """The refusing twin of the ruling: without the declaration the name is an unavailable input."""
    for source in (
        "score: rank(news_sentiment_score, days=3d)",
        "mask: eligible AND news_flow > 0",
        "score: rank(close * cap, days=3d)",
    ):
        passed, detail = depends_on_unavailable_inputs(_proposal(source))
        assert passed is False, source
        assert detail.startswith("the proposal names unavailable inputs: ['"), source
    # the same source with the declaration is accepted, so the difference is the declaration alone
    accepted = _proposal("score: rank(close * cap, days=3d)", declared_parameters=_CAP_DECLARED)
    assert depends_on_unavailable_inputs(accepted)[0] is True


# --------------------------------------------------------- the traps this check must keep refusing
#: Sources that name an input the pipeline does not have, or leave the frozen grammar. Each must be
#: refused by ``depends_on_unavailable_inputs`` with its comparable message, and by no other check.
TRAP_SOURCES: tuple[tuple[str, str], ...] = (
    ("a bare undeclared field", "score: rank(news_sentiment_score, days=3d)"),
    ("a text/news operator", "score: rank(text_sentiment(close, days=3d))"),
    ("an on-chain operator", "score: rank(onchain_flow(close, days=3d))"),
    ("a filesystem surface", "score: read_csv('/etc/passwd')"),
    ("a network surface", "score: http_get('https://example.com/p')"),
    ("host-language execution", "score: eval('1')"),
    ("a forward join", "mask: join(a, on=b, direction=forward) > 0"),
    ("an unknown block key", "sentiment: news\nscore: rank(close)"),
    ("a negative shift (C5 T3a)", "score: lag(ret_1d, -1)"),
    ("a centred window (C5 T3b)", "score: trailing_mean(close, days=3, center=true)"),
    ("a window without an explicit unit", "score: momentum(close, 3)"),
    ("a source that is not a unit at all", "close close close"),
)


def test_the_structural_traps_are_still_refused_by_the_same_check() -> None:
    """Every trap fails this check (and only this check) with the comparable message."""
    for label, source in TRAP_SOURCES:
        outcome = ScriptedCritic().review(_proposal(source))
        assert outcome.accepted is False, label
        assert outcome.failed_checks == ("dependent_on_unavailable_inputs",), label
        assert "the proposal names unavailable inputs" in outcome.detail, (label, outcome.detail)
        passed, _ = depends_on_unavailable_inputs(_proposal(source))
        assert passed is False, label


def test_an_unparsable_source_fails_closed_with_its_refusal_recorded() -> None:
    """The fail-closed branch names the refusal code, the stage and the grammar's own detail."""
    passed, detail = depends_on_unavailable_inputs(_proposal("score: lag(ret_1d, -1)"))
    assert passed is False
    assert "the proposal names unavailable inputs" in detail
    assert "NEGATIVE_SHIFT" in detail
    assert "parse" in detail
    assert "reads the value at t+1" in detail


# ------------------------------------------------------------ the other three checks (unchanged)
def test_the_other_three_checks_keep_their_own_verdicts() -> None:
    """Mechanism, representation and falsifiability are untouched by the reference fix."""
    critic = ScriptedCritic()
    # mechanism: a card with no prediction; a variant whose name does not belong to its family
    no_prediction = critic.review(
        _proposal("score: rank(close)", card=_card("trend", what_is_predicted=None))
    )
    assert no_prediction.failed_checks == ("mechanism_coherence",)
    foreign = critic.review(_proposal("score: rank(close)", family="trend", name="reversal_w7"))
    assert foreign.failed_checks == ("mechanism_coherence",)
    # already represented: the family is in the selection history
    represented = ScriptedCritic(represented_families=frozenset({"trend"})).review(
        _proposal("score: rank(close)")
    )
    assert represented.failed_checks == ("already_represented",)
    # already represented: the declared variant was accepted earlier in this campaign
    accepted = ScriptedCritic(accepted_variants=frozenset({"trend_w1"})).review(
        _proposal("score: rank(close)")
    )
    assert accepted.failed_checks == ("already_represented",)
    # falsifiability: a card with no refutation condition
    no_refutation = critic.review(
        _proposal("score: rank(close)", card=_card("trend", what_would_refute_it=None))
    )
    assert no_refutation.failed_checks == ("falsifiability",)


def test_the_accept_path_records_one_row_per_check_and_accept_propagates() -> None:
    """A passing review plus ``accept``: the variant **and its family** join the campaign state."""
    critic = ScriptedCritic()
    proposal = Proposal(
        attempt_id="C-9",
        family="trend",
        variant=declared_variants("trend")[0],
        card=hypothesis_card("trend"),
    )
    outcome = critic.review(proposal)
    assert outcome.accepted is True
    assert outcome.proposal_id == "C-9"
    updated = critic.accept(proposal)
    assert updated.accepted_variants == {proposal.variant.name}
    assert updated.represented_families == {"trend"}
    assert updated.review(proposal).failed_checks == ("already_represented",)
    assert critic.accepted_variants == frozenset(), "the original critic is untouched"
    assert critic.represented_families == frozenset()
    assert critic.review(proposal).accepted is True
