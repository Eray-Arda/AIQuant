"""WP8 month to the typed gate of the factor code (D54, D65, D70, D75; review M1).

``factors.portfolios.Wp8Gate`` is the proof that the WP8 screens were applied at a decision date:
the decision date, the universe ``U`` (the base universe: type, identifier and listing conditions),
the screen failures with their reason codes (they stay inside ``U``, are counted in
``fraction_excluded`` and are never ranked) and the canonical SHA-256 of the frozen calibration
spec (D66). Base exclusions are outside ``U`` and are never injected (D59 U9).

The mapping from the string codes of ``equity.universe`` to ``PreExclusionReason`` is closed: a
code it does not know raises (a drift test pins both sets to each other).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from aiquant.equity.universe import (
    DV_BELOW_MIN,
    DV_INCOMPLETE,
    PRICE_BELOW_MIN,
    PRICE_SPLIT_UNCERTAIN,
    PRICE_STRADDLES,
    PRICE_UNSUPPORTED,
    MonthUniverse,
)
from aiquant.factors.portfolios import ExclusionRecord, PreExclusionReason, Wp8Gate
from aiquant.runs.errors import RunnerError

__all__ = ["UNIVERSE_CODE_TO_REASON", "build_wp8_gate", "pre_exclusion_reason"]

#: Every screen code ``equity.universe`` can emit, mapped to the factor-layer enum (P-W2, D65, D70).
UNIVERSE_CODE_TO_REASON: Final[Mapping[str, PreExclusionReason]] = {
    PRICE_BELOW_MIN: PreExclusionReason.PRICE_BELOW_MIN,
    PRICE_UNSUPPORTED: PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE,
    PRICE_STRADDLES: PreExclusionReason.PRICE_BAND_STRADDLES_5USD,
    PRICE_SPLIT_UNCERTAIN: PreExclusionReason.PRICE_SPLIT_DATE_UNCERTAIN,
    DV_INCOMPLETE: PreExclusionReason.DOLLAR_VOLUME_WINDOW_INCOMPLETE,
    DV_BELOW_MIN: PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN,
}


def pre_exclusion_reason(code: str) -> PreExclusionReason:
    """The ``PreExclusionReason`` of a WP8 screen code.

    Raises:
        RunnerError: for a code that is not one of the six screen codes (never guessed).
    """
    try:
        return UNIVERSE_CODE_TO_REASON[code]
    except KeyError:
        raise RunnerError(f"unknown WP8 screen code {code!r}: it cannot enter the gate") from None


def build_wp8_gate(month: MonthUniverse, calibration_spec_sha256: str) -> Wp8Gate:
    """The gate of one month: ``U`` ids, the screen failures (all reasons) and the spec hash.

    ``failing_reasons`` keep the P-W4 order (price, coverage, median) of the month builder and the
    first is the primary reason.

    Raises:
        RunnerError: an unknown screen code, or a failing member without failing reasons.
        FactorError: the gate's own validation (``SCHEMA_ERROR``), for example a bad hash.
    """
    members = [record for record in month.records if record.in_universe]
    pre_exclusions: dict[str, ExclusionRecord] = {}
    for record in members:
        if record.eligible:
            continue
        if not record.failing_reasons or record.primary_reason != record.failing_reasons[0]:
            raise RunnerError(
                f"{record.security_id}: a screened member needs failing reasons whose first is "
                f"the primary reason, got {record.failing_reasons!r} / {record.primary_reason!r}"
            )
        failing = tuple(pre_exclusion_reason(code) for code in record.failing_reasons)
        pre_exclusions[record.security_id] = ExclusionRecord(failing[0], failing)
    return Wp8Gate(
        decision_date=month.decision_date,
        universe_ids=tuple(record.security_id for record in members),
        pre_exclusions=pre_exclusions,
        calibration_spec_sha256=calibration_spec_sha256,
    )
