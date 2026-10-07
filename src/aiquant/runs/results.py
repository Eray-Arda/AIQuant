"""Typed results of the phase-1 run. Counts, exact signals and exact variances only.

There is no field in any of these types that holds a holding-month return, a leg return, a spread, a
funded return or any performance number: phase 1 is counts and signal distributions ([G p.10]); the
academic and account performance paths are phase 2 (``specs/runner_design.md`` section 1).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from aiquant.equity.universe import MonthUniverse
from aiquant.factors.lowvol import LowVolFormation
from aiquant.factors.momentum import MomentumFormation
from aiquant.factors.portfolios import Wp8Gate
from aiquant.runs.holding import HoldingMonthEvents
from aiquant.runs.numbers import ExactSummary
from aiquant.runs.open_cases import FlatPeriodPrecount

__all__ = [
    "FACTOR_LOWVOL",
    "FACTOR_MOMENTUM",
    "FactorMonth",
    "MonthResult",
    "Phase1Result",
    "SignalExclusions",
]

FACTOR_MOMENTUM = "momentum"
FACTOR_LOWVOL = "lowvol"


@dataclass(frozen=True)
class SignalExclusions:
    """Names that passed the WP8 gate but have no valid signal: counts by reason code and detail."""

    count: int
    by_reason_code: Mapping[str, int]
    by_detail: Mapping[str, int]
    ids: tuple[str, ...]


@dataclass(frozen=True)
class FactorMonth:
    """One factor at one decision date: formation, counts, distribution, holding-month counts.

    ``distribution`` is the U-R7 summary of the exact signals (momentum) or of the exact annualised
    variances ``252 x variance`` (low-vol; the signal ``-vol`` is derived from it). ``ranked_names``
    are the names with a valid signal that passed the gate (their number is ``eligible_count``).
    ``flat_period`` is the precount of the account-path open cases when this month's rebalance is
    unavailable (``None`` otherwise).
    """

    factor: str
    formation: MomentumFormation | LowVolFormation
    eligible_count: int
    leg_size: int
    fraction_excluded: Fraction | None
    signal_exclusions: SignalExclusions
    ranked_names: tuple[str, ...]
    distribution: ExactSummary
    holding: HoldingMonthEvents
    no_valid_formation_close: tuple[str, ...]
    flat_period: FlatPeriodPrecount | None

    @property
    def rebalance_available(self) -> bool:
        """Whether the rebalance of this month can be formed."""
        return self.formation.rebalance.available


@dataclass(frozen=True)
class MonthResult:
    """Everything published for one decision date."""

    decision_date: date
    formation_month: int
    holding_month: int
    universe: MonthUniverse
    gate: Wp8Gate
    momentum: FactorMonth
    lowvol: FactorMonth

    def factor_month(self, factor: str) -> FactorMonth:
        """The :class:`FactorMonth` of ``"momentum"`` or ``"lowvol"``."""
        if factor == FACTOR_MOMENTUM:
            return self.momentum
        if factor == FACTOR_LOWVOL:
            return self.lowvol
        raise KeyError(factor)


@dataclass(frozen=True)
class Phase1Result:
    """The phase-1 result: months in ascending date order and the stages executed, in order."""

    spec_sha256: str
    max_gap_sessions: int
    export_first_date: date
    export_last_date: date
    months: tuple[MonthResult, ...]
    stages: tuple[str, ...]
