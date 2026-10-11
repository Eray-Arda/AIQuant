"""Runner phase 2a: the ACADEMIC gross close-to-close performance path (M09/P9; D56, D63, D68, D55).

Mandated [G p.8]: "For an unadjusted equity price P and a dividend D, a simple one-period total
return is (P_end + D)/P_start - 1 when the share count is unchanged" and "retain a separate gross
academic-comparison path with its convention clearly labeled". Mandated [G p.9]: the ECONOMIC FACTOR
SPREAD is "a unit long portfolio minus a unit short portfolio ... return R_high - R_low" and the
FUNDED RESEARCH PORTFOLIO is "+0.5 and -0.5 of starting equity to the two legs, giving gross
exposure 1 ... Return contribution is 0.5(R_high - R_low)".

For every factor and decision date of a COMPLETED phase-1 run (counts and distributions first,
[G p.10]) this module computes, on the split-adjusted close basis (P1, D56):

* the holding-month return of every leg name, ``r = (P_end + D)/P_start - 1``, from the formation
  close to the last NYSE session of the holding month, with the dividends ex-dated in the window
  summed on the post-split basis;
* a STALE MARK (D68, D78 U-R5/U-R6) when the holding month-end close is missing and a later usable
  quote exists: valued at the last valid close with the dividends ex-dated on or before it;
* a TERMINAL event (D55, D76) when no later usable quote exists: the three frozen recovery
  fractions of the last valid close, reported SIDE BY SIDE with the affected names and weights and
  with NO headline value ([G p.8]: a material unresolved terminal exposure blocks an
  investment-grade claim);
* ``R_high`` and ``R_low`` (plain means of the legs), the economic spread ``R_high - R_low`` and
  the funded return = exactly half the spread, all exact ``Fraction``s (D53);
* the D79 (b) holding-discontinuity flags of the phase-1 run with the return KEPT (the flag never
  changes a number) and every flagged case listed (D79 (c), D81);
* cumulative series of the spread and of the funded path per factor; a month whose rebalance is
  unavailable has NO factor return (D63: missing, never zero, never carried) and a month whose
  holding month is not complete in the data has none either (never 0).

A row the world classified usable (``quote_status == 'ok'``, i.e. NOT a zero-OHLC row) whose
vendor Close rounds to 0.00 is a QUOTE (D65; D104): the 2-decimal rounding of a sub-cent price. A
period ending on it is a catastrophic but genuine return computed by the same formula, never an
error; a zero-OHLC row stays a MISSING quote with its reason code (stale mark or terminal event).

There is NO cost, borrow, financing or account number in this module: the NEXT_OPEN_EXECUTION
account path with costs is phase 2b. :func:`no_account_path_keys` scans a report for such keys.
"""

from __future__ import annotations

import bisect
import io
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

import polars as pl

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.equity.calibration import CalibrationSpec, require_frozen
from aiquant.equity.universe import exact_decimal_from_float
from aiquant.factors.months import month_end_session, month_label
from aiquant.factors.portfolios import (
    FUNDED_LEG_WEIGHT,
    TERMINAL_RECOVERY_FRACTIONS,
    PortfolioLabel,
    RebalanceOutcome,
    ReturnPath,
)
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.histories import BarRow, iter_security_rows
from aiquant.runs.holding import (
    STATUS_BEYOND_DATA,
    HoldingFlagRecord,
    HoldingMonthEvents,
)
from aiquant.runs.numbers import exact_number_json, fraction_text
from aiquant.runs.phase1 import PHASE1_STAGES
from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
    FactorMonth,
    MonthResult,
    Phase1Result,
)
from aiquant.runs.world import RunnerWorld

__all__ = [
    "KIND_REGULAR",
    "KIND_STALE_MARK",
    "KIND_TERMINAL",
    "MONTH_STATUS_AVAILABLE",
    "MONTH_STATUS_BEYOND_DATA",
    "MONTH_STATUS_MISSING",
    "PERFORMANCE_DETAIL_NAME",
    "PERFORMANCE_DETAIL_SCHEMA",
    "PHASE2A_STAGES",
    "REPORT_SCHEMA",
    "AffectedWeight",
    "CumulativePoint",
    "CumulativeTrack",
    "FactorMonthPerformance",
    "HoldingSeries",
    "NameHoldingReturn",
    "Phase2aParameters",
    "Phase2aResult",
    "RecoveryCase",
    "ScenarioAggregate",
    "build_performance_report",
    "holding_return_decimal",
    "leg_mean_decimal",
    "no_account_path_keys",
    "performance_detail_frame",
    "performance_detail_rows",
    "recovery_return_decimal",
    "render_performance_markdown",
    "run_phase2a",
    "write_performance_outputs",
]

#: The stages of phase 2a in the order they run; none of them is a cost or account stage.
PHASE2A_STAGES: Final = ("holding_leg_returns", "leg_aggregates", "cumulative_series")
#: The report schema id (a different document from the phase-1 counts report).
REPORT_SCHEMA: Final = "runner_phase2a_performance_v1"

#: File name of the per-name detail inside the gitignored detail directory of a phase-2a run.
PERFORMANCE_DETAIL_NAME: Final = "performance_detail.parquet"

MONTH_STATUS_AVAILABLE: Final = "available"
#: The no-factor-return label of the fixture vocabulary (file 05: ``status: MISSING``): an
#: unavailable rebalance has no value, never zero and never carried (D63).
MONTH_STATUS_MISSING: Final = "MISSING"
MONTH_STATUS_BEYOND_DATA: Final = "holding_month_beyond_data"

KIND_REGULAR: Final = "regular"
KIND_STALE_MARK: Final = "stale_mark"
KIND_TERMINAL: Final = "terminal"

POINT_COMPOUNDED: Final = "compounded"
POINT_SKIPPED_MISSING: Final = "skipped_missing_month"
POINT_SKIPPED_BEYOND_DATA: Final = "skipped_holding_month_beyond_data"

_QUOTE_OK: Final = "ok"
#: Key parts that would make this an ACCOUNT report; phase 2b owns those ([G p.8], D49).
_ACCOUNT_KEY_PARTS: Final = ("cost", "borrow", "financing", "account", "rebate", "slippage")

#: Stated in the report: the academic path is gross and free of costs, borrow and cash treatment.
GROSS_PATH_STATEMENT: Final = (
    "ACADEMIC_CLOSE_TO_CLOSE_GROSS: no costs, no execution lag, no borrow, no financing and no "
    "cash treatment. This is a gross academic comparison path ([G p.8], M09), not a deployable "
    "account return; the NEXT_OPEN_EXECUTION path with costs is phase 2b (D49, D52)."
)

Progress = Callable[[str], None]


# --------------------------------------------------------------------------------------------
# exact return arithmetic (no float ever participates)
# --------------------------------------------------------------------------------------------
def holding_return_decimal(
    *, start_close_usd: Fraction, end_close_usd: Fraction, dividends_usd: Fraction
) -> Fraction:
    """``(P_end + D)/P_start - 1`` on one split-adjusted basis ([G p.8], P1), exact.

    Args:
        start_close_usd: Split-adjusted close of the formation session (strictly positive: a leg
            name passed the $5 screen, D65, and the return divides by it).
        end_close_usd: Split-adjusted close of the period end (not negative). A usable close of
            exactly 0 is a QUOTE (D65: "a usable Close 0.00 is a quote"): the vendor's 2-decimal
            rounding of a sub-cent price, a catastrophic but genuine period, never a missing value.
        dividends_usd: Cash dividends per share ex-dated inside the period (not negative).

    Raises:
        InvariantViolationError: a non-positive start price, a negative end price or a negative
            dividend (a missing quote is never a price, [G p.7]).
    """
    if start_close_usd <= 0:
        raise InvariantViolationError(
            "a holding-period return needs a strictly positive start price (a leg name passed the "
            "$5 screen, D65); a usable 0 end close is a quote and is accepted"
        )
    if end_close_usd < 0:
        raise InvariantViolationError(
            "a close cannot be negative (a missing quote is never a price)"
        )
    if dividends_usd < 0:
        raise InvariantViolationError("a cash dividend per share cannot be negative")
    return (end_close_usd + dividends_usd) / start_close_usd - 1


def recovery_return_decimal(
    *,
    start_close_usd: Fraction,
    last_valid_close_usd: Fraction,
    dividends_before_usd: Fraction,
    recovery_fraction: Fraction,
) -> Fraction:
    """``(rho P_last + D)/P_start - 1`` of one D55 recovery scenario, exact.

    ``rho`` is a frozen fraction of the last valid close ([G p.8]: "alternative conservative
    loss/recovery scenarios"); ``rho = 0`` is a total loss (a value, never a missing one). A last
    valid close of exactly 0 is a QUOTE (D65), so the three scenarios coincide at ``D/P_start - 1``
    (they are published side by side as D55 requires; none is selected).

    Raises:
        InvariantViolationError: a non-positive start price, a negative last close, a negative
            dividend, or a ``rho`` outside the closed interval [0, 1].
    """
    if not Fraction(0) <= recovery_fraction <= Fraction(1):
        raise InvariantViolationError(
            f"a recovery fraction must be in [0, 1], got {recovery_fraction}"
        )
    if start_close_usd <= 0:
        raise InvariantViolationError("a recovery return needs a strictly positive start price")
    if last_valid_close_usd < 0:
        raise InvariantViolationError(
            "a terminal recovery close cannot be negative; a usable 0 close is a quote (D65)"
        )
    if dividends_before_usd < 0:
        raise InvariantViolationError("a cash dividend per share cannot be negative")
    return (recovery_fraction * last_valid_close_usd + dividends_before_usd) / start_close_usd - 1


def leg_mean_decimal(returns_decimal: Sequence[Fraction]) -> Fraction:
    """The plain (equal-weight) mean of a leg's exact returns (M08, [G p.9]).

    Raises:
        InvariantViolationError: an empty leg (a leg return would be undefined, never 0).
    """
    if not returns_decimal:
        raise InvariantViolationError("a leg return needs at least one name")
    return sum(returns_decimal, Fraction(0)) / len(returns_decimal)


# --------------------------------------------------------------------------------------------
# the bars of one security, on the split-adjusted basis
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class HoldingSeries:
    """The usable split-adjusted closes and the dividend events of one security, ascending.

    A quote is usable iff ``quote_status == 'ok'`` and ``Close`` is not null (the same rule as
    ``runs.holding.BarIndex``; a Volume 0 bar is still a usable close, D64). A usable close of
    exactly 0 is a QUOTE (D65: "a usable Close 0.00 is a quote that fails the $5 screen"), i.e. the
    vendor's 2-decimal rounding of a sub-cent price: it is kept, and a period ending on it is
    valued by the ordinary formula (a catastrophic but genuine return, D104). A zero-OHLC row is a
    MISSING quote in the world's own vocabulary and is skipped here. Every float is converted to
    the vendor's exact decimal before it is stored (D53). ``close_by_session`` is a lookup cache
    and is never mutated by this module.
    """

    close_by_session: Mapping[date, Fraction]
    sessions: tuple[date, ...]
    dividends: tuple[tuple[date, Fraction], ...]

    @classmethod
    def from_rows(cls, rows: Sequence[BarRow]) -> HoldingSeries:
        """Build the series from one security's rows (any order; sorted here).

        Raises:
            InvariantViolationError: a usable row with a NEGATIVE close (not a rounding artifact;
                a missing quote is never a price, [G p.7]) or a negative dividend.
        """
        closes: dict[date, Fraction] = {}
        dividends: dict[date, Fraction] = {}
        for day, close, _volume, dividend, status, _reason in rows:
            if status == _QUOTE_OK and close is not None:
                value = exact_decimal_from_float(float(close))
                if value < 0:
                    raise InvariantViolationError(
                        f"{day}: a usable row carries a negative close ({value}); a missing quote "
                        "is never a price and a usable 0.00 close is a quote (D65)"
                    )
                closes[day] = value
            if dividend is not None:
                cash = exact_decimal_from_float(float(dividend))
                if cash < 0:
                    raise InvariantViolationError(f"{day}: a negative cash dividend")
                dividends[day] = dividends.get(day, Fraction(0)) + cash
        return cls(
            close_by_session=closes,
            sessions=tuple(sorted(closes)),
            dividends=tuple(sorted(dividends.items())),
        )

    def close_on(self, day: date) -> Fraction | None:
        """The usable split-adjusted close of ``day``, or ``None`` (never 0)."""
        return self.close_by_session.get(day)

    def last_usable_at_or_before(self, day: date) -> tuple[date, Fraction] | None:
        """The last ``(session, close)`` with a usable close at or before ``day``, or ``None``."""
        index = bisect.bisect_right(self.sessions, day)
        if index == 0:
            return None
        session = self.sessions[index - 1]
        return session, self.close_by_session[session]

    def dividends_ex_dated(self, after: date, through: date) -> Fraction:
        """The dividends ex-dated in ``(after, through]`` (P1; an empty window sums to zero).

        Raises:
            InvariantViolationError: ``after > through`` (an undefined window).
        """
        if after > through:
            raise InvariantViolationError(
                f"an ex-date window needs after <= through, got {after} > {through}"
            )
        return sum((value for day, value in self.dividends if after < day <= through), Fraction(0))


# --------------------------------------------------------------------------------------------
# frozen parameters
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Phase2aParameters:
    """The frozen-spec parameters of the academic path and the values cross-checked against code.

    ``checked`` maps each spec path to the value found (for the report header).
    """

    spec_sha256: str
    spec_status: str
    path_label: str
    recovery_fractions: tuple[Fraction, ...]
    recovery_labels: tuple[str, ...]
    funded_leg_weight: Fraction
    economic_label: str
    funded_label: str
    checked: Mapping[str, str]

    @classmethod
    def from_spec(cls, spec: CalibrationSpec) -> Phase2aParameters:
        """Read the academic-path parameters from a FROZEN spec and cross-check the code constants.

        Raises:
            CalibrationSpecNotFrozenError: the spec is not ``FROZEN_v2`` (D66, D81).
            RunnerError: a value of the spec differs from the constant this module uses.
        """
        require_frozen(spec)
        expected_text: dict[str, str] = {
            "holding_and_returns.academic_path_label": (
                ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS.value
            ),
            "holding_and_returns.total_return_formula": "(P_end + D)/P_start - 1",
            "holding_and_returns.monthly_dividends": (
                "summed_on_post_split_basis_no_intra_month_reinvestment"
            ),
            "holding_and_returns.returns_price_basis": "split_adjusted_close_plus_dividends",
            "holding_and_returns.raw_close_use": "prior_raw_close_screen_only_never_returns",
            "terminal_events.scenarios_reported": "side_by_side_with_affected_portfolio_weights",
            "terminal_events.material_unresolved_terminal_exposure": (
                "blocks_investment_grade_performance_claim"
            ),
            "portfolios.weights_within_leg": "equal",
            "portfolios.economic_factor_spread_label": PortfolioLabel.ECONOMIC_FACTOR_SPREAD.value,
            "portfolios.funded_research_portfolio_label": (
                PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
            ),
            "missing_data.unavailable_rebalance_academic_path": (
                "that_month_factor_return_is_missing_never_zero_never_carried_comparisons_skip_it"
            ),
        }
        checked: dict[str, str] = {}
        for path_text, constant_text in expected_text.items():
            found_text = spec.value(path_text)
            if str(found_text) != constant_text:
                raise RunnerError(
                    f"the frozen spec says {path_text} = {found_text!r} but this module uses "
                    f"{constant_text!r}"
                )
            checked[path_text] = str(found_text)
        expected_value: dict[str, Fraction] = {
            "holding_and_returns.percent_to_decimal_conversions": Fraction(1),
            "portfolios.funded_long_weight": Fraction(1, 2),
            "portfolios.funded_short_weight": Fraction(-1, 2),
            "portfolios.funded_gross_exposure": Fraction(1),
            "portfolios.economic_factor_spread_gross_exposure": Fraction(2),
            "portfolios.economic_factor_spread_net_exposure": Fraction(0),
        }
        for path_value, constant_value in expected_value.items():
            found_value = spec.value(path_value)
            if Fraction(str(found_value)) != constant_value:
                raise RunnerError(
                    f"the frozen spec says {path_value} = {found_value!r} but this module uses "
                    f"{constant_value}"
                )
            checked[path_value] = str(found_value)
        expected_flag: dict[str, bool] = {
            "holding_and_returns.rf_subtracted_from_published_long_short_factor": False,
            "portfolios.clip_individual_weights_in_academic_reconstruction": False,
            "terminal_events.headline_selects_a_scenario": False,
        }
        for path_flag, constant_flag in expected_flag.items():
            found_flag = spec.value(path_flag)
            if found_flag is not constant_flag:
                raise RunnerError(
                    f"the frozen spec says {path_flag} = {found_flag!r} but this module needs "
                    f"{constant_flag}"
                )
            checked[path_flag] = str(found_flag)
        labels = tuple(
            str(item)
            for item in spec.value(
                "terminal_events.recovery_scenarios_fraction_of_last_valid_close"
            )
        )
        fractions = tuple(Fraction(label) for label in labels)
        if fractions != TERMINAL_RECOVERY_FRACTIONS:
            raise RunnerError(
                "the frozen spec's recovery scenarios "
                f"{list(labels)} differ from the code constants {list(TERMINAL_RECOVERY_FRACTIONS)}"
            )
        checked["terminal_events.recovery_scenarios_fraction_of_last_valid_close"] = str(
            list(labels)
        )
        return cls(
            spec_sha256=spec.sha256,
            spec_status=str(spec.value("metadata.status")),
            path_label=ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS.value,
            recovery_fractions=fractions,
            recovery_labels=labels,
            funded_leg_weight=FUNDED_LEG_WEIGHT,
            economic_label=PortfolioLabel.ECONOMIC_FACTOR_SPREAD.value,
            funded_label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value,
            checked=dict(sorted(checked.items())),
        )


# --------------------------------------------------------------------------------------------
# typed results (no cost, no borrow, no account number)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RecoveryCase:
    """One D55 recovery scenario: a fraction of the last valid close and the return ``r(rho)``."""

    fraction: Fraction
    label: str
    return_decimal: Fraction


@dataclass(frozen=True)
class NameHoldingReturn:
    """The holding-month outcome of one leg name (exact; a terminal name has no single return).

    ``holding_return_decimal`` is set exactly for ``regular`` and ``stale_mark`` and is ``None`` for
    a ``terminal`` name, whose three ``recovery_cases`` are reported side by side (D55).
    """

    security_id: str
    leg: str
    kind: str
    start_close_usd: Fraction
    end_close_usd: Fraction | None
    dividends_usd: Fraction | None
    holding_return_decimal: Fraction | None
    last_valid_session: date | None
    last_valid_close_usd: Fraction | None
    dividends_before_usd: Fraction | None
    recovery_cases: tuple[RecoveryCase, ...]
    weight_economic: Fraction
    weight_funded: Fraction

    @property
    def is_terminal(self) -> bool:
        """Whether the name carries an unresolved terminal event (no single return)."""
        return self.kind == KIND_TERMINAL


@dataclass(frozen=True)
class ScenarioAggregate:
    """One full recomputation of a month with a terminal exposure, for one recovery fraction."""

    fraction: Fraction
    label: str
    r_high: Fraction
    r_low: Fraction
    spread: Fraction
    funded: Fraction


@dataclass(frozen=True)
class AffectedWeight:
    """One terminal name and the portfolio weights it affects (D55; ``+-1/k`` and ``+-1/(2k)``)."""

    security_id: str
    leg: str
    weight_economic: Fraction
    weight_funded: Fraction


@dataclass(frozen=True)
class FactorMonthPerformance:
    """The academic performance of one factor at one decision date.

    ``status`` is ``available`` (the month has values), ``missing`` (the rebalance is unavailable:
    no legs, D63) or ``holding_month_beyond_data``. ``r_high``..``funded`` are ``None`` when no
    headline value exists: a missing month and a month with a terminal exposure (the three
    ``recovery_cases`` carry the values there, D55).
    """

    factor: str
    decision_date: date
    formation_month: int
    holding_month: int
    path_label: str
    status: str
    reason_code: str | None
    details: tuple[str, ...]
    leg_size: int | None
    winners: tuple[str, ...]
    losers: tuple[str, ...]
    members: tuple[NameHoldingReturn, ...]
    holding_status: str
    stale_mark_ids: tuple[str, ...] | None
    terminal_event_ids: tuple[str, ...] | None
    month_flag: str | None
    flagged_names: tuple[HoldingFlagRecord, ...] | None
    non_leg_flagged_names: tuple[HoldingFlagRecord, ...] | None
    r_high: Fraction | None
    r_low: Fraction | None
    spread: Fraction | None
    funded: Fraction | None
    recovery_cases: tuple[ScenarioAggregate, ...]
    affected_weights: tuple[AffectedWeight, ...]

    @property
    def headline_available(self) -> bool:
        """Whether a single headline value exists for this month (a terminal exposure has none)."""
        return self.spread is not None

    @property
    def has_holding_flags(self) -> bool:
        """Whether the month carries the D79 (b) holding flag."""
        return self.month_flag is not None


@dataclass(frozen=True)
class CumulativePoint:
    """One decision date of a cumulative track (the running spread and funded total)."""

    decision_date: date
    status: str
    monthly_spread: Fraction | None
    monthly_funded: Fraction | None
    cumulative_spread: Fraction
    cumulative_funded: Fraction


@dataclass(frozen=True)
class CumulativeTrack:
    """The cumulative spread and funded path of one factor under one recovery fraction."""

    factor: str
    recovery_fraction: Fraction
    label: str
    points: tuple[CumulativePoint, ...]


@dataclass(frozen=True)
class Phase2aResult:
    """The academic result: one entry per (decision date, factor) and the cumulative tracks."""

    spec_sha256: str
    path_label: str
    economic_label: str
    funded_label: str
    recovery_labels: tuple[str, ...]
    export_first_date: date
    export_last_date: date
    months: tuple[FactorMonthPerformance, ...]
    cumulative: Mapping[str, tuple[CumulativeTrack, ...]]
    stages: tuple[str, ...]


# --------------------------------------------------------------------------------------------
# the per-month computation
# --------------------------------------------------------------------------------------------
def _usable_close_or_raise(
    series: HoldingSeries, day: date, *, what: str, security_id: str
) -> Fraction:
    close = series.close_on(day)
    if close is None:
        raise InvariantViolationError(
            f"{security_id}: no usable split-adjusted close on {day} ({what}); nothing is defaulted"
        )
    return close


def _weights_for(name: str, rebalance: RebalanceOutcome) -> tuple[Fraction, Fraction]:
    """``(economic, funded)`` weight of one leg name from the formation's own conventions (M08)."""
    economic = rebalance.economic
    funded = rebalance.funded
    if economic is None or funded is None:
        raise InvariantViolationError(f"an available rebalance of {name} carries no weights (M08)")
    weight_economic = economic.weights.get(name)
    weight_funded = funded.weights.get(name)
    if weight_economic is None or weight_funded is None:
        raise InvariantViolationError(f"{name}: a leg name without a weight (M08)")
    if weight_funded != weight_economic * FUNDED_LEG_WEIGHT:
        raise InvariantViolationError(
            f"{name}: the funded weight {weight_funded} is not half the economic weight "
            f"{weight_economic} (M08, D56)"
        )
    return weight_economic, weight_funded


def _terminal_cases(
    *,
    start_close_usd: Fraction,
    last_valid_close_usd: Fraction,
    dividends_before_usd: Fraction,
    parameters: Phase2aParameters,
) -> tuple[RecoveryCase, ...]:
    """The three D55 recovery cases of one terminal name (the frozen fractions, in spec order)."""
    return tuple(
        RecoveryCase(
            fraction=fraction,
            label=label,
            return_decimal=recovery_return_decimal(
                start_close_usd=start_close_usd,
                last_valid_close_usd=last_valid_close_usd,
                dividends_before_usd=dividends_before_usd,
                recovery_fraction=fraction,
            ),
        )
        for fraction, label in zip(
            parameters.recovery_fractions, parameters.recovery_labels, strict=True
        )
    )


def _member_return(
    security_id: str,
    leg: str,
    *,
    decision_date: date,
    holding_end: date,
    phase1_holding: HoldingMonthEvents,
    series: HoldingSeries,
    rebalance: RebalanceOutcome,
    parameters: Phase2aParameters,
) -> NameHoldingReturn:
    """Value one leg name over ``(decision_date, holding_end]`` (D68 stale mark, D55 terminal)."""
    start_close = _usable_close_or_raise(
        series, decision_date, what="the formation close", security_id=security_id
    )
    weight_economic, weight_funded = _weights_for(security_id, rebalance)
    end_close = series.close_on(holding_end)
    if end_close is not None:
        dividends = series.dividends_ex_dated(decision_date, holding_end)
        return NameHoldingReturn(
            security_id=security_id,
            leg=leg,
            kind=KIND_REGULAR,
            start_close_usd=start_close,
            end_close_usd=end_close,
            dividends_usd=dividends,
            holding_return_decimal=holding_return_decimal(
                start_close_usd=start_close, end_close_usd=end_close, dividends_usd=dividends
            ),
            last_valid_session=None,
            last_valid_close_usd=None,
            dividends_before_usd=None,
            recovery_cases=(),
            weight_economic=weight_economic,
            weight_funded=weight_funded,
        )
    is_stale = phase1_holding.stale_mark_ids is not None and (
        security_id in phase1_holding.stale_mark_ids
    )
    is_terminal = phase1_holding.terminal_event_ids is not None and (
        security_id in phase1_holding.terminal_event_ids
    )
    if not is_stale and not is_terminal:
        raise InvariantViolationError(
            f"{security_id}: the holding month-end close of {holding_end} is missing but the "
            f"phase-1 classification ({phase1_holding.status}) does not list the name"
        )
    last = series.last_usable_at_or_before(holding_end)
    if last is not None and last[0] > decision_date:
        last_valid_session, last_valid_close = last
    else:  # D78 U-R5 edge: no quote inside the holding month, the formation close is the mark
        last_valid_session, last_valid_close = decision_date, start_close
    dividends_before = series.dividends_ex_dated(decision_date, last_valid_session)
    if is_stale:
        return NameHoldingReturn(
            security_id=security_id,
            leg=leg,
            kind=KIND_STALE_MARK,
            start_close_usd=start_close,
            end_close_usd=None,
            dividends_usd=None,
            holding_return_decimal=holding_return_decimal(
                start_close_usd=start_close,
                end_close_usd=last_valid_close,
                dividends_usd=dividends_before,
            ),
            last_valid_session=last_valid_session,
            last_valid_close_usd=last_valid_close,
            dividends_before_usd=dividends_before,
            recovery_cases=(),
            weight_economic=weight_economic,
            weight_funded=weight_funded,
        )
    return NameHoldingReturn(
        security_id=security_id,
        leg=leg,
        kind=KIND_TERMINAL,
        start_close_usd=start_close,
        end_close_usd=None,
        dividends_usd=None,
        holding_return_decimal=None,  # D55: no headline value selects a scenario
        last_valid_session=last_valid_session,
        last_valid_close_usd=last_valid_close,
        dividends_before_usd=dividends_before,
        recovery_cases=_terminal_cases(
            start_close_usd=start_close,
            last_valid_close_usd=last_valid_close,
            dividends_before_usd=dividends_before,
            parameters=parameters,
        ),
        weight_economic=weight_economic,
        weight_funded=weight_funded,
    )


def _aggregate(
    winners: Sequence[Fraction], losers: Sequence[Fraction], parameters: Phase2aParameters
) -> tuple[Fraction, Fraction, Fraction, Fraction]:
    """``(R_high, R_low, spread, funded)``: plain leg means, the spread and exactly half of it."""
    r_high = leg_mean_decimal(winners)
    r_low = leg_mean_decimal(losers)
    spread = r_high - r_low
    return r_high, r_low, spread, spread * parameters.funded_leg_weight


def _scenario_aggregates(
    members: Sequence[NameHoldingReturn], parameters: Phase2aParameters
) -> tuple[ScenarioAggregate, ...]:
    """The three full recomputations of a month with a terminal exposure (D55, D76)."""
    cases: list[ScenarioAggregate] = []
    for index, fraction in enumerate(parameters.recovery_fractions):
        label = parameters.recovery_labels[index]
        winners: list[Fraction] = []
        losers: list[Fraction] = []
        for member in members:
            value = (
                member.recovery_cases[index].return_decimal
                if member.is_terminal
                else member.holding_return_decimal
            )
            if value is None:  # pragma: no cover - only a terminal name can lack a single value
                raise InvariantViolationError(
                    f"{member.security_id}: no value under recovery fraction {label}"
                )
            (winners if member.leg == "winner" else losers).append(value)
        r_high, r_low, spread, funded = _aggregate(winners, losers, parameters)
        cases.append(
            ScenarioAggregate(
                fraction=fraction,
                label=label,
                r_high=r_high,
                r_low=r_low,
                spread=spread,
                funded=funded,
            )
        )
    return tuple(cases)


def _empty_month(
    factor: str,
    month: MonthResult,
    factor_month: FactorMonth,
    parameters: Phase2aParameters,
    *,
    status: str,
) -> FactorMonthPerformance:
    """A month without a factor return (D63 unavailable rebalance, or holding month beyond data)."""
    rebalance = factor_month.formation.rebalance
    available = (
        rebalance.available and rebalance.winners is not None and rebalance.losers is not None
    )
    reason_code = None if rebalance.reason_code is None else rebalance.reason_code.value
    details = tuple(sorted(detail.value for detail in rebalance.details))
    holding = factor_month.holding_discontinuity
    return FactorMonthPerformance(
        factor=factor,
        decision_date=month.decision_date,
        formation_month=month.formation_month,
        holding_month=month.holding_month,
        path_label=parameters.path_label,
        status=status,
        reason_code=reason_code,
        details=details,
        leg_size=factor_month.leg_size if available else None,
        winners=tuple(rebalance.winners) if available and rebalance.winners is not None else (),
        losers=tuple(rebalance.losers) if available and rebalance.losers is not None else (),
        members=(),
        holding_status=factor_month.holding.status,
        stale_mark_ids=factor_month.holding.stale_mark_ids,
        terminal_event_ids=factor_month.holding.terminal_event_ids,
        month_flag=holding.month_flag,
        flagged_names=holding.flags,
        non_leg_flagged_names=holding.non_leg_flags,
        r_high=None,
        r_low=None,
        spread=None,
        funded=None,
        recovery_cases=(),
        affected_weights=(),
    )


def _month_performance(
    factor: str,
    month: MonthResult,
    factor_month: FactorMonth,
    series_by_name: Mapping[str, HoldingSeries],
    parameters: Phase2aParameters,
) -> FactorMonthPerformance:
    """The academic performance of one factor at one decision date (all cases of the design)."""
    rebalance = factor_month.formation.rebalance
    if not rebalance.available or rebalance.winners is None or rebalance.losers is None:
        return _empty_month(factor, month, factor_month, parameters, status=MONTH_STATUS_MISSING)
    holding = factor_month.holding
    if (
        holding.status == STATUS_BEYOND_DATA
        or factor_month.holding_discontinuity.status == STATUS_BEYOND_DATA
    ):
        return _empty_month(
            factor, month, factor_month, parameters, status=MONTH_STATUS_BEYOND_DATA
        )
    try:
        holding_end = month_end_session(month.holding_month)
    except CalendarBoundsError:  # pragma: no cover - the phase-1 status already covers this
        return _empty_month(
            factor, month, factor_month, parameters, status=MONTH_STATUS_BEYOND_DATA
        )
    members = tuple(
        _member_return(
            name,
            leg,
            decision_date=month.decision_date,
            holding_end=holding_end,
            phase1_holding=holding,
            series=series_by_name[name],
            rebalance=rebalance,
            parameters=parameters,
        )
        for leg, names in (("winner", rebalance.winners), ("loser", rebalance.losers))
        for name in names
    )
    stale_ids = () if holding.stale_mark_ids is None else tuple(sorted(holding.stale_mark_ids))
    terminal_ids = (
        () if holding.terminal_event_ids is None else tuple(sorted(holding.terminal_event_ids))
    )
    valued_stale = tuple(sorted(m.security_id for m in members if m.kind == KIND_STALE_MARK))
    valued_terminal = tuple(sorted(m.security_id for m in members if m.kind == KIND_TERMINAL))
    if valued_stale != stale_ids or valued_terminal != terminal_ids:
        raise InvariantViolationError(
            f"{factor} {month.decision_date}: the bars give stale {valued_stale} / terminal "
            f"{valued_terminal} but phase 1 classified {stale_ids} / {terminal_ids} (D68, D55)"
        )
    terminal_members = [member for member in members if member.is_terminal]
    holding_flag = factor_month.holding_discontinuity
    r_high: Fraction | None
    r_low: Fraction | None
    spread: Fraction | None
    funded: Fraction | None
    if not terminal_members:
        r_high, r_low, spread, funded = _aggregate(
            [
                member.holding_return_decimal
                for member in members
                if member.leg == "winner" and member.holding_return_decimal is not None
            ],
            [
                member.holding_return_decimal
                for member in members
                if member.leg == "loser" and member.holding_return_decimal is not None
            ],
            parameters,
        )
        cases: tuple[ScenarioAggregate, ...] = ()
        affected: tuple[AffectedWeight, ...] = ()
    else:
        r_high = r_low = spread = funded = None
        cases = _scenario_aggregates(members, parameters)
        affected = tuple(
            AffectedWeight(
                security_id=member.security_id,
                leg=member.leg,
                weight_economic=member.weight_economic,
                weight_funded=member.weight_funded,
            )
            for member in terminal_members
        )
    return FactorMonthPerformance(
        factor=factor,
        decision_date=month.decision_date,
        formation_month=month.formation_month,
        holding_month=month.holding_month,
        path_label=parameters.path_label,
        status=MONTH_STATUS_AVAILABLE,
        reason_code=None,
        details=(),
        leg_size=factor_month.leg_size,
        winners=tuple(rebalance.winners),
        losers=tuple(rebalance.losers),
        members=members,
        holding_status=holding.status,
        stale_mark_ids=holding.stale_mark_ids,
        terminal_event_ids=holding.terminal_event_ids,
        month_flag=holding_flag.month_flag,
        flagged_names=holding_flag.flags,
        non_leg_flagged_names=holding_flag.non_leg_flags,
        r_high=r_high,
        r_low=r_low,
        spread=spread,
        funded=funded,
        recovery_cases=cases,
        affected_weights=affected,
    )


# --------------------------------------------------------------------------------------------
# the cumulative series (the stated reading of the unresolved U-R8: one track per D55 fraction)
# --------------------------------------------------------------------------------------------
def _cumulative_tracks(
    factor: str, months: Sequence[FactorMonthPerformance], parameters: Phase2aParameters
) -> tuple[CumulativeTrack, ...]:
    """One cumulative track per recovery fraction (the tracks agree where no terminal exists)."""
    tracks: list[CumulativeTrack] = []
    for index, (fraction, label) in enumerate(
        zip(parameters.recovery_fractions, parameters.recovery_labels, strict=True)
    ):
        points: list[CumulativePoint] = []
        spread_running = Fraction(0)
        funded_running = Fraction(0)
        for month in months:
            if month.status in (MONTH_STATUS_MISSING, MONTH_STATUS_BEYOND_DATA):
                points.append(
                    CumulativePoint(
                        decision_date=month.decision_date,
                        status=(
                            POINT_SKIPPED_MISSING
                            if month.status == MONTH_STATUS_MISSING
                            else POINT_SKIPPED_BEYOND_DATA
                        ),
                        monthly_spread=None,
                        monthly_funded=None,
                        cumulative_spread=spread_running,
                        cumulative_funded=funded_running,
                    )
                )
                continue
            if month.recovery_cases:
                monthly_spread = month.recovery_cases[index].spread
                monthly_funded = month.recovery_cases[index].funded
            else:
                if month.spread is None or month.funded is None:  # pragma: no cover - status guard
                    raise InvariantViolationError(
                        f"{month.factor} {month.decision_date}: an available month without values"
                    )
                monthly_spread, monthly_funded = month.spread, month.funded
            spread_running = (1 + spread_running) * (1 + monthly_spread) - 1
            funded_running = (1 + funded_running) * (1 + monthly_funded) - 1
            points.append(
                CumulativePoint(
                    decision_date=month.decision_date,
                    status=POINT_COMPOUNDED,
                    monthly_spread=monthly_spread,
                    monthly_funded=monthly_funded,
                    cumulative_spread=spread_running,
                    cumulative_funded=funded_running,
                )
            )
        tracks.append(
            CumulativeTrack(
                factor=factor,
                recovery_fraction=fraction,
                label=label,
                points=tuple(points),
            )
        )
    return tuple(tracks)


# --------------------------------------------------------------------------------------------
# the entry point
# --------------------------------------------------------------------------------------------
def _leg_names(phase1: Phase1Result) -> tuple[str, ...]:
    """The union of the leg names of every month of the phase-1 result, ascending."""
    names: set[str] = set()
    for month in phase1.months:
        for factor_month in (month.momentum, month.lowvol):
            rebalance = factor_month.formation.rebalance
            if not rebalance.available:
                continue
            names.update(rebalance.winners or ())
            names.update(rebalance.losers or ())
    return tuple(sorted(names))


def _validate_inputs(
    world: RunnerWorld, phase1: Phase1Result, parameters: Phase2aParameters
) -> None:
    """The entry invariants ("counts first", same spec, same window); a violation stops the run."""
    if tuple(phase1.stages) != PHASE1_STAGES:
        raise RunnerError(
            "phase 2a needs a COMPLETE phase-1 run (counts and distributions first, [G p.10]); got "
            f"stages {list(phase1.stages)}"
        )
    if phase1.spec_sha256 != parameters.spec_sha256:
        raise RunnerError(
            "the phase-1 result and the phase-2a parameters come from different specs"
        )
    if (phase1.export_first_date, phase1.export_last_date) != (
        world.export_first_date,
        world.export_last_date,
    ):
        raise RunnerError("the phase-1 result and the world cover different export windows")
    dates = [month.decision_date for month in phase1.months]
    if not dates or any(earlier >= later for earlier, later in pairwise(dates)):
        raise RunnerError("the phase-1 decision dates must be strictly ascending and non-empty")


def run_phase2a(
    world: RunnerWorld,
    phase1: Phase1Result,
    parameters: Phase2aParameters,
    *,
    progress: Progress | None = None,
) -> Phase2aResult:
    """The academic gross close-to-close result of every factor and decision date of ``phase1``.

    Args:
        world: the typed inputs (the bars hold the holding-month closes and dividends).
        phase1: a COMPLETE phase-1 result (the counts and the legs are its own: this module never
            re-screens and never re-ranks, D81).
        parameters: from the FROZEN spec (:meth:`Phase2aParameters.from_spec`).
        progress: optional callback receiving one line per stage (for the CLI).

    Raises:
        RunnerError: the phase-1 result is incomplete or from another spec or window.
        InvariantViolationError: a leg name without a usable formation close, a malformed price or
            dividend row, or a stale/terminal mismatch with the phase-1 counts.
    """
    log = progress or (lambda _line: None)
    _validate_inputs(world, phase1, parameters)
    stages: list[str] = []

    leg_names = _leg_names(phase1)
    key_of = {name: key for key, name in world.name_of.items()}
    missing_keys = [name for name in leg_names if name not in key_of]
    if missing_keys:
        raise InvariantViolationError(f"leg names without a security key: {missing_keys[:3]}")
    series_by_name: dict[str, HoldingSeries] = {}
    for key, rows in iter_security_rows(world.bars, [key_of[name] for name in leg_names]):
        series_by_name[world.name_of[key]] = HoldingSeries.from_rows(rows)
    absent = [name for name in leg_names if name not in series_by_name]
    if absent:
        raise InvariantViolationError(f"{len(absent)} leg names have no bars: {absent[:3]}")
    stages.append(PHASE2A_STAGES[0])
    log(f"holding leg returns: {len(leg_names)} leg names")

    months: list[FactorMonthPerformance] = []
    for month in phase1.months:
        for factor, factor_month in (
            (FACTOR_MOMENTUM, month.momentum),
            (FACTOR_LOWVOL, month.lowvol),
        ):
            months.append(
                _month_performance(factor, month, factor_month, series_by_name, parameters)
            )
    stages.append(PHASE2A_STAGES[1])

    cumulative = {
        factor: _cumulative_tracks(
            factor, [month for month in months if month.factor == factor], parameters
        )
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL)
    }
    stages.append(PHASE2A_STAGES[2])
    log(f"phase 2a complete: {len(months)} factor-months")
    return Phase2aResult(
        spec_sha256=phase1.spec_sha256,
        path_label=parameters.path_label,
        economic_label=parameters.economic_label,
        funded_label=parameters.funded_label,
        recovery_labels=parameters.recovery_labels,
        export_first_date=phase1.export_first_date,
        export_last_date=phase1.export_last_date,
        months=tuple(months),
        cumulative=cumulative,
        stages=tuple(stages),
    )


# --------------------------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------------------------
def _num(value: Fraction | None, limit: int | None) -> dict[str, Any] | None:
    return None if value is None else exact_number_json(value, max_fraction_chars=limit)


def _optional_fraction_text(value: Fraction | None) -> str | None:
    return None if value is None else fraction_text(value)


def _member_derivation(member: NameHoldingReturn) -> str:
    """The arithmetic of one member, step by step, in exact text (never a rounded value)."""
    start = fraction_text(member.start_close_usd)
    if member.kind == KIND_REGULAR:
        end = fraction_text(member.end_close_usd or Fraction(0))
        dividends = fraction_text(member.dividends_usd or Fraction(0))
        result = fraction_text(member.holding_return_decimal or Fraction(0))
        return f"(P_end + D)/P_start - 1 = ({end} + {dividends})/{start} - 1 = {result}"
    last = fraction_text(member.last_valid_close_usd or Fraction(0))
    before = fraction_text(member.dividends_before_usd or Fraction(0))
    if member.kind == KIND_STALE_MARK:
        result = fraction_text(member.holding_return_decimal or Fraction(0))
        return (
            f"stale mark, last valid close {member.last_valid_session}: "
            f"(P_last + D)/P_start - 1 = ({last} + {before})/{start} - 1 = {result}"
        )
    cases = "; ".join(
        f"rho = {case.label}: ({case.label} x {last} + {before})/{start} - 1 = "
        f"{fraction_text(case.return_decimal)}"
        for case in member.recovery_cases
    )
    return (
        f"terminal event, last valid close {member.last_valid_session} (D55: no headline value): "
        f"{cases}"
    )


def performance_detail_rows(result: Phase2aResult) -> list[dict[str, Any]]:
    """One row per leg name and factor-month: the per-name academic holding return (exact text).

    This is the gitignored detail the committed report only summarises (the committed JSON stays a
    summary: per-name prices and returns live in ``data/reports/runner/`` only). Exact values are
    published as their fraction text (a member return is a ratio of two 2-decimal prices and a
    dividend, so its text is short by construction); no float appears anywhere.
    """
    rows: list[dict[str, Any]] = []
    for month in result.months:
        flagged = {record.security_id for record in (month.flagged_names or ())}
        for member in month.members:
            cases = {
                case.label: fraction_text(case.return_decimal) for case in member.recovery_cases
            }
            rows.append(
                {
                    "decision_date": month.decision_date.isoformat(),
                    "factor": month.factor,
                    "formation_month": month_label(month.formation_month),
                    "holding_month": month_label(month.holding_month),
                    "security_id": member.security_id,
                    "leg": member.leg,
                    "kind": member.kind,
                    "start_close_usd": fraction_text(member.start_close_usd),
                    "end_close_usd": _optional_fraction_text(member.end_close_usd),
                    "dividends_usd": _optional_fraction_text(member.dividends_usd),
                    "holding_return": _optional_fraction_text(member.holding_return_decimal),
                    "last_valid_session": (
                        None
                        if member.last_valid_session is None
                        else member.last_valid_session.isoformat()
                    ),
                    "last_valid_close_usd": _optional_fraction_text(member.last_valid_close_usd),
                    "dividends_before_usd": _optional_fraction_text(member.dividends_before_usd),
                    "recovery_return_1.0": cases.get("1.0"),
                    "recovery_return_0.7": cases.get("0.7"),
                    "recovery_return_0.0": cases.get("0.0"),
                    "weight_economic": fraction_text(member.weight_economic),
                    "weight_funded": fraction_text(member.weight_funded),
                    "holding_flagged": member.security_id in flagged,
                    "derivation": _member_derivation(member),
                }
            )
    rows.sort(key=lambda row: (row["decision_date"], row["factor"], row["security_id"]))
    return rows


PERFORMANCE_DETAIL_SCHEMA: Final = {
    "decision_date": pl.Utf8,
    "factor": pl.Utf8,
    "formation_month": pl.Utf8,
    "holding_month": pl.Utf8,
    "security_id": pl.Utf8,
    "leg": pl.Utf8,
    "kind": pl.Utf8,
    "start_close_usd": pl.Utf8,
    "end_close_usd": pl.Utf8,
    "dividends_usd": pl.Utf8,
    "holding_return": pl.Utf8,
    "last_valid_session": pl.Utf8,
    "last_valid_close_usd": pl.Utf8,
    "dividends_before_usd": pl.Utf8,
    "recovery_return_1.0": pl.Utf8,
    "recovery_return_0.7": pl.Utf8,
    "recovery_return_0.0": pl.Utf8,
    "weight_economic": pl.Utf8,
    "weight_funded": pl.Utf8,
    "holding_flagged": pl.Boolean,
    "derivation": pl.Utf8,
}


def performance_detail_frame(result: Phase2aResult) -> pl.DataFrame:
    """The per-name detail as a typed frame (explicit schema), sorted by (date, factor, id)."""
    return pl.DataFrame(performance_detail_rows(result), schema=PERFORMANCE_DETAIL_SCHEMA).sort(
        ["decision_date", "factor", "security_id"]
    )


def _flag_json(record: HoldingFlagRecord, limit: int | None) -> dict[str, Any]:
    return {
        "id": record.security_id,
        "leg": record.leg,
        "pairs": [
            {
                "prev_session": pair.prev_session.isoformat(),
                "session": pair.session.isoformat(),
                "ratio": _num(pair.ratio, limit),
                "adjacent_sessions": pair.adjacent_sessions,
            }
            for pair in record.pairs
        ],
    }


def _month_json(month: FactorMonthPerformance, limit: int | None) -> dict[str, Any]:
    return {
        "factor": month.factor,
        "decision_date": month.decision_date.isoformat(),
        "formation_month": month_label(month.formation_month),
        "holding_month": month_label(month.holding_month),
        "path_label": month.path_label,
        "status": month.status,
        "reason_code": month.reason_code,
        "details": list(month.details),
        "leg_size": month.leg_size,
        # The committed report is a SUMMARY: the leg names' count here, the per-name holding
        # returns and prices in the gitignored detail parquet (referenced by the header).
        "winner_count": None if month.status == MONTH_STATUS_MISSING else len(month.winners),
        "loser_count": None if month.status == MONTH_STATUS_MISSING else len(month.losers),
        "holding_month_status": month.holding_status,
        "stale_mark_count": None if month.stale_mark_ids is None else len(month.stale_mark_ids),
        "stale_mark_ids": None if month.stale_mark_ids is None else list(month.stale_mark_ids),
        "terminal_event_count": (
            None if month.terminal_event_ids is None else len(month.terminal_event_ids)
        ),
        "terminal_event_ids": (
            None if month.terminal_event_ids is None else list(month.terminal_event_ids)
        ),
        "headline_available": month.headline_available,
        "r_high": _num(month.r_high, limit),
        "r_low": _num(month.r_low, limit),
        "economic_factor_spread": _num(month.spread, limit),
        "funded_research_portfolio": _num(month.funded, limit),
        "holding_flag": {
            "month_flag": month.month_flag,
            "flagged_names": [_flag_json(record, limit) for record in (month.flagged_names or ())],
            "non_leg_names": [
                _flag_json(record, limit) for record in (month.non_leg_flagged_names or ())
            ],
        },
        "recovery_cases": [
            {
                "recovery_fraction": case.label,
                "r_high": _num(case.r_high, limit),
                "r_low": _num(case.r_low, limit),
                "economic_factor_spread": _num(case.spread, limit),
                "funded_research_portfolio": _num(case.funded, limit),
            }
            for case in month.recovery_cases
        ],
        "affected_weights": [
            {
                "id": affected.security_id,
                "leg": affected.leg,
                "economic_weight": _num(affected.weight_economic, limit),
                "funded_weight": _num(affected.weight_funded, limit),
            }
            for affected in month.affected_weights
        ],
    }


def performance_counts(result: Phase2aResult) -> dict[str, Any]:
    """The counts of the academic path: months by status, marks and flags (per factor and total)."""
    per_factor: dict[str, Any] = {}
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        months = [month for month in result.months if month.factor == factor]
        per_factor[factor] = {
            "months": len(months),
            "months_available": sum(1 for m in months if m.status == MONTH_STATUS_AVAILABLE),
            "months_missing_unavailable_rebalance": sum(
                1 for m in months if m.status == MONTH_STATUS_MISSING
            ),
            "months_holding_month_beyond_data": sum(
                1 for m in months if m.status == MONTH_STATUS_BEYOND_DATA
            ),
            "holding_month_beyond_data_dates": [
                m.decision_date.isoformat() for m in months if m.status == MONTH_STATUS_BEYOND_DATA
            ],
            "stale_marks": sum(
                len(m.stale_mark_ids or ()) for m in months if m.status == MONTH_STATUS_AVAILABLE
            ),
            "terminal_events": sum(
                len(m.terminal_event_ids or ())
                for m in months
                if m.status == MONTH_STATUS_AVAILABLE
            ),
            "holding_flags": sum(len(m.flagged_names or ()) for m in months),
            "flagged_months": [m.decision_date.isoformat() for m in months if m.has_holding_flags],
            "headline_months": sum(1 for m in months if m.headline_available),
            "scenario_months": sum(1 for m in months if m.recovery_cases),
        }
    return {
        "per_factor": per_factor,
        "total_stale_marks": sum(v["stale_marks"] for v in per_factor.values()),
        "total_terminal_events": sum(v["terminal_events"] for v in per_factor.values()),
        "total_holding_flags": sum(v["holding_flags"] for v in per_factor.values()),
        "total_months_missing_unavailable_rebalance": sum(
            v["months_missing_unavailable_rebalance"] for v in per_factor.values()
        ),
        "total_months_holding_month_beyond_data": sum(
            v["months_holding_month_beyond_data"] for v in per_factor.values()
        ),
    }


def _cumulative_json(result: Phase2aResult, limit: int | None) -> dict[str, Any]:
    return {
        factor: [
            {
                "recovery_fraction": track.label,
                "points": [
                    {
                        "decision_date": point.decision_date.isoformat(),
                        "status": point.status,
                        "monthly_spread": _num(point.monthly_spread, limit),
                        "monthly_funded": _num(point.monthly_funded, limit),
                        "cumulative_spread": _num(point.cumulative_spread, limit),
                        "cumulative_funded": _num(point.cumulative_funded, limit),
                    }
                    for point in track.points
                ],
            }
            for track in tracks
        ]
        for factor, tracks in sorted(result.cumulative.items())
    }


def _flagged_cases_json(result: Phase2aResult, limit: int | None) -> list[dict[str, Any]]:
    """Every D79 (c) holding flag with the return this module KEEPS for the flagged name."""
    cases: list[dict[str, Any]] = []
    for month in result.months:
        for record in month.flagged_names or ():
            member = next((m for m in month.members if m.security_id == record.security_id), None)
            cases.append(
                {
                    "kind": "holding_flag",
                    "decision_date": month.decision_date.isoformat(),
                    "factor": month.factor,
                    **_flag_json(record, limit),
                    "kept_return": (
                        None if member is None else _num(member.holding_return_decimal, limit)
                    ),
                    "kept_recovery_cases": (
                        []
                        if member is None
                        else [
                            {
                                "recovery_fraction": case.label,
                                "holding_return": _num(case.return_decimal, limit),
                            }
                            for case in member.recovery_cases
                        ]
                    ),
                }
            )
    return cases


LIMITATIONS: Final = (
    GROSS_PATH_STATEMENT,
    "The academic path is the gross close-to-close path only: the returns are not attainable "
    "trades, no execution lag or cost is modelled, and the economic spread is displayed as a "
    "spread, never as a deployable account return ([G p.9]).",
    "A month whose rebalance is unavailable has NO factor return (missing, never zero, never "
    "carried; comparisons skip it, D63). A month whose holding month is not complete in the data "
    "has none either (status holding_month_beyond_data), never 0.",
    "A terminal exposure (D55, D76) has no headline value: the three recovery fractions of the "
    "last valid close are reported side by side with the affected names and weights ([G p.8]).",
    "A stale mark (D68, D78 U-R5/U-R6) is valued at the last valid close of the holding month with "
    "the dividends ex-dated on or before that session; it is a vendor gap or a halt, not a sale.",
    "The cumulative series are published per recovery fraction (U-R8 stays unresolved, D78): a "
    "month with a terminal exposure contributes its own scenario value to each track and no track "
    "selects a scenario (D55); where no terminal exposure exists the tracks are identical.",
    "Legs, counts and exclusions are phase 1's own (D81): this module never re-screens, never "
    "re-ranks, and a D79 (a) excluded name never appears here.",
    "D79 (b) holding flags are published with the return KEPT (the flag never changes a number); "
    "whether flagged months are compared with or without the flag is WP12's (D79, D81).",
    "Every number is exact (Fraction, D53); the decimals are display strings derived from them, "
    "and a fraction longer than the published limit is replaced by its length and SHA-256.",
    "This committed report is a SUMMARY (per factor and decision date). The per-name academic "
    "holding returns with their start/end prices, dividends and derivations are in the gitignored "
    "detail parquet named by the header (path, SHA-256, row count, columns) under data/; that file "
    "is not committed.",
)


def build_performance_report(
    result: Phase2aResult,
    header: Mapping[str, Any],
    *,
    max_fraction_chars: int | None = None,
) -> dict[str, Any]:
    """The academic performance report: header, scope, limitations, months, cumulative, flags."""
    limit = max_fraction_chars
    first, last = result.months[0], result.months[-1]
    full_header: dict[str, Any] = {
        **header,
        "path_label": result.path_label,
        "path_statement": GROSS_PATH_STATEMENT,
        "portfolio_labels": {
            "path": result.path_label,
            "economic_factor_spread": result.economic_label,
            "funded_research_portfolio": result.funded_label,
        },
        "recovery_scenarios": list(result.recovery_labels),
        "calibration_spec_sha256": result.spec_sha256,
        "export_first_date": result.export_first_date.isoformat(),
        "export_last_date": result.export_last_date.isoformat(),
        "decision_dates": {
            "first": first.decision_date.isoformat(),
            "last": last.decision_date.isoformat(),
            "count": len({month.decision_date for month in result.months}),
        },
        "stages": list(result.stages),
        "counts": performance_counts(result),
    }
    return {
        "schema": REPORT_SCHEMA,
        "scope": (
            "the ACADEMIC gross close-to-close path of the two fixed factors "
            "(ACADEMIC_CLOSE_TO_CLOSE_GROSS, M09/P9): holding-month returns, R_high, R_low, the "
            "economic factor spread, the funded research portfolio and their cumulative series, "
            "with the D79 (b) holding flags. No cost, no borrow and no account number (phase 2b)."
        ),
        "header": full_header,
        "limitations": list(LIMITATIONS),
        "months": [_month_json(month, limit) for month in result.months],
        "cumulative": _cumulative_json(result, limit),
        "flagged_cases": _flagged_cases_json(result, limit),
    }


def no_account_path_keys(document: Any, path: str = "") -> list[str]:
    """Paths of every mapping key that looks like a cost, borrow or account field.

    The academic path must stay free of the phase-2b account numbers ([G p.8]: the gross academic
    comparison path and the net account path are separate). The scan is on KEYS only; an empty list
    is the expected result for :func:`build_performance_report`.
    """
    found: list[str] = []
    if isinstance(document, Mapping):
        for key, value in document.items():
            here = f"{path}.{key}" if path else str(key)
            lowered = str(key).lower()
            if any(part in lowered for part in _ACCOUNT_KEY_PARTS):
                found.append(here)
            found.extend(no_account_path_keys(value, here))
    elif isinstance(document, list):
        for position, value in enumerate(document):
            found.extend(no_account_path_keys(value, f"{path}[{position}]"))
    return found


def _md_number(value: dict[str, Any] | None) -> str:
    return "n/a" if value is None else str(value["decimal"])


def _md_header_line(value: Any) -> str:
    return json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value)


def render_performance_markdown(report: Mapping[str, Any]) -> str:
    """Human-readable form of the performance report (same content, no extra number)."""
    header = report["header"]
    lines = [
        "# Runner phase 2a: academic gross close-to-close performance",
        "",
        str(report["scope"]),
        "",
        "## Header",
        "",
    ]
    lines += [f"- {key}: `{_md_header_line(header[key])}`" for key in sorted(header)]
    lines += ["", "## Limitations", ""]
    lines += [f"- {text}" for text in report["limitations"]]
    lines += [
        "",
        "## Months (headlines; the per-name returns and the three recovery cases are in the JSON)",
        "",
        "`R_high`/`R_low` are the leg means, `spread` = `R_high - R_low`, `funded` = exactly half "
        "the spread; `n/a` = no headline (a missing month or an unresolved terminal exposure).",
        "",
        "| decision date | factor | status | k | R_high | R_low | spread | funded | stale/term | "
        "holding flag |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for month in report["months"]:
        stale = "n/a" if month["stale_mark_count"] is None else str(month["stale_mark_count"])
        term = (
            "n/a" if month["terminal_event_count"] is None else str(month["terminal_event_count"])
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    month["decision_date"],
                    month["factor"],
                    month["status"],
                    "n/a" if month["leg_size"] is None else str(month["leg_size"]),
                    _md_number(month["r_high"]),
                    _md_number(month["r_low"]),
                    _md_number(month["economic_factor_spread"]),
                    _md_number(month["funded_research_portfolio"]),
                    f"{stale}/{term}",
                    str(month["holding_flag"]["month_flag"]),
                ]
            )
            + " |"
        )
    lines += ["", "## Cumulative (per recovery fraction; a skipped month is never carried)", ""]
    for factor in sorted(report["cumulative"]):
        for track in report["cumulative"][factor]:
            final = track["points"][-1] if track["points"] else None
            spread = "n/a" if final is None else _md_number(final["cumulative_spread"])
            funded = "n/a" if final is None else _md_number(final["cumulative_funded"])
            skipped = sum(1 for point in track["points"] if point["status"] != "compounded")
            lines.append(
                f"- {factor} rho={track['recovery_fraction']}: cumulative spread {spread}, "
                f"cumulative funded {funded}, points {len(track['points'])}, skipped {skipped}"
            )
    cases = report["flagged_cases"]
    lines += ["", "## Flagged cases (D79 (b)/(c), D81) with the return KEPT", ""]
    if not cases:
        lines.append("- none: no leg name of any factor-month carries the holding flag")
    for case in cases:
        pair = case["pairs"][0] if case["pairs"] else None
        where = "" if pair is None else f"{pair['prev_session']} -> {pair['session']}"
        ratio = "n/a" if pair is None else _md_number(pair["ratio"])
        lines.append(
            f"- {case['decision_date']} {case['factor']} {case['id']} ({case['leg']}): {where} "
            f"ratio {ratio}; kept return {_md_number(case['kept_return'])}"
        )
    return "\n".join(lines) + "\n"


def write_performance_outputs(
    result: Phase2aResult,
    header: Mapping[str, Any],
    out_dir: Path,
    detail_dir: Path,
    *,
    max_fraction_chars: int | None = 200,
) -> dict[str, str]:
    """Build every artifact in memory first, then write them; returns their SHA-256.

    The committed aggregates go to ``<out_dir>/performance.json`` and ``.md`` (a summary: the
    per-name holding returns and prices are NOT in it), the per-name detail to
    ``<detail_dir>/performance_detail.parquet`` (gitignored, like every ``data/`` output). The
    committed header references the detail by path, SHA-256 and row count, so the summary stays
    verifiable against it. Nothing is written if building any artifact fails.
    """
    frame = performance_detail_frame(result)
    buffer = io.BytesIO()
    frame.write_parquet(buffer)
    detail_bytes = buffer.getvalue()
    detail_path = detail_dir / PERFORMANCE_DETAIL_NAME
    full_header: dict[str, Any] = {
        **header,
        "detail": {
            "path": detail_path.as_posix(),
            "sha256": sha256_bytes(detail_bytes),
            "rows": frame.height,
            "columns": list(PERFORMANCE_DETAIL_SCHEMA),
            "note": (
                "per-name academic holding returns (exact fraction text) and their inputs; the "
                "committed report carries the aggregates only"
            ),
        },
    }
    report = build_performance_report(result, full_header, max_fraction_chars=max_fraction_chars)
    json_bytes = canonical_json(report).encode("utf-8")
    md_bytes = render_performance_markdown(report).encode("utf-8")
    write_atomic(detail_path, detail_bytes)
    write_atomic(out_dir / "performance.json", json_bytes)
    write_atomic(out_dir / "performance.md", md_bytes)
    return {
        "json": sha256_bytes(json_bytes),
        "md": sha256_bytes(md_bytes),
        "detail": sha256_bytes(detail_bytes),
    }
