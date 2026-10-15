"""The shared campaign types and the two swappable-role protocols ([G p.28]).

Design: ``specs/c6_design.md`` section 3 and section 5.

This module holds **types only**: the proposal a proposer emits (with its [G p.28] hypothesis card
and its declared windows/parameters), the request/feedback a proposer receives, and the ``Proposer``
and ``Critic`` protocols. The scripted 0C implementations live in
:mod:`aiquant.campaigns.proposer` and :mod:`aiquant.campaigns.critic`; Phase 1's LLM roles
implement the same protocols without a change to the pipeline, which is the plan's one-code-path
contract ([G p.28]: "the LLM proposer is Phase 1; 0C uses a scripted proposer behind the same
interface").

Missing values are ``None`` with a reason, never ``""`` and never a zero: the hypothesis card's
Phase-1 LLM fields are nullable-with-reason in 0C (plan ambiguity 9), and a proposal that carries no
card field records why.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Protocol, runtime_checkable

__all__ = [
    "CARD_NULL_REASON_NO_LLM",
    "Critic",
    "CriticEvidence",
    "CritiqueOutcome",
    "FeedbackPayload",
    "HypothesisCard",
    "Proposal",
    "Proposer",
    "ProposerProvenance",
    "ProposerRequest",
    "Variant",
]

#: The reason a card field has no value in 0C (there is no model call to produce one).
CARD_NULL_REASON_NO_LLM: str = "no_llm_in_0c"


@dataclass(frozen=True, slots=True)
class Variant:
    """One declared variant of a hypothesis: the [G p.28] "at most five declared variants".

    ``source`` is the DSL text the C2 compiler consumes; ``declared_windows_days`` and
    ``declared_parameters`` are the values PD52's neighborhood perturbs by one grid step each, and
    they are **declared before evaluation** ([G p.29]).
    """

    family: str
    name: str
    source: str
    declared_windows_days: tuple[int, ...] = ()
    declared_parameters: tuple[tuple[str, Fraction], ...] = ()


@dataclass(frozen=True, slots=True)
class HypothesisCard:
    """The [G p.28] hypothesis card: field -> value, or ``None`` with a reason.

    The field names are the frozen ``proposer.hypothesis_card_fields`` list of
    ``specs/search_spec.yaml``; the scripted proposer fills what a script can know (what is
    predicted, the horizon, the population, what would refute it) and leaves the model-produced
    fields null with :data:`CARD_NULL_REASON_NO_LLM`.
    """

    fields: tuple[tuple[str, str | None], ...]
    null_reasons: tuple[tuple[str, str], ...] = ()

    def value(self, name: str) -> str | None:
        """The declared value of one card field.

        Raises:
            KeyError: the field is not part of this card.
        """
        for field, value in self.fields:
            if field == name:
                return value
        raise KeyError(name)

    def reason(self, name: str) -> str | None:
        """The reason one field carries no value, or ``None`` when it carries one."""
        for field, reason in self.null_reasons:
            if field == name:
                return reason
        return None

    def as_mapping(self) -> dict[str, object]:
        """The card as the mapping a record stores (values and null reasons side by side)."""
        return {
            field: {
                "value": value,
                "null_reason": None if value is not None else self.reason(field),
            }
            for field, value in self.fields
        }


@dataclass(frozen=True, slots=True)
class Proposal:
    """One proposal: its attempt id, its family, its declared variant and its card."""

    attempt_id: str
    family: str
    variant: Variant
    card: HypothesisCard


@dataclass(frozen=True, slots=True)
class FeedbackPayload:
    """The feedback the proposer is given ([G p.28], PD40: fixed and recorded per campaign).

    ``content`` names the discovery-only summaries exposed; ``validation_feedback_to_proposer`` is
    the frozen ``[G p.35]`` value (``forbidden``), recorded so the payload is auditable.
    """

    frequency: str
    content: tuple[str, ...]
    validation_feedback_to_proposer: str


@dataclass(frozen=True, slots=True)
class ProposerRequest:
    """What a proposer receives: the campaign identity, the budget and the recorded feedback.

    The request carries **no** validation or holdout field by construction (PD51's typed redaction:
    the proposer sees discovery-only summaries and the campaign's recorded feedback payload).
    """

    campaign_id: str
    world_id: str
    seed: int
    max_hypotheses: int
    max_variants_per_hypothesis: int
    feedback: FeedbackPayload | None = None


@dataclass(frozen=True, slots=True)
class CritiqueOutcome:
    """The critic's verdict on one proposal: one row per [G p.28] check, and the decision."""

    proposal_id: str
    checks: tuple[tuple[str, bool], ...]
    accepted: bool
    code: str | None
    detail: str

    @property
    def failed_checks(self) -> tuple[str, ...]:
        """The checks the proposal failed, in the declared order."""
        return tuple(name for name, passed in self.checks if not passed)


@runtime_checkable
class Proposer(Protocol):
    """The proposer role ([G p.28]): scripted in 0C, an LLM in Phase 1 - the only swappable part.

    The three attributes are read-only: a caller reads the policy version and the seed it records,
    and never sets them (a mutable protocol member would force every implementation to expose a
    writable attribute).
    """

    @property
    def policy_version(self) -> str:
        """The proposer's policy version, recorded in every campaign record ([G p.25])."""
        ...

    @property
    def proposer_seed(self) -> int | None:
        """The proposer's RNG seed, or ``None`` with :attr:`proposer_seed_reason`."""
        ...

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why the proposer records no seed (the scripted proposer runs no RNG)."""
        ...

    def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
        """The proposals for one campaign, deterministic given the request."""
        ...


@runtime_checkable
class ProposerProvenance(Protocol):
    """The optional [G p.25] provenance a proposer exposes beside its proposals.

    The scripted 0C proposer records nothing (``prompt_hash`` is null with reason
    ``no_llm_in_0c``); a Phase-1 proposer that records its calls (PD53: "model choice and prompts
    are recorded per campaign") exposes the canonical prompt hash here, so
    :func:`aiquant.campaigns.runner.run_campaign` fills the record's field **without importing any
    proposer** - the runner's import rule (``tests/unit/campaigns/test_c6_runner.py``) stays intact,
    and the campaign pipeline is unchanged by the role swap.

    Both members are read-only and nullable-with-reason: a hash is present exactly when its reason
    is absent (missing is never an empty hash).

    **The provenance is scoped to one campaign.** A Phase-1 proposer is reused across a phase (one
    object, hundreds of campaigns), so the runner opens the scope with :meth:`start_campaign` before
    asking for proposals and then reads the hash and the cost of *that* campaign: a recording that
    accumulated across campaigns would make every record's ``prompt_hash`` fail to regenerate from
    its own inputs ([G p.25]).
    """

    def start_campaign(self, campaign_id: str) -> None:
        """Open the recording scope for one campaign (replacing any previous scope)."""
        ...

    @property
    def prompt_hash(self) -> str | None:
        """The campaign's canonical prompt hash, or ``None`` with :attr:`prompt_hash_reason`."""
        ...

    @property
    def prompt_hash_reason(self) -> str | None:
        """Why no prompt hash is recorded, or ``None`` when one is."""
        ...


@runtime_checkable
class CriticEvidence(Protocol):
    """The critic's own evidence for one campaign: the version travels with the verdicts.

    The campaign record's ``critic_version`` must name the critic that **actually** reviewed the
    campaign. A version string alone cannot prove that (a caller can declare any string), so the
    runner accepts this object instead and derives the field from it: the version, the campaign it
    reviewed and the number of verdicts behind it are one artefact
    (``aiquant.search.proposer.critic.CampaignCritique`` is the Phase-1 implementation).
    """

    @property
    def campaign_id(self) -> str:
        """The campaign these verdicts reviewed."""
        ...

    @property
    def version(self) -> str:
        """The critic version that produced them."""
        ...

    @property
    def verdict_count(self) -> int:
        """How many proposals the critique covers (evidence of nothing is not evidence)."""
        ...


@runtime_checkable
class Critic(Protocol):
    """The critic role ([G p.28]): scripted checks in 0C, an LLM critic in Phase 1.

    The role is the campaign's **propose-stage filter** (reading C6-R15): the runner reviews every
    proposal before the pipeline sees anything and passes only the accepted ones on. The critic
    never enters the frozen decision function: a refusal drops a proposal before evaluation, an
    acceptance promotes nothing (PD54).
    """

    @property
    def version(self) -> str:
        """The critic's version, recorded in the campaign record."""
        ...

    def review(self, proposal: Proposal) -> CritiqueOutcome:
        """Review one proposal: mechanism coherence, already represented, unavailable inputs,
        falsifiability."""
        ...

    def accept(self, proposal: Proposal) -> Critic:
        """A copy of this critic with the proposal accepted: variant and family remembered.

        The runner's propose-stage filter advances the critic through this method after each
        accepted proposal, so a later round sees the variant as already accepted and the family as
        already represented ([G p.28]'s selection history: "reopening a family is a new campaign
        carrying its selection history"). A refused proposal is never passed here, so a refusal
        leaves the campaign state untouched.
        """
        ...
