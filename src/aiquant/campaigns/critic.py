"""The scripted [G p.28] critic, behind the interface Phase 1's LLM critic will use.

[G p.28]: "The critic checks whether the mechanism is coherent, already represented or dependent on
unavailable information"; a proposal must also "write a falsifiable hypothesis". PD40's
``proposer.critic_checks`` freezes the four check names
(:data:`aiquant.campaigns.critic.CRITIC_CHECKS`), and C0 requires the scripted 0C critic to sit
behind the same interface as Phase 1's.

Every check is **deterministic and inspectable**: it reads the proposal's declared text, its family
and its hypothesis card - never a performance number. The critic runs before any evaluation, so no
selection information can flow back to the proposer ([G p.21]'s information rule).

"Already represented" is measured against the campaign's **selection history**: a family already
represented there is refused, which is how the protocol's stopping rule ("reopening a family is a
new campaign carrying its selection history", [G p.28]) becomes mechanical.

**The unavailable-input check reads references, never raw text.** What a source *names* is
extracted by the frozen C2 parser
(:func:`aiquant.search.dsl.unit_inputs`, the parse stage only: no typing, no limits, no
evaluation), which classifies every name against the declared field table. The seven [G p.27] block
keys and their declared values (the strategy name, ``portfolio``, ``gross_limit``, ``decision``,
``execution``) are declarations and are never references, and an operator name is the grammar's own
vocabulary; so a strategy block that declares itself is checked on exactly the inputs its
``score``/``mask`` expressions read. A **declared parameter symbol** (R20, e.g. [G p.27]'s ``cap``)
is a declaration too: the check accepts it exactly when the proposal's variant carries it in
``declared_parameters``, and refuses an undeclared name however it is spelled. A source the grammar
cannot parse fails **closed**: the check cannot read its references, so it never certifies one (a
source the critic cannot parse is one the compiler would refuse in any case).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Final

from aiquant.campaigns.interfaces import CritiqueOutcome, Proposal, Variant
from aiquant.search.dsl import DslRefusalError, unit_inputs

__all__ = [
    "AVAILABLE_TOKENS",
    "CRITIC_CHECKS",
    "CRITIC_VERSION",
    "ScriptedCritic",
    "already_represented",
    "depends_on_unavailable_inputs",
    "falsifiable",
    "mechanism_coherent",
    "variant_of",
]

#: The frozen check names (``specs/search_spec.yaml`` ``proposer.critic_checks``; [G p.28]).
CRITIC_CHECKS: Final[tuple[str, ...]] = (
    "mechanism_coherence",
    "already_represented",
    "dependent_on_unavailable_inputs",
    "falsifiability",
)

#: The scripted critic's version, recorded in the campaign record.
CRITIC_VERSION: Final = "scripted-critic-pd40-v1"

#: The fields and operators the 0C pipeline can read (the M2 tables through the frozen DSL). A
#: proposal's source references anything else -> it depends on an input the pipeline does not have
#: [G p.28]. The block keys and their declared values are not in this set because they are never
#: *references*: the frozen parser separates them out as declarations (see the module docstring).
AVAILABLE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "close",
        "ret_1d",
        "volatility",
        "quote_volume",
        "dollar_volume",
        "funding_rate",
        "past_funding_sum",
        "eligible",
        "lag",
        "trailing_mean",
        "trailing_sd",
        "delta",
        "momentum",
        "rank",
        "zscore",
        "sign",
        "clip",
    }
)


def mechanism_coherent(proposal: Proposal) -> tuple[bool, str]:
    """The mechanism check: the card states what is predicted, for a declared family."""
    predicted = proposal.card.value("what_is_predicted")
    if predicted is None or not predicted.strip():
        return (False, "the hypothesis card states no prediction")
    if proposal.family not in proposal.variant.name:
        return (
            False,
            f"the variant {proposal.variant.name!r} does not belong to the family "
            f"{proposal.family!r}",
        )
    return (True, "a prediction is stated for a declared family")


def depends_on_unavailable_inputs(proposal: Proposal) -> tuple[bool, str]:
    """The unavailable-input check: every input the source references is one the pipeline has.

    The references come from the frozen C2 **parse stage** (``unit_inputs``), so the check reads
    what the source *references* and never a token of its raw text; it never evaluates the
    expression. A name the DSL classifies as a **declared parameter symbol** (R20: a name outside
    the declared field table) is a *declaration*, not a data read - exactly like a block key - so
    it is accepted when the proposal's variant declares it
    (``Variant.declared_parameters``; [G p.27]: "Use at most two tunable economic parameters in the
    pilot ... The funding cap has to be declared before evaluation") and refused when it does not.
    An undeclared name is an unavailable input however it is spelled. A source the grammar refuses
    fails closed (see the module docstring).
    """
    try:
        references = unit_inputs(proposal.variant.source)
    except DslRefusalError as exc:
        refusal = exc.refusal
        return (
            False,
            "the proposal names unavailable inputs: its source does not parse under the frozen DSL "
            f"({refusal.code} at the {refusal.refused_at} stage: {refusal.detail})",
        )
    symbols = frozenset(references.symbols)
    declared = {name for name, _ in proposal.variant.declared_parameters}
    unknown = sorted(
        name
        for name in references.names
        if name not in AVAILABLE_TOKENS and not (name in symbols and name in declared)
    )
    if unknown:
        return (False, f"the proposal names unavailable inputs: {unknown}")
    return (True, "every named field and operator is declared")


def already_represented(proposal: Proposal, *, history: frozenset[str]) -> tuple[bool, str]:
    """The duplication check: the family is in the campaign's declared selection history."""
    if proposal.family in history:
        return (
            False,
            f"the family {proposal.family!r} is already represented in the selection history",
        )
    return (True, "the family is not in the selection history")


def falsifiable(proposal: Proposal) -> tuple[bool, str]:
    """The falsifiability check ([G p.28]): the card states what would refute it."""
    refutation = proposal.card.value("what_would_refute_it")
    if refutation is None or not refutation.strip():
        return (False, "the card states no falsification condition")
    return (True, "a falsification condition is stated")


@dataclass(frozen=True, slots=True)
class ScriptedCritic:
    """The scripted critic: the four [G p.28] checks, with the campaign's selection history."""

    version: str = CRITIC_VERSION
    #: The families already represented in the selection history ([G p.28]).
    represented_families: frozenset[str] = field(default_factory=frozenset)
    #: The variant names already accepted, so a repeated variant is refused, never double-counted.
    accepted_variants: frozenset[str] = field(default_factory=frozenset)

    def review(self, proposal: Proposal) -> CritiqueOutcome:
        """Review one proposal; returns one row per check plus the decision."""
        mechanism = mechanism_coherent(proposal)
        duplicate = already_represented(proposal, history=self.represented_families)
        unavailable = depends_on_unavailable_inputs(proposal)
        refusal = falsifiable(proposal)
        if proposal.variant.name in self.accepted_variants:
            duplicate = (False, "the declared variant was already accepted in this campaign")
        checks = (
            ("mechanism_coherence", mechanism[0]),
            ("already_represented", duplicate[0]),
            ("dependent_on_unavailable_inputs", unavailable[0]),
            ("falsifiability", refusal[0]),
        )
        failures = [text for ok, text in (mechanism, duplicate, unavailable, refusal) if not ok]
        accepted = all(passed for _, passed in checks)
        return CritiqueOutcome(
            proposal_id=proposal.attempt_id,
            checks=checks,
            accepted=accepted,
            code=None if accepted else "CRITIC_REJECTED",
            detail="every check passed" if accepted else "; ".join(failures),
        )

    def accept(self, proposal: Proposal) -> ScriptedCritic:
        """A copy of this critic with the proposal accepted: its variant and its family remembered.

        The runner's propose-stage filter advances the critic with this after every accepted
        proposal (reading C6-R15), so a later round of the same campaign finds the variant in
        ``accepted_variants`` and the family in ``represented_families``; a refused proposal is
        never passed here, so a refusal leaves the campaign state untouched.
        """
        return replace(
            self,
            accepted_variants=self.accepted_variants | {proposal.variant.name},
            represented_families=self.represented_families | {proposal.family},
        )


def variant_of(proposal: Proposal) -> Variant:
    """The proposal's declared variant (a convenience for a caller that stores the two apart)."""
    return proposal.variant
