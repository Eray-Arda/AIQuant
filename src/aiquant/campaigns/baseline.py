"""The declared in-world venue baseline the primary test's daily net excess is taken against.

Authority: [G p.23] ("define daily net excess performance relative to a prespecified baseline"), the
frozen protocol §(d) (PD33: the **0B equal-weight venue benchmark with lagged membership**) and the
C5 world↔evaluator contract ("the venue benchmark is re-derived inside each world by the frozen PB5
baseline code").

Reading **C6-R8** (recorded for ratification): the real 0B PD18 benchmark is re-derived by the PB5
baseline code from real releases; the synthetic C5 worlds carry no such artefact, so this module
builds the baseline the only way that invents no number - the equal-weight return of the decision's
**eligible** set under the **lagged membership** the world publishes, with no cost charged (the
member's own daily close-to-close return), and refuses with ``BASELINE_MISSING`` when a world
declares no membership ledger or prices no member on the return day. Every consumer records
:data:`BASELINE_NOTE` beside the series, so a reader sees which construction was used.

A missing value is never zero: a member the world does not price is excluded from that day's
average with a count of the excluded members recorded, and an empty cross-section refuses.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.nulls.worlds.common import day_before
from aiquant.search.eval.world import WorldTables, decision_instant_text

__all__ = [
    "BASELINE_NOTE",
    "BaselineSeries",
    "DeclaredBaseline",
    "equal_weight_lagged_venue",
    "venue_series",
]

#: The construction label every consumer records beside the baseline series.
BASELINE_NOTE: Final = (
    "declared in-world venue baseline (reading C6-R8): equal-weight daily close-to-close return of "
    "the decision's eligible set under the lagged membership the world publishes, no cost charged; "
    "the real 0B PD18 benchmark is re-derived by the PB5 baseline code from real releases"
)


@dataclass(frozen=True, slots=True)
class BaselineSeries:
    """One baseline series with its member counts (what the arithmetic actually used)."""

    returns: tuple[Fraction, ...]
    members_used: tuple[int, ...]
    members_excluded: tuple[int, ...]
    note: str = BASELINE_NOTE


def equal_weight_lagged_venue(
    world: WorldTables,
    *,
    decisions: tuple[str, ...],
    return_days: tuple[str, ...],
) -> BaselineSeries:
    """The declared equal-weight lagged-membership baseline over the campaign's return days.

    Args:
        world: the loaded world (its membership ledger and daily bars are read).
        decisions: the decision days, one per return day (the lagged membership at each decision).
        return_days: the return days, aligned with ``decisions``.

    Raises:
        CampaignError: the world declares no membership for a decision, an empty eligible set, or no
            priced member on a return day (``BASELINE_MISSING``: a baseline is never zero-filled).
    """
    if len(decisions) != len(return_days):
        raise CampaignError(
            f"{len(decisions)} decisions but {len(return_days)} return days",
            CampaignRefusal.BASELINE_MISSING,
        )
    series: list[Fraction] = []
    used: list[int] = []
    excluded: list[int] = []
    for decision, return_day in zip(decisions, return_days, strict=True):
        members = world.membership_at(decision_instant_text(decision))
        eligible = sorted(row.instrument_id for row in members if row.eligible)
        if not eligible:
            raise CampaignError(
                f"the world declares no eligible member at {decision}: the venue baseline is a "
                "declared artefact and is never zero-filled",
                CampaignRefusal.BASELINE_MISSING,
            )
        previous = day_before(return_day)
        closes_today = {bar.instrument_id: bar.close for bar in world.daily_day(return_day)}
        closes_previous = {bar.instrument_id: bar.close for bar in world.daily_day(previous)}
        returns: list[Fraction] = []
        missing = 0
        for instrument_id in eligible:
            first = closes_previous.get(instrument_id)
            second = closes_today.get(instrument_id)
            if first is None or second is None or first == 0:
                missing += 1
                continue
            returns.append(second / first - 1)
        if not returns:
            raise CampaignError(
                f"no eligible member of {decision} is priced on {return_day}: the venue baseline "
                "does not exist for that day",
                CampaignRefusal.BASELINE_MISSING,
            )
        series.append(sum(returns, Fraction(0)) / len(returns))
        used.append(len(returns))
        excluded.append(missing)
    return BaselineSeries(
        returns=tuple(series), members_used=tuple(used), members_excluded=tuple(excluded)
    )


@dataclass(frozen=True, slots=True)
class DeclaredBaseline:
    """A baseline a caller declares explicitly (the real frozen artefact's shape)."""

    returns: tuple[Fraction, ...]
    source: str

    def note(self) -> str:
        """The label recorded beside the series."""
        return f"declared baseline artefact: {self.source}"


def venue_series(
    world: WorldTables,
    *,
    decisions: tuple[str, ...],
    return_days: tuple[str, ...],
    declared: DeclaredBaseline | None = None,
) -> tuple[tuple[Fraction, ...], str]:
    """``(series, note)``: the declared artefact when one is given, else the in-world construction.

    Raises:
        CampaignError: neither exists (``BASELINE_MISSING``).
    """
    if declared is not None:
        if len(declared.returns) != len(return_days):
            raise CampaignError(
                f"the declared baseline has {len(declared.returns)} rows for "
                f"{len(return_days)} return days",
                CampaignRefusal.BASELINE_MISSING,
            )
        return (declared.returns, declared.note())
    try:
        built = equal_weight_lagged_venue(world, decisions=decisions, return_days=return_days)
    except CampaignError:
        raise
    return (built.returns, built.note)
