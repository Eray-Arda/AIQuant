"""Baseline 1: the time-series trend rule ([G p.16], PD22, PD11, PD20, PD21).

[G p.16]: "trailing 90 completed daily close-to-close returns through the preceding UTC day; long
when the cumulative return is positive, short when negative, and flat at exactly zero". The
portfolio construction, the warm-up (90 returns need 91 closes, PD22) and the inverse-vol weights
with the 10 % annualized volatility-target scale and the caps after scaling are frozen by
PD22/PD11/PD21 and implemented by the PB4-owned
:func:`aiquant.crypto.ledger.risk.trend_book` - this module computes the *signals* and the
*execution/account* layer around it and never re-implements the risk pipeline.

Reading map (the fixture's own R-1..R-10 plus the escalation list E-PB5-1..7):

* R-1 the eligible universe is an input (PB2's ledger output); this module only skips PD22 windows;
* R-2 the compounded cumulative return is primary, the arithmetic sum is published beside it;
* R-5/R-9 the book is normalised to gross 0.98, scaled by ``k``, then capped; the daily net return
  uses the constant 1.0 starting-equity denominator with the PD21 buffer disclosed;
* E-PB5-1 a zero-vol instrument whose sign is exactly 0 gets weight 0 and never divides.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.baselines.exact import ExactText, exact_text, exact_text_list, exact_text_map
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    NestedRoot,
    ReturnWindow,
    SettlementLedger,
    fill_instant_utc,
    return_window,
    settlement_mark_read,
    usable_closes,
)
from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.costs import CostModel, execution_cost
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.crypto.ledger.radical import (
    Radical,
    Weight,
    weight_abs_sum,
    weight_compare,
    weight_ratio,
    weight_scale,
    weight_text,
)
from aiquant.crypto.ledger.risk import CappedBook, RiskLimits, VolTargetScalar, WeightBook
from aiquant.storage.reasons import MissingReason

__all__ = [
    "IN_BOOK",
    "SKIPPED_INCOMPLETE_WINDOW",
    "TrendAccount",
    "TrendAccountDay",
    "TrendBookResult",
    "TrendExecution",
    "TrendFill",
    "TrendSignal",
    "TrendVolatility",
    "held_mark",
    "trend_account",
    "trend_book",
    "trend_execution",
    "trend_signals",
]

#: The signal's status vocabulary (never an eligibility verdict: PD22 skips, PB2 excludes).
IN_BOOK = "IN_BOOK"
SKIPPED_INCOMPLETE_WINDOW = "SKIPPED_INCOMPLETE_WINDOW"

#: The PD16/PD22 denominator label of the trend book ([G p.9]: one denominator per baseline).
TREND_DENOMINATOR_LABEL = (
    "1.0 starting equity with the PD21 2 % cash buffer disclosed ([G p.16, 19]; PD21)"
)


def _fraction_text(value: Fraction | None) -> ExactText | None:
    """The published text of a fraction (the class-7 route; ``None`` stays ``None``)."""
    return None if value is None else exact_text(value)


@dataclass(frozen=True)
class TrendSignal:
    """One instrument's [G p.16] trend signal at one decision.

    ``compounded_cumulative`` is the primary reading ("cumulative return" as the compounded product
    minus one, E-PB5-5) and ``arithmetic_cumulative`` the labelled alternative; ``sign`` is +1 long,
    -1 short and 0 **flat at exactly zero** ([G p.16]).
    """

    instrument_id: str
    decision_day: date
    status: str
    sign: int
    compounded_cumulative: Fraction | None
    arithmetic_cumulative: Fraction | None
    usable_closes: int
    closes_required: int
    returns: tuple[Fraction, ...] | None
    missing_days: tuple[date, ...] = ()
    skip_reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {IN_BOOK, SKIPPED_INCOMPLETE_WINDOW}:
            raise InputError(f"unknown trend signal status {self.status!r}")
        if self.status == IN_BOOK and (self.compounded_cumulative is None or self.returns is None):
            raise InputError(f"{self.instrument_id}: an in-book signal needs a complete window")
        if self.status == SKIPPED_INCOMPLETE_WINDOW and self.skip_reason is None:
            raise InputError(f"{self.instrument_id}: a skipped signal needs a reason")

    @property
    def readings_agree(self) -> bool:
        """True iff the compounded and arithmetic readings agree in sign (E-PB5-5)."""
        if self.compounded_cumulative is None or self.arithmetic_cumulative is None:
            return False
        primary = (self.compounded_cumulative > 0) - (self.compounded_cumulative < 0)
        alternative = (self.arithmetic_cumulative > 0) - (self.arithmetic_cumulative < 0)
        return primary == alternative

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the signal (exact fractions as strings)."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "decision_day": self.decision_day.isoformat(),
                "status": self.status,
                "sign": self.sign,
                "compounded_cumulative": _fraction_text(self.compounded_cumulative),
                "arithmetic_cumulative": _fraction_text(self.arithmetic_cumulative),
                "readings_agree": self.readings_agree,
                "usable_closes": self.usable_closes,
                "closes_required": self.closes_required,
                "skip_reason": self.skip_reason,
            }
        )


def trend_signals(inputs: BaselineInputs, decision_day: date) -> tuple[TrendSignal, ...]:
    """The [G p.16] trend signal of every eligible instrument at one 00:00 UTC decision.

    The eligible universe is PB2's (R-1). An instrument whose 90-return window is incomplete is
    ``SKIPPED_INCOMPLETE_WINDOW`` with its [G p.7] reason code and stays in the benchmark universe
    (PD22, E-PB5-2); it is never made ineligible here.
    """
    parameters = inputs.parameters_or_raise
    out: list[TrendSignal] = []
    for instrument_id in inputs.eligible_on(decision_day):
        window = return_window(inputs, instrument_id, decision_day, parameters.trend_lookback_days)
        count = usable_closes(inputs, instrument_id, decision_day)
        if window.returns is None:
            reason = window.reason_code or MissingReason.UNKNOWN.value
            out.append(
                TrendSignal(
                    instrument_id=instrument_id,
                    decision_day=decision_day,
                    status=SKIPPED_INCOMPLETE_WINDOW,
                    sign=0,
                    compounded_cumulative=None,
                    arithmetic_cumulative=None,
                    usable_closes=count,
                    closes_required=parameters.trend_closes_required,
                    returns=None,
                    missing_days=window.missing_days,
                    skip_reason=(
                        f"{parameters.trend_lookback_days} returns need "
                        f"{parameters.trend_closes_required} closes in complete daily bars (PD22); "
                        f"the window is incomplete ({reason}) -- skipped for this decision, never "
                        "ineligible"
                    ),
                )
            )
            continue
        compounded = window.compounded
        alternative = window.arithmetic
        if compounded is None or alternative is None:  # pragma: no cover - complete windows only
            raise InputError(f"{instrument_id}: a complete window without a cumulative return")
        sign = (compounded > 0) - (compounded < 0)
        out.append(
            TrendSignal(
                instrument_id=instrument_id,
                decision_day=decision_day,
                status=IN_BOOK,
                sign=sign,
                compounded_cumulative=compounded,
                arithmetic_cumulative=alternative,
                usable_closes=count,
                closes_required=parameters.trend_closes_required,
                returns=window.returns,
            )
        )
    return tuple(out)


@dataclass(frozen=True)
class TrendVolatility:
    """The sizing/covariance window facts of one in-book instrument (PD11 + PD22, one window)."""

    instrument_id: str
    window: ReturnWindow


@dataclass(frozen=True)
class TrendBookCore:
    """The trend book's pipeline output, every intermediate published ([G p.16, 19]; D102).

    The fields mirror :class:`aiquant.crypto.ledger.risk.TrendBook` and the intermediate objects are
    PB4's own (``WeightBook``, ``VolTargetScalar``, ``CappedBook``); the realized annualized
    volatility is a :class:`NestedRoot` because a binding instrument cap makes its square a
    two-term surd (E-PB5-3).
    """

    names: tuple[str, ...]
    signs: Mapping[str, Fraction]
    daily_vols: Mapping[str, Weight]
    raw_weights: Mapping[str, Weight]
    raw_gross: Weight
    normalized: WeightBook
    covariance: Sequence[Sequence[Fraction]]
    covariance_window: int
    daily_variance: Weight
    scalar: VolTargetScalar
    scaled: WeightBook
    caps: CappedBook
    realized_gross: Weight
    realized_net: Weight
    unallocated: Weight
    realized_annualized_volatility: NestedRoot
    label: str = "a volatility target is a convention, not a promise ([G p.19])"

    @property
    def cap_binds(self) -> bool:
        """True iff the instrument cap changed a weight ([G p.19] "report realized exposure")."""
        return self.caps.instrument_cap_binds


@dataclass(frozen=True)
class TrendBookResult:
    """The trend book at one decision: the signals, the PD22 skips and the risk pipeline."""

    decision_day: date
    signals: tuple[TrendSignal, ...]
    book: TrendBookCore
    in_book: tuple[str, ...]
    skipped: tuple[TrendSignal, ...]
    precision_text: str
    flat: tuple[str, ...] = ()

    @property
    def final_weights(self) -> Mapping[str, Weight]:
        """The final target weights after the caps (excess to cash, never redistributed).

        An E-PB5-1 flat instrument (signal exactly zero, volatility exactly zero) is reported with
        weight 0 so every eligible in-book name has a target.
        """
        weights: dict[str, Weight] = dict(self.book.caps.final.weights)
        for instrument_id in self.flat:
            weights[instrument_id] = Fraction(0)
        return MappingProxyType(weights)

    @property
    def normalized_weights(self) -> Mapping[str, Weight]:
        """The normalised weights including the flat instruments' zero weights."""
        weights: dict[str, Weight] = dict(self.book.normalized.weights)
        for instrument_id in self.flat:
            weights[instrument_id] = Fraction(0)
        return MappingProxyType(weights)

    @property
    def scaled_weights(self) -> Mapping[str, Weight]:
        """The vol-target-scaled weights including the flat instruments' zero weights."""
        weights: dict[str, Weight] = dict(self.book.scaled.weights)
        for instrument_id in self.flat:
            weights[instrument_id] = Fraction(0)
        return MappingProxyType(weights)

    @property
    def realized_gross(self) -> Weight:
        """The realized gross exposure of the final book ([G p.19]: report realized exposure)."""
        return self.book.realized_gross

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the book and every intermediate the fixture publishes."""
        return MappingProxyType(
            {
                "decision_day": self.decision_day.isoformat(),
                "signals": [dict(signal.as_mapping()) for signal in self.signals],
                "skips": [
                    {"instrument_id": signal.instrument_id, "reason": signal.skip_reason}
                    for signal in self.skipped
                ],
                "daily_vols": {
                    name: weight_text(value) for name, value in sorted(self.book.daily_vols.items())
                },
                "raw_weights": {
                    name: weight_text(value)
                    for name, value in sorted(self.book.raw_weights.items())
                },
                "raw_gross": weight_text(self.book.raw_gross),
                "normalized_weights": {
                    name: weight_text(value)
                    for name, value in sorted(self.normalized_weights.items())
                },
                "normalized_gross": weight_text(self.book.normalized.gross),
                "covariance_window_days": self.book.covariance_window,
                "sigma_daily": self.book.scalar.decimal_sigma_daily,
                "sigma_annualized": self.book.scalar.annualized_volatility_decimal,
                "scalar_k": self.book.scalar.decimal,
                "scaled_weights": {
                    name: weight_text(value) for name, value in sorted(self.scaled_weights.items())
                },
                "final_weights": {
                    name: weight_text(value) for name, value in sorted(self.final_weights.items())
                },
                "realized_gross": weight_text(self.realized_gross),
                "realized_net": weight_text(self.book.realized_net),
                "unallocated_cash": weight_text(self.book.unallocated),
                "instrument_cap_binds": self.book.cap_binds,
                "realized_annualized_volatility": (
                    self.book.realized_annualized_volatility.decimal()
                ),
                "realized_annualized_volatility_exact_form": (
                    self.book.realized_annualized_volatility.exact_form
                ),
                "caps_order": list(self.book.caps.caps_order),
                "volatility_target_label": self.book.label,
                "flat_instruments_zero_vol": list(self.flat),
                "precision": self.precision_text,
            }
        )


def trend_book(
    inputs: BaselineInputs,
    decision_day: date,
    *,
    signals: Sequence[TrendSignal] | None = None,
) -> TrendBookResult:
    """Build the PD22/PD11 trend book at one decision through the PB4 risk pipeline.

    The pipeline (PB4's ``risk.trend_book``, D102): inverse-vol raw weights -> proportional
    normalisation to the PD21 gross target 0.98 -> the lagged population covariance of the same
    30-day window -> the volatility-target scalar ``k = 0.10/(sigma_daily.sqrt(365))`` -> the caps
    **after** scaling (instrument, then leg, then gross; excess to cash, never redistributed).

    Raises:
        InputError: no instrument carries a signal, fewer than two are in the book (a covariance
            needs two), or a non-zero sign meets a zero volatility (an infinite weight is never
            invented).
    """
    parameters = inputs.parameters_or_raise
    resolved = tuple(signals) if signals is not None else trend_signals(inputs, decision_day)
    in_book = [signal for signal in resolved if signal.status == IN_BOOK]
    if not in_book:
        raise InputError(
            f"{decision_day.isoformat()}: no eligible instrument carries a complete "
            f"{parameters.trend_lookback_days}-return window: the trend book cannot be built"
        )
    signs = {signal.instrument_id: Fraction(signal.sign) for signal in in_book}
    returns = {
        signal.instrument_id: volatility_window(inputs, signal, parameters) for signal in in_book
    }
    # E-PB5-1: an instrument whose signal is exactly zero AND whose 30-day volatility is exactly
    # zero receives weight 0 and is never divided by (0 x 1/0 vs (0 x sign) first); a NON-zero
    # signal with a zero volatility has no finite weight and refuses.
    flat: list[str] = []
    for signal in in_book:
        if signal.instrument_id in flat:
            continue
        volatility = risk_policy.daily_volatility(
            returns[signal.instrument_id],
            parameters.ledger.trend_vol_covariance_window_days,
        )
        if weight_compare(volatility, Fraction(0)) > 0:
            continue
        if signal.sign != 0:
            raise InputError(
                f"{signal.instrument_id}: a zero 30-day volatility with a non-zero trend signal "
                "has no inverse-vol weight (an infinite weight is never invented; E-PB5-1)"
            )
        flat.append(signal.instrument_id)
    for instrument_id in flat:
        del signs[instrument_id]
        del returns[instrument_id]
    if len(signs) < 2:
        raise InputError(
            f"{decision_day.isoformat()}: fewer than two instruments carry a finite inverse-vol "
            "weight: the trend book's covariance cannot be estimated"
        )
    limits = trend_limits(parameters.ledger)
    book = _composition(
        signs=signs,
        returns=returns,
        limits=limits,
        target_annualized=parameters.ledger.trend_vol_target_annualized,
        covariance_window=parameters.ledger.trend_vol_covariance_window_days,
    )
    return TrendBookResult(
        decision_day=decision_day,
        signals=resolved,
        book=book,
        in_book=tuple(sorted(signs)),
        flat=tuple(sorted(flat)),
        skipped=tuple(signal for signal in resolved if signal.status != IN_BOOK),
        precision_text=parameters.precision.text,
    )


def trend_limits(ledger: LedgerParameters) -> RiskLimits:
    """The trend book's limits ([G p.19], PD21/PD22, D102's caps order).

    Instrument cap 10 % of equity, gross target 0.98 (the PD21 2 % cash buffer) and the hard gross
    ceiling 1.0. **No leg cap**: [G p.19]'s "+-0.5 per side" is the *cross-sectional* long-short
    rule, while [G p.16] constructs the trend book as sign x inverse vol scaled to gross <= 0.98
    and states no per-side bound (the frozen pb5 fixture reports a long side of 0.5450 with only the
    instrument cap binding). ``risk.RiskLimits.for_book("trend")`` sets a 0.5 leg cap for every
    book, which would scale this fixture's book by 0.9174 and contradict it - reported as a PB5
    escalation.

    Args:
        ledger: The frozen ledger parameters (the spec's own numbers).
    """
    return RiskLimits(
        instrument_weight_max=ledger.instrument_weight_max,
        leg_weight_max=Fraction(1),
        gross_target=ledger.target_gross_exposure_max,
        gross_hard_max=ledger.gross_exposure_max,
        cash_buffer_fraction=ledger.cash_buffer_fraction,
        book="trend",
    )


def _composition(
    *,
    signs: Mapping[str, Fraction],
    returns: Mapping[str, Sequence[Fraction]],
    limits: RiskLimits,
    target_annualized: Fraction,
    covariance_window: int,
) -> TrendBookCore:
    """The PD22/D102 trend pipeline, composing the PB4-owned primitives exactly.

    :func:`aiquant.crypto.ledger.risk.trend_book` is the same composition except that it normalises
    through :func:`~aiquant.crypto.ledger.risk.scale_to_gross`, which needs a **rational** gross.
    The raw inverse-vol gross is ``(15.sqrt(14)/14).S`` - irrational for every world whose members
    have different amplitudes, i.e. the general case - while the *normalised* weight is rational
    because ``sqrt(14)`` cancels: ``w_i = raw_i / raw_gross . 0.98 = sign_i.0.98/(a_i.S)``. The
    exact division below performs that cancellation (``weight_ratio`` divides surds in canonical
    form), so the book is built exactly instead of refusing. A unit test asserts this composition
    equals ``risk.trend_book`` on a book whose raw gross IS rational (they agree wherever PB4's
    function can run); the difference is recorded as a PB5 escalation.
    """
    names = tuple(sorted(signs))
    vols: Mapping[str, Weight] = MappingProxyType(
        {name: risk_policy.daily_volatility(returns[name], covariance_window) for name in names}
    )
    raw = risk_policy.inverse_vol_weights(signs=signs, daily_vols=vols)
    raw_gross = weight_abs_sum(raw.values())
    normalized = risk_policy.book_of(
        {
            name: weight_scale(weight_ratio(raw[name], raw_gross), limits.gross_target)
            for name in names
        }
    )
    _, covariance = risk_policy.population_covariance(
        {name: list(returns[name]) for name in names}, covariance_window
    )
    daily_variance = risk_policy.portfolio_daily_variance(normalized.weights, names, covariance)
    variance_fraction = (
        daily_variance if isinstance(daily_variance, Fraction) else daily_variance.rational_value
    )
    if variance_fraction is None:
        raise InputError("the trend book's daily variance is irrational")
    scalar = risk_policy.vol_target_scalar(
        daily_variance=variance_fraction, target_annualized=target_annualized
    )
    k = scalar.radical
    scaled = normalized.scaled(k)
    caps = risk_policy.apply_caps(normalized.weights, limits, vol_scalar=k)
    realized_variance = risk_policy.portfolio_daily_variance(caps.final.weights, names, covariance)
    return TrendBookCore(
        names=names,
        signs=MappingProxyType({name: signs[name] for name in names}),
        daily_vols=MappingProxyType({name: vols[name] for name in names}),
        raw_weights=MappingProxyType({name: raw[name] for name in names}),
        raw_gross=raw_gross,
        normalized=normalized,
        covariance=covariance,
        covariance_window=covariance_window,
        daily_variance=daily_variance,
        scalar=scalar,
        scaled=scaled,
        caps=caps,
        realized_gross=caps.final.gross,
        realized_net=caps.final.net,
        unallocated=caps.final.unallocated,
        realized_annualized_volatility=NestedRoot(realized_variance * 365),
    )


def volatility_window(
    inputs: BaselineInputs, signal: TrendSignal, parameters: BaselineParameters
) -> tuple[Fraction, ...]:
    """The trailing sizing/covariance window of one in-book instrument (PD11 + PD22, one window).

    Raises:
        InputError: the window is incomplete although the 90-return signal window is complete (both
            read the same completed days, so such an input is inconsistent, not skippable).
    """
    window = return_window(
        inputs,
        signal.instrument_id,
        signal.decision_day,
        parameters.ledger.trend_vol_covariance_window_days,
    )
    if window.returns is None:
        reason = window.reason_code or MissingReason.UNKNOWN.value
        raise InputError(
            f"{signal.instrument_id} at {signal.decision_day.isoformat()}: the "
            f"{parameters.ledger.trend_vol_covariance_window_days}-day volatility window is "
            f"incomplete even though the signal window is complete ({reason}): PD11 and PD22 read "
            "the same window, so this input is inconsistent"
        )
    return window.returns


# ------------------------------------------------------------------------------- execution (PD20)
@dataclass(frozen=True)
class TrendFill:
    """One PD20 fill: the target, the two prices, the sized quantity and the fee.

    ``decision_price_usd`` is the previous UTC day's close - the price a zero-latency computation
    would use and therefore the **forbidden** fill price (PD20) - and ``fill_price_usd`` the open of
    the hourly bar one hour after the decision. The two are published side by side so "no fill at
    the signal price" is observable.
    """

    instrument_id: str
    target_weight: Weight
    sized_weight: Fraction
    desired_quantity: Fraction
    lot_rounded_quantity: Fraction
    decision_price_usd: Fraction
    fill_price_usd: Fraction
    filled_notional_usd: Fraction
    fee_usd: Fraction
    half_spread_usd: Fraction
    slippage_impact_usd: Fraction
    total_cost_usd: Fraction
    dropped: bool = False
    dropped_because: str | None = None
    #: PD27/[G p.18]: the order cap ``0.1 % x the trailing median hourly quote volume`` and whether
    #: it bound; ``None`` means the world declares no trailing hourly volume series (the fixture
    #: world's own declared position - its ``participation_cap_test`` note records the constant
    #: volume by inspection).
    participation_median_hourly_quote_volume: Fraction | None = None
    participation_cap_notional_usd: Fraction | None = None
    capped: bool = False
    #: PD24/[G p.18]: an order whose participation volume cannot be sourced is REFUSED (never
    #: filled uncapped); a refused order trades nothing and the pre-trade position stands.
    refused: bool = False
    refused_because: str | None = None

    @property
    def side(self) -> str:
        """``long``, ``short`` or ``flat`` from the sign of the filled quantity."""
        if self.lot_rounded_quantity > 0:
            return "long"
        if self.lot_rounded_quantity < 0:
            return "short"
        return "flat"

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the fill."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "target_weight": weight_text(self.target_weight),
                "sized_weight": exact_text(self.sized_weight),
                "desired_quantity": exact_text(self.desired_quantity),
                "lot_rounded_quantity": exact_text(self.lot_rounded_quantity),
                "decision_price_usd": exact_text(self.decision_price_usd),
                "fill_price_usd": exact_text(self.fill_price_usd),
                "filled_notional_usd": exact_text(self.filled_notional_usd),
                "fee_usd": exact_text(self.fee_usd),
                "half_spread_usd": exact_text(self.half_spread_usd),
                "slippage_impact_usd": exact_text(self.slippage_impact_usd),
                "total_cost_usd": exact_text(self.total_cost_usd),
                "side": self.side,
                "dropped": self.dropped,
                "dropped_because": self.dropped_because,
                "participation_median_hourly_quote_volume": (
                    None
                    if self.participation_median_hourly_quote_volume is None
                    else exact_text(self.participation_median_hourly_quote_volume)
                ),
                "participation_cap_notional_usd": (
                    None
                    if self.participation_cap_notional_usd is None
                    else exact_text(self.participation_cap_notional_usd)
                ),
                "capped": self.capped,
                "refused": self.refused,
                "refused_because": self.refused_because,
            }
        )


@dataclass(frozen=True)
class TrendExecution:
    """The PD20 execution day of one trend book ([G p.16]; PD20/D83; PD9, PD10)."""

    decision_day: date
    decision_instant_utc: datetime
    fill_instant_utc: datetime
    fills: tuple[TrendFill, ...]
    multipliers: tuple[int, ...]
    precision_text: str
    starting_equity_usd: Fraction = Fraction(0)
    lot_steps: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))
    unfilled: tuple[str, ...] = ()
    #: The equity the orders were sized at (the equity at the fill instant). ``None`` means the
    #: standalone execution's own ``starting_equity_usd`` (the fixture path).
    sizing_equity_usd: Fraction | None = None

    @property
    def sizing_equity(self) -> Fraction:
        """The equity the orders were sized at ([G p.17]'s current-equity sizing)."""
        if self.sizing_equity_usd is None:
            return self.starting_equity_usd
        return self.sizing_equity_usd

    @property
    def total_filled_notional_usd(self) -> Fraction:
        """The day's traded notional (fees are charged on filled notional only, PD9)."""
        return sum((fill.filled_notional_usd for fill in self.fills), Fraction(0))

    @property
    def total_cost_usd(self) -> Fraction:
        """The 1x execution cost of the entry (PD10)."""
        return self.cost_usd(1)

    def cost_usd(self, multiplier: int) -> Fraction:
        """The entry cost at one of the 1x/2x/3x scenarios ([G p.16]; no window is selected)."""
        if multiplier < 1:
            raise InputError("a cost multiplier is at least one")
        return sum(
            (
                (fill.fee_usd + fill.half_spread_usd + fill.slippage_impact_usd) * multiplier
                for fill in self.fills
            ),
            Fraction(0),
        )

    @property
    def zero_latency_notional_usd(self) -> Fraction:
        """The FORBIDDEN counterfactual: the same targets sized at the decision prices (PD20)."""
        total = Fraction(0)
        for fill in self.fills:
            quantity = _floor_to_lot(
                fill.sized_weight * self.sizing_equity / fill.decision_price_usd,
                self.lot_steps[fill.instrument_id],
            )
            total += abs(quantity) * fill.decision_price_usd
        return total

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the execution day."""
        return MappingProxyType(
            {
                "decision_day": self.decision_day.isoformat(),
                "decision_instant_utc": self.decision_instant_utc.isoformat(),
                "fill_instant_utc": self.fill_instant_utc.isoformat(),
                "fills": [dict(fill.as_mapping()) for fill in self.fills],
                "total_filled_notional_usd": exact_text(self.total_filled_notional_usd),
                "zero_latency_notional_usd": exact_text(self.zero_latency_notional_usd),
                "cost_scenarios_usd": {
                    f"x{multiplier}": exact_text(self.cost_usd(multiplier))
                    for multiplier in self.multipliers
                },
                "unfilled": list(self.unfilled),
                "no_fill_at_the_signal_price": True,
                "precision": self.precision_text,
            }
        )


def trend_execution(
    inputs: BaselineInputs,
    book: TrendBookResult,
    *,
    equity_usd: Fraction | None = None,
    denominator_usd: Fraction | None = None,
    cost_model: CostModel | None = None,
    participation_medians: Mapping[str, Fraction] | None = None,
) -> TrendExecution:
    """Execute the trend book at the PD20 instant with lot rounding and fees on filled notional.

    ``desired_q = weight . E / fill_price`` with the target weight at the declared D113(b)
    precision; the quantity is lot-rounded toward zero (PD9); a residual below the minimum notional
    is **dropped** (PD9) and the unfilled remainder is cancelled for this execution (PD24). The
    decision price (the previous day's close) is recorded but never filled at.

    ``equity_usd`` is the **sizing** equity at the fill instant (the account's own equity on a
    daily path); ``denominator_usd`` is the account's return denominator (R-9's 1.0 starting
    equity), defaulting to the sizing equity so a standalone execution keeps the fixture reading.

    ``participation_medians`` carries the PD27 trailing median hourly quote volume per instrument at
    the decision; when given, every order is capped at ``0.1 % x median`` ([G p.18]) with the
    remainder cancelled (PD24), and an instrument whose median is **not sourced** has its order
    refused - never filled uncapped. ``None`` is the fixture world's declared position: it has no
    trailing hourly volume series and its own ``participation_cap_test`` note checks the constant
    volume by inspection, so no cap is applied there and no frozen value moves.

    Raises:
        InputError: a target's decision-day close is absent (the forbidden fill price must still be
            recorded), the previous day's close cannot be read, or a declared participation median
            is negative.
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    equity = ledger.starting_equity_usd if equity_usd is None else equity_usd
    denominator = equity if denominator_usd is None else denominator_usd
    model = cost_model if cost_model is not None else CostModel.from_parameters(ledger)
    decision_instant = decision_instant_utc(book.decision_day)
    fill_instant = fill_instant_utc(decision_instant)
    fills: list[TrendFill] = []
    unfilled: list[str] = []
    lot_steps: dict[str, Fraction] = {}
    for instrument_id in sorted(book.final_weights):
        weight = book.final_weights[instrument_id]
        terms = inputs.terms_of(instrument_id)
        lot_steps[instrument_id] = terms.lot_step
        bar = inputs.hourly_bar(instrument_id, fill_instant)
        if bar is None:
            # no executable price at the fill instant: the order is unfilled (PD24) and the
            # pre-trade position stands; the [G p.7] reason is recorded by the caller's report
            unfilled.append(instrument_id)
            continue
        decision_close = inputs.daily_bar(instrument_id, book.decision_day - timedelta(days=1))
        if decision_close is None or not decision_close.usable:
            raise InputError(
                f"{instrument_id}: the decision-day close is missing, so the forbidden "
                "signal-price fill is not computable (PD20)"
            )
        sized_weight = parameters.precision.quantize(weight)
        desired = sized_weight * equity / bar.open_usd
        median: Fraction | None = None
        cap_notional: Fraction | None = None
        if participation_medians is not None:
            if instrument_id in participation_medians:
                median = participation_medians[instrument_id]
                if median < 0:
                    raise InputError(
                        f"{instrument_id}: a participation median must not be negative (PD27)"
                    )
                cap_notional = ledger.participation_max * median
            else:
                # PD27 cannot be evaluated for this order: refuse it rather than fill uncapped
                unfilled.append(instrument_id)
                fills.append(
                    TrendFill(
                        instrument_id=instrument_id,
                        target_weight=weight,
                        sized_weight=sized_weight,
                        desired_quantity=desired,
                        lot_rounded_quantity=Fraction(0),
                        decision_price_usd=decision_close.close_usd,
                        fill_price_usd=bar.open_usd,
                        filled_notional_usd=Fraction(0),
                        fee_usd=Fraction(0),
                        half_spread_usd=Fraction(0),
                        slippage_impact_usd=Fraction(0),
                        total_cost_usd=Fraction(0),
                        refused=True,
                        refused_because="participation_volume_missing",
                        participation_cap_notional_usd=None,
                    )
                )
                continue
        capped = (
            cap_notional is not None
            and abs(desired) * bar.open_usd > cap_notional
            and bar.open_usd > 0
        )
        sized = (
            (desired / abs(desired)) * (cap_notional / bar.open_usd)
            if capped and desired != 0 and cap_notional is not None
            else desired
        )
        rounded = _floor_to_lot(sized, terms.lot_step)
        notional = abs(rounded) * bar.open_usd
        dropped = notional < terms.min_notional_usd
        cost = execution_cost(
            model=model,
            instrument_id=instrument_id,
            fill_notional=Fraction(0) if dropped else notional,
        )
        fills.append(
            TrendFill(
                instrument_id=instrument_id,
                target_weight=weight,
                sized_weight=sized_weight,
                desired_quantity=desired,
                lot_rounded_quantity=Fraction(0) if dropped else rounded,
                decision_price_usd=decision_close.close_usd,
                fill_price_usd=bar.open_usd,
                filled_notional_usd=Fraction(0) if dropped else notional,
                fee_usd=cost.fee,
                half_spread_usd=cost.half_spread,
                slippage_impact_usd=cost.slippage_impact,
                total_cost_usd=cost.total,
                dropped=dropped,
                dropped_because="min_notional_after_rounding" if dropped else None,
                participation_median_hourly_quote_volume=median,
                participation_cap_notional_usd=cap_notional,
                capped=capped,
            )
        )
    return TrendExecution(
        decision_day=book.decision_day,
        decision_instant_utc=decision_instant,
        fill_instant_utc=fill_instant,
        fills=tuple(fills),
        multipliers=tuple(sorted(ledger.cost_scenario_multipliers)),
        precision_text=parameters.precision.text,
        unfilled=tuple(unfilled),
        starting_equity_usd=denominator,
        sizing_equity_usd=equity,
        lot_steps=MappingProxyType(lot_steps),
    )


def decision_instant_utc(decision_day: date) -> datetime:
    """The 00:00 UTC decision instant of a decision day (the spec's ``decision``)."""
    return datetime.combine(decision_day, time(0, 0), tzinfo=UTC)


def _floor_to_lot(quantity: Fraction, lot_step: Fraction) -> Fraction:
    """Round a quantity toward zero to the lot step (PD9, "never over-trade").

    The magnitude is truncated to a whole number of lot steps and the sign is re-applied, which is
    the arithmetic of the ledger's own ``costs.lot_round_toward_zero`` and what the re-derived pb5
    fixtures encode (commit 966ef46, "toward-zero negative lot roundings"): -3.873359 -> -3.873.
    The superseded ``quantity // lot_step`` reading floors a negative quantity to -3.874 (away from
    zero, i.e. *over*-trading a short), which the earlier fixtures' values carried.
    """
    if lot_step <= 0:
        raise InputError("a lot step must be positive")
    magnitude = (abs(quantity) // lot_step) * lot_step
    return magnitude if quantity >= 0 else -magnitude


# ------------------------------------------------------------------------------- first days
@dataclass(frozen=True)
class TrendAccountDay:
    """One day of the trend book's account path ([G p.17] identity; R-9's 1.0 denominator)."""

    day_utc: date
    gross_pnl_usd: Fraction
    funding_usd: Fraction
    trading_costs_usd: Fraction
    equity_start_usd: Fraction
    equity_end_usd: Fraction
    daily_net_return: Fraction
    gross_exposure_usd: Fraction
    net_exposure_usd: Fraction

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the day (the [G p.16] per-day fields)."""
        return MappingProxyType(
            {
                "day": self.day_utc.isoformat(),
                "daily_net_account_return": exact_text(self.daily_net_return),
                "gross_pnl_usd": exact_text(self.gross_pnl_usd),
                "funding_usd": exact_text(self.funding_usd),
                "trading_costs_usd": exact_text(self.trading_costs_usd),
                "equity_start_usd": exact_text(self.equity_start_usd),
                "equity_end_usd": exact_text(self.equity_end_usd),
                "gross_exposure_usd": exact_text(self.gross_exposure_usd),
                "net_exposure_usd": exact_text(self.net_exposure_usd),
            }
        )


@dataclass(frozen=True)
class TrendAccount:
    """The trend account path after one execution: the days, the identity and the denominators."""

    days: tuple[TrendAccountDay, ...]
    starting_equity_usd: Fraction
    denominator_usd: Fraction
    denominator_label: str
    cost_scenarios: Mapping[str, tuple[Fraction, ...]]
    no_cost_returns: tuple[Fraction, ...]
    precision_text: str

    @property
    def final_equity_usd(self) -> Fraction:
        """The last day's closing equity (the starting equity when the account has no day)."""
        return self.days[-1].equity_end_usd if self.days else self.starting_equity_usd

    def equity_series(self) -> tuple[Fraction, ...]:
        """The closing equity of every day."""
        return tuple(day.equity_end_usd for day in self.days)

    def as_mapping(self) -> Mapping[str, object]:
        """The [G p.16]/[G p.20] account fields of this book."""
        return MappingProxyType(
            {
                "days": [dict(day.as_mapping()) for day in self.days],
                "starting_equity_usd": exact_text(self.starting_equity_usd),
                "denominator_usd": exact_text(self.denominator_usd),
                "denominator_label": self.denominator_label,
                "cost_scenarios": {
                    name: exact_text_list(values)
                    for name, values in sorted(self.cost_scenarios.items())
                },
                "no_cost_daily_returns": exact_text_list(self.no_cost_returns),
                "precision": self.precision_text,
            }
        )


def trend_account(
    inputs: BaselineInputs,
    execution: TrendExecution,
    *,
    days: int,
    settlement_ledger: SettlementLedger | None = None,
) -> TrendAccount:
    """The trend book's account path for ``days`` days after the execution day.

    Per day: ``gross_pnl = sum q_i.(P_t - P_{t-1})`` on the daily trade closes, ``funding`` the
    settlements of the day charged on the position actually held at the D98 settlement mark
    (``q.M.f``, positive = paid away, [G p.17]), ``trading_costs`` from the fill. The
    ``equity_end = equity_start + gross_pnl - funding - trading_costs`` identity is closed on every
    day, and the daily net return uses the constant 1.0 starting-equity denominator (R-9) with the
    PD21 buffer disclosed. The 1x/2x/3x scenarios and the no-cost variant recompute the whole series
    end to end ([G p.16]: no window is selected).

    Raises:
        InputError: a day's close or a settlement's mark is missing (nothing is forward-filled).
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    quantities = {
        fill.instrument_id: fill.lot_rounded_quantity
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    entry_prices = {
        fill.instrument_id: fill.fill_price_usd
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    starting = execution.starting_equity_usd
    entry_cost = execution.total_cost_usd
    equity = starting
    rows: list[TrendAccountDay] = []
    for index in range(days):
        day = execution.decision_day + timedelta(days=index)
        previous = day - timedelta(days=1)
        gross_pnl = Fraction(0)
        gross_exposure = Fraction(0)
        net_exposure = Fraction(0)
        for instrument_id, quantity in quantities.items():
            # a held position is valued at the freshest real observation of each day (class 8):
            # an incomplete day's own last traded close, never a stale carry
            today, _ = held_mark(inputs, instrument_id, day)
            basis = (
                entry_prices[instrument_id]
                if index == 0
                else held_mark(inputs, instrument_id, previous)[0]
            )
            gross_pnl += quantity * (today - basis)
            net_exposure += quantity * today
            gross_exposure += abs(quantity * today)
        funding = funding_of_day(inputs, execution, day, quantities, ledger=settlement_ledger)
        costs = entry_cost if index == 0 else Fraction(0)
        equity_end = equity + gross_pnl - funding - costs
        rows.append(
            TrendAccountDay(
                day_utc=day,
                gross_pnl_usd=gross_pnl,
                funding_usd=funding,
                trading_costs_usd=costs,
                equity_start_usd=equity,
                equity_end_usd=equity_end,
                daily_net_return=(equity_end - equity) / starting,
                gross_exposure_usd=gross_exposure,
                net_exposure_usd=net_exposure,
            )
        )
        equity = equity_end
    scenarios = {
        f"x{multiplier}": scenario_returns(
            inputs, execution, quantities, days=days, multiplier=multiplier
        )
        for multiplier in ledger.cost_scenario_multipliers
    }
    return TrendAccount(
        days=tuple(rows),
        starting_equity_usd=starting,
        denominator_usd=starting,
        denominator_label=TREND_DENOMINATOR_LABEL,
        cost_scenarios=MappingProxyType(scenarios),
        no_cost_returns=scenario_returns(inputs, execution, quantities, days=days, multiplier=0),
        precision_text=execution.precision_text,
    )


def close_on(inputs: BaselineInputs, instrument_id: str, day: date) -> Fraction:
    """The usable daily close of one instrument and day.

    Raises:
        InputError: the bar is absent or unusable (a held position is marked at a real close, never
            forward-filled; [G p.14]).
    """
    bar = inputs.daily_bar(instrument_id, day)
    if bar is None or not bar.usable:
        reason = "no bar" if bar is None else f"reason {bar.reason}"
        raise InputError(
            f"{instrument_id} {day.isoformat()}: the daily close needed to mark a held position is "
            f"unavailable ({reason}): a stale mark is never carried into a baseline return"
        )
    return bar.close_usd


def _prior_mark(inputs: BaselineInputs, instrument_id: str, day: date) -> tuple[date, Fraction]:
    """The last observed mark strictly before ``day`` (the class-9 unchanged mark).

    Raises:
        InputError: no earlier observation exists (the position cannot be marked before it has ever
            been priced) or the walk finds none within a decade of days.
    """
    cursor = day - timedelta(days=1)
    for _ in range(3660):  # a decade: far beyond any documented archive hole
        bar = inputs.daily_bar(instrument_id, cursor)
        if bar is not None and bar.close_usd > 0 and bar.hours_present >= 1:
            return cursor, bar.close_usd
        cursor -= timedelta(days=1)
    raise InputError(
        f"{instrument_id} {day.isoformat()}: no prior observed mark exists (the position has "
        "never been priced), so a venue no-trade day cannot hold it (never an invented price)"
    )


def held_mark(inputs: BaselineInputs, instrument_id: str, day: date) -> tuple[Fraction, str]:
    """The close used to VALUE an already-held position on ``day``, with its provenance ([G p.7]).

    The controller's class-8 decision: an incomplete day (fewer than 24 hourly slots) still has a
    **fresh, real venue observation** - the last hour that traded - and that is what a held
    position is marked at; D68's prohibition targets carrying an OLD day's mark forward without a
    fresh quote, and PD23's complete-day rule governs usability for **signals, fills, eligibility
    and the benchmark composition**, never this mark. The provenance is returned so the record can
    publish it (``incomplete_day_last_close`` with the hour count), and a bar with no traded close
    at all still refuses: there is nothing real to observe.

    A day the archive cannot serve resolves through the class-9/class-10 disambiguation:
    ``venue_no_trade_day(prior_mark=<day>)`` - the archived month has no rows for the day, the
    venue produced no new information, so the truthful value change is zero; or
    ``terminated(<last day>)`` - the day's month is strictly after the symbol's last archived
    period, the venue ENDED the instrument, and the position is closed at that last observed close
    (the caller realizes it; D52/D55's last-valid-close convention). An acquisition hole - a
    missing month inside the traded span, or no declared coverage at all - refuses.

    Raises:
        InputError: the bar is absent under the disambiguation above (an acquisition hole), carries
            no positive close, has no hourly slots at all, or a held day has no prior observation.
    """
    bar = inputs.daily_bar(instrument_id, day)
    if bar is None:
        # class 9/10, one hard disambiguation: the class-9 decision keeps a venue NO-TRADE day
        # (the archived month simply has no rows) at its prior mark, and the class-10 decision
        # closes a TERMINATED instrument (the archive ENDS - the day's month is strictly after the
        # symbol's last archived period, a venue fact: the venue stopped publishing the instrument)
        # at its last observed close; a hole INSIDE the traded span, or a world that declares no
        # coverage at all, is an ACQUISITION hole and refuses loudly (a data problem is never
        # masked). Nothing is invented in either held case: the prior mark is the last observed
        # price, and the terminal close is that same observation.
        covered = inputs.archive_periods.get(instrument_id)
        if not covered:
            raise InputError(
                f"{instrument_id} {day.isoformat()}: the archive manifest carries no entry for "
                f"{day.year:04d}-{day.month:02d}, so the missing day is an acquisition hole - the "
                "held position is not marked from an unarchived month (never an invented price)"
            )
        if (day.year, day.month) > max(covered):
            last_day, last_close = _prior_mark(inputs, instrument_id, day)
            return last_close, f"terminated({last_day.isoformat()})"
        if (day.year, day.month) not in covered:
            raise InputError(
                f"{instrument_id} {day.isoformat()}: the archive manifest carries no entry for "
                f"{day.year:04d}-{day.month:02d}, so the missing day is an acquisition hole - the "
                "held position is not marked from an unarchived month (never an invented price)"
            )
        prior_day, prior_close = _prior_mark(inputs, instrument_id, day)
        return prior_close, f"venue_no_trade_day(prior_mark={prior_day.isoformat()})"
    if bar.usable:
        return bar.close_usd, "usable_daily_close"
    if bar.close_usd > 0 and bar.hours_present >= 1:
        return bar.close_usd, (
            f"incomplete_day_last_close(hours={bar.hours_present},reason={bar.reason or 'unknown'})"
        )
    raise InputError(
        f"{instrument_id} {day.isoformat()}: the day has no traded close "
        f"({bar.hours_present} hourly slots, reason {bar.reason or 'unknown'}), so the held "
        "position cannot be marked at any real observation (never an invented price; [G p.14])"
    )


def funding_of_day(
    inputs: BaselineInputs,
    execution: TrendExecution,
    day: date,
    quantities: Mapping[str, Fraction],
    *,
    ledger: SettlementLedger | None = None,
) -> Fraction:
    """The day's funding charge ``sum q.M.f`` on the position actually held ([G p.17], D98).

    A settlement at or before the fill instant is never charged to this execution: on the entry day
    the position did not exist before the fill, and on a later day such a settlement belongs to the
    book carried into the fill (:func:`carry_into_fill`, [G p.17]'s event order).
    """
    total = Fraction(0)
    for instrument_id, quantity in quantities.items():
        for row in inputs.funding_rows(instrument_id):
            if row.calc_time_utc.date() != day:
                continue
            if row.calc_time_utc <= execution.fill_instant_utc:
                # [G p.17]'s event order: a settlement due at the fill instant settles on the
                # position held *before* the fill; on the entry day that position does not exist,
                # so a settlement exactly at the fill instant is never charged to the new book
                # (the driver charges it to the book carried into the fill instead)
                continue
            mark = settlement_mark_read(
                inputs,
                instrument_id,
                row.calc_time_utc,
                allow_missing=ledger is not None,
            )
            if ledger is not None:
                ledger.record(instrument_id, row.calc_time_utc, mark)
            if mark is None:
                # class 13: the venue's mark tape carries no bar for this settlement (the residual
                # after the class-13 re-acquisition); the settlement is skipped and recorded -
                # missing is never zero, and a guessed mark would be an invented number
                continue
            total += quantity * mark.venue_mark_usd * row.rate_decimal
    return total


@dataclass(frozen=True)
class TrendCarryIn:
    """The previous execution's positions marked from their close into this day's PD20 fill.

    A once-daily rule re-targets every day, so the book set at day ``D-1`` is still held when day
    ``D``'s 01:00 fill arrives: its P&L over ``(close(D-1), open(D))`` and the settlements due at or
    before that fill (charged on the position actually held, [G p.17]) belong to day ``D``'s record
    and are exactly the gap a single-execution account never sees.
    """

    day_utc: date
    previous_decision_day: date
    fill_instant_utc: datetime
    gross_pnl_usd: Fraction
    funding_usd: Fraction
    per_instrument_pnl_usd: Mapping[str, Fraction]
    quantities: Mapping[str, Fraction]
    #: Carried positions whose PD20 fill bar is absent: the position stands (PD24) and is marked
    #: from its previous close onward by the caller, with the [G p.7] ``no_trade`` gap recorded -
    #: a missing bar never refuses the run and is never marked at an invented price.
    unmarked: tuple[str, ...] = ()

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the carry-in."""
        return MappingProxyType(
            {
                "day": self.day_utc.isoformat(),
                "previous_decision_day": self.previous_decision_day.isoformat(),
                "fill_instant_utc": self.fill_instant_utc.isoformat(),
                "gross_pnl_usd": exact_text(self.gross_pnl_usd),
                "funding_usd": exact_text(self.funding_usd),
                "per_instrument_pnl_usd": exact_text_map(self.per_instrument_pnl_usd),
                "quantities": exact_text_map(self.quantities),
                "unmarked": list(self.unmarked),
            }
        )


def carry_into_fill(
    inputs: BaselineInputs,
    execution: TrendExecution,
    day: date,
    *,
    ledger: SettlementLedger | None = None,
) -> TrendCarryIn:
    """Mark the previous execution's book from its close into ``day``'s PD20 fill ([G p.17]).

    The previous execution must sit on the immediately preceding decision day (the once-daily
    schedule); the P&L is ``sum q_i.(open_i(fill) - close_i(previous day))`` and the funding is
    ``sum q_i.M_i.f_i`` over the settlements with ``previous midnight < t <= fill`` - the interval
    a daily driver has not charged anywhere else, with a settlement exactly at the fill instant
    charged to the position held **before** the fill ([G p.17]'s event order).

    A carried position whose PD20 fill bar is absent is **not** a refusal (design section 6: an
    order without a fill bar is unfilled with reason ``no_trade`` and the pre-trade position
    stands): it is excluded from the fill-mark P&L, listed in :attr:`TrendCarryIn.unmarked` and
    left in :attr:`TrendCarryIn.quantities`, so the caller marks it onward from its previous close
    and records the gap. A position is never marked at an invented price.

    Raises:
        InputError: the days are not consecutive, or a carried position has no usable previous
            close (nothing is forward-filled).
    """
    if day != execution.decision_day + timedelta(days=1):  # pragma: no cover - the driver checks
        raise InputError(
            f"{day.isoformat()}: the carry-in needs the immediately preceding decision day "
            f"({execution.decision_day.isoformat()})"
        )
    fill_instant = fill_instant_utc(decision_instant_utc(day))
    midnight = decision_instant_utc(day)
    pnl: dict[str, Fraction] = {}
    quantities: dict[str, Fraction] = {}
    unmarked: list[str] = []
    for fill in execution.fills:
        quantity = fill.lot_rounded_quantity
        if quantity == 0:
            continue
        instrument_id = fill.instrument_id
        previous_close, _ = held_mark(inputs, instrument_id, execution.decision_day)
        quantities[instrument_id] = quantity
        bar = inputs.hourly_bar(instrument_id, fill_instant)
        if bar is None:
            # design section 6: the order is unfilled with reason no_trade and the pre-trade
            # position stands; the caller books the standing position from its previous close
            unmarked.append(instrument_id)
            continue
        pnl[instrument_id] = quantity * (bar.open_usd - previous_close)
    funding = Fraction(0)
    for instrument_id, quantity in quantities.items():
        for row in inputs.funding_rows(instrument_id):
            if not (midnight <= row.calc_time_utc <= fill_instant):
                continue
            mark = settlement_mark_read(
                inputs,
                instrument_id,
                row.calc_time_utc,
                allow_missing=ledger is not None,
            )
            if ledger is not None:
                ledger.record(instrument_id, row.calc_time_utc, mark)
            if mark is None:
                # class 13: the venue carries no mark for this settlement; it is skipped and
                # recorded, never charged at a guessed mark (missing is never zero)
                continue
            funding += quantity * mark.venue_mark_usd * row.rate_decimal
    return TrendCarryIn(
        day_utc=day,
        previous_decision_day=execution.decision_day,
        fill_instant_utc=fill_instant,
        gross_pnl_usd=sum(pnl.values(), Fraction(0)),
        funding_usd=funding,
        per_instrument_pnl_usd=MappingProxyType(pnl),
        quantities=MappingProxyType(quantities),
        unmarked=tuple(sorted(unmarked)),
    )


def scenario_returns(
    inputs: BaselineInputs,
    execution: TrendExecution,
    quantities: Mapping[str, Fraction],
    *,
    days: int,
    multiplier: int,
) -> tuple[Fraction, ...]:
    """The daily net returns of one 1x/2x/3x scenario (or the no-cost variant at ``0``).

    The no-cost variant (``multiplier == 0``) is [G p.16]'s "no-cost output for arithmetic
    comparison": the same book and returns with neither execution costs nor funding (the pb5
    fixture's reading of the same instruction, ``02_xsmom.yaml`` ``no_cost_variant``).
    """
    starting = execution.starting_equity_usd
    equity = starting
    entry_cost = execution.cost_usd(multiplier) if multiplier > 0 else Fraction(0)
    out: list[Fraction] = []
    entry_prices = {
        fill.instrument_id: fill.fill_price_usd
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    for index in range(days):
        day = execution.decision_day + timedelta(days=index)
        previous = day - timedelta(days=1)
        gross_pnl = Fraction(0)
        for instrument_id, quantity in quantities.items():
            basis = (
                entry_prices[instrument_id]
                if index == 0
                else held_mark(inputs, instrument_id, previous)[0]
            )
            gross_pnl += quantity * (held_mark(inputs, instrument_id, day)[0] - basis)
        funding = (
            Fraction(0)
            if multiplier == 0
            else funding_of_day(inputs, execution, day, quantities, ledger=SettlementLedger())
        )
        costs = entry_cost if index == 0 else Fraction(0)
        equity_end = equity + gross_pnl - funding - costs
        out.append((equity_end - equity) / starting)
        equity = equity_end
    return tuple(out)


def volatility_of(returns: Sequence[Fraction], window: int) -> Radical:
    """The population daily volatility of one return window (PD11/D102; the PB4-owned rule)."""
    return risk_policy.daily_volatility(returns, window)


def weight_is_zero(weight: Weight) -> bool:
    """True iff a weight is exactly zero (the E-PB5-1 flat instrument's weight)."""
    return weight_compare(weight, Fraction(0)) == 0
