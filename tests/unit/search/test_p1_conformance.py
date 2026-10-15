"""Cross-implementation conformance: the scripted 0C roles and the Phase-1 LLM roles agree.

PD53 (``docs/plan_phase1.md``): "The 0C scripted proposer and Phase 1's LLM proposer sit behind the
same request/response contract; swapping in the LLM changes no downstream code path." This
suite runs **both** implementations over the **same** requests and asserts the invariants the
campaign path depends on - the attempt-id scheme, the frozen ceilings, the seven-field card, the
declared windows on the frozen grid, a compilable DSL source, determinism - plus the critic
agreement property: with the same declared selection history, the scripted critic and the LLM
critic (through the in-process fake) return the same verdicts, because the fake mirrors the
scripted checks rather than inventing a reviewer.

**That agreement is a drift guard, not independent verification.** The fake below *calls the
scripted critic's own check functions*, so the two implementations agree by construction: the
test fails if the frozen check list, their order or the verdict envelope drifts apart, and it
proves nothing about whether the checks themselves are the right checks. A reviewer that could
disagree is the one the non-override suite builds explicitly (``FixedVerdictProvider``).

The declarations themselves are cross-checked too: :data:`CARD_FIELDS`, :data:`START_LIST_FAMILIES`
and :data:`CRITIC_CHECKS_DECLARED` must equal the spec leaves and the scripted modules' own
lists, so a drift between the 0C reference and the Phase-1 copy fails here instead of at a
campaign.
"""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction

import pytest
from proposer_support import (
    SEED,
    bare_variant_proposal,
    block_variant_proposal,
    declared_parameter_proposal,
    discovery_summary,
    frozen_fixture_spec,
    limits_for,
    limits_from_spec,
    proposal_limits,
    propose_for_campaign,
    proposer_request,
)

from aiquant.campaigns.critic import CRITIC_CHECKS, ScriptedCritic
from aiquant.campaigns.interfaces import Critic, Proposal, Proposer
from aiquant.campaigns.proposer import FAMILY_NAMES, ScriptedProposer
from aiquant.search.dsl import compile_source
from aiquant.search.proposer import (
    CARD_FIELDS,
    CRITIC_CHECKS_DECLARED,
    MAX_CRITIC_ATTEMPTS,
    START_LIST_FAMILIES,
    FakeProvider,
    LlmCritic,
    LlmProposer,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal

#: The requests every implementation is run over (the same requests for both, by construction).
REQUESTS = (
    proposer_request(seed=SEED),
    proposer_request(seed=7, campaign_id="P1-TEST-0002"),
    proposer_request(
        seed=200000, campaign_id="P1-TEST-0003", limits=proposal_limits(max_hypotheses=6)
    ),
    proposer_request(
        seed=11,
        campaign_id="P1-TEST-0004",
        limits=proposal_limits(max_variants_per_hypothesis=1),
    ),
)


def implementations() -> dict[str, Proposer]:
    """The two implementations of the frozen proposer protocol, over the same declared inputs."""
    limits = limits_from_spec()
    return {
        "scripted": ScriptedProposer(),
        "llm_fake": LlmProposer(FakeProvider(), limits, seed=SEED, summary=discovery_summary()),
    }


@pytest.mark.parametrize("name", ["scripted", "llm_fake"])
def test_both_implementations_satisfy_the_frozen_proposer_protocol(name: str) -> None:
    """The structural half of conformance: same protocol, same nullable-with-reason seed pair."""
    proposer = implementations()[name]
    assert isinstance(proposer, Proposer)
    assert proposer.policy_version
    assert (proposer.proposer_seed is None) != (proposer.proposer_seed_reason is None), (
        "a proposer records either a seed or the reason it has none"
    )


@pytest.mark.parametrize("name", ["scripted", "llm_fake"])
def test_both_implementations_share_the_declared_proposal_invariants(name: str) -> None:
    """The behavioural half: the invariants the campaign path relies on hold for both."""
    proposer = implementations()[name]
    dsl_limits = limits_for(frozen_fixture_spec())
    grid = set(dsl_limits.window_grid_days)
    for request in REQUESTS:
        proposals = propose_for_campaign(proposer, request)
        assert proposals, "an implementation never returns an empty proposal set"
        ids = [proposal.attempt_id for proposal in proposals]
        assert len(set(ids)) == len(ids), "attempt ids are unique"
        assert ids == [f"{request.campaign_id}-A{index:04d}" for index in range(1, len(ids) + 1)]
        families: dict[str, int] = {}
        for proposal in proposals:
            assert proposal.variant.family == proposal.family
            families[proposal.family] = families.get(proposal.family, 0) + 1
            assert [field for field, _ in proposal.card.fields] == list(CARD_FIELDS)
            assert proposal.variant.declared_windows_days
            assert set(proposal.variant.declared_windows_days) <= grid
            compiled = compile_source(proposal.variant.source, limits=dsl_limits)
            assert compiled.canonical_hash
        assert len(families) <= request.max_hypotheses
        assert all(count <= request.max_variants_per_hypothesis for count in families.values()), (
            f"{name} exceeded the declared variants per hypothesis"
        )
        # determinism: the same request returns the same proposals
        assert propose_for_campaign(proposer, request) == proposals


@pytest.mark.parametrize("name", ["scripted", "llm_fake"])
def test_both_implementations_carry_the_phase_one_card(name: str) -> None:
    """The card's seven fields are present in the frozen order for both implementations.

    The 0C scripted proposer leaves the model-produced fields null with reason ``no_llm_in_0c``;
    the LLM proposer fills them. What conformance fixes is the *shape*: seven fields, in order,
    null only with a reason.
    """
    proposer = implementations()[name]
    for proposal in propose_for_campaign(proposer, REQUESTS[0]):
        for field in CARD_FIELDS:
            value = proposal.card.value(field)
            reason = proposal.card.reason(field)
            assert (value is None) != (reason is None), f"{name}: {field} is neither nor both"
            if value is not None:
                assert value.strip()


def test_the_declared_lists_match_the_spec_and_the_scripted_modules() -> None:
    """The Phase-1 copies of the frozen lists cannot drift from the 0C reference silently."""
    spec = frozen_fixture_spec()
    assert list(CARD_FIELDS) == [
        str(field) for field in spec.value("proposer.hypothesis_card_fields")
    ]
    assert list(CRITIC_CHECKS_DECLARED) == [
        str(check) for check in spec.value("proposer.critic_checks")
    ]
    assert CRITIC_CHECKS_DECLARED == CRITIC_CHECKS
    assert START_LIST_FAMILIES == FAMILY_NAMES
    assert limits_from_spec().card_fields == CARD_FIELDS


def test_the_fake_fills_every_card_field_the_scripted_proposer_leaves_null() -> None:
    """The Phase-1 delta the plan's P1 gate names: "the card fields non-null"."""
    limits = limits_from_spec()
    llm = LlmProposer(FakeProvider(), limits, seed=SEED, summary=discovery_summary())
    scripted = ScriptedProposer()
    request = REQUESTS[0]
    llm_cards = {proposal.family: proposal.card for proposal in propose_for_campaign(llm, request)}
    scripted_cards = {
        proposal.family: proposal.card for proposal in propose_for_campaign(scripted, request)
    }
    assert set(llm_cards) == set(scripted_cards)
    for family, card in llm_cards.items():
        for field in CARD_FIELDS:
            assert card.value(field) is not None, f"{family}.{field} is not filled by the model"
        for field in CARD_FIELDS:
            if scripted_cards[family].value(field) is None:
                assert card.value(field) is not None


# ---------------------------------------------------------------------------------- the critic
def critic_pair(
    *,
    represented: frozenset[str] = frozenset(),
    accepted: frozenset[str] = frozenset(),
) -> tuple[ScriptedCritic, LlmCritic]:
    """The two critics over one declared selection history."""
    return (
        ScriptedCritic(represented_families=represented, accepted_variants=accepted),
        LlmCritic(FakeProvider(), represented_families=represented, accepted_variants=accepted),
    )


@pytest.mark.parametrize(
    "proposal",
    [
        bare_variant_proposal(),
        block_variant_proposal(),
        block_variant_proposal(attempt_id="P1-TEST-0001-A0002", family="cross_sectional_momentum"),
        # a declared tunable parameter (R20; [G p.27]'s cap): the mirror must read the variant's
        # declaration exactly as the scripted check does (the controller's ruling of 2026-10-12)
        declared_parameter_proposal(),
    ],
)
@pytest.mark.parametrize(
    "history",
    [
        (frozenset(), frozenset()),
        (frozenset({"trend"}), frozenset()),
        (frozenset(), frozenset({"trend_w1"})),
        (frozenset(), frozenset({"trend_cap"})),
    ],
)
def test_the_two_critics_agree_over_the_same_proposals(
    proposal: Proposal, history: tuple[frozenset[str], frozenset[str]]
) -> None:
    """Same interface, same history, same verdict: the LLM critic mirrors the scripted one."""
    scripted, llm = critic_pair(represented=history[0], accepted=history[1])
    assert isinstance(scripted, Critic)
    assert isinstance(llm, Critic)
    left = scripted.review(proposal)
    right = llm.review(proposal)
    assert right.checks == left.checks
    assert right.accepted == left.accepted
    assert right.code == left.code
    assert right.detail == left.detail
    assert right.proposal_id == proposal.attempt_id
    assert [name for name, _ in right.checks] == list(CRITIC_CHECKS_DECLARED)
    assert scripted.version != llm.version


def test_the_declared_parameter_review_is_accepted_by_both_critics() -> None:
    """The declared-symbol case, stated positively: both critics accept the declared ``cap``.

    The fake reads the request block's ``declared_parameters`` (the prompt carries them), so the
    mirror accepts what the scripted critic accepts - and would refuse the same source with the
    declaration removed, which is what makes this assertion non-vacuous.
    """
    scripted, llm = critic_pair()
    declared = declared_parameter_proposal()
    assert declared.variant.declared_parameters == (("cap", Fraction(1, 100)),)
    assert scripted.review(declared).accepted is True
    assert llm.review(declared).accepted is True
    undeclared = replace(
        declared,
        variant=replace(declared.variant, declared_parameters=()),
    )
    assert scripted.review(undeclared).failed_checks == ("dependent_on_unavailable_inputs",)
    assert llm.review(undeclared).failed_checks == ("dependent_on_unavailable_inputs",)


def test_the_critique_covers_both_verdicts() -> None:
    """Non-vacuity: the fake reviewer accepts an available proposal, refuses one already used."""
    _, accepting = critic_pair()
    bare = accepting.review(bare_variant_proposal())
    assert bare.accepted is True
    assert bare.code is None
    assert bare.detail == "every check passed"
    _, rejecting = critic_pair(represented=frozenset({"trend"}))
    blocked = rejecting.review(bare_variant_proposal())
    assert blocked.accepted is False
    assert blocked.code == "CRITIC_REJECTED"
    assert blocked.failed_checks == ("already_represented",)


def test_the_llm_critic_refuses_a_partial_verdict() -> None:
    """A response that omits a frozen check is a typed refusal, never a partial review.

    The reviewer's bounded re-ask policy answers the partial verdict for every attempt: each is a
    billed call and is recorded; after the cap the refusal stands and no verdict is recorded.
    """
    from proposer_support import StubProvider

    proposal = bare_variant_proposal()
    full_checks: dict[str, object] = {
        name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED
    }
    body = json.dumps({"checks": full_checks}, sort_keys=True)
    full = LlmCritic(StubProvider([body]))
    assert full.review(proposal).accepted is True
    partial_checks = {
        name: entry for name, entry in full_checks.items() if name != "falsifiability"
    }
    partial_body = json.dumps({"checks": partial_checks}, sort_keys=True)
    partial = LlmCritic(StubProvider([partial_body] * MAX_CRITIC_ATTEMPTS))
    with pytest.raises(ProposerError) as excinfo:
        partial.review(proposal)
    assert excinfo.value.code is ProposerRefusal.CRITIC_CHECK_MISSING
    assert len(partial.ledger.calls) == MAX_CRITIC_ATTEMPTS, (
        "every attempt is a recorded billed call"
    )
    assert all(call.refusal_code == "CRITIC_CHECK_MISSING" for call in partial.ledger.calls)
    assert partial.ledger.verdicts == [], "a refused review records no verdict"


def test_a_proposal_type_is_accepted_by_both_reviewers_and_nothing_else() -> None:
    """The critic reads a Proposal and returns a CritiqueOutcome: no other coupling exists."""
    from aiquant.campaigns.interfaces import CritiqueOutcome

    _, llm = critic_pair()
    outcome = llm.review(bare_variant_proposal())
    assert isinstance(outcome, CritiqueOutcome)
    assert [row["proposal_id"] for row in llm.evidence] == [outcome.proposal_id]
    assert llm.evidence[0]["overrides_promotion"] is False
