"""Runner phase 2b: the equity ACCOUNT path through the WP3 segmented engine.

For each factor (``momentum``, ``lowvol``) and each portfolio label the phase-1 factor code fixes
(``FUNDED_RESEARCH_PORTFOLIO`` and ``ECONOMIC_FACTOR_SPREAD``, M08 of ``specs/wp9_conventions.md``),
this module drives the REAL-DATA legs into ONE continuous segmented WP3 account per factor and label
(D69, conventions C24-C28) over every NYSE session from the first decision date to the data end
(the account fixture's reading R2: the borrow rule is per listed session, so a sparse session list
would under-accrue it).

What is driven ([G p.8], [G p.9]):

* signals at the close of the month, targets frozen, execution at the NEXT session's open with costs
  (C01-C03); drifted pre-trade weights (C06); fractional shares (C04);
* the D49 cost scenarios: 10 bp per side of traded notional at 1x / 2x / 3x, each scaling the
  EXECUTION cost only, and one borrow rate in every scenario; borrow accrued on the actual short
  notional at 0.0025/252 per NYSE session (C17);
* an unavailable rebalance (D63) is an all-zero target tagged ``FLAT_UNAVAILABLE``, exited at the
  next session open with costs and held as cash (C26); a `name excluded at the next decision is
  exited under the ordinary execution convention ([G p.9]);
* the D72 unfilled flat exit: the position is carried stale inside the flat period, the flat period
  is marked ``not_fully_flat`` with the residual exposure, and the exit is retried at the next
  session open (C28); the D77 key group is what the engine emits when a retry happened;
* the D76 terminal events: the runner supplies the event as RESOLVED with
  ``proceeds = recovery_fraction x last valid close`` and runs ONE account per recovery fraction
  (1.0, 0.7, 0.0, D55). The three variants are ALWAYS published side by side and NO HEADLINE
  SELECTS ONE; when the account window holds no terminal event the three inputs are identical, so
  one simulation serves the three entries and the report says so
  (``identical_by_construction``).

A ``U23_*`` or ``U26_*`` rejection of the engine (D74, D77) is a RECORDED OUTCOME, never a swallow:
the exact code, session (only when the location IS a listed session), decision date, message and the
affected names are recorded, the month it belongs to is marked ``unavailable``, and the run
CONTINUES with every other factor, label, cost scenario and recovery variant. The engine produces no
partial event log, so an account with a recorded raise publishes no series: nothing is invented to
fill the gap. Every other engine error propagates (the run stops).

Determinism is a property of the output (two runs are byte-identical): no clock, no randomness and
no iteration over an unordered set reaches the report.

Memory (the account path's second constraint, after determinism): the published statistics read a
CLOSE event, never a corporate-action event's per-asset payload, so the account calls
``simulate(..., corporate_action_positions=False)``. The engine then records every corporate action
with every scalar field and NO whole-book snapshot: a real account emits one corporate-action event
per dividend and per split, and the default snapshot is O(assets) per event, i.e. O(assets^2) per
session on a book of hundreds or thousands of names (measured: 4.5 events per session already at 888
assets, 5.5 position entries per account asset-session). No rule and no other field changes -- the
flag is a payload the runner never reads, so the published values are untouched. The scenario itself
(one quote per asset per session) and the close event's whole-book snapshot are inherent to the
engine's contract and are NOT reduced here.

Escalations this module works around are listed in ``specs/runner_phase2b_design.md`` section 9;
the most important is E-1: the YAML scenario reader accepts only integers and decimals, while the
M08 equal-leg weight is ``1/(2k)`` / ``1/k`` and has no terminating decimal expansion for real-data
``k`` (21, 22, 23). The engine's typed :class:`~aiquant.engine.scenario.Scenario` is therefore built
directly with exact ``Fraction`` weights and validated by the engine's own whole-scenario
dispatcher, so no convention rule is re-implemented here.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from statistics import NormalDist
from types import MappingProxyType
from typing import Any, Final

import polars as pl

from aiquant.calendar import nyse
from aiquant.engine.canonical import format_int
from aiquant.engine.errors import UnsupportedCode, UnsupportedScenarioError
from aiquant.engine.numeric import Precision
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import (
    FLAT_SEGMENT_TAG,
    PORTFOLIO_GROSS_EXPOSURE,
    Asset,
    CostRate,
    Dividend,
    Quote,
    Scenario,
    Session,
    Split,
    Target,
    TerminalEvent,
    _cross_check,
)
from aiquant.equity.calibration import (
    DEFAULT_SPEC_PATH,
    CalibrationSpec,
    load_frozen_calibration_spec,
    require_frozen,
)
from aiquant.equity.corporate_actions import reconstruct_raw_close
from aiquant.factors.portfolios import PortfolioLabel
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.results import FACTOR_LOWVOL, FACTOR_MOMENTUM, Phase1Result
from aiquant.runs.world import (
    DeclaredSplit,
    RunnerWorld,
    accepted_split_events_by_name,
    accepted_splits_by_name,
    declared_split_detection,
    first_row_dates,
)
from aiquant.storage.snapshot import sha256_file

__all__ = [
    "ACCOUNT_PATH_LABEL",
    "CONFIDENCE_LEVEL",
    "DEFAULT_STARTING_CASH",
    "FACTORS",
    "PRECISION_EXACT",
    "PRECISION_REAL",
    "RECORDED_RAISE_CODES",
    "AccountFixtureBar",
    "AccountFixtureInputs",
    "AccountPlan",
    "AccountRun",
    "AccountStatistics",
    "DailyRow",
    "Drawdown",
    "ExactSeries",
    "FactorMonthPlan",
    "MonthlyReturn",
    "Phase2bParameters",
    "Phase2bResult",
    "RecordedRaise",
    "SegmentStatistics",
    "Sharpe",
    "compute_statistics",
    "exactify",
    "fraction_text_large",
    "load_account_fixture_inputs",
    "main",
    "parse_exact",
    "parse_exact_number",
    "plan_accounts",
    "run_phase2b",
    "synthetic_account_world",
    "to_fraction",
    "validate_scenario",
    "with_open_prices",
    "write_outputs",
]

#: Return path label of this account ([G p.8]; WP9 M09, P9).
ACCOUNT_PATH_LABEL: Final = "NEXT_OPEN_EXECUTION"
#: The precision of the synthetic fixture runs ([G p.7]; D21: the exact oracle).
PRECISION_EXACT: Final = "exact"
#: The precision of a real-data run (D21: exact mode is impractical beyond fixture size).
PRECISION_REAL: Final = "decimal34"
#: The factors of the run, in the published order.
FACTORS: Final = (FACTOR_MOMENTUM, FACTOR_LOWVOL)
#: Engine rejections this runner RECORDS instead of failing (D74, D77; conventions U23/U26).
RECORDED_RAISE_CODES: Final = frozenset(
    {
        UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT.value,
        UnsupportedCode.U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN.value,
        UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY.value,
        UnsupportedCode.U26_EXIT_STILL_BLOCKED_AT_RETRY.value,
        UnsupportedCode.U26_RETRY_AFTER_UNFILLED_OVERRIDE.value,
        UnsupportedCode.U26_STALE_UNTIL_END_OF_SAMPLE.value,
    }
)
#: Confidence level of the Sharpe interval ([G p.20] "Sharpe with uncertainty").
CONFIDENCE_LEVEL: Final = Fraction(95, 100)
#: Sessions in an equity year ([G p.20] "252 in a conventional equity summary"; D49).
SESSIONS_PER_YEAR: Final = 252
#: The C17 label the engine gives every net result of a scenario with a short at a close (D19).
COST_SCENARIO_LABEL: Final = "cost scenario"
#: Upper bound on the exact fraction text of a published number before it is replaced by a
#: SHA-256 (the runner's existing rule, `runs/report.py` design 4.3).
MAX_FRACTION_CHARS: Final = 200
#: The scale-only starting cash of a real-data run when the caller gives none ([G p.9] fixes
#: the weights, not the capital; escalation E-4 of ``specs/runner_phase2b_design.md``).
DEFAULT_STARTING_CASH: Final = Fraction(1_000_000)
#: Status of an account whose every session is published.
STATUS_COMPLETE: Final = "complete"
#: Status of an account that produced no session at all (the whole run was rejected).
STATUS_UNAVAILABLE: Final = "unavailable"


# ---------------------------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Phase2bParameters:
    """The D49 cost scenarios, the D76 recovery variants and the spec cross-checks.

    Every value is read from the FROZEN calibration spec (D66/D81) or, for ``starting_cash``, is a
    scale-only runner parameter ([G p.9] fixes the weights, not the capital; escalation E-4).
    """

    cost_bp_per_side_1x: Fraction
    cost_scenario_multipliers: tuple[int, ...]
    borrow_rate_per_year: Fraction
    borrow_rate_per_session: Fraction
    borrow_sessions_per_year: int
    recovery_fractions: tuple[Fraction, ...]
    net_result_label: str
    portfolio_labels: tuple[str, ...]
    starting_cash: Fraction
    spec_sha256: str
    spec_status: str
    checked: Mapping[str, str]

    @classmethod
    def from_spec(
        cls,
        spec: CalibrationSpec,
        *,
        starting_cash: Fraction = DEFAULT_STARTING_CASH,
    ) -> Phase2bParameters:
        """Read the D49/D55 values from a FROZEN spec and cross-check the code constants.

        Raises:
            CalibrationSpecNotFrozenError: the spec is not ``FROZEN_v2`` (D66, D81).
            RunnerError: a value disagrees with a code constant, or a cash level that is not
                positive was given.
        """
        require_frozen(spec)
        if starting_cash <= 0:
            raise RunnerError(f"starting cash must be positive, got {starting_cash}")
        bp = parse_exact(spec.value("costs.execution_cost_bp_per_side"))
        raw_multipliers = _sequence(spec.value("costs.cost_scenario_multipliers"))
        multipliers = tuple(_as_int(value) for value in raw_multipliers)
        if not multipliers or any(m <= 0 for m in multipliers):
            raise RunnerError(f"cost_scenario_multipliers must be positive, got {multipliers}")
        per_year = parse_exact(spec.value("costs.borrow_rate_per_year"))
        sessions_per_year = _as_int(spec.value("costs.borrow_sessions_per_year"))
        per_session_text = str(spec.value("costs.borrow_rate_per_session"))
        per_session = parse_exact_number(per_session_text)
        if sessions_per_year <= 0:
            raise RunnerError("borrow_sessions_per_year must be positive")
        if per_session != per_year / sessions_per_year:
            raise RunnerError(
                f"the spec says borrow_rate_per_session = {per_session_text!r} "
                f"({per_session}) but borrow_rate_per_year / borrow_sessions_per_year = "
                f"{per_year / sessions_per_year}"
            )
        recovery = tuple(
            parse_exact(v)
            for v in _sequence(
                spec.value("terminal_events.recovery_scenarios_fraction_of_last_valid_close")
            )
        )
        if not recovery:
            raise RunnerError("at least one recovery fraction is required (D55)")
        if any(not 0 <= value <= 1 for value in recovery):
            raise RunnerError(f"a recovery fraction must lie in [0, 1], got {recovery}")
        label = str(spec.value("costs.net_result_label"))
        if label != "cost scenario":
            raise RunnerError(
                f"the spec says costs.net_result_label = {label!r}; the engine's C17 label is "
                "'cost scenario'"
            )
        funded = str(spec.value("portfolios.funded_research_portfolio_label"))
        spread = str(spec.value("portfolios.economic_factor_spread_label"))
        for name, value in (
            ("portfolios.funded_gross_exposure", Fraction(1)),
            ("portfolios.economic_factor_spread_gross_exposure", Fraction(2)),
            ("portfolios.funded_net_exposure", Fraction(0)),
            ("portfolios.economic_factor_spread_net_exposure", Fraction(0)),
        ):
            found = parse_exact(spec.value(name))
            if found != value:
                raise RunnerError(f"the spec says {name} = {found} but the engine uses {value}")
        if spec.value("portfolios.labels_never_merged") is not True:
            raise RunnerError("portfolios.labels_never_merged must be true ([G p.9])")
        if spec.value("terminal_events.headline_selects_a_scenario") is not False:
            raise RunnerError("terminal_events.headline_selects_a_scenario must be false (D55)")
        if spec.value("labels.strict_portfolio_label_exposure") is not True:
            raise RunnerError("labels.strict_portfolio_label_exposure must be true (D52)")
        if spec.value("labels.end_of_sample_liquidation") != (
            "reported_separately_never_relabelled"
        ):
            raise RunnerError("labels.end_of_sample_liquidation must be D52's reading")
        for name in (
            "portfolios.funded_research_portfolio_label",
            "portfolios.economic_factor_spread_label",
        ):
            if PORTFOLIO_GROSS_EXPOSURE.get(str(spec.value(name))) is None:
                raise RunnerError(
                    f"the spec says {name} = {spec.value(name)!r}, which is not a WP3 label"
                )
        if {funded, spread} != set(PORTFOLIO_GROSS_EXPOSURE):
            raise RunnerError(
                f"the spec labels {funded!r} and {spread!r} are not the WP3 portfolio labels"
            )
        checked = {
            "costs.execution_cost_bp_per_side": str(bp),
            "costs.cost_scenario_multipliers": ",".join(str(m) for m in multipliers),
            "costs.borrow_rate_per_year": str(per_year),
            "costs.borrow_rate_per_session": per_session_text,
            "costs.borrow_sessions_per_year": str(sessions_per_year),
            "costs.net_result_label": label,
            "costs.rebate": str(spec.value("costs.rebate")),
            "terminal_events.recovery_scenarios_fraction_of_last_valid_close": ",".join(
                str(value) for value in recovery
            ),
            "portfolios.funded_research_portfolio_label": funded,
            "portfolios.economic_factor_spread_label": spread,
            "labels.end_of_sample_liquidation": str(spec.value("labels.end_of_sample_liquidation")),
        }
        return cls(
            cost_bp_per_side_1x=bp,
            cost_scenario_multipliers=multipliers,
            borrow_rate_per_year=per_year,
            borrow_rate_per_session=per_session,
            borrow_sessions_per_year=sessions_per_year,
            recovery_fractions=recovery,
            net_result_label=label,
            portfolio_labels=tuple(sorted((funded, spread))),
            starting_cash=starting_cash,
            spec_sha256=spec.sha256,
            spec_status=str(spec.value("metadata.status")),
            checked=MappingProxyType(dict(sorted(checked.items()))),
        )

    def cost_rate_total(self, multiplier: int) -> Fraction:
        """The total execution cost rate of one D49 scenario (a fraction of traded notional)."""
        return self.cost_bp_per_side_1x * multiplier / 10_000

    def cost_bp_per_side(self, multiplier: int) -> Fraction:
        """The per-side cost in basis points of one D49 scenario (10 / 20 / 30 at 1x / 2x / 3x)."""
        return self.cost_bp_per_side_1x * multiplier


def parse_exact(value: object) -> Fraction:
    """Exact ``Fraction`` of a spec value or a fixture text (``"0.0025"``, ``"1/1000"``).

    Raises:
        RunnerError: a boolean, or a value that is not an int, a ``Fraction``, a ``Decimal`` or a
            number text. Missing is never zero and nothing is coerced.
    """
    if isinstance(value, bool):
        raise RunnerError(f"expected a number, got the boolean {value!r}")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    if isinstance(value, str):
        return parse_exact_number(value)
    raise RunnerError(f"expected a number, got {value!r}")


def parse_exact_number(text: str) -> Fraction:
    """An exact ``Fraction`` of ``"0.0025"`` or ``"0.0025/252"`` (a spec's daily rate).

    Raises:
        RunnerError: the text is not a decimal body or a ``numerator/denominator`` pair.
    """
    if not isinstance(text, str):
        raise RunnerError(f"expected a number text, got {text!r}")
    body = text.strip()
    if "/" in body:
        numerator, _, denominator = body.partition("/")
        divided = parse_exact_number(denominator)
        if divided == 0:
            raise RunnerError(f"a rate cannot be divided by zero: {text!r}")
        return parse_exact_number(numerator) / divided
    try:
        return Fraction(Decimal(body))
    except (ArithmeticError, ValueError) as exc:
        raise RunnerError(f"{text!r} is not a decimal number") from exc


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RunnerError(f"expected an int, got {value!r}")
    return value


def _sequence(value: object) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        raise RunnerError(f"expected a list, got {value!r}")
    return list(value)


# ---------------------------------------------------------------------------------------------
# The plan: one continuous account per factor and label
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FactorMonthPlan:
    """One decision date of one factor: its segment tag and, if available, its exact weights."""

    decision_date: date
    execution_session: date
    segment_tag: str
    available: bool
    eligible_count: int
    leg_size: int
    reason_code: str | None
    details: tuple[str, ...]
    weights: Mapping[str, Fraction]
    winner_weight: Fraction | None
    loser_weight: Fraction | None

    @property
    def asset_count(self) -> int:
        """Number of assets the target names (0 for a flat target: an all-zero map)."""
        return len(self.weights)


@dataclass(frozen=True)
class AccountPlan:
    """The continuous account of one factor and label: sessions, assets and one target per month."""

    factor: str
    label: str
    sessions: tuple[date, ...]
    assets: tuple[str, ...]
    months: tuple[FactorMonthPlan, ...]

    @property
    def first_session(self) -> date:
        """The first listed session of the account."""
        return self.sessions[0]

    @property
    def last_session(self) -> date:
        """The last listed session of the account."""
        return self.sessions[-1]


def _formation(phase1: Phase1Result, index: int, factor: str) -> Any:
    """The formation of one factor-date of a phase-1 result."""
    month = phase1.months[index]
    return month.momentum if factor == FACTOR_MOMENTUM else month.lowvol


def factor_month_plans(
    phase1: Phase1Result, factor: str, label: str, sessions: Sequence[date]
) -> tuple[FactorMonthPlan, ...]:
    """The plan of one factor's target months at one portfolio label.

    An available month carries the phase-1 factor code's own weights for ``label`` (M08: each
    winner ``+1/(2k)`` and each loser ``-1/(2k)`` for ``FUNDED_RESEARCH_PORTFOLIO``, ``+1/k`` /
    ``-1/k`` for ``ECONOMIC_FACTOR_SPREAD``); an unavailable month is an all-zero
    ``FLAT_UNAVAILABLE`` target with an empty weight map (C24, D63/D69).

    Raises:
        InvariantViolationError: a decision date has no later listed session, or the weights of an
            available month have the wrong gross exposure for the label (nothing is defaulted).
    """
    if factor not in FACTORS:
        raise RunnerError(f"factor must be one of {list(FACTORS)}, got {factor!r}")
    ordered = list(sessions)
    position = {day: index for index, day in enumerate(ordered)}
    plans: list[FactorMonthPlan] = []
    for index, month in enumerate(phase1.months):
        formation = _formation(phase1, index, factor)
        rebalance = formation.formation.rebalance
        decision = month.decision_date
        here = position.get(decision)
        if here is None or here + 1 >= len(ordered):
            raise InvariantViolationError(
                f"{factor} {decision}: the decision date has no later listed session in the "
                "account's session list (C01)"
            )
        execution = ordered[here + 1]
        if not rebalance.available:
            plans.append(
                FactorMonthPlan(
                    decision_date=decision,
                    execution_session=execution,
                    segment_tag=FLAT_SEGMENT_TAG,
                    available=False,
                    eligible_count=rebalance.eligible_count,
                    leg_size=rebalance.leg_size,
                    reason_code=(
                        None if rebalance.reason_code is None else rebalance.reason_code.value
                    ),
                    details=tuple(sorted(detail.value for detail in rebalance.details)),
                    weights=MappingProxyType({}),
                    winner_weight=None,
                    loser_weight=None,
                )
            )
            continue
        # ``weights_for`` returns the weight set of the requested label, so its gross exposure is
        # the label's by construction (M08); the strict D52 check itself is the engine's C25 rule 6
        # and is applied on the built scenario.
        chosen = rebalance.weights_for(label)
        plans.append(
            FactorMonthPlan(
                decision_date=decision,
                execution_session=execution,
                segment_tag=label,
                available=True,
                eligible_count=rebalance.eligible_count,
                leg_size=rebalance.leg_size,
                reason_code=None,
                details=(),
                weights=MappingProxyType(dict(sorted(chosen.weights.items()))),
                winner_weight=chosen.winner_weight,
                loser_weight=chosen.loser_weight,
            )
        )
    return tuple(plans)


def plan_account(phase1: Phase1Result, world: RunnerWorld, factor: str, label: str) -> AccountPlan:
    """The continuous account of one factor and label over every NYSE session of the window.

    The session list runs from the first decision date to the data end (the fixture's reading R2);
    the asset set is the union of the leg names of every available month (a position persists after
    a name leaves a leg, and a name missing from a target map has target weight 0, C03).

    Raises:
        RunnerError: no decision date.
        InvariantViolationError: see :func:`factor_month_plans`.
    """
    if not phase1.months:
        raise RunnerError("an account needs at least one decision date")
    first = phase1.months[0].decision_date
    last = world.export_last_date
    if first > last:
        raise RunnerError(f"the first decision date {first} is after the data end {last}")
    sessions = tuple(nyse.sessions(first, last))
    months = factor_month_plans(phase1, factor, label, sessions)
    # ``factor_month_plans`` places every month on the next listed session after its decision, so
    # distinct decision dates give distinct execution sessions by construction.
    # A factor whose whole run is flat has no leg name and no position: its account holds cash
    # only, which is a legal (if degenerate) continuous account, never an error.
    assets = sorted({name for month in months for name in month.weights})
    return AccountPlan(
        factor=factor, label=label, sessions=sessions, assets=tuple(assets), months=months
    )


def plan_accounts(
    phase1: Phase1Result,
    world: RunnerWorld,
    labels: Sequence[str] | None = None,
) -> tuple[AccountPlan, ...]:
    """One :class:`AccountPlan` per factor and portfolio label, in the published order."""
    chosen = (
        tuple(sorted(member.value for member in PortfolioLabel))
        if labels is None
        else tuple(labels)
    )
    return tuple(
        plan_account(phase1, world, factor, label) for factor in FACTORS for label in chosen
    )


#: The release columns the C02 fill price needs, on top of the phase-1 world's close-oriented set.
_OPEN_RELEASE_COLUMNS: Final = ("SimFinId", "Date", "Open")


def with_open_prices(world: RunnerWorld, bar_release_path: Path) -> RunnerWorld:
    """Return ``world`` with the release's ``Open`` column attached (the C02 fill price).

    ``runs.real.build_real_world`` reads a close-oriented subset of ``simfin_equity_bar``: the
    phase-1 count path never needs an open, so the frame the ACCOUNT path receives has no ``Open``
    and C02 ("the fill price is the raw open of the execution session") cannot be honoured. The
    normalized release DOES carry the column (``Open``, with ``High``, ``Low``, ``Close``,
    ``Adj. Close``, ...). The release's ``(SimFinId, Date, Open)`` slice is therefore left-joined
    onto ``world.bars`` HERE rather than by widening the shared builder: the phase-1 frame keeps its
    exact column set for every phase-1 call, and only this package asks for the open.

    Every phase-1 column and row is preserved: the join is driven by ``world.bars``, the duplicate
    keys are refused, and a bar row without a matching release row is refused. An ``Open`` column
    already present on ``world.bars`` is dropped first, so the release is always the single source
    of the fill price and the function is idempotent.

    Raises:
        RunnerError: the release has no ``Open`` column, it has duplicate ``(SimFinId, Date)`` keys,
            or a bar row has no matching release row.
    """
    base = world.bars.drop("Open") if "Open" in world.bars.columns else world.bars
    try:
        release = pl.read_parquet(bar_release_path, columns=list(_OPEN_RELEASE_COLUMNS))
    except (pl.exceptions.ColumnNotFoundError, pl.exceptions.ComputeError, OSError) as exc:
        raise RunnerError(
            f"{bar_release_path}: cannot read the C02 fill price columns "
            f"{list(_OPEN_RELEASE_COLUMNS)} from the release ({type(exc).__name__}: {exc})"
        ) from exc
    keys = list(_OPEN_RELEASE_COLUMNS[:2])
    if release.select(pl.struct("SimFinId", "Date").is_duplicated().any()).item():
        raise RunnerError(f"{bar_release_path}: duplicate (SimFinId, Date) keys in the release")
    unmatched = base.join(release.select(keys), on=keys, how="anti")
    if unmatched.height:
        first = unmatched.select("security_id", "Date").head(1).rows()[0]
        raise RunnerError(
            f"{unmatched.height} bar row(s) have no row in {bar_release_path} "
            f"(first {first[0]} on {first[1]}): the C02 fill price is not defaulted"
        )
    # ``keys`` are unique on both sides and the duplicate and anti-join checks above passed, so
    # this left join is one-to-one and cannot add or drop a row.
    joined = base.join(release, on=keys, how="left").sort(keys)
    return replace(world, bars=joined)


# ---------------------------------------------------------------------------------------------
# Market data -> the engine's typed scenario input
# ---------------------------------------------------------------------------------------------
_MARKET_COLUMNS: Final = (
    "security_id",
    "Date",
    "Open",
    "Close",
    "Volume",
    "Dividend",
    "quote_status",
    "missing_reason",
)


@dataclass(frozen=True)
class _MarketRow:
    """One usable bar of an account asset: the split-adjusted open and close of one session."""

    open_usd: Fraction
    close_usd: Fraction
    cumulative_split_factor: int
    dividend_usd: Fraction | None


def _exact_usd(value: float | int) -> Fraction:
    """The vendor's decimal of a float64 price (D53: ``Fraction(Decimal(repr(x)))``)."""
    return Fraction(Decimal(repr(float(value))))


def _market_rows(
    world: RunnerWorld, plan: AccountPlan
) -> tuple[dict[tuple[str, date], _MarketRow], dict[tuple[str, date], str]]:
    """The usable bars of the account assets inside the window, and the unusable ones.

    Returns ``(rows, unusable_reasons)``: ``rows`` are the sessions C02 can trade and C10 can mark,
    keyed by ``(asset, session)``; ``unusable_reasons`` names the ``[G p.7]`` reason of every other
    row, so a session the data cannot price is NEVER silently a zero.

    **D104 (real-data edge):** a row the world classified usable (``quote_status == 'ok'``, not a
    zero-OHLC row) can carry a vendor Close rounded to ``0.00`` -- a sub-cent price. That is a
    QUOTE, not a missing price: the position is marked at ``0.00`` at that close and the one-period
    return is ``-1`` in the limit (``(P_end + D)/P_start - 1``, [G p.8]), never a stale carry and
    never a rejection. The raw close is therefore used as it is, zero included.

    A raw OPEN of ``0.00`` is a different case: C03 sizes an order as ``target_notional / open``, so
    a zero open cannot price a fill, and a quote with an open and no close (or the reverse) is a
    half-missing quote that U2 leaves unspecified and the engine refuses. Such a row is therefore
    NOT tradable and is reported as unusable with reason ``unknown`` (reading D104-R of
    ``specs/runner_phase2b_design.md``); the last valid close still carries the position (C10).
    """
    window = world.bars.filter(
        pl.col("security_id").is_in(list(plan.assets))
        & (pl.col("Date") >= plan.first_session)
        & (pl.col("Date") <= plan.last_session)
    )
    if "Open" not in world.bars.columns:
        raise InvariantViolationError(
            "the bar frame has no Open column: the account fills at the next session's raw open "
            "(C02) and cannot size an order without it"
        )
    factors: dict[tuple[int, date], int] = {}
    for row in world.raw_close.select("simfin_id", "Date", "cumulative_split_factor").iter_rows(
        named=True
    ):
        factor = row["cumulative_split_factor"]
        factors[(int(row["simfin_id"]), row["Date"])] = 1 if factor is None else int(factor)
    key_of = {name: key for key, name in world.name_of.items()}
    out: dict[tuple[str, date], _MarketRow] = {}
    unusable: dict[tuple[str, date], str] = {}
    for row in window.select(*_MARKET_COLUMNS).iter_rows(named=True):
        name = str(row["security_id"])
        day = row["Date"]
        if str(row["quote_status"]) != "ok" or row["Close"] is None or row["Open"] is None:
            continue
        close_usd = _exact_usd(row["Close"])
        open_usd = _exact_usd(row["Open"])
        if open_usd <= 0 or close_usd < 0:
            unusable[(name, day)] = "unknown"
            continue
        dividend = row["Dividend"]
        out[(name, day)] = _MarketRow(
            open_usd=open_usd,
            close_usd=close_usd,
            cumulative_split_factor=factors.get((key_of[name], day), 1),
            dividend_usd=None if dividend is None else _exact_usd(dividend),
        )
    return out, unusable


def _row_presence(world: RunnerWorld, plan: AccountPlan) -> dict[str, tuple[date, date]]:
    """The first and the last row date of every account asset (any row, usable or not)."""
    rows = (
        world.bars.filter(
            pl.col("security_id").is_in(list(plan.assets))
            & (pl.col("Date") >= plan.first_session)
            & (pl.col("Date") <= plan.last_session)
        )
        .group_by("security_id")
        .agg(first=pl.col("Date").min(), last=pl.col("Date").max())
    )
    return {
        str(row["security_id"]): (row["first"], row["last"]) for row in rows.iter_rows(named=True)
    }


def _vendor_missing_reasons(world: RunnerWorld, plan: AccountPlan) -> dict[tuple[str, date], str]:
    """The [G p.7] reason of every unusable row inside the window (a zero-OHLC row, D65)."""
    rows = world.bars.filter(
        pl.col("security_id").is_in(list(plan.assets))
        & (pl.col("Date") >= plan.first_session)
        & (pl.col("Date") <= plan.last_session)
        & (pl.col("quote_status") != "ok")
    ).select("security_id", "Date", "missing_reason")
    out: dict[tuple[str, date], str] = {}
    for row in rows.iter_rows(named=True):
        reason = row["missing_reason"]
        out[(str(row["security_id"]), row["Date"])] = "unknown" if reason is None else str(reason)
    return out


def _missing_reason(
    presence: Mapping[str, tuple[date, date]],
    vendor: Mapping[tuple[str, date], str],
    name: str,
    day: date,
) -> str:
    """The [G p.7] reason of a missing quote (a vendor row wins; else D65 / D78 U-R4)."""
    recorded = vendor.get((name, day))
    if recorded is not None:
        return recorded
    bounds = presence.get(name)
    if bounds is None:
        return "pre_listing"
    first, last = bounds
    if day < first:
        return "pre_listing"
    if day > last:
        return "terminated"
    return "unknown"


def _session_quotes(
    plan: AccountPlan,
    rows: Mapping[tuple[str, date], _MarketRow],
    presence: Mapping[str, tuple[date, date]],
    vendor: Mapping[tuple[str, date], str],
) -> tuple[Session, ...]:
    """Every listed session with a RAW open and close for every account asset (C02, C10, C22).

    ``raw = split-adjusted bar x cumulative_split_factor`` (D41/D45) on BOTH the open (the fill
    price, C02) and the close (the mark, C10).
    """
    sessions: list[Session] = []
    for day in plan.sessions:
        quotes: dict[str, Quote] = {}
        for name in plan.assets:
            row = rows.get((name, day))
            if row is None:
                quotes[name] = Quote(None, None, _missing_reason(presence, vendor, name, day))
                continue
            factor = row.cumulative_split_factor
            quotes[name] = Quote(row.open_usd * factor, row.close_usd * factor, None)
        sessions.append(Session(day.isoformat(), MappingProxyType(quotes)))
    return tuple(sessions)


def _dividends(
    plan: AccountPlan, rows: Mapping[tuple[str, date], _MarketRow]
) -> tuple[Dividend, ...]:
    """Every non-null vendor dividend of an account asset inside the session list (C07)."""
    listed = set(plan.sessions)
    out: list[Dividend] = []
    for (name, day), row in rows.items():
        if row.dividend_usd is None or day not in listed or row.dividend_usd <= 0:
            continue
        out.append(Dividend(name, day.isoformat(), row.dividend_usd))
    return tuple(sorted(out, key=lambda item: (item.ex_date, item.asset)))


def _splits(plan: AccountPlan, world: RunnerWorld) -> tuple[Split, ...]:
    """Every accepted dated split of an account asset inside the session list (C09)."""
    listed = set(plan.sessions)
    out: list[Split] = []
    for name in plan.assets:
        out.extend(
            Split(name, event.effective_date.isoformat(), Fraction(event.factor))
            for event in world.accepted_split_events.get(name, ())
            if event.effective_date in listed
        )
    return tuple(sorted(out, key=lambda item: (item.effective_date, item.asset)))


def terminal_event_session(
    plan: AccountPlan, presence: Mapping[str, tuple[date, date]], name: str
) -> date | None:
    """The first listed session after the last row of ``name``, or ``None`` if its data reach on."""
    bounds = presence.get(name)
    if bounds is None:
        return None
    last_row = bounds[1]
    after = nyse.next_session(last_row)
    return after if after <= plan.last_session else None


def _last_valid_closes(
    plan: AccountPlan, rows: Mapping[tuple[str, date], _MarketRow]
) -> dict[str, Fraction]:
    """The raw close of the last usable session of every account asset."""
    out: dict[str, Fraction] = {}
    for (name, _day), row in rows.items():
        out[name] = row.close_usd * row.cumulative_split_factor
    return out


def build_scenario(
    plan: AccountPlan,
    world: RunnerWorld,
    parameters: Phase2bParameters,
    *,
    multiplier: int,
    recovery_fraction: Fraction,
    validate: bool = True,
) -> Scenario:
    """The engine's typed scenario of one (factor, label, cost multiplier, recovery variant).

    The weights are EXACT ``Fraction`` values (M08); see the module docstring (escalation E-1) for
    why the YAML reader cannot carry them. With ``validate`` true (the default) the whole-scenario
    rules are applied by the engine's own dispatcher, so no convention is re-implemented here;
    :func:`run_account` passes ``validate=False`` so that a load-time rejection (U23, U5, ...) is
    recorded by the caller rather than raised out of this builder.

    Raises:
        InvariantViolationError: the bar frame is unusable for the account.
        ScenarioError: any whole-scenario rejection of the engine (C08, C25, U5, U6, U23, ...).
    """
    rows, unusable = _market_rows(world, plan)
    presence = _row_presence(world, plan)
    last_close = _last_valid_closes(plan, rows)
    scenario = Scenario(
        name=f"runner_{plan.factor}_{plan.label.lower()}_{multiplier}x",
        currency="USD",
        starting_cash=parameters.starting_cash,
        cost_rate=CostRate(
            fee=parameters.cost_rate_total(multiplier),
            half_spread=Fraction(0),
            slippage=Fraction(0),
            total=parameters.cost_rate_total(multiplier),
        ),
        borrow_rate_daily=parameters.borrow_rate_per_session,
        borrow_data_provenance=None,
        cash_rate_daily=Fraction(0),
        portfolio_label=None,
        assets=tuple(Asset(name, "raw") for name in plan.assets),
        sessions=_session_quotes(
            plan,
            rows,
            presence,
            {**_vendor_missing_reasons(world, plan), **unusable},
        ),
        dividends=_dividends(plan, rows),
        splits=_splits(plan, world),
        terminal_events=_terminal_events_from_closes(plan, presence, last_close, recovery_fraction),
        targets=tuple(
            Target(
                decision_date=month.decision_date.isoformat(),
                weights=month.weights,
                segment=month.segment_tag,
                portfolio_label=None,
            )
            for month in plan.months
        ),
        fill_overrides=(),
    )
    if validate:
        validate_scenario(scenario)
    return scenario


def validate_scenario(scenario: Scenario) -> None:
    """Apply the engine's whole-scenario rules (C08, C25, U5, U6, U23) to a built scenario.

    This is the engine's own dispatcher (``aiquant.engine.scenario._cross_check``, escalation E-1 of
    ``specs/runner_phase2b_design.md``): no rule is re-implemented here, and the order is the
    documented one.

    Raises:
        ScenarioError: any whole-scenario rejection of the engine.
    """
    _cross_check(scenario)


def _terminal_events_from_closes(
    plan: AccountPlan,
    presence: Mapping[str, tuple[date, date]],
    last_close: Mapping[str, Fraction],
    fraction: Fraction,
) -> tuple[TerminalEvent, ...]:
    """The D76 events of one variant, priced off the last usable raw close of each asset."""
    out: list[TerminalEvent] = []
    for name in plan.assets:
        effective = terminal_event_session(plan, presence, name)
        if effective is None:
            continue
        price = last_close.get(name)
        if price is None:
            raise RunnerError(f"{name}: no usable raw close at its terminal event ({effective})")
        out.append(
            TerminalEvent(
                asset=name,
                effective_date=effective.isoformat(),
                proceeds_per_share=price * fraction,
                recovery_scenarios=(),
            )
        )
    return tuple(sorted(out, key=lambda item: (item.effective_date, item.asset)))


# ---------------------------------------------------------------------------------------------
# Running the account, with the D74/U26/U23 recording path
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RecordedRaise:
    """One ``U23_*`` / ``U26_*`` rejection of the engine, recorded and published (D74, D77).

    A raise is an outcome, not a swallow: the code, the session, the decision date of the month it
    belongs to, the message and the affected names are all published, and the month is marked
    ``unavailable``.
    """

    code: str
    session: str | None
    decision_date: str | None
    message: str
    factor: str
    label: str
    multiplier: int
    recovery_fraction: Fraction
    affected_assets: tuple[str, ...]


@dataclass(frozen=True)
class AccountRun:
    """One account simulation: the engine result, or the recorded rejection that stopped it."""

    plan: AccountPlan
    multiplier: int
    recovery_fraction: Fraction
    status: str
    result: SimulationResult | None
    raises: tuple[RecordedRaise, ...]
    #: True when the three recovery variants share one simulation (no terminal event in the window).
    identical_by_construction: bool


def _record(
    error: UnsupportedScenarioError,
    *,
    plan: AccountPlan,
    multiplier: int,
    recovery_fraction: Fraction,
    affected: Sequence[str],
) -> RecordedRaise:
    """One rejection as a record: ``session`` only when the location IS a listed session."""
    listed = {day.isoformat() for day in plan.sessions}
    location = error.location if error.location in listed else None
    decision = _decision_of(plan, location)
    return RecordedRaise(
        code=error.code,
        session=location,
        decision_date=decision,
        message=error.detail,
        factor=plan.factor,
        label=plan.label,
        multiplier=multiplier,
        recovery_fraction=recovery_fraction,
        affected_assets=tuple(sorted(set(affected))),
    )


def _decision_of(plan: AccountPlan, session: str | None) -> str | None:
    """The decision date whose execution session is ``session``, or ``None``."""
    if session is None:
        return None
    for month in plan.months:
        if month.execution_session.isoformat() == session:
            return month.decision_date.isoformat()
    return None


def affected_assets_for(
    plan: AccountPlan,
    error: UnsupportedScenarioError,
    scenario: Scenario,
) -> tuple[str, ...]:
    """The names a recorded rejection concerns, re-derived from this runner's own inputs (E-5).

    A U26 rejection at session ``S`` concerns the assets without a usable quote at ``S`` or at the
    preceding listed session (the flat exit that left the retry pending, or the retry that is still
    blocked); a U23 rejection concerns the assets with a corporate action inside a flat segment
    window. The engine's message carries no structured asset field (escalation E-5 of
    ``specs/runner_phase2b_design.md``).

    The dispatch is on the CODE, never on the location alone: since D123 a U23 raise can carry a
    listed session too (the run-time stale-residual case, D123(d)), and its affected names are
    still the corporate-action names, not the session's missing quotes.
    """
    dates = scenario.session_dates
    if error.code.startswith("U26_") and error.location in dates:
        index = dates.index(error.location)
        window = {dates[index], dates[index - 1] if index else dates[index]}
        concerned: set[str] = set()
        for day in sorted(window):
            session = next(s for s in scenario.sessions if s.date == day)
            concerned.update(a for a in plan.assets if session.quotes[a].is_missing)
        return tuple(sorted(concerned))
    out: set[str] = set()
    for start, end in _flat_windows(scenario):
        out.update(d.asset for d in scenario.dividends if start <= d.ex_date <= end)
        out.update(s.asset for s in scenario.splits if start <= s.effective_date <= end)
        out.update(e.asset for e in scenario.terminal_events if start <= e.effective_date <= end)
    return tuple(sorted(out & set(plan.assets)))


def _flat_windows(scenario: Scenario) -> tuple[tuple[str, str], ...]:
    """``(execution session, end session)`` of every flat segment (C27 rule 2)."""
    if not scenario.segmented:
        return ()
    plan = scenario.segment_plan()
    last = scenario.session_dates[-1]
    return tuple(
        (spec.opened_at_session, spec.closed_at_session or last)
        for spec in plan.segments
        if spec.is_flat
    )


def run_account(
    plan: AccountPlan,
    world: RunnerWorld,
    parameters: Phase2bParameters,
    *,
    multiplier: int,
    recovery_fraction: Fraction,
    precision: Precision,
    identical_by_construction: bool = False,
) -> AccountRun:
    """Simulate one account, RECORDING (never swallowing) the D74/U26/U23 rejections.

    The engine produces no partial event log: a rejection leaves the account with no published
    series (`status: "unavailable"`), the rejection recorded with its exact code, session, decision
    date, message and affected names, and the affected month reported ``unavailable``. The run
    itself CONTINUES with every other factor, label, cost scenario and recovery variant. Every
    engine error that is not one of :data:`RECORDED_RAISE_CODES` propagates.
    """
    scenario = build_scenario(
        plan,
        world,
        parameters,
        multiplier=multiplier,
        recovery_fraction=recovery_fraction,
        validate=False,
    )
    try:
        validate_scenario(scenario)
        # C02/C10: the account reads a close's whole-book snapshot; a corporate-action event's
        # O(assets) payload is never read (see the module docstring, "Memory"), so it is not
        # requested. The events stay RECORDED with every scalar field they carry, unchanged.
        result = simulate(scenario, precision=precision, corporate_action_positions=False)
    except UnsupportedScenarioError as error:
        if error.code not in RECORDED_RAISE_CODES:
            raise
        recorded = _record(
            error,
            plan=plan,
            multiplier=multiplier,
            recovery_fraction=recovery_fraction,
            affected=affected_assets_for(plan, error, scenario),
        )
        return AccountRun(
            plan=plan,
            multiplier=multiplier,
            recovery_fraction=recovery_fraction,
            status=STATUS_UNAVAILABLE,
            result=None,
            raises=(recorded,),
            identical_by_construction=identical_by_construction,
        )
    return AccountRun(
        plan=plan,
        multiplier=multiplier,
        recovery_fraction=recovery_fraction,
        status=STATUS_COMPLETE,
        result=result,
        raises=(),
        identical_by_construction=identical_by_construction,
    )


# ---------------------------------------------------------------------------------------------
# The [G p.20] statistics
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Drawdown:
    """A maximum drawdown: the depth, its duration and the recovery, in exact arithmetic."""

    amount_usd: Fraction
    fraction_of_peak: Fraction | None
    peak_session: str
    trough_session: str
    peak_to_trough_sessions: int
    recovery_sessions: int | None


@dataclass(frozen=True)
class Sharpe:
    """A Sharpe ratio with its uncertainty ([G p.20]: "Sharpe with uncertainty").

    ``annualised_square`` is the EXACT square of the annualised ratio, so the value is published as
    an exact square plus a 25-significant-digit decimal (the runner's irrational rule). ``None``
    with ``reason`` when the standard deviation is zero or there are fewer than two observations
    (undefined is never zero).
    """

    observations: int
    mean_daily: Fraction | None
    sd_daily: Fraction | None
    annualised_mean: Fraction | None
    annualised_volatility_square: Fraction | None
    annualised_square: Fraction | None
    standard_error_square: Fraction | None
    confidence_level: Fraction
    z: Fraction
    reason: str | None


@dataclass(frozen=True)
class MonthlyReturn:
    """One calendar month of one segment's close-observation chain."""

    month: str
    sessions: int
    first_session: str
    last_session: str
    complete: bool
    return_fraction: Fraction


@dataclass(frozen=True)
class SegmentStatistics:
    """The [G p.20] packet of ONE segment (U21: segments are reported separately)."""

    segment_id: int
    tag: str
    labels: tuple[str, ...]
    opened_at_session: str
    closed_at_session: str | None
    close_sessions: int
    first_close_session: str | None
    last_close_session: str | None
    start_equity: Fraction
    end_equity: Fraction
    return_fraction: Fraction
    costs_total: Fraction
    borrow_total: Fraction
    traded_notional: Fraction
    executions: int
    retries: int
    short_held_at_a_close: bool
    not_fully_flat: bool
    residual_exposure_closes: tuple[str, ...]
    daily_observations: int
    daily_mean: Fraction | None
    daily_sd: Fraction | None
    #: Lag-1 autocorrelation of the segment's close-observation returns ([G p.20]: "Report sample
    #: length, autocorrelation and the frequency convention beside the metric").
    daily_autocorrelation: Fraction | None
    worst_day: Fraction | None
    worst_week: Fraction | None
    drawdown: Drawdown | None
    sharpe: Sharpe
    monthly: tuple[MonthlyReturn, ...]
    #: Exposure at the segment's last close with a non-zero equity: gross is the sum of the
    #: ABSOLUTE market values over that close's equity, net the sum of the SIGNED market values
    #: over the same equity (the engine's ``scenario.target_gross_net`` reading of gross/net).
    #: ``maximum_gross_exposure`` is the largest of those gross ratios over the segment's closes.
    closing_gross_exposure: Fraction | None
    closing_net_exposure: Fraction | None
    maximum_gross_exposure: Fraction | None
    long_contribution: Fraction
    short_contribution: Fraction
    dividends_total: Fraction


@dataclass(frozen=True)
class AccountStatistics:
    """The published account: the continuous-ledger facts plus one packet per segment."""

    plan: AccountPlan
    multiplier: int
    recovery_fraction: Fraction
    status: str
    labels: tuple[str, ...]
    precision: str
    identical_by_construction: bool
    sessions_published: int
    final_equity: Fraction | None
    final_cash: Fraction | None
    total_costs: Fraction
    total_borrow: Fraction
    total_traded_notional: Fraction
    total_dividends: Fraction
    executions: int
    retries: int
    corporate_actions: Mapping[str, int]
    #: D123(a): counts of the disposition the engines gave to corporate actions inside a flat
    #: segment's window (``recorded_inert_zero_position`` for an exactly zero position). The
    #: disposition name is a PROPOSED default (D123(a), user review pending); the recorded event
    #: is the asserted part.
    corporate_action_dispositions: Mapping[str, int]
    segments: tuple[SegmentStatistics, ...]
    daily_series_sha256: str
    daily: tuple[DailyRow, ...]
    continuity: Mapping[str, Fraction | bool | None]
    ledger_residual_max_abs: Fraction
    metadata: Mapping[str, Any]
    raises: tuple[RecordedRaise, ...]


@dataclass(frozen=True)
class DailyRow:
    """One session of one account: the published gitignored detail row."""

    session: str
    segment_id: int | None
    segment_tag: str | None
    equity: Fraction
    cash: Fraction
    net_market_value: Fraction
    gross_market_value: Fraction
    short_notional: Fraction
    borrow_accrued: Fraction
    period_return: Fraction
    is_execution: bool
    execution_kind: str | None
    costs: Fraction
    traded_notional: Fraction


@dataclass(frozen=True)
class ExactSeries:
    """The daily net series of one account (the digest input, never written in full)."""

    sessions: tuple[str, ...]
    segment_ids: tuple[int | None, ...]
    equities: tuple[Fraction, ...]
    returns: tuple[Fraction, ...]


def to_fraction(value: Fraction | Decimal | int) -> Fraction:
    """The exact ``Fraction`` of an engine value.

    The reference simulator returns ``Fraction`` in ``"exact"`` mode and ``Decimal`` in
    ``"decimal34"`` mode (D21: exact arithmetic is impractical beyond fixture size). Every
    statistic here is exact, and ``Fraction(Decimal)`` is exact, so the value is converted once at
    the boundary instead of every arithmetic mode being handled separately.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    return Fraction(value)


def exactify(value: Any) -> Any:
    """Convert every numeric leaf of an engine event node to ``Fraction``, in place.

    Mutating the event log is deliberate: the :class:`SimulationResult` of a real run holds one
    position entry per asset per session (hundreds of thousands of leaves), so a copy would double
    the peak memory of every account. The result object belongs to the caller of
    :func:`run_account` and is never shared. Idempotent.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = exactify(item)
        return value
    if isinstance(value, (list, tuple)):
        # the containers are immutable at the top level (``result.events`` is a tuple), but every
        # node that holds numbers in it is a dict, so recursing is enough.
        for item in value:
            exactify(item)
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    return value


def _close_events(result: SimulationResult) -> list[dict[str, Any]]:
    return [event for event in result.events if event["type"] == "close"]


def _execution_events(result: SimulationResult) -> list[dict[str, Any]]:
    return [event for event in result.events if event["type"] == "execution"]


def daily_series(result: SimulationResult) -> ExactSeries:
    """The account's daily net series: one entry per close, with its segment id."""
    sessions: list[str] = []
    segments: list[int | None] = []
    equities: list[Fraction] = []
    returns: list[Fraction] = []
    for event in _close_events(result):
        sessions.append(str(event["session"]))
        segments.append(event.get("segment_id"))
        equities.append(to_fraction(event["equity"]))
        returns.append(to_fraction(event["period_return"]))
    return ExactSeries(tuple(sessions), tuple(segments), tuple(equities), tuple(returns))


def fraction_text_large(value: Fraction) -> str:
    """``"n/d"`` of a fraction of ANY size (``engine.canonical.format_int``, no digit limit).

    ``aiquant.runs.numbers.fraction_text`` builds the text with an f-string, which CPython refuses
    beyond ``sys.get_int_max_str_digits()`` (4300 digits): a long exact account produces fractions
    far above that. The process-wide limit is never modified.
    """
    text = format_int(value.numerator)
    return text if value.denominator == 1 else f"{text}/{format_int(value.denominator)}"


def series_digest(series: ExactSeries) -> str:
    """SHA-256 of the canonical text of a daily series (exact ``Fraction`` values)."""
    import hashlib

    parts = [
        f"{session}|{'' if segment is None else segment}|{fraction_text_large(equity)}|"
        f"{fraction_text_large(ret)}"
        for session, segment, equity, ret in zip(
            series.sessions, series.segment_ids, series.equities, series.returns, strict=True
        )
    ]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def segment_observations(
    result: SimulationResult, segment_id: int
) -> list[tuple[str, str, Fraction, Fraction, Fraction]]:
    """The ``(session, leg, start, end, return)`` observations owned by one segment (C27 rule 3)."""
    out: list[tuple[str, str, Fraction, Fraction, Fraction]] = []
    for event in _close_events(result):
        series = event.get("segment_series")
        if series is None:
            continue
        out.extend(
            (
                str(event["session"]),
                str(observation["leg"]),
                to_fraction(observation["start_equity"]),
                to_fraction(observation["end_equity"]),
                to_fraction(observation["return"]),
            )
            for observation in series["observations"]
            if observation["segment_id"] == segment_id
        )
    return out


def _mean(values: Sequence[Fraction]) -> Fraction:
    return sum(values, Fraction(0)) / len(values)


def _sample_sd(values: Sequence[Fraction]) -> Fraction | None:
    """The sample standard deviation (divisor ``n - 1``), or ``None`` for fewer than two values."""
    if len(values) < 2:
        return None
    mean = _mean(values)
    variance = sum(((value - mean) ** 2 for value in values), Fraction(0)) / (len(values) - 1)
    return variance


def sharpe(returns: Sequence[Fraction], *, sessions_per_year: int = SESSIONS_PER_YEAR) -> Sharpe:
    """The annualised Sharpe ratio and its closed-form uncertainty ([G p.20]).

    The ratio is ``sqrt(sessions_per_year) x mean / sd`` with the sample standard deviation
    (divisor ``n - 1``); the standard error is the i.i.d. closed form
    ``sqrt(sessions_per_year x (1 + SR_daily**2 / 2) / n)``. Both are irrational in general, so each
    is published as its EXACT square plus a 25-significant-digit decimal (the runner's rule). The
    frequency convention, the sample length and the lag-1 autocorrelation are reported beside the
    metric, as [G p.20] requires.
    """
    count = len(returns)
    empty = Sharpe(
        observations=count,
        mean_daily=None,
        sd_daily=None,
        annualised_mean=None,
        annualised_volatility_square=None,
        annualised_square=None,
        standard_error_square=None,
        confidence_level=CONFIDENCE_LEVEL,
        z=_normal_z(),
        reason="no_observations",
    )
    if count == 0:
        return empty
    mean = _mean(returns)
    variance = _sample_sd(returns)
    if variance is None:
        return replace(
            empty,
            mean_daily=mean,
            annualised_mean=mean * sessions_per_year,
            reason="fewer_than_two_observations",
        )
    if variance == 0:
        return replace(
            empty,
            mean_daily=mean,
            sd_daily=Fraction(0),
            annualised_mean=mean * sessions_per_year,
            annualised_volatility_square=Fraction(0),
            reason="zero_standard_deviation",
        )
    daily_square = mean * mean / variance
    return Sharpe(
        observations=count,
        mean_daily=mean,
        sd_daily=variance,
        annualised_mean=mean * sessions_per_year,
        annualised_volatility_square=variance * sessions_per_year,
        annualised_square=daily_square * sessions_per_year,
        standard_error_square=sessions_per_year * (1 + daily_square / 2) / count,
        confidence_level=CONFIDENCE_LEVEL,
        z=_normal_z(),
        reason=None,
    )


def _normal_z() -> Fraction:
    """The two-sided 95 percent normal quantile, from the stdlib (no invented constant)."""
    level = float(CONFIDENCE_LEVEL)
    quantile = NormalDist().inv_cdf(1 - (1 - level) / 2)
    return Fraction(Decimal(repr(quantile)))


def daily_autocorrelation(returns: Sequence[Fraction]) -> Fraction | None:
    """Lag-1 autocorrelation of a daily series (``None`` when it is undefined)."""
    if len(returns) < 3:
        return None
    first, second = returns[:-1], returns[1:]
    mean_first, mean_second = _mean(first), _mean(second)
    covariance = sum(
        ((a - mean_first) * (b - mean_second) for a, b in zip(first, second, strict=True)),
        Fraction(0),
    ) / len(first)
    var_first = sum(((a - mean_first) ** 2 for a in first), Fraction(0)) / len(first)
    var_second = sum(((b - mean_second) ** 2 for b in second), Fraction(0)) / len(second)
    if var_first == 0 or var_second == 0:
        return None
    return covariance / _sqrt_rational(var_first * var_second)


def _sqrt_rational(value: Fraction) -> Fraction:
    """A rational approximation of ``sqrt(value)`` at 60 significant digits (a display statistic).

    Only used for the autocorrelation, which [G p.20] asks to be reported next to the metric.
    """
    from decimal import localcontext

    with localcontext() as ctx:
        ctx.prec = 60
        root = (Decimal(value.numerator) / Decimal(value.denominator)).sqrt()
    return Fraction(root)


def drawdown(equities: Sequence[Fraction], sessions: Sequence[str]) -> Drawdown | None:
    """Maximum peak-to-trough decline of an equity path with its duration and recovery."""
    if len(equities) < 2:
        return None
    peak = equities[0]
    peak_index = 0
    peak_at_worst = 0
    trough_index: int | None = None
    worst = Fraction(0)
    for index, equity in enumerate(equities):
        if equity > peak:
            peak, peak_index = equity, index
        drop = peak - equity
        if drop > worst:
            worst, trough_index, peak_at_worst = drop, index, peak_index
    if trough_index is None:
        return Drawdown(
            amount_usd=Fraction(0),
            fraction_of_peak=Fraction(0),
            peak_session=sessions[0],
            trough_session=sessions[0],
            peak_to_trough_sessions=0,
            recovery_sessions=0,
        )
    target = equities[peak_at_worst]
    recovery: int | None = None
    for index in range(trough_index + 1, len(equities)):
        if equities[index] >= target:
            recovery = index - peak_at_worst
            break
    return Drawdown(
        amount_usd=worst,
        fraction_of_peak=None if target == 0 else worst / target,
        peak_session=sessions[peak_at_worst],
        trough_session=sessions[trough_index],
        peak_to_trough_sessions=trough_index - peak_at_worst,
        recovery_sessions=recovery,
    )


def _month_of(session: str) -> str:
    return session[:7]


def _iso_week(session: str) -> tuple[int, int]:
    day = date.fromisoformat(session)
    iso = day.isocalendar()
    return (iso.year, iso.week)


def monthly_returns(
    observations: Sequence[tuple[str, str, Fraction, Fraction, Fraction]],
    account_sessions: Sequence[str],
) -> tuple[MonthlyReturn, ...]:
    """The monthly return panel of one segment's observation chain ([G p.20])."""
    first_of_month: dict[str, str] = {}
    last_of_month: dict[str, str] = {}
    for session in account_sessions:
        month = _month_of(session)
        first_of_month.setdefault(month, session)
        last_of_month[month] = session
    out: list[MonthlyReturn] = []
    keys = sorted({_month_of(item[0]) for item in observations})
    for month in keys:
        rows = [item for item in observations if _month_of(item[0]) == month]
        total = Fraction(1)
        for _session, _leg, _start, _end, ret in rows:
            total *= 1 + ret
        out.append(
            MonthlyReturn(
                month=month,
                sessions=len(rows),
                first_session=rows[0][0],
                last_session=rows[-1][0],
                complete=(
                    rows[0][0] == first_of_month[month] and rows[-1][0] == last_of_month[month]
                ),
                return_fraction=total - 1,
            )
        )
    return tuple(out)


def _worst_week(
    observations: Sequence[tuple[str, str, Fraction, Fraction, Fraction]],
) -> Fraction | None:
    if not observations:
        return None
    worst: Fraction | None = None
    for _key, group in groupby(observations, key=lambda item: _iso_week(item[0])):
        total = Fraction(1)
        for _session, _leg, _start, _end, ret in group:
            total *= 1 + ret
        week_return = total - 1
        worst = week_return if worst is None else min(worst, week_return)
    return worst


def _position_sign(shares: Fraction) -> int:
    return 0 if shares == 0 else (1 if shares > 0 else -1)


def compute_statistics(run: AccountRun, *, precision: str) -> AccountStatistics:
    """Turn one engine result into the published [G p.20] packet (per segment, U21 respected)."""
    plan = run.plan
    result = run.result
    if result is None:
        return AccountStatistics(
            plan=plan,
            multiplier=run.multiplier,
            recovery_fraction=run.recovery_fraction,
            status=run.status,
            labels=(),
            precision=precision,
            identical_by_construction=run.identical_by_construction,
            sessions_published=0,
            final_equity=None,
            final_cash=None,
            total_costs=Fraction(0),
            total_borrow=Fraction(0),
            total_traded_notional=Fraction(0),
            total_dividends=Fraction(0),
            executions=0,
            retries=0,
            corporate_actions=MappingProxyType({}),
            corporate_action_dispositions=MappingProxyType({}),
            segments=(),
            daily_series_sha256="",
            daily=(),
            continuity=MappingProxyType({}),
            ledger_residual_max_abs=Fraction(0),
            metadata=MappingProxyType({}),
            raises=run.raises,
        )
    exactify(result.events)
    exactify(result.segments)
    exactify(result.account_continuity)
    closes = _close_events(result)
    executions = _execution_events(result)
    actions = [event for event in result.events if event["type"] == "corporate_action"]
    series = daily_series(result)
    traded_total = sum((to_fraction(e["traded_notional"]) for e in executions), Fraction(0))
    costs_total = sum((to_fraction(e["costs"]) for e in executions), Fraction(0))
    borrow_total = sum((to_fraction(e["borrow_accrual"]) for e in closes), Fraction(0))
    dividends_total = sum(
        (to_fraction(e["cash_flow"]) for e in actions if e["subtype"] == "dividend"),
        Fraction(0),
    )
    retries = sum(1 for event in executions if event.get("execution_kind") == "retry")
    residuals = [
        abs(to_fraction(event["ledger_identity"]["residual"]))
        for event in closes
        if "ledger_identity" in event
    ]
    segments = tuple(
        _segment_statistics(result, record, plan, closes, executions, actions)
        for record in result.segments
    )
    continuity: dict[str, Fraction | bool | None] = {
        "first_segment_start_equity": _optional(
            result.account_continuity, "first_segment_start_equity"
        ),
        "final_equity": _optional(result.account_continuity, "final_equity"),
        "account_return_from_equities": _optional(
            result.account_continuity, "account_return_from_equities"
        ),
        "account_return_from_segment_chain": _optional(
            result.account_continuity, "account_return_from_segment_chain"
        ),
    }
    chain = continuity["account_return_from_segment_chain"]
    equities = continuity["account_return_from_equities"]
    continuity["agrees"] = None if chain is None or equities is None else bool(chain == equities)
    last = closes[-1]
    return AccountStatistics(
        plan=plan,
        multiplier=run.multiplier,
        recovery_fraction=run.recovery_fraction,
        status=run.status,
        labels=tuple(result.labels),
        precision=precision,
        identical_by_construction=run.identical_by_construction,
        sessions_published=len(closes),
        final_equity=to_fraction(last["equity"]),
        final_cash=to_fraction(last["cash"]),
        total_costs=costs_total,
        total_borrow=borrow_total,
        total_traded_notional=traded_total,
        total_dividends=dividends_total,
        executions=len(executions),
        retries=retries,
        corporate_actions=MappingProxyType(
            dict(sorted(_counts([event["subtype"] for event in actions]).items()))
        ),
        corporate_action_dispositions=MappingProxyType(
            dict(
                sorted(
                    _counts(
                        [
                            str(record["disposition"])
                            for record in result.corporate_action_dispositions
                        ]
                    ).items()
                )
            )
        ),
        segments=segments,
        daily_series_sha256="sha256:" + series_digest(series),
        daily=_daily_rows(closes, executions, result),
        continuity=MappingProxyType(continuity),
        ledger_residual_max_abs=max(residuals, default=Fraction(0)),
        metadata=MappingProxyType(
            {
                "precision": result.metadata.precision,
                "decimal_precision": result.metadata.decimal_precision,
                "rounding": result.metadata.rounding,
                "operations": result.metadata.operations,
                "inexact_operations": result.metadata.inexact_operations,
            }
        ),
        raises=run.raises,
    )


def _daily_rows(
    closes: Sequence[Mapping[str, Any]],
    executions: Sequence[Mapping[str, Any]],
    result: SimulationResult,
) -> tuple[DailyRow, ...]:
    """The per-session detail rows of one account (the gitignored parquet)."""
    tags: dict[int, str] = {
        int(record["segment_id"]): str(record["tag"]) for record in result.segments
    }
    by_session = {str(event["session"]): event for event in executions}
    out: list[DailyRow] = []
    for event in closes:
        session = str(event["session"])
        execution = by_session.get(session)
        segment_id = event.get("segment_id")
        positions = event["positions"]
        out.append(
            DailyRow(
                session=session,
                segment_id=segment_id,
                segment_tag=None if segment_id is None else tags.get(int(segment_id)),
                equity=event["equity"],
                cash=event["cash"],
                net_market_value=sum((p["market_value"] for p in positions.values()), Fraction(0)),
                gross_market_value=sum(
                    (abs(p["market_value"]) for p in positions.values()), Fraction(0)
                ),
                short_notional=event["short_notional"],
                borrow_accrued=event["borrow_accrual"],
                period_return=event["period_return"],
                is_execution=execution is not None,
                execution_kind=(
                    None if execution is None else str(execution.get("execution_kind", "decision"))
                ),
                costs=Fraction(0) if execution is None else to_fraction(execution["costs"]),
                traded_notional=(
                    Fraction(0) if execution is None else to_fraction(execution["traded_notional"])
                ),
            )
        )
    return tuple(out)


def _optional(continuity: Mapping[str, Any] | None, key: str) -> Fraction | None:
    if continuity is None:
        return None
    value = continuity.get(key)
    return None if value is None else to_fraction(value)


def _counts(values: Sequence[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def _segment_statistics(
    result: SimulationResult,
    record: Mapping[str, Any],
    plan: AccountPlan,
    closes: Sequence[Mapping[str, Any]],
    executions: Sequence[Mapping[str, Any]],
    actions: Sequence[Mapping[str, Any]],
) -> SegmentStatistics:
    """The [G p.20] packet of one segment (its OWN observation chain, C27 rule 3)."""
    segment_id = int(record["segment_id"])
    observations = segment_observations(result, segment_id)
    returns = [item[4] for item in observations]
    sessions = [item[0] for item in observations]
    opens = [record["start_equity"]] + [item[3] for item in observations]
    close_sessions = tuple(str(day) for day in record["close_sessions"])
    owned_closes = [event for event in closes if str(event["session"]) in set(close_sessions)]
    segment_executions = [
        event for event in executions if str(event["session"]) in set(close_sessions)
    ]
    traded = sum((to_fraction(e["traded_notional"]) for e in segment_executions), Fraction(0))
    costs = sum((to_fraction(e["costs"]) for e in segment_executions), Fraction(0))
    borrow = sum((to_fraction(e["borrow_accrual"]) for e in owned_closes), Fraction(0))
    gross_exposure: Fraction | None = None
    net_exposure: Fraction | None = None
    maximum_gross: Fraction | None = None
    for event in owned_closes:
        # The exposure of one close, read the way the engine defines it
        # (``engine.scenario.target_gross_net``: gross is the sum of ABSOLUTE values, net the sum
        # of the signed values) and the way the report states it (``report2b.segment_json``:
        # "|market value| and market value over the close equity of the segment"). A book with a
        # long and a short leg at the same close has gross > |net|; computing gross with the net
        # expression made the two identical by construction.
        market_values = [
            to_fraction(position["market_value"]) for position in event["positions"].values()
        ]
        gross = sum((abs(value) for value in market_values), Fraction(0))
        net = sum(market_values, Fraction(0))
        equity = to_fraction(event["equity"])
        if equity == 0:
            continue
        ratio = gross / equity
        maximum_gross = ratio if maximum_gross is None else max(maximum_gross, ratio)
        gross_exposure, net_exposure = ratio, net / equity
    dividend_event_ids = {id(event) for event in actions if event["subtype"] == "dividend"}
    long_contribution = Fraction(0)
    short_contribution = Fraction(0)
    dividends = Fraction(0)
    for event in owned_closes:
        ledger = event.get("ledger_identity") or {}
        for asset, pnl in ledger.get("price_pnl_by_asset", {}).items():
            value = to_fraction(pnl)
            sign = _position_sign(to_fraction(event["positions"][asset]["shares"]))
            if sign > 0:
                long_contribution += value
            elif sign < 0:
                short_contribution += value
    for event in actions:
        if id(event) not in dividend_event_ids:
            continue
        if str(event["session"]) not in set(close_sessions):
            continue
        dividends += to_fraction(event["cash_flow"])
        if _position_sign(to_fraction(event["entitled_shares"])) > 0:
            long_contribution += to_fraction(event["cash_flow"])
        else:
            short_contribution += to_fraction(event["cash_flow"])
    return SegmentStatistics(
        segment_id=segment_id,
        tag=str(record["tag"]),
        labels=tuple(str(x) for x in record["labels"]),
        opened_at_session=str(record["opened_at_session_open"]),
        closed_at_session=(
            None
            if record["closed_at_open_of_session"] is None
            else str(record["closed_at_open_of_session"])
        ),
        close_sessions=len(close_sessions),
        first_close_session=close_sessions[0] if close_sessions else None,
        last_close_session=close_sessions[-1] if close_sessions else None,
        start_equity=to_fraction(record["start_equity"]),
        end_equity=to_fraction(record["end_equity"]),
        return_fraction=to_fraction(record["return"]),
        costs_total=costs,
        borrow_total=borrow,
        traded_notional=traded,
        executions=len(segment_executions),
        retries=sum(1 for e in segment_executions if e.get("execution_kind") == "retry"),
        short_held_at_a_close=bool(record["short_held_at_a_close"]),
        not_fully_flat=bool(record.get("not_fully_flat", False)),
        residual_exposure_closes=tuple(
            str(day) for day in record.get("residual_exposure_closes", ())
        ),
        daily_observations=len(returns),
        daily_mean=None if not returns else _mean(returns),
        daily_sd=_sample_sd(returns),
        daily_autocorrelation=daily_autocorrelation(returns),
        worst_day=min(returns) if returns else None,
        worst_week=_worst_week(observations),
        drawdown=drawdown(opens, [str(record["opened_at_session_open"]), *sessions]),
        sharpe=sharpe(returns),
        monthly=monthly_returns(observations, [day.isoformat() for day in plan.sessions]),
        closing_gross_exposure=gross_exposure,
        closing_net_exposure=net_exposure,
        maximum_gross_exposure=maximum_gross,
        long_contribution=long_contribution,
        short_contribution=short_contribution,
        dividends_total=dividends,
    )


# ---------------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Phase2bResult:
    """Everything the phase-2b report needs: one statistics packet per account and the raises."""

    spec_sha256: str
    spec_status: str
    export_first_date: date
    export_last_date: date
    decision_dates: tuple[date, ...]
    accounts: tuple[AccountStatistics, ...]
    plans: tuple[AccountPlan, ...]
    phases: tuple[str, ...]


def run_phase2b(
    world: RunnerWorld,
    decision_dates: Sequence[date],
    phase1_parameters: Phase1Parameters,
    parameters: Phase2bParameters,
    *,
    precision: Precision = PRECISION_EXACT,
    progress: Callable[[str], None] | None = None,
    phase1: Phase1Result | None = None,
) -> Phase2bResult:
    """Build and simulate every account of the run.

    Args:
        world: the typed inputs (real or synthetic).
        decision_dates: strictly ascending month-end sessions inside the data window.
        phase1_parameters: the FROZEN phase-1 parameters (the formations are rebuilt here, so the
            legs are exactly the phase-1 factor code's).
        parameters: the D49/D55 parameters (``Phase2bParameters.from_spec``).
        precision: ``"exact"`` for the hand fixtures, ``"decimal34"`` for a real-data run (D21).
        progress: optional callback receiving one line per phase.
        phase1: a phase-1 result to reuse (the CLI computes it once for its own cross-check
            against the committed phase-1 report); ``None`` rebuilds it here.

    Raises:
        RunnerError: bad dates or parameters.
        InvariantViolationError: a formation or a bar frame the account cannot use.
        ScenarioError: an engine rejection that is not one of the recorded D74/U26/U23 cases.
        LedgerIdentityError: an accounting defect of the engine.
    """
    log = progress or (lambda _line: None)
    started = time.monotonic()
    computed = run_phase1(world, decision_dates, phase1_parameters) if phase1 is None else phase1
    log(f"phase 1 (the legs): {len(computed.months)} months in {time.monotonic() - started:.1f}s")
    plans = plan_accounts(computed, world, parameters.portfolio_labels)
    log(f"account plans: {len(plans)} (factor x label) in {time.monotonic() - started:.1f}s")
    accounts: list[AccountStatistics] = []
    for plan in plans:
        presence = _row_presence(world, plan)
        window_has_terminal = any(
            terminal_event_session(plan, presence, name) is not None for name in plan.assets
        )
        for multiplier in parameters.cost_scenario_multipliers:
            # D55/D76: the three recovery fractions are ALWAYS published side by side. When the
            # window holds no terminal event the event list is byte-identical for every fraction,
            # so ONE simulation serves all three entries and the report says so
            # (``identical_by_construction``), instead of pretending to run three worlds.
            fractions = (
                parameters.recovery_fractions
                if window_has_terminal
                else parameters.recovery_fractions[:1]
            )
            for fraction in fractions:
                run = run_account(
                    plan,
                    world,
                    parameters,
                    multiplier=multiplier,
                    recovery_fraction=fraction,
                    precision=precision,
                    identical_by_construction=not window_has_terminal,
                )
                statistics = compute_statistics(run, precision=precision)
                # Release the engine's event log and the built scenario NOW, not when the next
                # account rebinds ``run``: the log is O(assets x sessions), so keeping it alive
                # through the next account's scenario build and simulation would add a whole
                # stale account to the peak (the statistics carry everything the report reads).
                del run
                accounts.append(statistics)
                if not window_has_terminal:
                    accounts.extend(
                        replace(
                            statistics,
                            recovery_fraction=other,
                            identical_by_construction=True,
                        )
                        for other in parameters.recovery_fractions[1:]
                    )
        log(
            f"{plan.factor} {plan.label}: {len(plan.months)} months, {len(plan.assets)} assets, "
            f"{len(plan.sessions)} sessions in {time.monotonic() - started:.1f}s"
        )
    return Phase2bResult(
        spec_sha256=parameters.spec_sha256,
        spec_status=parameters.spec_status,
        export_first_date=world.export_first_date,
        export_last_date=world.export_last_date,
        decision_dates=tuple(decision_dates),
        accounts=tuple(accounts),
        plans=plans,
        phases=("phase1_legs", "account_plans", "engine_accounts", "statistics"),
    )


# ---------------------------------------------------------------------------------------------
# Synthetic entry point: the hand fixture directory
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AccountFixtureBar:
    """One row of a runner account fixture ``bars.csv`` (decimal strings as written)."""

    security_id: str
    session: date
    open_usd: str
    close_usd: str
    volume: int
    dividend_usd: str | None


@dataclass(frozen=True)
class AccountFixtureInputs:
    """The INPUTS of a runner account fixture directory (nothing from files 01-06 is read)."""

    securities: tuple[str, ...]
    #: ``(security, session, declared volume)`` of every declared zero-OHLC row. The fixture
    #: declares the stated volume of a missing quote in ``00_inputs.yaml`` (``zero_ohlc_rows``);
    #: the ``bars.csv`` volume column carries the security's volume family instead, so the
    #: DECLARED volume is what decides ``no_trade`` (0) against ``unknown`` (> 0).
    zero_ohlc_volumes: tuple[tuple[str, date, int], ...]
    bars: tuple[AccountFixtureBar, ...]
    declared_splits: tuple[DeclaredSplit, ...]
    decision_dates: tuple[date, ...]
    account_session_first: date
    starting_cash: Fraction
    cost_bp_per_side_1x: Fraction
    cost_scenario_multipliers: tuple[int, ...]
    borrow_rate_per_session: Fraction
    recovery_fractions: tuple[Fraction, ...]
    split_events_accepted: tuple[tuple[str, date, int], ...]
    terminal_assets: tuple[str, ...]
    flat_exit_assets: tuple[str, ...]


def load_account_fixture_inputs(directory: Path) -> AccountFixtureInputs:
    """Parse ``00_inputs.yaml`` and ``bars.csv`` of a runner ACCOUNT fixture directory.

    Only the inputs are read: ``01_targets.yaml`` to ``06_boundary_attribution.yaml`` hold expected
    values and belong to the tests alone ([G p.8], the fixture SCHEMA section 1). The fixture's
    split table (``split_events_accepted``: ``asset`` / ``effective_date`` / ``ratio``) is injected
    (D78 U-R2/U-R3); every security is ``ordinary_common`` with no financial class.

    Raises:
        RunnerError: a missing input block, an unknown security or a non-integer split ratio.
    """
    import csv

    import yaml

    loaded: Any = yaml.safe_load((directory / "00_inputs.yaml").read_text(encoding="utf-8"))
    securities = tuple(sorted(str(entry["id"]) for entry in loaded["securities"]))
    known = set(securities)
    zero_ohlc: list[tuple[str, date, int]] = []
    for entry in loaded["securities"]:
        for session, volume in sorted((entry.get("zero_ohlc_rows") or {}).items()):
            zero_ohlc.append((str(entry["id"]), date.fromisoformat(str(session)), int(volume)))
    declared: list[DeclaredSplit] = []
    accepted: list[tuple[str, date, int]] = []
    for event in loaded.get("split_events_accepted", ()):
        asset = str(event["asset"])
        if asset not in known:
            raise RunnerError(f"declared split for unknown security {asset!r}")
        ratio = int(str(event["ratio"]))
        if ratio < 2:
            raise RunnerError(f"a declared split factor must be an int >= 2, got {ratio}")
        effective = date.fromisoformat(str(event["effective_date"]))
        declared.append(
            DeclaredSplit(
                security_id=asset, effective_date=effective, factor=ratio, kind="forward_split"
            )
        )
        accepted.append((asset, effective, ratio))
    entries = loaded.get("calendar", {}).get("decision_dates")
    if entries is None:
        raise RunnerError(f"{directory}: no decision dates in 00_inputs.yaml")
    dates = tuple(sorted(date.fromisoformat(str(item["decision_date"])) for item in entries))
    if "account_sessions_first" not in loaded:
        raise RunnerError(f"{directory}: no account_sessions_first in 00_inputs.yaml")
    values = loaded.get("calibration_values_used", {})
    bars: list[AccountFixtureBar] = []
    with (directory / "bars.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["id"] not in known:
                raise RunnerError(f"bar of undeclared security {row['id']!r}")
            dividend = row["dividend"].strip()
            bars.append(
                AccountFixtureBar(
                    security_id=row["id"],
                    session=date.fromisoformat(row["session"]),
                    open_usd=row["open"],
                    close_usd=row["close"],
                    volume=int(row["volume"]),
                    dividend_usd=dividend if dividend else None,
                )
            )
    scenarios = list(loaded.get("cost_scenarios", ()))
    terminal = loaded.get("terminal_events", ())
    flat_exit = loaded.get("flat_exit_input")
    return AccountFixtureInputs(
        securities=securities,
        zero_ohlc_volumes=tuple(zero_ohlc),
        bars=tuple(bars),
        declared_splits=tuple(declared),
        decision_dates=dates,
        account_session_first=date.fromisoformat(str(loaded["account_sessions_first"])),
        starting_cash=parse_exact(str(values.get("starting_cash", "1000000"))),
        cost_bp_per_side_1x=parse_exact(
            str(scenarios[0]["cost_bp_per_side"]) if scenarios else "10"
        ),
        cost_scenario_multipliers=(
            tuple(
                _as_int(item["multiplier"])
                for item in scenarios
                if str(item.get("label", "")) == COST_SCENARIO_LABEL
            )
            or (1,)
        ),
        borrow_rate_per_session=parse_exact(
            str(scenarios[0]["borrow_rate_per_session"]) if scenarios else "0.0025/252"
        ),
        recovery_fractions=tuple(
            parse_exact(str(value)) for value in values.get("recovery_fractions", ("1.0",))
        ),
        split_events_accepted=tuple(accepted),
        terminal_assets=tuple(sorted(str(item["asset"]) for item in terminal)),
        flat_exit_assets=((str(flat_exit["asset"]),) if isinstance(flat_exit, dict) else ()),
    )


def synthetic_account_world(
    inputs: AccountFixtureInputs, bars: Sequence[AccountFixtureBar] | None = None
) -> RunnerWorld:
    """The ``RunnerWorld`` of a runner ACCOUNT fixture, with its declared splits injected.

    Mirrors :func:`aiquant.runs.synthetic.synthetic_world` and adds the ``Open`` column the account
    path needs (the fill price of C02). A close of ``0`` is a zero-OHLC row: a missing quote
    (``no_trade`` for volume 0, else ``unknown`` with detail ``zero_ohlc_with_positive_volume``);
    every other row is usable. ``bars`` replaces the fixture rows (a prefix, a perturbation or a
    permutation); the securities and the declared split table are always those of ``inputs``.

    Raises:
        RunnerError: no bars at all.
    """
    rows = inputs.bars if bars is None else tuple(bars)
    if not rows:
        raise RunnerError("a synthetic account world needs at least one bar")
    key_of = {name: index + 1 for index, name in enumerate(inputs.securities)}
    name_of = {key: name for name, key in key_of.items()}
    declared_volumes = {
        (name, session): volume for name, session, volume in inputs.zero_ohlc_volumes
    }
    frame_rows: list[dict[str, Any]] = []
    for bar in rows:
        close = Decimal(bar.close_usd)
        open_px = Decimal(bar.open_usd)
        usable = close != 0
        if usable:
            reason: str | None = None
            detail: str | None = None
        else:
            # a declared zero-OHLC row states its own volume; without a declaration the bars.csv
            # volume decides (the runner fixture's rule)
            declared = declared_volumes.get((bar.security_id, bar.session))
            volume = bar.volume if declared is None else declared
            if volume == 0:
                reason, detail = "no_trade", "zero_ohlc_zero_volume"
            else:
                reason, detail = "unknown", "zero_ohlc_with_positive_volume"
        frame_rows.append(
            {
                "SimFinId": key_of[bar.security_id],
                "security_id": bar.security_id,
                "Date": bar.session,
                "Open": float(open_px),
                "Close": float(close),
                "Volume": bar.volume,
                "Dividend": (
                    None if bar.dividend_usd is None else float(Decimal(bar.dividend_usd))
                ),
                "quote_status": "ok" if usable else "missing",
                "missing_reason": reason,
                "missing_detail": detail,
            }
        )
    frame = pl.DataFrame(
        frame_rows,
        schema={
            "SimFinId": pl.Int64,
            "security_id": pl.Utf8,
            "Date": pl.Date,
            "Open": pl.Float64,
            "Close": pl.Float64,
            "Volume": pl.Int64,
            "Dividend": pl.Float64,
            "quote_status": pl.Utf8,
            "missing_reason": pl.Utf8,
            "missing_detail": pl.Utf8,
        },
    ).sort(["SimFinId", "Date"])
    detection = declared_split_detection(key_of, inputs.declared_splits)
    raw_close = reconstruct_raw_close(frame, detection)
    return RunnerWorld(
        bars=frame,
        raw_close=raw_close,
        keys=tuple(sorted(name_of)),
        name_of=name_of,
        type_decision=lambda _key, _day: (None, None),
        identifier_exclusion=dict.fromkeys(name_of),
        financial_class=lambda _key, _day: None,
        export_first_date=min(bar.session for bar in rows),
        export_last_date=max(bar.session for bar in rows),
        first_row_date=first_row_dates(frame),
        accepted_splits=accepted_splits_by_name(detection, name_of),
        accepted_split_events=accepted_split_events_by_name(detection, name_of),
    )


# ---------------------------------------------------------------------------------------------
# CLI (``python -m aiquant.runs.phase2b``, ``make runner-account``)
# ---------------------------------------------------------------------------------------------
def write_outputs(
    result: Phase2bResult,
    header: Mapping[str, Any],
    out_dir: Path,
    detail_dir: Path,
) -> dict[str, str]:
    """Build every artifact in memory first, then write them atomically; returns SHA-256 digests.

    The JSON and markdown report (committed aggregates) go to ``out_dir``, the per-session detail
    parquet (gitignored) to ``detail_dir``. Nothing is written if building any artifact fails.
    """
    from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic
    from aiquant.runs.report2b import build_report, detail_frame, render_markdown

    report = build_report(result, header)
    json_bytes = canonical_json(report).encode("utf-8")
    md_bytes = render_markdown(report).encode("utf-8")
    detail = detail_frame(result)
    detail_path = detail_dir / "account_daily.parquet"
    detail_dir.mkdir(parents=True, exist_ok=True)
    detail_tmp = detail_path.with_suffix(".parquet.tmp")
    try:
        detail.write_parquet(detail_tmp)
        detail_tmp.replace(detail_path)
    except BaseException:
        detail_tmp.unlink(missing_ok=True)
        raise
    write_atomic(out_dir / "account_performance.json", json_bytes)
    write_atomic(out_dir / "account_performance.md", md_bytes)
    return {
        "json": sha256_bytes(json_bytes),
        "md": sha256_bytes(md_bytes),
        "detail_rows": str(detail.height),
    }


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="a hand-fixture directory (synthetic run; exact arithmetic, never the real export)",
    )
    parser.add_argument("--normalized-root", type=Path, default=Path("data/normalized"))
    parser.add_argument("--version", default=None, help="release version (default: newest common)")
    parser.add_argument(
        "--sec-index", type=Path, default=Path("data/work/wp8/sec_submissions_index.json")
    )
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument(
        "--starting-cash",
        default=None,
        help="the account's starting cash (a scale-only runner parameter; [G p.9] fixes the "
        "weights, not the level)",
    )
    parser.add_argument("--out-dir", type=Path, default=Path("reports/runner"))
    parser.add_argument("--detail-dir", type=Path, default=Path("data/reports/runner"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the runner code or the spec is not committed",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the account path on the real export, or on a hand fixture with ``--fixture``."""
    args = _parser().parse_args(argv)
    started = time.monotonic()
    spec = load_frozen_calibration_spec(args.spec)  # D66/D81: before any data is touched
    given_cash = None if args.starting_cash is None else parse_exact_number(args.starting_cash)
    if args.fixture is not None:
        inputs = load_account_fixture_inputs(args.fixture)
        world = synthetic_account_world(inputs)
        decision_dates = inputs.decision_dates
        precision: Precision = PRECISION_EXACT
        header: dict[str, Any] = {
            "run_kind": "synthetic_fixture",
            "fixture_directory": args.fixture.as_posix(),
            "fixture_files_sha256": _fixture_digests(args.fixture),
            "reporting_mode": "the fixture's own aggregates (no release resolution)",
            "decision_dates": [day.isoformat() for day in decision_dates],
        }
        starting_cash = inputs.starting_cash if given_cash is None else given_cash
    else:
        from aiquant.runs.real import (
            build_real_world,
            cross_check_wp8_report,
            decision_dates_for,
            resolve_releases,
        )

        releases = resolve_releases(args.normalized_root, args.registry, args.version)
        world, sec_facts = build_real_world(
            releases,
            sec_index_path=args.sec_index,
            registry_path=args.registry,
            raw_root=args.raw_root,
        )
        # C02: the fill price is the raw OPEN of the execution session, which the phase-1 world's
        # close-oriented bar frame does not carry; the release does (see with_open_prices).
        world = with_open_prices(world, releases.paths["simfin_equity_bar"])
        decision_dates = tuple(decision_dates_for(world))
        precision = PRECISION_REAL
        header = {
            "run_kind": "real_data",
            "release_version": releases.version,
            "release_ids": dict(sorted(releases.release_ids.items())),
            "release_file_sha256": dict(sorted(releases.sha256.items())),
            "release_input_snapshot_ids": {
                table: list(ids) for table, ids in sorted(releases.input_snapshot_ids.items())
            },
            "run_manifest_data_version": releases.run_manifest_data_version,
            "sec_submissions_index_sha256": sha256_file(args.sec_index)[0],
            "fill_price_source": {
                "table": releases.release_ids["simfin_equity_bar"],
                "sha256": releases.sha256["simfin_equity_bar"],
                "column": "Open",
                "rule": "raw = Open x cumulative_split_factor at the C02 execution open",
            },
            **sec_facts,
            "decision_dates": [day.isoformat() for day in decision_dates],
        }
        starting_cash = DEFAULT_STARTING_CASH if given_cash is None else given_cash
    parameters = Phase2bParameters.from_spec(spec, starting_cash=starting_cash)
    phase1_parameters = Phase1Parameters.from_spec(spec)
    commit = code_commit(args.repo_root, allow_dirty=args.allow_dirty)
    header.update(
        {
            "code_commit": commit,
            "code_source_sha256": source_digest(Path(__file__).resolve().parents[1]),
            "calibration_spec": {
                "path": args.spec.as_posix(),
                "status": parameters.spec_status,
                "sha256": spec.sha256,
                "parameters_checked_against_code": [
                    {"path": path, "value": value} for path, value in parameters.checked.items()
                ],
            },
            "account": {
                "path": ACCOUNT_PATH_LABEL,
                "precision": precision,
                "starting_cash": fraction_text_large(starting_cash),
                "cost_scenario_multipliers": list(parameters.cost_scenario_multipliers),
                "cost_bp_per_side_1x": str(parameters.cost_bp_per_side_1x),
                "borrow_rate_per_session": fraction_text_large(parameters.borrow_rate_per_session),
                "recovery_fractions": [str(x) for x in parameters.recovery_fractions],
                "headline_selects_a_scenario": False,
            },
            "starting_cash_note": (
                "starting_cash is a scale-only runner parameter, not a frozen spec value "
                "(escalation E-4 of specs/runner_phase2b_design.md)"
            ),
        }
    )
    _say(f"spec {parameters.spec_status}; code commit {commit}; precision {precision}")
    phase1 = run_phase1(world, decision_dates, phase1_parameters)
    if args.fixture is None:
        header["wp8_cross_check"] = cross_check_wp8_report(
            Path("reports/wp8/universe_counts.json"),
            phase1,
            release_ids=header["release_ids"],
            spec_sha256=spec.sha256,
        )
    result = run_phase2b(
        world,
        decision_dates,
        phase1_parameters,
        parameters,
        precision=precision,
        progress=_say,
        phase1=phase1,
    )
    hashes = write_outputs(result, header, args.out_dir, args.detail_dir)
    _say(
        f"accounts={len(result.accounts)} elapsed={time.monotonic() - started:.1f}s\n"
        f"account_performance.json sha256={hashes['json']}\n"
        f"account_performance.md sha256={hashes['md']}\n"
        f"account_daily.parquet rows={hashes['detail_rows']}"
    )
    return 0


def _fixture_digests(directory: Path) -> dict[str, str]:
    """SHA-256 of every fixture file except the manifest itself (immutability evidence)."""
    import hashlib

    out: dict[str, str] = {}
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.name != "MANIFEST.sha256":
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
