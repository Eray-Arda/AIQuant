"""The C6 refusal codes and the campaign error type.

Design: ``specs/c6_design.md`` section 6. Every boundary the runner refuses at is named here with
the authority that fixes it, so a refusal is greppable and never a silent default: the campaign
paths refuse a non-frozen spec (plan C6; [G p.3, 25]), a missing seed draw procedure (C6-A3), an
unlocked partition (PD30/C0b), an unfrozen MERNE (PD46/C0b), a missing or mismatched seed manifest
(PD39), a reused seed (PD39), an exhausted budget ceiling ([G p.28, 35]) and a missing baseline
(reading C6-R8).
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["CampaignError", "CampaignRefusal"]


class CampaignRefusal(StrEnum):
    """The named refusals of the campaign path (one per boundary of ``specs/c6_design.md`` §6)."""

    SPEC_NOT_FROZEN = "SPEC_NOT_FROZEN"
    DRAW_PROCEDURE_MISSING = "DRAW_PROCEDURE_MISSING"
    PARTITION_NOT_LOCKED = "PARTITION_NOT_LOCKED"
    MERNE_NOT_FROZEN = "MERNE_NOT_FROZEN"
    SEED_MANIFEST_MISSING = "SEED_MANIFEST_MISSING"
    SEED_MANIFEST_MISMATCH = "SEED_MANIFEST_MISMATCH"
    SEED_REUSED_ACROSS_BLOCKS = "SEED_REUSED_ACROSS_BLOCKS"
    CAMPAIGN_COUNT_MISMATCH = "CAMPAIGN_COUNT_MISMATCH"
    BUDGET_CEILING_REACHED = "BUDGET_CEILING_REACHED"
    BASELINE_MISSING = "BASELINE_MISSING"
    CANDIDATE_NOT_COMPILED = "CANDIDATE_NOT_COMPILED"
    UNKNOWN_PHASE = "UNKNOWN_PHASE"
    CAMPAIGN_ALREADY_RECORDED = "CAMPAIGN_ALREADY_RECORDED"


class CampaignError(Exception):
    """A campaign-path refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: CampaignRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
