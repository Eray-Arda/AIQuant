"""The PB5 input contract: daily/hourly panels, the PD6/D86 window rule and the D113(b) precision.

Guide basis: [G p.16] (the three baselines), [G p.7] (missing is not zero; the reason vocabulary),
[G p.17] (bars, funding, fills), [G p.19] (caps), [G p.35] (the frozen parameters).
Plan ``docs/plan_phase0b.md`` (FROZEN, D82) PB5 with PD2/PD6/PD9/PD11/PD20/PD21/PD22/PD23/PD27 and
the decision-log readings D98 (settlement mark), D99 (matched carry quantity), D102 (turnover basis,
caps order, root-365 population n=30 scalar) and **D113(b)** (production target-weight precision).

This module holds no baseline rule: it holds the data the rules read (daily bars, hourly fill/mark
bars, realized funding settlements, instrument terms and the frozen parameters) plus the exact
window and precision helpers every baseline shares. Everything on a decision path is exact
(exact :class:`~fractions.Fraction`, or the ledger's
:class:`~aiquant.crypto.ledger.radical.Radical` when a square root is kept).
"""

from __future__ import annotations

import csv
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import yaml

from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.inputs import HOUR, LedgerParameters, floor_to_hour, format_instant
from aiquant.crypto.ledger.radical import Radical, square_root_reading
from aiquant.crypto.spec import DEFAULT_SPEC_PATH, CryptoSpec
from aiquant.storage.reasons import MissingReason

__all__ = [
    "DAILY_HOURS",
    "EXACT_SIZING_DIGITS",
    "PRODUCTION_SIGNIFICANT_DIGITS",
    "PUBLISHED_DIGITS",
    "SETTLEMENT_HOLE_REASON",
    "BaselineInputs",
    "BaselineParameters",
    "DailyBar",
    "FundingRow",
    "HourlyBar",
    "InstrumentTerms",
    "NestedRoot",
    "ReturnWindow",
    "SettlementLedger",
    "SettlementMarkRead",
    "TargetPrecision",
    "arithmetic_return",
    "compounded_return",
    "fill_instant_utc",
    "load_daily_bars_csv",
    "load_funding_csv",
    "load_hourly_bars_csv",
    "load_instruments_yaml",
    "return_window",
    "settlement_mark_read",
    "significant_decimal_text",
    "usable_closes",
    "window_days",
]

#: A complete UTC day carries exactly 24 hourly bars (PD2/PD23).
DAILY_HOURS: Final = 24

#: D113(b): production target weights are rounded to this many significant decimal digits before
#: quantity sizing. The fixtures keep exact values; every record states the precision it used.
PRODUCTION_SIGNIFICANT_DIGITS: Final = 12

#: Working precision of the decimal conversion for the significant-digit rounding (the kept surds
#: are published at 25 digits; 60 leaves a wide margin before a 12-digit rounding boundary).
_WORKING_PRECISION: Final = 60

#: The precision at which an *irrational* target weight is evaluated for quantity sizing on the
#: exact fixture path: the weight itself is published exactly (as a surd), and the sizing evaluation
#: is far below the lot step (the fixtures publish the distance to the nearest lot multiple).
EXACT_SIZING_DIGITS: Final = 60

#: The published decimal width (PB4's convention, kept for cross-fixture comparability).
PUBLISHED_DIGITS: Final = 25

#: The [G p.7] reason-code vocabulary (never a substitute for a value).
REASON_CODES: Final = frozenset(reason.value for reason in MissingReason)


def _instant_text(instant: datetime) -> str:
    return format_instant(instant)


# ------------------------------------------------------------------------------------- precision
@dataclass(frozen=True)
class TargetPrecision:
    """The D113(b) precision of a target weight before quantity sizing.

    ``significant_digits`` is ``None`` on the fixture path (the target weights are kept **exact** -
    they are published as exact fractions and surds - and only an irrational weight's *sizing
    evaluation* is taken to :data:`EXACT_SIZING_DIGITS`, far below the lot step) and 12 in
    production (:data:`PRODUCTION_SIGNIFICANT_DIGITS`, D113(b)). :meth:`quantize` is the single
    place a weight loses exactness; every record states :attr:`text`.
    """

    significant_digits: int | None = None

    def __post_init__(self) -> None:
        if self.significant_digits is not None and self.significant_digits < 1:
            raise InputError("a precision needs at least one significant digit")

    @classmethod
    def exact(cls) -> TargetPrecision:
        """The exact path: exact target weights, the sizing evaluation at 60 digits (fixtures)."""
        return cls(None)

    @classmethod
    def production(cls) -> TargetPrecision:
        """The declared engineering precision of a real-data run (D113(b): 12 digits)."""
        return cls(PRODUCTION_SIGNIFICANT_DIGITS)

    @property
    def text(self) -> str:
        """A one-line statement of the precision, for every record and the report header."""
        if self.significant_digits is None:
            return (
                "exact target weights (fractions and surds, no rounding of the published weight); "
                f"an irrational weight's quantity sizing is evaluated at {EXACT_SIZING_DIGITS} "
                "significant decimal digits (the fixture path, D113(b))"
            )
        # the production record also states the radical selection (radical.square_root_reading,
        # D129): a real archive's variances are beyond exact factorisation, a fixture's are not
        return (
            f"exact arithmetic where the algebra permits, rounded to {self.significant_digits} "
            "significant decimal digits before quantity sizing (declared engineering precision, "
            f"D113(b)); {square_root_reading()}"
        )

    def quantize(self, value: Fraction | Radical) -> Fraction:
        """The value this precision hands to the sizer, as an exact :class:`Fraction`."""
        digits = self.significant_digits
        if isinstance(value, Fraction):
            if value == 0 or digits is None:
                return value
            return _round_significant(_decimal_of_fraction(value), digits)
        if value.coefficient == 0:
            return value.rational
        with localcontext() as context:
            context.prec = _WORKING_PRECISION
            evaluated = _decimal_of_radical(value)
            if digits is None:
                return _round_significant(evaluated, EXACT_SIZING_DIGITS)
            return _round_significant(evaluated, digits)


def _decimal_of_fraction(value: Fraction) -> Decimal:
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        return Decimal(value.numerator) / Decimal(value.denominator)


def _decimal_of_radical(value: Radical) -> Decimal:
    """``rational + coefficient.sqrt(radicand)`` at the working precision."""
    coefficient = _decimal_of_fraction(value.coefficient)
    radicand = value.radicand
    root = (
        _decimal_of_fraction(Fraction(radicand.numerator))
        / _decimal_of_fraction(Fraction(radicand.denominator))
    ).sqrt()
    return _decimal_of_fraction(value.rational) + coefficient * root


def _round_significant(value: Decimal, digits: int) -> Fraction:
    """``value`` rounded to ``digits`` significant digits (ROUND_HALF_EVEN, power-of-ten exact)."""
    if value == 0:
        return Fraction(0)
    quantum = Decimal(1).scaleb(value.adjusted() - (digits - 1))
    return Fraction(value.quantize(quantum, rounding=ROUND_HALF_EVEN))


@dataclass(frozen=True)
class NestedRoot:
    """``sqrt(square)`` where ``square`` is a two-term surd (E-PB5-3's case).

    After the instrument cap binds, the trend book mixes a rational weight with radical weights
    sharing one radicand, so the realized portfolio variance is ``P + Q.sqrt(R)`` and the realized
    annualized volatility - its square root - is a **nested** radical that no single-radical form
    can express. The fixtures publish it as a 25-significant-digit decimal beside its exact form;
    this type carries both (a record, never a decision input).
    """

    square: Fraction | Radical

    def __post_init__(self) -> None:
        if isinstance(self.square, Fraction):
            if self.square < 0:
                raise InputError("a nested root needs a non-negative square")
            return
        if self.square.sign < 0:
            raise InputError("a nested root needs a non-negative square")

    def decimal(self, digits: int = PUBLISHED_DIGITS) -> str:
        """The root as a ``digits``-significant-digit decimal (evaluated, never used to decide)."""
        with localcontext() as context:
            context.prec = _WORKING_PRECISION
            if isinstance(self.square, Fraction):
                value = _decimal_of_fraction(self.square)
            else:
                value = _decimal_of_radical(self.square)
            return _decimal_text(value.sqrt(), digits)

    @property
    def exact_form(self) -> str:
        """The exact form as text (``"sqrt(P + Q*sqrt(R))"``), for the record."""
        if isinstance(self.square, Fraction):
            return f"sqrt({self.square})"
        return (
            f"sqrt({self.square.rational} + {self.square.coefficient}*sqrt({self.square.radicand}))"
        )

    def as_mapping(self) -> Mapping[str, str]:
        """The fixture's nested-root node: the decimal, its exactness flag and the exact form."""
        return MappingProxyType(
            {"decimal": self.decimal(), "decimal_is_exact": "false", "exact_form": self.exact_form}
        )


def significant_decimal_text(value: Fraction | Radical, digits: int = PUBLISHED_DIGITS) -> str:
    """The value as a ``digits``-significant-digit decimal (never for a decision; for records)."""
    if isinstance(value, Fraction):
        if value == 0:
            return "0"
        with localcontext() as context:
            context.prec = _WORKING_PRECISION
            return _decimal_text(_decimal_of_fraction(value), digits)
    if value.coefficient == 0:
        return significant_decimal_text(value.rational, digits)
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        return _decimal_text(_decimal_of_radical(value), digits)


def _decimal_text(value: Decimal, digits: int) -> str:
    """The rounded decimal's fixed-point text (the record's published form)."""
    if value == 0:
        return "0"
    quantum = Decimal(1).scaleb(value.adjusted() - (digits - 1))
    return format(value.quantize(quantum, rounding=ROUND_HALF_EVEN), "f")


# ----------------------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class DailyBar:
    """One derived UTC daily bar (PD2) with its PD23 usability verdict.

    ``usable`` is ``24/24`` complete hours and a positive close; ``reason`` carries the [G p.7]
    code of an unusable bar (``no_trade`` for a zero-volume day, ``outage``/``terminated``/... as
    classified by the source). A zero-volume day is stale but its return is a **genuine zero**
    (PD23), which is why ``reason`` and ``usable`` are separate facts.
    """

    instrument_id: str
    day_utc: date
    close_usd: Fraction
    quote_volume_usd: Fraction
    hours_present: int
    usable: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.hours_present < 0 or self.hours_present > DAILY_HOURS:
            raise InputError(
                f"{self.instrument_id} {self.day_utc}: hours_present must be in 0..24, got "
                f"{self.hours_present}"
            )
        if self.usable and self.hours_present != DAILY_HOURS:
            raise InputError(
                f"{self.instrument_id} {self.day_utc}: a usable daily bar needs 24/24 hours "
                f"(got {self.hours_present})"
            )
        if self.usable and self.close_usd <= 0:
            raise InputError(
                f"{self.instrument_id} {self.day_utc}: a usable daily bar needs a positive close"
            )
        if not self.usable and self.reason is None:
            raise InputError(
                f"{self.instrument_id} {self.day_utc}: an unusable daily bar needs a [G p.7] "
                "reason code"
            )
        if self.reason is not None and self.reason not in REASON_CODES:
            raise InputError(
                f"{self.instrument_id} {self.day_utc}: unknown reason code {self.reason!r}"
            )


@dataclass(frozen=True)
class HourlyBar:
    """One hourly bar: the PD20 fill read (``open_usd``) and the mark read (same fields).

    The PB5 fixture world's marks equal its trade prices (its SCHEMA R-6), so one type serves both;
    a real-data run supplies the trade bar for the fill and the ``markPriceKlines`` bar for a
    settlement mark read (D98 reads ``open_usd``).
    """

    instrument_id: str
    open_time_utc: datetime
    close_time_utc: datetime
    open_usd: Fraction
    close_usd: Fraction
    quote_volume_usd: Fraction
    kind: str = ""

    def __post_init__(self) -> None:
        if self.close_time_utc <= self.open_time_utc:
            raise InputError(
                f"{self.instrument_id}: the hourly bar at "
                f"{_instant_text(self.open_time_utc)} does not close after it opens"
            )
        if self.open_usd <= 0 or self.close_usd <= 0:
            raise InputError(
                f"{self.instrument_id}: a positive price is required at "
                f"{_instant_text(self.open_time_utc)}"
            )


@dataclass(frozen=True)
class FundingRow:
    """One realized funding settlement ([G p.13]: an outcome, never a forecast).

    ``rate_decimal`` is the signed rate in decimals after the exactly-once percent conversion
    (plan rule 6); ``calc_time_utc`` is the venue's settlement time, 1 ms artefacts already floored
    to the hour (D98/PB1). The settlement **mark** is not stored here: it is read from the mark
    series at the settlement instant (:func:`settlement_mark_read`).
    """

    instrument_id: str
    calc_time_utc: datetime
    interval_hours: int
    rate_decimal: Fraction

    def __post_init__(self) -> None:
        if self.interval_hours <= 0:
            raise InputError(f"{self.instrument_id}: a funding interval must be positive")
        if self.calc_time_utc != floor_to_hour(self.calc_time_utc):
            raise InputError(
                f"{self.instrument_id}: a settlement time must be floored to the hour "
                f"({_instant_text(self.calc_time_utc)})"
            )


@dataclass(frozen=True)
class InstrumentTerms:
    """The metadata a baseline needs (PB2's instrument master rows, [G p.14])."""

    instrument_id: str
    symbol: str
    lot_step: Fraction
    min_notional_usd: Fraction
    is_spot: bool = False
    funding_interval_hours: int | None = None

    def __post_init__(self) -> None:
        if self.lot_step <= 0:
            raise InputError(f"{self.instrument_id}: a lot step must be positive")
        if self.min_notional_usd < 0:
            raise InputError(f"{self.instrument_id}: a minimum notional cannot be negative")


_PARAMETER_PATHS: Final = {
    "trend_lookback_days": "baselines.trend_lookback_days",
    "trend_signal": "baselines.trend_signal",
    "trend_zero_signal_action": "baselines.trend_zero_signal_action",
    "trend_sizing": "baselines.trend_sizing",
    "trend_execution": "baselines.trend_execution",
    "trend_warmup": "baselines.trend_warmup",
    "incomplete_signal_window_action": "baselines.incomplete_signal_window_action",
    "no_lookback_selection_in_0b": "baselines.no_lookback_selection_in_0b",
    "xsmom_lookback_days": "baselines.xsmom_lookback_days",
    "xsmom_leg_weights": "baselines.xsmom_leg_weights",
    "xsmom_min_instruments_per_leg": "baselines.xsmom_min_instruments_per_leg",
    "xsmom_rebalance": "baselines.xsmom_rebalance",
    "xsmom_deducts_fees_and_funding": "baselines.xsmom_deducts_fees_and_funding",
    "xsmom_no_cost_output_retained": "baselines.xsmom_no_cost_output_retained",
    "xsmom_label": "baselines.xsmom_label",
    "carry_condition": "baselines.carry_condition",
    "carry_condition_window_hours": "baselines.carry_condition_window_hours",
    "carry_condition_boundary": "baselines.carry_condition_boundary",
    "carry_condition_forecasts_nothing": "baselines.carry_condition_forecasts_nothing",
    "carry_return_denominator": "risk.carry_return_denominator",
    "carry_research_framing": "baselines.carry_research_framing",
    "baseline_fill_instant": "accounting.baseline_fill_instant",
    "no_fill_at_the_signal_price": "accounting.no_fill_at_the_signal_price",
    "starting_equity_usd": "risk.starting_equity_usd",
    "target_gross_exposure_max": "risk.target_gross_exposure_max",
    "instrument_weight_max": "risk.instrument_weight_max",
    "trend_volatility_target_annualized": "risk.trend_volatility_target_annualized",
    "trend_volatility_covariance_window_days": "risk.trend_volatility_covariance_window_days",
    "total_bp_per_side": "costs.total_bp_per_side",
    "cost_scenario_multipliers": "costs.cost_scenario_multipliers",
    "venue_benchmark_membership": "comparators.venue_benchmark_membership",
    "venue_benchmark_label": "comparators.venue_benchmark_label",
    "reason_codes": "missing_data.reason_codes",
}

#: The spec **sentence** rows the carry capital constants are the arithmetic of (PD16 v2/D84).
CARRY_SPEC_TEXT: Final[Mapping[str, str]] = MappingProxyType(
    {
        "risk.carry_spot_leg_notional": "0.5E",
        "risk.carry_derivative_collateral": (
            "0.65E (1.3 x the short leg notional, held separately and never netted for margin)"
        ),
        "risk.carry_total_committed_capital": (
            "1.15E (0.5E spot + 0.65E collateral), no borrowed capital"
        ),
        "risk.carry_return_denominator": (
            "total_committed_capital_1.15E_identical_across_returns_sharpe_drawdown_and_turnover"
        ),
    }
)


@dataclass(frozen=True)
class BaselineParameters:
    """The frozen parameters of the three baselines, each with its dotted spec path.

    ``ledger`` carries the numbers PB5 shares with the ledger (starting equity, gross target,
    instrument cap, cost scenario, trend volatility target, covariance window); the baseline-only
    numbers are read here. The carry capital fractions are frozen project defaults recorded in the
    spec as *sentences* (``risk.carry_spot_leg_notional`` "0.5E",
    ``risk.carry_derivative_collateral`` "0.65E (1.3 x ...)",
    ``risk.carry_total_committed_capital`` "1.15E (...)"): the code constants
    below are their arithmetic consequence and :data:`CARRY_SPEC_TEXT` pins the sentence a spec
    change would have to keep (a unit test compares the live spec against it, so drift fails loudly
    instead of silently re-pricing the carry).
    """

    ledger: LedgerParameters
    trend_lookback_days: int
    xsmom_lookback_days: int
    xsmom_min_instruments_per_leg: int
    carry_window_hours: int
    spec_path: str
    spec_status: str
    spec_sha256: str
    #: The carry capital structure of PD16 v2/D84, in units of the starting equity.
    carry_spot_fraction: Fraction = Fraction(1, 2)
    carry_collateral_multiple: Fraction = Fraction(13, 10)
    carry_design_capital_fraction: Fraction = Fraction(115, 100)
    #: The xsmom leg weight ([G p.16]: +0.5 top quintile, -0.5 bottom quintile).
    xsmom_leg_weight: Fraction = Fraction(1, 2)
    #: D113(b): the precision applied before quantity sizing (production) or exact (fixtures).
    precision: TargetPrecision = field(default_factory=TargetPrecision.production)
    citation_paths: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(dict(_PARAMETER_PATHS))
    )

    def __post_init__(self) -> None:
        if self.trend_lookback_days < 2:
            raise InputError("the trend lookback needs at least two returns")
        if self.xsmom_lookback_days < 2:
            raise InputError("the xsmom lookback needs at least two returns")
        if self.xsmom_min_instruments_per_leg < 1:
            raise InputError("the per-leg minimum must be at least one instrument")
        if self.carry_window_hours % 24 != 0:
            raise InputError(
                "the PD19 carry window is a whole number of days (168 completed hours)"
            )
        if self.xsmom_leg_weight <= 0 or self.xsmom_leg_weight > Fraction(1, 2):
            raise InputError("a leg weight must be in (0, 0.5] ([G p.19]: each side at most 0.5)")

    @property
    def starting_equity_usd(self) -> Fraction:
        """PD21 starting equity (a level only: every reported series is a return)."""
        return self.ledger.starting_equity_usd

    @property
    def trend_closes_required(self) -> int:
        """PD22: 90 returns need 91 closes (warm-up in complete daily bars)."""
        return self.trend_lookback_days + 1

    @property
    def xsmom_closes_required(self) -> int:
        """PD22: 30 returns need 31 closes."""
        return self.xsmom_lookback_days + 1

    @classmethod
    def from_spec(
        cls,
        spec: CryptoSpec,
        *,
        spec_path: Path | str = DEFAULT_SPEC_PATH,
        precision: TargetPrecision | None = None,
    ) -> BaselineParameters:
        """Read every baseline parameter from the frozen crypto spec (the loader's status only).

        Raises:
            InputError: a path is missing or carries the wrong type (the message names the path).
        """
        # a missing ledger parameter names its own path; the baseline rows are read below
        ledger = LedgerParameters.from_spec(spec)

        def integer(path: str) -> int:
            try:
                raw = spec.value(path)
            except KeyError as exc:  # pragma: no cover - the frozen spec always carries the row
                raise InputError(f"specs/crypto_spec.yaml: {path} is missing ({exc})") from None
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise InputError(f"specs/crypto_spec.yaml: {path} must be an integer, got {raw!r}")
            return raw

        return cls(
            ledger=ledger,
            trend_lookback_days=integer("baselines.trend_lookback_days"),
            xsmom_lookback_days=integer("baselines.xsmom_lookback_days"),
            xsmom_min_instruments_per_leg=integer("baselines.xsmom_min_instruments_per_leg"),
            carry_window_hours=integer("baselines.carry_condition_window_hours"),
            spec_path=str(spec_path),
            spec_status=str(spec.value("metadata.status")),
            spec_sha256=spec.sha256,
            precision=precision if precision is not None else TargetPrecision.production(),
        )


#: The dotted spec paths every PB5 baseline parameter is read from (a missing path is a failure).
@dataclass(frozen=True)
class BaselineInputs:
    """Everything the three baselines read: panels, funding, terms, the PB2 universe, parameters.

    ``eligibility`` maps each 00:00 UTC decision day to the **PB2 ledger's eligible ids** at that
    decision (R-1: the baselines rank and trade that universe and never re-decide it). A decision
    day absent from the mapping is an error at read time, never an empty universe.
    """

    daily_bars: Mapping[str, tuple[DailyBar, ...]]
    hourly_bars: Mapping[str, tuple[HourlyBar, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    #: The hourly MARK series (``markPriceKlines``): the D98 settlement-mark read. Empty for a world
    #: whose mark tape is its daily closes (:attr:`mark_source` ``daily``).
    mark_bars: Mapping[str, tuple[HourlyBar, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    funding: Mapping[str, tuple[FundingRow, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    terms: Mapping[str, InstrumentTerms] = field(default_factory=lambda: MappingProxyType({}))
    eligibility: Mapping[date, tuple[str, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    parameters: BaselineParameters | None = None
    #: How a settlement mark is read (D98). ``hourly`` is the real-data rule: the open of the
    #: hourly MARK bar whose ``open_time`` is the settlement time floored to the hour
    #: (``markPriceKlines``). ``daily`` is the minimal fixture world's convention (its SCHEMA R-6:
    #: marks equal the trade closes, published as daily bars only), where the settlement day's daily
    #: close is the mark. A real run never uses ``daily``, so a missing mark there stays a failure.
    #: The archive's DECLARED coverage per instrument: the set of ``(year, month)`` periods the
    #: klines manifest carries an entry for. It is what separates a venue no-trade day (the month
    #: is archived, the day simply has no rows - the D106 documented holes) from an ACQUISITION
    #: hole (no entry at all), which refuses. Empty = not declared (the fixture worlds' complete
    #: tapes), and then a missing day is treated as an acquisition hole: never masked.
    archive_periods: Mapping[str, frozenset[tuple[int, int]]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    mark_source: str = "hourly"

    def __post_init__(self) -> None:
        for instrument_id, bars in self.daily_bars.items():
            days = [bar.day_utc for bar in bars]
            if any(later <= earlier for earlier, later in pairwise(days)):
                raise InputError(f"{instrument_id}: duplicate or unsorted daily bars")
        for instrument_id, rows in self.funding.items():
            times = [row.calc_time_utc for row in rows]
            if any(later <= earlier for earlier, later in pairwise(times)):
                raise InputError(f"{instrument_id}: duplicate or unsorted funding settlements")
        if self.mark_source not in {"hourly", "daily"}:
            raise InputError(f"unknown mark source {self.mark_source!r}")
        for day in self.eligibility:
            if day != datetime(day.year, day.month, day.day).date():
                raise InputError(f"{day}: an eligibility day must be a calendar day")
            if not self.eligibility[day]:
                raise InputError(f"{day}: an empty eligible set is never a universe")

    # -- accessors ------------------------------------------------------------------------------
    def days(self, instrument_id: str) -> tuple[date, ...]:
        """The covered calendar days of one instrument, ascending."""
        return tuple(bar.day_utc for bar in self.daily_bars.get(instrument_id, ()))

    def daily_bar(self, instrument_id: str, day: date) -> DailyBar | None:
        """The daily bar of one instrument and day, or ``None`` when the day has no bar."""
        bars = self.daily_bars.get(instrument_id)
        if not bars:
            return None
        days = [bar.day_utc for bar in bars]
        position = bisect_left(days, day)
        if position < len(bars) and bars[position].day_utc == day:
            return bars[position]
        return None

    def hourly_bar(self, instrument_id: str, open_time_utc: datetime) -> HourlyBar | None:
        """The hourly bar that OPENS at the instant (the D98/PD20 read), or ``None``."""
        bars = self.hourly_bars.get(instrument_id)
        if not bars:
            return None
        times = [bar.open_time_utc for bar in bars]
        position = bisect_left(times, open_time_utc)
        if position < len(bars) and bars[position].open_time_utc == open_time_utc:
            return bars[position]
        return None

    def funding_rows(self, instrument_id: str) -> tuple[FundingRow, ...]:
        """The realized settlements of one instrument, ascending."""
        return self.funding.get(instrument_id, ())

    def terms_of(self, instrument_id: str) -> InstrumentTerms:
        """The instrument's metadata.

        Raises:
            InputError: the instrument has no declared terms (a fill would need a lot step).
        """
        try:
            return self.terms[instrument_id]
        except KeyError:
            raise InputError(f"{instrument_id}: no instrument terms declared") from None

    def eligible_on(self, decision_day: date) -> tuple[str, ...]:
        """The PB2 eligible set at one decision.

        Raises:
            InputError: the decision day is not in the eligibility table (never an empty set).
        """
        try:
            return self.eligibility[decision_day]
        except KeyError:
            raise InputError(
                f"{decision_day.isoformat()}: no PB2 eligible set declared for this decision "
                "(the universe is an input, R-1)"
            ) from None

    def decision_days(self) -> tuple[date, ...]:
        """The declared decision days, ascending."""
        return tuple(sorted(self.eligibility))

    @property
    def parameters_or_raise(self) -> BaselineParameters:
        """The parameters (a run without them cannot size or price anything)."""
        if self.parameters is None:
            raise InputError("a baseline run needs the frozen parameters (BaselineParameters)")
        return self.parameters


# ---------------------------------------------------------------------------------- window rules
@dataclass(frozen=True)
class ReturnWindow:
    """The trailing ``days`` daily returns ending the day before a decision (PD6/D86/PD22).

    ``returns`` is ``None`` for an incomplete window (a gap, an unusable bar or a pre-listing day):
    the instrument is SKIPPED for that decision, never made ineligible (PD22). ``missing_days`` and
    ``reason_code`` record **why** (missing is never zero), and ``usable_closes`` counts the closes
    the window could see so the PD22 warm-up is checkable.
    """

    instrument_id: str
    decision_day: date
    days: int
    returns: tuple[Fraction, ...] | None
    missing_days: tuple[date, ...] = ()
    reason_code: str | None = None
    usable_closes: int = 0

    @property
    def complete(self) -> bool:
        """True iff every slot of the window is present and usable."""
        return self.returns is not None

    @property
    def compounded(self) -> Fraction | None:
        """The compounded cumulative return ``prod(1 + r) - 1`` (the primary reading, E-PB5-5)."""
        return None if self.returns is None else compounded_return(self.returns)

    @property
    def arithmetic(self) -> Fraction | None:
        """The arithmetic sum of the same returns (the labelled alternative reading)."""
        return None if self.returns is None else arithmetic_return(self.returns)


def window_days(decision_day: date, days: int) -> tuple[date, ...]:
    """The ``days`` UTC days whose returns a window ending the day before the decision uses."""
    if days < 1:
        raise InputError("a window needs at least one day")
    return tuple(decision_day - timedelta(days=offset) for offset in range(days, 0, -1))


def usable_closes(inputs: BaselineInputs, instrument_id: str, decision_day: date) -> int:
    """How many usable daily closes exist strictly before the decision (PD22's warm-up count)."""
    bars = inputs.daily_bars.get(instrument_id, ())
    return sum(1 for bar in bars if bar.usable and bar.day_utc < decision_day)


def return_window(
    inputs: BaselineInputs, instrument_id: str, decision_day: date, days: int
) -> ReturnWindow:
    """The trailing daily return window at a 00:00 UTC decision (PD6/D86/PD22/PD23).

    The window is the returns of days ``(decision_day - days) .. (decision_day - 1)``; each return
    needs the two usable closes of consecutive days. A day whose bar is absent, unusable or
    pre-listing is a missing slot: the window is incomplete (``returns is None``), the first
    offending day's [G p.7] reason code is recorded, and the caller skips the instrument (PD22).
    """
    if days < 1:
        raise InputError("a return window needs at least one day")
    target_days = window_days(decision_day, days)
    closes: dict[date, Fraction] = {}
    missing: list[date] = []
    reason: str | None = None
    for day in (decision_day - timedelta(days=days + 1), *target_days):
        bar = inputs.daily_bar(instrument_id, day)
        if bar is None:
            missing.append(day)
            if reason is None:
                reason = (
                    MissingReason.PRE_LISTING.value
                    if not _has_bar_before(inputs, instrument_id, day)
                    else MissingReason.UNKNOWN.value
                )
            continue
        if not bar.usable:
            missing.append(day)
            if reason is None:
                reason = bar.reason
            continue
        closes[day] = bar.close_usd
    count = usable_closes(inputs, instrument_id, decision_day)
    if missing:
        return ReturnWindow(
            instrument_id=instrument_id,
            decision_day=decision_day,
            days=days,
            returns=None,
            missing_days=tuple(missing),
            reason_code=reason,
            usable_closes=count,
        )
    first = decision_day - timedelta(days=days + 1)
    returns = tuple(closes[day] / closes[day - timedelta(days=1)] - 1 for day in target_days)
    if first not in closes:  # pragma: no cover - the completeness loop above guarantees it
        raise InputError(f"{instrument_id}: the window base close at {first} is missing")
    return ReturnWindow(
        instrument_id=instrument_id,
        decision_day=decision_day,
        days=days,
        returns=returns,
        usable_closes=count,
    )


def _has_bar_before(inputs: BaselineInputs, instrument_id: str, day: date) -> bool:
    """True iff the instrument has any bar strictly before ``day`` (pre_listing vs a later gap)."""
    return any(bar.day_utc < day for bar in inputs.daily_bars.get(instrument_id, ()))


def compounded_return(returns: Sequence[Fraction]) -> Fraction:
    """``prod(1 + r) - 1`` exactly (the primary reading of "cumulative return", E-PB5-5)."""
    product = Fraction(1)
    for value in returns:
        product *= 1 + value
    return product - 1


def arithmetic_return(returns: Sequence[Fraction]) -> Fraction:
    """The arithmetic sum of the same returns (the published alternative reading)."""
    return sum(returns, Fraction(0))


# ----------------------------------------------------------------------------------- D98 marks
@dataclass(frozen=True)
class SettlementMarkRead:
    """A settlement's mark under D98 (primary) and the superseded D86 sentence (alternative)."""

    instrument_id: str
    settlement_instant_utc: datetime
    venue_mark_usd: Fraction
    previous_close_mark_usd: Fraction

    @property
    def readings_agree(self) -> bool:
        """True iff both readings give the same mark (the fixture publishes both)."""
        return self.venue_mark_usd == self.previous_close_mark_usd


def settlement_mark_read(
    inputs: BaselineInputs,
    instrument_id: str,
    settlement_instant_utc: datetime,
    *,
    allow_missing: bool = False,
) -> SettlementMarkRead | None:
    """Read the settlement mark ([G p.17], D98 primary, D86 alternative).

    D98: the venue's published mark is the **open** of the hourly mark bar whose ``open_time``
    equals the settlement time floored to the hour. D86 (superseded, published as a labelled
    alternative for the class-(ii) sensitivity): the close of the bar ending at that instant.

    ``allow_missing`` implements the class-13 decision's residual branch: the venue's mark tape
    genuinely does not carry the hour (neither the monthly nor the daily file - the class-13
    re-acquisition filled everything the venue publishes), so the settlement is SKIPPED and
    recorded by the caller's ledger ([G p.7]: missing is never zero - the funding series and the
    report publish the hole and the coverage). The default keeps the D98 discipline: a caller with
    no ledger refuses rather than values a settlement at a guessed mark.

    Raises:
        InputError: the mark bar at the floored hour is missing and ``allow_missing`` is false (the
            venue's number is never guessed; a coverage failure is PB2's PD26 matter, not a
            fill-in).
    """
    floored = floor_to_hour(settlement_instant_utc)
    bar = _mark_bar(inputs, instrument_id, floored)
    if bar is None:
        daily = (
            inputs.daily_bar(instrument_id, settlement_instant_utc.date())
            if inputs.mark_source == "daily"
            else None
        )
        if daily is None or not daily.usable:
            if allow_missing:
                return None
            raise InputError(
                f"{instrument_id}: no mark bar opens at {_instant_text(floored)} "
                f"(settlement {_instant_text(settlement_instant_utc)}): the settlement mark "
                "cannot be read and is never guessed (D98)"
            )
        return SettlementMarkRead(
            instrument_id=instrument_id,
            settlement_instant_utc=settlement_instant_utc,
            venue_mark_usd=daily.close_usd,
            previous_close_mark_usd=daily.close_usd,
        )
    previous = _mark_bar(inputs, instrument_id, floored - HOUR)
    previous_close = previous.close_usd if previous is not None else bar.open_usd
    return SettlementMarkRead(
        instrument_id=instrument_id,
        settlement_instant_utc=settlement_instant_utc,
        venue_mark_usd=bar.open_usd,
        previous_close_mark_usd=previous_close,
    )


#: The [G p.7] reason code of a settlement the venue's mark tape does not carry (class-13 decision:
#: the feed published no bar for that hour - a publication hole, recorded, never a guessed value).
SETTLEMENT_HOLE_REASON: Final = "outage"


@dataclass
class SettlementLedger:
    """The settlement-read ledger of one baseline run (class-13 decision).

    Every D98 mark read attempted is counted and every settlement whose marked hour the venue's
    tape does not carry is recorded as a hole, so the report can publish the funding coverage
    (rows found / expected) and a freeze carries the limitation instead of a silent zero.
    """

    marks_read: int = 0
    holes: list[tuple[str, datetime]] = field(default_factory=list)

    def record(
        self,
        instrument_id: str,
        instant: datetime,
        mark: SettlementMarkRead | None,
    ) -> None:
        """Count one mark found and record a hole when the venue carries none for the instant."""
        if mark is None:
            self.holes.append((instrument_id, instant))
        else:
            self.marks_read += 1

    def as_holes(self) -> tuple[tuple[str, str, str], ...]:
        """The holes as sorted ``(instrument_id, instant ISO, reason code)`` rows."""
        return tuple(
            sorted(
                (name, _instant_text(instant), SETTLEMENT_HOLE_REASON)
                for name, instant in self.holes
            )
        )


def _mark_bar(inputs: BaselineInputs, instrument_id: str, instant: datetime) -> HourlyBar | None:
    """The hourly mark bar that opens at the instant (the D98 read), or ``None``."""
    if inputs.mark_bars:
        bars = inputs.mark_bars.get(instrument_id)
        if not bars:
            return None
        times = [bar.open_time_utc for bar in bars]
        position = bisect_left(times, instant)
        if position < len(bars) and bars[position].open_time_utc == instant:
            return bars[position]
        return None
    return inputs.hourly_bar(instrument_id, instant)


def fill_instant_utc(decision_instant_utc: datetime) -> datetime:
    """PD20/D83: the fill instant is the open of the bar opening one hour after the decision."""
    return decision_instant_utc + HOUR


# ------------------------------------------------------------------------------- CSV / YAML I/O
def _fraction(text: str, *, what: str) -> Fraction:
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise InputError(f"{what}: {text!r} is not an exact fraction") from exc


def _instant(text: str, *, what: str) -> datetime:
    try:
        return datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(f"{what}: {text!r} is not a UTC instant") from exc


def load_daily_bars_csv(path: Path | str) -> tuple[DailyBar, ...]:
    """Load ``instrument_id,symbol,day,date,close,quote_volume,hours`` (the pb5 fixture's inputs).

    A row is usable iff it carries 24 hours and a positive close (PD2/PD23); an unusable row's
    ``reason`` comes from an optional fourth ``reason`` column, defaulting to ``no_trade`` (the
    venue's zero-volume stale case).
    """
    rows: list[DailyBar] = []
    with Path(path).open(newline="") as handle:
        for index, row in enumerate(csv.DictReader(handle)):
            where = f"{path} row {index}"
            day = date.fromisoformat(str(row["date"]).strip())
            hours = int(str(row["hours"]).strip())
            close = _fraction(str(row["close"]).strip(), what=f"{where} close")
            volume = _fraction(str(row["quote_volume"]).strip(), what=f"{where} quote_volume")
            usable = hours == DAILY_HOURS and close > 0
            reason = (row.get("reason") or "").strip() or (None if usable else "no_trade")
            rows.append(
                DailyBar(
                    instrument_id=str(row["instrument_id"]).strip(),
                    day_utc=day,
                    close_usd=close,
                    quote_volume_usd=volume,
                    hours_present=hours,
                    usable=usable,
                    reason=reason,
                )
            )
    return tuple(rows)


def load_hourly_bars_csv(path: Path | str) -> tuple[HourlyBar, ...]:
    """Load hourly bars (``open_time,close_time,open,close,quote_volume``; optional ``kind``)."""
    rows: list[HourlyBar] = []
    with Path(path).open(newline="") as handle:
        for index, row in enumerate(csv.DictReader(handle)):
            where = f"{path} row {index}"
            rows.append(
                HourlyBar(
                    instrument_id=str(row["instrument_id"]).strip(),
                    open_time_utc=_instant(str(row["open_time"]), what=f"{where} open_time"),
                    close_time_utc=_instant(str(row["close_time"]), what=f"{where} close_time"),
                    open_usd=_fraction(str(row["open"]).strip(), what=f"{where} open"),
                    close_usd=_fraction(str(row["close"]).strip(), what=f"{where} close"),
                    quote_volume_usd=_fraction(
                        str(row["quote_volume"]).strip(), what=f"{where} quote_volume"
                    ),
                    kind=(row.get("kind") or "").strip(),
                )
            )
    return tuple(rows)


def load_funding_csv(path: Path | str) -> tuple[FundingRow, ...]:
    """Load realized settlements (``calc_time,funding_interval_hours,rate``)."""
    rows: list[FundingRow] = []
    with Path(path).open(newline="") as handle:
        for index, row in enumerate(csv.DictReader(handle)):
            where = f"{path} row {index}"
            rows.append(
                FundingRow(
                    instrument_id=str(row["instrument_id"]).strip(),
                    calc_time_utc=floor_to_hour(
                        _instant(str(row["calc_time"]), what=f"{where} calc_time")
                    ),
                    interval_hours=int(str(row["funding_interval_hours"]).strip()),
                    rate_decimal=_fraction(str(row["rate"]).strip(), what=f"{where} rate"),
                )
            )
    return tuple(rows)


def load_instruments_yaml(path: Path | str) -> tuple[InstrumentTerms, ...]:
    """Load the metadata rows (``instrument_id``, ``symbol``, ``lot_step``, ``min_notional``)."""
    document: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise InputError(f"{path}: the document must be a mapping")
    raw_rows = document.get("instruments")
    if not isinstance(raw_rows, list):
        raise InputError(f"{path}: expected an 'instruments' list")
    out: list[InstrumentTerms] = []
    for row in raw_rows:
        if not isinstance(row, Mapping):
            raise InputError(f"{path}: every instrument row must be a mapping")
        instrument_id = str(row["instrument_id"])
        funding_interval = row.get("funding_interval_hours")
        out.append(
            InstrumentTerms(
                instrument_id=instrument_id,
                symbol=str(row.get("symbol", instrument_id.split(":")[-1])),
                lot_step=_fraction(str(row["lot_step"]), what=f"{instrument_id} lot_step"),
                min_notional_usd=_fraction(
                    str(row["min_notional"]), what=f"{instrument_id} min_notional"
                ),
                is_spot=(
                    bool(row.get("is_spot", False))
                    or str(row.get("contract_type", "")).upper() == "SPOT"
                ),
                funding_interval_hours=(
                    int(funding_interval) if funding_interval is not None else None
                ),
            )
        )
    return tuple(out)


def index_by_instrument(rows: Iterable[Any]) -> Mapping[str, tuple[Any, ...]]:
    """Group rows by ``instrument_id`` deterministically (sorted, immutable)."""
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(str(row.instrument_id), []).append(row)
    return MappingProxyType(
        {instrument_id: tuple(grouped[instrument_id]) for instrument_id in sorted(grouped)}
    )
