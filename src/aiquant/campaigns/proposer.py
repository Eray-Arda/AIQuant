"""The scripted PD40 proposer: the only swappable component of the campaign pipeline.

Authority: [G p.28] ("Use 20 hypothesis proposals, at most five declared variants each, plus a fixed
neighborhood study … The LLM proposer is a later phase; 0C needs a scripted proposer behind the same
interface"), PD40 and ``specs/search_spec.yaml``'s ``proposer`` block; the [G p.28] start list
("Start with trend, cross-sectional momentum, reversal with cost limits, and past-funding
interactions") supplies the four families.

The proposer is **deterministic and runs no RNG**: ``proposer_seed`` is ``None`` with the reason
``deterministic_scripted_proposer_no_rng`` (the record's field exists so Phase 1 fills it without a
schema change, and a hash of nothing is never the empty hash). ``variant_index`` for a one-variant
request is ``seed mod len(variants)`` - a declared deterministic mapping used by the power phase
(reading C6-R9), never a stochastic draw.

Every proposal declares its windows and parameters **before** evaluation ([G p.29], PD52) and
carries the [G p.28] hypothesis card: the fields a script can know are filled, the model-produced
fields are ``None`` with reason :data:`aiquant.campaigns.interfaces.CARD_NULL_REASON_NO_LLM` (plan
ambiguity 9).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import (
    CARD_NULL_REASON_NO_LLM,
    HypothesisCard,
    Proposal,
    ProposerRequest,
    Variant,
)

__all__ = [
    "BLOCK_TEMPLATE",
    "FAMILY_NAMES",
    "NULL_PROPOSER_SEED_REASON",
    "PROPOSER_POLICY_VERSION",
    "ScriptedProposer",
    "declared_variants",
    "hypothesis_card",
]

#: The proposer's policy version, recorded in every campaign record ([G p.25]).
PROPOSER_POLICY_VERSION: Final = "scripted-pd40-v1"

#: Why the scripted proposer records no seed ([G p.25] "model randomness").
NULL_PROPOSER_SEED_REASON: Final = "deterministic_scripted_proposer_no_rng"

#: The [G p.28] start list: the four families the scripted proposer opens with.
FAMILY_NAMES: Final[tuple[str, ...]] = (
    "trend",
    "cross_sectional_momentum",
    "reversal_with_cost_limit",
    "past_funding_interaction",
)

#: The seven strategy-block keys in their canonical order ([G p.27]); the score line is inserted.
BLOCK_TEMPLATE: Final[tuple[str, ...]] = (
    "strategy: {strategy}",
    "{score_key}: {score}",
    "{mask_key}: {mask}",
    "portfolio: {portfolio}",
    "gross_limit: {gross_limit}",
    "decision: {decision}",
    "execution: {execution}",
)

#: The declared frozen block values the C2 compiler and the C3 evaluator require (C3's own
#: ``frozen_portfolio_specification``); a variant never varies them.
_BLOCK_VALUES: Final[dict[str, str]] = {
    "portfolio": "top_bottom_quintile",
    "gross_limit": "0.98",
    "decision": "daily_00_UTC",
    "execution": "next_hour_with_delay_costs",
}

#: The declared windows of each family's variants, in days (all on the PD43 grid).
_FAMILY_WINDOWS: Final[dict[str, tuple[int, ...]]] = {
    "trend": (1, 2, 3),
    "cross_sectional_momentum": (1, 2, 3),
    "reversal_with_cost_limit": (1, 2, 3),
    "past_funding_interaction": (1, 2, 3),
}

#: The score line of each family: ``momentum`` is the frozen alias of ``delta`` (CR1/R12).
_FAMILY_EXPRESSIONS: Final[dict[str, str]] = {
    "trend": "rank(momentum(close, days={window}d))",
    "cross_sectional_momentum": "rank(momentum(close, days={window}d) + momentum(close, days=1d))",
    "reversal_with_cost_limit": "rank(-1 * momentum(close, days={window}d))",
    "past_funding_interaction": "rank(past_funding_sum(days={window}d))",
}

#: What each family predicts and how it is refuted (the filled card fields; [G p.28]).
_FAMILY_CARD: Final[dict[str, tuple[str, str, str]]] = {
    "trend": (
        "the instruments whose price rose most over the declared window keep rising more than the "
        "rest over the next holding day",
        "1 trading day",
        "a rank-permutation null in which the selection has no forward-looking relation to the "
        "next day's return; if the recovered promotion rate at 1x MERNE is not above the cell's "
        "target, the family is refuted at that effect size",
    ),
    "cross_sectional_momentum": (
        "the cross-section of recent price change plus yesterday's return separates next-day "
        "returns into a top and a bottom group",
        "1 trading day",
        "a permuted cross-section with preserved eligibility, where the ranked selection carries "
        "no information: recovery collapses to the zero-plant cell",
    ),
    "reversal_with_cost_limit": (
        "yesterday's losers rebound relative to yesterday's winners, and the rebound exceeds the "
        "declared 1x cost drag",
        "1 trading day",
        "a cost screen at 1x that turns the recovered net mean non-positive: the family is refuted "
        "wherever the reversal does not clear its own costs",
    ),
    "past_funding_interaction": (
        "instruments with the largest past realized funding settlements underperform the rest on "
        "the next holding day",
        "1 trading day",
        "a funding null in which the settlement history carries no information about the next "
        "day's return (the W-FN design)",
    ),
}


def _source(strategy: str, score: str, mask: str) -> str:
    """Render a strategy block from the score line (the field order is the [G p.27] order)."""
    lines = (
        BLOCK_TEMPLATE[0].format(strategy=strategy),
        BLOCK_TEMPLATE[1].format(score_key="score", score=score),
        BLOCK_TEMPLATE[2].format(mask_key="mask", mask=mask),
        BLOCK_TEMPLATE[3].format(portfolio=_BLOCK_VALUES["portfolio"]),
        BLOCK_TEMPLATE[4].format(gross_limit=_BLOCK_VALUES["gross_limit"]),
        BLOCK_TEMPLATE[5].format(decision=_BLOCK_VALUES["decision"]),
        BLOCK_TEMPLATE[6].format(execution=_BLOCK_VALUES["execution"]),
    )
    return "\n".join(lines) + "\n"


def declared_variants(family: str) -> tuple[Variant, ...]:
    """The family's declared variants, in draw order (deterministic, never drawn at run time).

    Raises:
        KeyError: the family is not one of the [G p.28] start-list families.
    """
    windows = _FAMILY_WINDOWS[family]
    template = _FAMILY_EXPRESSIONS[family]
    variants: list[Variant] = []
    for window in windows:
        score = template.format(window=window)
        variants.append(
            Variant(
                family=family,
                name=f"{family}_w{window}",
                source=_source(f"{family}_v1", score, "eligible"),
                declared_windows_days=(window,),
                declared_parameters=(),
            )
        )
    return tuple(variants)


def hypothesis_card(family: str) -> HypothesisCard:
    """The family card: script-known fields filled, model fields null + reason."""
    predicted, horizon, refutation = _FAMILY_CARD[family]
    fields: tuple[tuple[str, str | None], ...] = (
        ("what_is_predicted", predicted),
        ("over_what_horizon", horizon),
        ("why_the_effect_might_exist", None),
        ("why_it_survives_costs", None),
        ("which_population", "the decision's eligible cross-section (routed through the PB2 gate)"),
        ("what_would_refute_it", refutation),
        ("which_known_factor_could_explain_it", None),
    )
    null_reasons = tuple(
        (field, CARD_NULL_REASON_NO_LLM) for field, value in fields if value is None
    )
    return HypothesisCard(fields=fields, null_reasons=null_reasons)


@dataclass(frozen=True, slots=True)
class ScriptedProposer:
    """The scripted [G p.28] proposer: deterministic, RNG-free, budget-shaped by the request."""

    families: tuple[str, ...] = FAMILY_NAMES
    policy_version: str = PROPOSER_POLICY_VERSION
    proposer_seed: int | None = None
    proposer_seed_reason: str | None = NULL_PROPOSER_SEED_REASON
    #: The number of declared variants a request returns per family (the power phase asks for one).
    variants_per_family: int = 3

    def __post_init__(self) -> None:
        if self.variants_per_family < 1:
            raise CampaignError(
                f"a proposer returns at least one declared variant, got {self.variants_per_family}",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )

    def propose(self, request: ProposerRequest) -> tuple[Proposal, ...]:
        """The campaign's proposals: one hypothesis per family, its declared variants inside.

        The declared variant count per family is ``min(variants_per_family,
        request.max_variants_per_hypothesis)`` - the [G p.28] "at most five declared variants each"
        is a ceiling, and the request carries the spec's value. A one-variant request selects the
        variant by ``seed mod len(variants)`` (reading C6-R9), deterministically.

        Raises:
            CampaignError: the request asks for fewer hypotheses than the proposer needs to state
                its families (the campaign's hypothesis count is a declared input, never truncated
                silently).
        """
        if request.max_hypotheses < len(self.families):
            raise CampaignError(
                f"the request allows {request.max_hypotheses} hypotheses but the proposer's "
                f"{len(self.families)} families each need one: a campaign never silently drops a "
                "family",
                CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
            )
        per_family = min(self.variants_per_family, request.max_variants_per_hypothesis)
        proposals: list[Proposal] = []
        for family in self.families:
            variants: Sequence[Variant] = declared_variants(family)
            if per_family >= len(variants):
                chosen: Sequence[Variant] = variants
            else:
                start = request.seed % len(variants)
                chosen = tuple(
                    variants[(start + offset) % len(variants)] for offset in range(per_family)
                )
            for variant in chosen:
                proposals.append(
                    Proposal(
                        attempt_id=f"{request.campaign_id}-A{len(proposals) + 1:04d}",
                        family=family,
                        variant=variant,
                        card=hypothesis_card(family),
                    )
                )
        return tuple(proposals)
