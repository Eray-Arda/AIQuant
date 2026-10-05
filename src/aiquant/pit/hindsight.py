"""Layer-2 hindsight audit of missing PIT results (WP7 W06). NOT point-in-time: reporting only.

This is the only code in the package that may look at rows with ``available_at > d``. It is kept
in its own module, imported by nothing in the join path (``aiquant.pit.statement_versions`` and
its dependencies), and it is deliberately not re-exported from ``aiquant.pit``: a test pins the
import graph so that a decision, a factor or a portfolio cannot depend on it by accident
(``tests/pit/test_wp7_hindsight_isolation.py``).

Import it explicitly: ``from aiquant.pit.hindsight import hindsight_audit``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import cast

from aiquant.pit.model import JoinStatus, Panel, StatementVersion
from aiquant.pit.periods import PeriodRule
from aiquant.pit.statement_versions import JoinResult
from aiquant.storage.reasons import MissingReason

__all__ = ["HindsightAudit", "HindsightCause", "hindsight_audit"]


class HindsightCause(StrEnum):
    """Layer-2 (hindsight, not PIT) cause attached to a missing result (W06)."""

    LATE_PUBLICATION_AFTER_DECISION = "LATE_PUBLICATION_AFTER_DECISION"
    NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET = (
        "NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET"
    )
    NO_ROW_IN_DATASET = "NO_ROW_IN_DATASET"


@dataclass(frozen=True)
class HindsightAudit:
    """Layer-2 (hindsight) classification of a missing PIT result (W06). Not PIT."""

    reason_code: MissingReason
    cause: HindsightCause


def hindsight_audit(result: JoinResult, all_rows: Iterable[StatementVersion]) -> HindsightAudit:
    """Layer-2 cause of a missing PIT result (W06). NOT PIT: reporting only, never a decision input.

    Rule: any missing layer-1 result gets ``late_publication`` iff ``all_rows`` has a verified
    annual row for the same ``(entity, concept)`` ending in the required year with
    ``available_at > d``; otherwise ``unknown`` with cause
    ``NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET``, or ``unknown`` with cause
    ``NO_ROW_IN_DATASET`` if the pair has no row at all.

    Raises:
        ValueError: if ``result`` is not a ``missing`` result of the PIT panel.
    """
    if result.status is not JoinStatus.MISSING or result.panel is not Panel.PIT:
        raise ValueError("hindsight_audit is defined for missing PIT-panel results only (W06)")
    rule = cast(PeriodRule, result.period_rule)  # guaranteed by JoinResult.__post_init__
    pair_rows = [
        r for r in tuple(all_rows) if r.entity == result.entity and r.concept == result.concept
    ]
    if not pair_rows:
        return HindsightAudit(MissingReason.UNKNOWN, HindsightCause.NO_ROW_IN_DATASET)
    if any(
        r.vintage_status.is_verified
        and r.fiscal_period.is_annual
        and r.fiscal_period.period_end.year == rule.calendar_year
        and r.available_at > result.decision_utc
        for r in pair_rows
    ):
        return HindsightAudit(
            MissingReason.LATE_PUBLICATION, HindsightCause.LATE_PUBLICATION_AFTER_DECISION
        )
    return HindsightAudit(
        MissingReason.UNKNOWN, HindsightCause.NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET
    )
