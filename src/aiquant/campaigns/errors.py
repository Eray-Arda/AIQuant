"""The C6 refusal codes and the campaign error type.

Design: ``specs/c6_design.md`` section 6. Every boundary the runner refuses at is named here with
the authority that fixes it, so a refusal is greppable and never a silent default: the campaign
paths refuse a non-frozen spec (plan C6; [G p.3, 25]), a missing seed draw procedure (C6-A3), an
unlocked partition (PD30/C0b), an unfrozen MERNE (PD46/C0b), a missing or mismatched seed manifest
(PD39), a reused seed (PD39), an exhausted budget ceiling ([G p.28, 35]) and a missing baseline
(reading C6-R8); the prior-evaluation reuse option refuses a declaration without its memory (§15:
the option is explicit, so it is neither silently honoured nor silently dropped).
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["CampaignError", "CampaignRefusal"]


class CampaignRefusal(StrEnum):
    """The named refusals of the campaign path (one per boundary of ``specs/c6_design.md`` §6).

    The last four mirror the C5 labels (``aiquant.nulls.gates`` / ``aiquant.nulls.manifest``), so a
    refusal is greppable from the campaign path back to the null it refused: the pre-campaign world
    gate, the design-set exclusion and the frozen manifest identity.
    """

    SPEC_NOT_FROZEN = "SPEC_NOT_FROZEN"
    GENERATOR_NOT_FITTED = "GENERATOR_NOT_FITTED"
    DRAW_PROCEDURE_MISSING = "DRAW_PROCEDURE_MISSING"
    PARTITION_NOT_LOCKED = "PARTITION_NOT_LOCKED"
    MERNE_NOT_FROZEN = "MERNE_NOT_FROZEN"
    SEED_MANIFEST_MISSING = "SEED_MANIFEST_MISSING"
    SEED_MANIFEST_MISMATCH = "SEED_MANIFEST_MISMATCH"
    SEED_REUSED_ACROSS_BLOCKS = "SEED_REUSED_ACROSS_BLOCKS"
    CAMPAIGN_COUNT_MISMATCH = "CAMPAIGN_COUNT_MISMATCH"
    #: A campaign's declared round count is not a positive integer (``rounds`` is how many proposer
    #: calls the loop may make; round 1 is the certified path and always runs).
    CAMPAIGN_ROUNDS_INVALID = "CAMPAIGN_ROUNDS_INVALID"
    #: The prior-evaluation reuse declaration and its memory disagree: reuse was declared with
    #: nothing to resolve against, or a memory was passed without the declaration (§15 of
    #: ``specs/p2_design.md``: the option is opt-in, explicit and never used implicitly).
    REUSE_PRIOR_EVALUATIONS_MISSING = "REUSE_PRIOR_EVALUATIONS_MISSING"
    BUDGET_CEILING_REACHED = "BUDGET_CEILING_REACHED"
    BASELINE_MISSING = "BASELINE_MISSING"
    CANDIDATE_NOT_COMPILED = "CANDIDATE_NOT_COMPILED"
    UNKNOWN_PHASE = "UNKNOWN_PHASE"
    CAMPAIGN_ALREADY_RECORDED = "CAMPAIGN_ALREADY_RECORDED"
    MANIFEST_NOT_FROZEN = "MANIFEST_NOT_FROZEN"
    DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET = "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET"
    WORLD_NOT_COHERENT = "WORLD_NOT_COHERENT"
    SHUFFLE_DETECTION_FAILED = "SHUFFLE_DETECTION_FAILED"
    WORLD_VARIANT_NOT_ENUMERATED = "WORLD_VARIANT_NOT_ENUMERATED"


class CampaignError(Exception):
    """A campaign-path refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: CampaignRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
