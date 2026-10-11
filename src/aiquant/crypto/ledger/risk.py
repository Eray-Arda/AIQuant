"""Risk constraints, the margin hook and the [G p.19] stress scenarios (PB4 owns this file).

[G p.19]: "Begin with total absolute exposure <= 1.0 times equity. For the cross-sectional
baseline, target each side at 0.5 and net exposure near zero ... Cap each instrument at 10 % of
equity and each individual order at the participation limit. Unallocated weight remains cash." For
trend: "estimate volatility from trailing daily returns and optionally target 10 % annualized
portfolio volatility using a lagged covariance estimate. Apply exposure and concentration caps
after scaling and report realized exposure." Margin: "If historical margin tiers cannot be
reconstructed, retain conservative buffers and label liquidation realism limited."

Frozen readings applied here (each cited; nothing is a local default):

* the caps order **instrument -> leg -> gross, no redistribution, excess to cash** is D102's reading
  by reference to the pb4 fixture SCHEMA section 4.3 (the spec's ``risk.caps_applied_after_scaling``
  orders scaling before the caps, not the caps among themselves);
* the volatility-target scalar is ``sqrt(365)`` with the **population (n = 30)** covariance
  (D102; ``baselines.baseline_annualization`` supplies the crypto annualization convention), the
  n-1 and sqrt(252) alternatives being labelled sensitivities;
* the margin model uses **maintenance margin = 1/80 of notional**, liquidation at the mark with the
  flat-close cost charged (D102 by reference to the pb4 fixture, whose SCHEMA section 4 escalates
  numeric rule because ``risk.margin_rules`` in the spec is a sentence); the model is labelled
  "liquidation realism limited" per PD8;
* the five [G p.19] stress scenarios are **inputs** (:class:`StressScenarioInput`), never hard-coded
  threats or frequency claims.

The module holds policy only: it never accumulates a ledger. The PB3 engines consume
:class:`RiskLimits`/``carry_capital`` as declared inputs, and PB4 extends the stress set.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import isqrt
from types import MappingProxyType

from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.runs.numbers import SQRT_SIGNIFICANT_DIGITS, sqrt_decimal_text

__all__ = [
    "CAPS_ORDER",
    "LIQUIDATION_REALISM_LABEL",
    "AdverseMoveOutcome",
    "CappedBook",
    "CarryCapital",
    "MarginModel",
    "RiskLimits",
    "StressOutcome",
    "StressScenario",
    "StressScenarioInput",
    "VolTargetScalar",
    "WeightBook",
    "adverse_move",
    "apply_caps",
    "apply_stress",
    "book_of",
    "carry_capital",
    "inverse_vol_weights",
    "population_covariance",
    "portfolio_daily_variance",
    "realized_exposure",
    "scale_to_gross",
    "vol_target_scalar",
]

#: D102's frozen caps order (spec ``risk.caps_applied_after_scaling`` orders scaling first).
CAPS_ORDER: tuple[str, ...] = ("instrument", "leg", "gross")

#: [G p.19]/PD8 label of every margin number this module publishes.
LIQUIDATION_REALISM_LABEL = "liquidation realism limited"


@dataclass(frozen=True)
class RiskLimits:
    """The [G p.19] limits of one book, read from the frozen spec."""

    instrument_weight_max: Fraction
    leg_weight_max: Fraction
    gross_target: Fraction
    gross_hard_max: Fraction
    cash_buffer_fraction: Fraction
    book: str = "xsmom"

    @classmethod
    def for_book(cls, book: str, parameters: LedgerParameters) -> RiskLimits:
        """The limits of one book.

        ``xsmom`` targets gross 1.0 (the [G p.19] long-short baseline bounds each side at 0.5);
        ``trend`` targets the PD21 buffered 0.98; ``carry`` uses the PD16 v2 committed-capital
        structure with gross 1.0 of the committed capital. The hard [G p.19] cap stays 1.0 either
        way, and the PD21 buffer is a target, never a hard cap ([G p.19] allows 1.0).

        Raises:
            InputError: an unknown book.
        """
        if book not in ("xsmom", "trend", "carry"):
            raise InputError(f"unknown book {book!r}; expected 'xsmom', 'trend' or 'carry'")
        return cls(
            instrument_weight_max=parameters.instrument_weight_max,
            leg_weight_max=Fraction(1, 2),
            gross_target=(parameters.target_gross_exposure_max if book == "trend" else Fraction(1)),
            gross_hard_max=parameters.gross_exposure_max,
            cash_buffer_fraction=parameters.cash_buffer_fraction,
            book=book,
        )


@dataclass(frozen=True)
class WeightBook:
    """A signed weight book with its gross, net and unallocated (cash) weight ([G p.19])."""

    weights: Mapping[str, Fraction]
    gross: Fraction
    net: Fraction
    unallocated: Fraction

    def scaled(self, factor: Fraction) -> WeightBook:
        """The multiplicatively scaled book (the proportional gross scaling of D102)."""
        return book_of({name: weight * factor for name, weight in self.weights.items()})


def book_of(weights: Mapping[str, Fraction]) -> WeightBook:
    """Summarise a weight map: gross = sum|w|, net = sum w, unallocated = 1 - gross."""
    gross = sum((abs(weight) for weight in weights.values()), Fraction(0))
    net = sum(weights.values(), Fraction(0))
    return WeightBook(
        weights=MappingProxyType(dict(weights)),
        gross=gross,
        net=net,
        unallocated=1 - gross,
    )


def scale_to_gross(weights: Mapping[str, Fraction], target_gross: Fraction) -> WeightBook:
    """Scale a book proportionally so ``sum|w| = target_gross`` (no shape change, D102).

    Raises:
        InputError: a negative target or a book that is already flat.
    """
    if target_gross < 0:
        raise InputError("a gross target must not be negative")
    book = book_of(weights)
    if book.gross == 0:
        raise InputError("cannot scale a flat book to a gross target")
    return book.scaled(target_gross / book.gross)


@dataclass(frozen=True)
class CappedBook:
    """The caps pipeline's result and every intermediate ([G p.19]; D102 order)."""

    candidate: WeightBook
    after_vol_scalar: WeightBook
    after_instrument_cap: WeightBook
    after_leg_cap: WeightBook
    final: WeightBook
    scale_factors: Mapping[str, Fraction]
    instrument_excess: Fraction
    leg_excess: Fraction
    gross_excess: Fraction
    excess_to_cash: Fraction
    caps_order: tuple[str, ...] = CAPS_ORDER

    @property
    def realized_gross(self) -> Fraction:
        """The realized gross exposure after every cap ([G p.19]: report realized exposure)."""
        return self.final.gross

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary of the pipeline (decimal strings)."""
        return MappingProxyType(
            {
                "candidate_gross": _text(self.candidate.gross),
                "after_vol_scalar_gross": _text(self.after_vol_scalar.gross),
                "after_instrument_cap_gross": _text(self.after_instrument_cap.gross),
                "after_leg_cap_gross": _text(self.after_leg_cap.gross),
                "final_gross": _text(self.final.gross),
                "final_net": _text(self.final.net),
                "unallocated_weight": _text(self.final.unallocated),
                "excess_to_cash": _text(self.excess_to_cash),
                "caps_order": list(self.caps_order),
            }
        )


def _text(value: Fraction) -> str:
    from aiquant.runs.numbers import decimal_text

    return decimal_text(value)[0]


def apply_caps(
    weights: Mapping[str, Fraction],
    limits: RiskLimits,
    *,
    vol_scalar: Fraction | None = None,
) -> CappedBook:
    """Apply the D102 caps order: instrument -> leg -> gross, excess to cash, no redistribution.

    ``vol_scalar`` is the PD22/PD11 volatility-target scalar applied *before* the caps (it is a
    scaling step, [G p.19] "apply exposure and concentration caps after scaling"); the scalar is not
    re-derived here, it is an input so the same function serves both books.
    """
    if vol_scalar is not None and vol_scalar <= 0:
        raise InputError("a volatility scalar must be positive")
    candidate = book_of(weights)
    after_scalar = candidate.scaled(vol_scalar) if vol_scalar is not None else candidate
    capped: dict[str, Fraction] = {}
    instrument_excess = Fraction(0)
    for name in sorted(after_scalar.weights):
        weight = after_scalar.weights[name]
        limit = limits.instrument_weight_max
        if abs(weight) > limit:
            instrument_excess += abs(weight) - limit
            capped[name] = limit if weight > 0 else -limit
        else:
            capped[name] = weight
    after_instrument = book_of(capped)

    long_names = [n for n, w in capped.items() if w > 0]
    short_names = [n for n, w in capped.items() if w < 0]
    long_leg = sum((capped[n] for n in long_names), Fraction(0))
    short_leg = -sum((capped[n] for n in short_names), Fraction(0))
    leg_excess = Fraction(0)
    leg_capped = dict(capped)
    leg_factor = Fraction(1)
    for names, leg in ((long_names, long_leg), (short_names, short_leg)):
        if leg > limits.leg_weight_max:
            side_factor = limits.leg_weight_max / leg
            leg_factor = min(leg_factor, side_factor)
            leg_excess += leg - limits.leg_weight_max
            for name in names:
                leg_capped[name] = leg_capped[name] * side_factor
    after_leg = book_of(leg_capped)

    gross_excess = Fraction(0)
    if after_leg.gross > limits.gross_target:
        gross_excess = after_leg.gross - limits.gross_target
        factor = limits.gross_target / after_leg.gross
        final = after_leg.scaled(factor)
    else:
        factor = Fraction(1)
        final = after_leg

    scale_factors = MappingProxyType(
        {
            "vol_scalar": vol_scalar if vol_scalar is not None else Fraction(1),
            "leg": leg_factor,
            "gross": factor,
        }
    )
    excess_to_cash = instrument_excess + leg_excess + gross_excess
    return CappedBook(
        candidate=candidate,
        after_vol_scalar=after_scalar,
        after_instrument_cap=after_instrument,
        after_leg_cap=after_leg,
        final=final,
        scale_factors=scale_factors,
        instrument_excess=instrument_excess,
        leg_excess=leg_excess,
        gross_excess=gross_excess,
        excess_to_cash=excess_to_cash,
    )


# ------------------------------------------------------------------------------- volatility target
def population_covariance(
    returns: Mapping[str, Sequence[Fraction]], window: int
) -> tuple[tuple[str, ...], tuple[tuple[Fraction, ...], ...]]:
    """The population (n) covariance of the trailing ``window`` returns per instrument.

    D102 fixes the estimator (population, n = 30) and the annualization (sqrt(365)); the arithmetic
    here is exact, so the only irrational step is the square root of the portfolio variance.

    Raises:
        InputError: fewer than two instruments, a series shorter than ``window``, or mixed lengths.
    """
    names = tuple(sorted(returns))
    if len(names) < 2:
        raise InputError("a covariance needs at least two instruments")
    series = {name: list(returns[name])[-window:] for name in names}
    lengths = {len(values) for values in series.values()}
    if lengths != {window}:
        raise InputError(
            f"every series needs exactly {window} returns (trailing window), got {sorted(lengths)}"
        )
    means = {name: sum(values, Fraction(0)) / window for name, values in series.items()}
    matrix: list[list[Fraction]] = []
    for left in names:
        row: list[Fraction] = []
        for right in names:
            total = Fraction(0)
            for a, b in zip(series[left], series[right], strict=True):
                total += (a - means[left]) * (b - means[right])
            row.append(total / window)
        matrix.append(row)
    return names, tuple(tuple(row) for row in matrix)


def portfolio_daily_variance(
    weights: Mapping[str, Fraction], names: Sequence[str], covariance: Sequence[Sequence[Fraction]]
) -> Fraction:
    """``w^T Sigma w`` — the exact daily variance of the weighted book (PD11/D102).

    Raises:
        InputError: a weight names an instrument outside the covariance matrix.
    """
    index = {name: position for position, name in enumerate(names)}
    total = Fraction(0)
    for left, left_weight in weights.items():
        if left not in index:
            raise InputError(f"{left} is not in the covariance matrix")
        for right, right_weight in weights.items():
            if right not in index:
                raise InputError(f"{right} is not in the covariance matrix")
            total += left_weight * covariance[index[left]][index[right]] * right_weight
    return total


@dataclass(frozen=True)
class VolTargetScalar:
    """``0.10 / (sigma_daily(w) . sqrt(annualization))`` with its exact square (PD11/D102)."""

    target_annualized: Fraction
    daily_variance: Fraction
    annualization_years: Fraction = Fraction(365)

    def __post_init__(self) -> None:
        if self.daily_variance < 0:
            raise InputError("a variance must not be negative")
        if self.annualization_years <= 0:
            raise InputError("the annualization factor must be positive")

    @property
    def exact_square(self) -> Fraction:
        """The exact fraction whose square root IS the scalar (undefined variance refuses)."""
        if self.daily_variance == 0:
            raise InputError(
                "a zero portfolio variance has no volatility-target scalar (the target would be "
                "unbounded); the caller must skip the scaling and report it"
            )
        return self.target_annualized**2 / (self.annualization_years * self.daily_variance)

    @property
    def as_fraction(self) -> Fraction | None:
        """The scalar when it is rational (a perfect square), else ``None``."""
        square = self.exact_square
        num_root, den_root = isqrt(square.numerator), isqrt(square.denominator)
        if num_root * num_root == square.numerator and den_root * den_root == square.denominator:
            return Fraction(num_root, den_root)
        return None

    @property
    def decimal(self) -> str:
        """The scalar as a 25-significant-digit decimal (the pb4 radical convention)."""
        return sqrt_decimal_text(self.exact_square)

    @property
    def annualized_volatility_decimal(self) -> str:
        """``sigma_daily(w) . sqrt(annualization)`` as a 25-digit decimal, for the report."""
        return sqrt_decimal_text(self.daily_variance * self.annualization_years)

    @property
    def significant_digits(self) -> int:
        """Digits of :attr:`decimal`."""
        return SQRT_SIGNIFICANT_DIGITS


def vol_target_scalar(
    *,
    daily_variance: Fraction,
    target_annualized: Fraction,
    annualization_years: Fraction = Fraction(365),
) -> VolTargetScalar:
    """Build the PD11/D102 volatility-target scalar from the exact portfolio variance."""
    return VolTargetScalar(
        target_annualized=target_annualized,
        daily_variance=daily_variance,
        annualization_years=annualization_years,
    )


def inverse_vol_weights(
    *, signs: Mapping[str, Fraction], daily_vols: Mapping[str, Fraction]
) -> Mapping[str, Fraction]:
    """``sign_i / vol_i`` per instrument (PD22's trend raw weights; exact).

    Raises:
        InputError: a missing or non-positive volatility, or a sign outside {-1, 0, 1}.
    """
    out: dict[str, Fraction] = {}
    for name in sorted(signs):
        sign = signs[name]
        if sign not in (Fraction(-1), Fraction(0), Fraction(1)):
            raise InputError(f"{name}: a trend sign must be -1, 0 or +1, got {sign}")
        if name not in daily_vols:
            raise InputError(f"{name}: no volatility for the inverse-vol weight")
        vol = daily_vols[name]
        if vol <= 0:
            raise InputError(f"{name}: a non-positive volatility has no inverse")
        out[name] = sign / vol
    return MappingProxyType(out)


def realized_exposure(
    *,
    positions: Mapping[str, Fraction],
    marks: Mapping[str, Fraction],
    equity: Fraction,
) -> Mapping[str, Fraction]:
    """Per-instrument realized exposure as a fraction of equity ([G p.19]: report it).

    Raises:
        InputError: a non-positive equity or a held instrument without a mark.
    """
    if equity <= 0:
        raise InputError("realized exposure needs a positive equity")
    out: dict[str, Fraction] = {}
    for name in sorted(positions):
        quantity = positions[name]
        if quantity == 0:
            continue
        if name not in marks:
            raise InputError(f"{name}: a held position without a mark has no exposure")
        out[name] = quantity * marks[name] / equity
    return MappingProxyType(out)


# --------------------------------------------------------------------------------- margin / stress
@dataclass(frozen=True)
class MarginModel:
    """The D102 margin reading: maintenance 1/80 of notional, liquidation at the mark.

    ``risk.margin_rules`` in the crypto spec is a sentence ("effective margin rules ... otherwise
    conservative buffers"), so no number can be read from it; D102 froze the pb4 fixture's
    ``mm = 1/80`` as the value to use and PB4's SCHEMA section 4 records it as an input parameter
    with alternatives (0.05 conservative, 0.005 venue-like BTC tier). Every published number
    carries the "liquidation realism limited" label (PD8).
    """

    maintenance_fraction: Fraction = Fraction(1, 80)
    label: str = LIQUIDATION_REALISM_LABEL

    def __post_init__(self) -> None:
        if not (0 < self.maintenance_fraction < 1):
            raise InputError("a maintenance fraction must lie strictly between 0 and 1")

    def maintenance_margin(self, *, quantity: Fraction, mark_price: Fraction) -> Fraction:
        """``mm . |q| . mark`` — the maintenance requirement of the position ([G p.19])."""
        if mark_price <= 0:
            raise InputError("a mark price must be positive")
        return self.maintenance_fraction * abs(quantity) * mark_price

    def liquidation_required(
        self, *, equity: Fraction, quantity: Fraction, mark_price: Fraction
    ) -> bool:
        """True iff ``equity < mm . |q| . mark`` at the check instant (the D102 rule)."""
        return equity < self.maintenance_margin(quantity=quantity, mark_price=mark_price)

    def forced_close_cost(
        self, *, quantity: Fraction, mark_price: Fraction, cost_rate: Fraction
    ) -> Fraction:
        """The flat-close cost at the mark ([G p.18]'s per-side rate; D102 charges it)."""
        return abs(quantity) * mark_price * cost_rate


class StressScenario(StrEnum):
    """The five [G p.19] project stress scenarios (never frequency claims)."""

    OVERNIGHT_MOVE_30_PCT = "30_percent_overnight_move"
    MARK_TRADE_DISLOCATION = "mark_trade_price_dislocation"
    NEGATIVE_FUNDING_SPIKE = "negative_funding_spike"
    UNTRADEABLE_HELD_ASSET = "untradeable_held_asset"
    COLLATERAL_DEPEG = "collateral_depeg"


@dataclass(frozen=True)
class StressScenarioInput:
    """One stress scenario as declared inputs ([G p.19]: project scenarios, not hard-coded)."""

    scenario: StressScenario
    parameters: Mapping[str, Fraction]
    label: str = "project stress scenario, not a frequency claim"

    def value(self, name: str) -> Fraction:
        """One declared parameter.

        Raises:
            InputError: the parameter was not declared (a stress number is never assumed).
        """
        try:
            return self.parameters[name]
        except KeyError:
            raise InputError(
                f"{self.scenario.value}: the scenario input {name!r} was not declared"
            ) from None


@dataclass(frozen=True)
class StressOutcome:
    """The outcome of one stress scenario: losses and failed executions stay inside equity."""

    scenario: StressScenario
    label: str
    pnl: Fraction
    wallet_before: Fraction
    wallet_after: Fraction
    equity_after: Fraction
    survives: bool
    components: Mapping[str, Fraction]
    detail: str = ""

    def __post_init__(self) -> None:
        # [G p.19]: losses and failed executions flow into equity and never disappear, so the
        # stressed equity is the pre-stress wallet plus the scenario's P&L and nothing else
        if self.wallet_before + self.pnl != self.equity_after:
            raise InputError(
                f"{self.scenario.value}: the stressed equity must equal the pre-stress wallet plus "
                f"the P&L ({self.wallet_before} + {self.pnl} != {self.equity_after})"
            )


def apply_stress(
    *,
    scenario_input: StressScenarioInput,
    positions: Mapping[str, Fraction],
    marks: Mapping[str, Fraction],
    wallet: Fraction,
    cost_rate: Fraction | None = None,
) -> StressOutcome:
    """Apply one [G p.19] stress scenario to a held book (the scenario is the input).

    The five scenarios ([G p.19]): a 30 % overnight move, a mark/trade-price dislocation, a negative
    funding spike, an untradeable held asset and a collateral depeg. Every one reports the account
    after the stress with the loss or the failed execution inside it, so nothing disappears from the
    record. A refusal is a failure mode, never a zero.
    """
    scenario = scenario_input.scenario
    if scenario is StressScenario.OVERNIGHT_MOVE_30_PCT:
        move = scenario_input.value("move_fraction")
        pnl = Fraction(0)
        for name, quantity in positions.items():
            if quantity == 0:
                continue
            mark = marks.get(name)
            if mark is None:
                raise InputError(f"{name}: the overnight move needs the instrument's mark")
            pnl += quantity * (mark * (1 + move) - mark)
        return StressOutcome(
            scenario=scenario,
            label=scenario_input.label,
            pnl=pnl,
            wallet_before=wallet,
            wallet_after=wallet,
            equity_after=wallet + pnl,
            survives=wallet + pnl > 0,
            components=MappingProxyType({"price_move_pnl": pnl}),
            detail=f"a declared {_text(move)} move applied to every mark",
        )
    if scenario is StressScenario.MARK_TRADE_DISLOCATION:
        trade_price = scenario_input.value("trade_price")
        mark_price = scenario_input.value("mark_price")
        pnl_mark = Fraction(0)
        pnl_trade = Fraction(0)
        for name, quantity in positions.items():
            if quantity == 0:
                continue
            mark = marks.get(name)
            if mark is None:
                raise InputError(f"{name}: the dislocation needs the instrument's mark")
            pnl_mark += quantity * (mark_price - mark)
            pnl_trade += quantity * (trade_price - mark)
        return StressOutcome(
            scenario=scenario,
            label=scenario_input.label,
            pnl=pnl_mark,
            wallet_before=wallet,
            wallet_after=wallet,
            equity_after=wallet + pnl_mark,
            survives=True,
            components=MappingProxyType(
                {"marked_at_the_mark": pnl_mark, "marked_at_the_trade_price": pnl_trade}
            ),
            detail="both marking readings are published; the venue marks at the mark price",
        )
    if scenario is StressScenario.NEGATIVE_FUNDING_SPIKE:
        rate = scenario_input.value("funding_rate")
        mark_price = scenario_input.value("mark_price")
        charged = Fraction(0)
        for quantity in positions.values():
            if quantity == 0:
                continue
            charged += quantity * mark_price * rate
        return StressOutcome(
            scenario=scenario,
            label=scenario_input.label,
            pnl=-charged,
            wallet_before=wallet,
            wallet_after=wallet - charged,
            equity_after=wallet - charged,
            survives=wallet - charged > 0,
            components=MappingProxyType({"funding_charged": charged}),
            detail=(
                "a separately declared adverse rate (signed funding is never multiplied by two, "
                "[G p.18])"
            ),
        )
    if scenario is StressScenario.UNTRADEABLE_HELD_ASSET:
        reason = scenario_input.parameters.get("reason_code")
        return StressOutcome(
            scenario=scenario,
            label=scenario_input.label,
            pnl=Fraction(0),
            wallet_before=wallet,
            wallet_after=wallet,
            equity_after=wallet,
            survives=True,
            components=MappingProxyType(
                {"retained_exposure": sum(positions.values(), Fraction(0))}
            ),
            detail=(
                "the order cannot fill: the exposure is retained and stressed, no executable price "
                "is created" + (f" (reason code {reason})" if reason is not None else "")
            ),
        )
    if scenario is StressScenario.COLLATERAL_DEPEG:
        factor = scenario_input.value("depeg_factor")
        stressed_wallet = wallet * factor
        return StressOutcome(
            scenario=scenario,
            label=scenario_input.label,
            pnl=stressed_wallet - wallet,
            wallet_before=wallet,
            wallet_after=stressed_wallet,
            equity_after=stressed_wallet,
            survives=stressed_wallet > 0,
            components=MappingProxyType(
                {
                    "at_par": wallet,
                    "marked_down": stressed_wallet,
                    "depeg_factor": factor,
                }
            ),
            detail=(
                "a stablecoin-denominated return is not automatically a USD return during a depeg "
                "(PD12); no FX series is acquired"
            ),
        )
    raise InputError(f"unsupported stress scenario {scenario!r}")


# ------------------------------------------------------------------------------------------ carry
@dataclass(frozen=True)
class CarryCapital:
    """The PD16 v2 / D84 / D99 carry capital structure of one matched two-leg position."""

    spot_budget: Fraction
    perp_budget: Fraction
    collateral_budget: Fraction
    budget_total: Fraction
    matched_quantity: Fraction
    spot_quantity: Fraction
    perp_quantity: Fraction
    spot_reference_price: Fraction
    perp_reference_price: Fraction
    cost_rate: Fraction
    deployed_spot_notional: Fraction
    deployed_perp_notional: Fraction
    deployed_total: Fraction
    collateral_multiple: Fraction

    @property
    def budget_denominator(self) -> Fraction:
        """The PD16 v2 return denominator: 0.5E spot + 0.65E collateral = 1.15E."""
        return self.budget_total

    @property
    def return_on_committed_capital_denominator(self) -> Fraction:
        """Alias of :attr:`budget_denominator` so the report's denominator is never implicit."""
        return self.budget_total


def carry_capital(
    *,
    starting_equity: Fraction,
    spot_reference_price: Fraction,
    perp_reference_price: Fraction,
    spot_lot_step: Fraction,
    perp_lot_step: Fraction,
    cost_rate: Fraction,
) -> CarryCapital:
    """Size the matched two-leg carry ([G p.16], PD16 v2/D84, D99/R-5).

    Each leg is sized from ``0.5E`` with the cost reserve (``0.5E/((1+c).P)``), lot-rounded toward
    zero (PD9), and the traded quantity is the **smaller** of the two so the base-asset quantities
    match exactly ([G p.16] "Match base-asset quantities"; D99). The unallocated remainder stays
    cash. The derivative collateral budget is ``1.3 x the short leg's notional`` (PD16) and is never
    netted against the spot account; the budget totals ``1.15E`` with no borrowed capital.
    """
    if starting_equity <= 0:
        raise InputError("the carry needs a positive starting equity")
    for price in (spot_reference_price, perp_reference_price):
        if price <= 0:
            raise InputError("carry reference prices must be positive")
    legacy = starting_equity / 2
    spot_quantity = _floor_to_lot(legacy / (1 + cost_rate) / spot_reference_price, spot_lot_step)
    perp_quantity = _floor_to_lot(legacy / (1 + cost_rate) / perp_reference_price, perp_lot_step)
    matched = min(spot_quantity, perp_quantity)
    if matched <= 0:
        raise InputError(
            "the carry matched quantity rounds to zero: the starting equity is below one lot"
        )
    deployed_spot = matched * spot_reference_price
    deployed_perp = matched * perp_reference_price
    collateral = Fraction(13, 10) * deployed_perp
    return CarryCapital(
        spot_budget=legacy,
        perp_budget=legacy,
        collateral_budget=Fraction(65, 100) * starting_equity,
        budget_total=Fraction(115, 100) * starting_equity,
        matched_quantity=matched,
        spot_quantity=spot_quantity,
        perp_quantity=perp_quantity,
        spot_reference_price=spot_reference_price,
        perp_reference_price=perp_reference_price,
        cost_rate=cost_rate,
        deployed_spot_notional=deployed_spot,
        deployed_perp_notional=deployed_perp,
        deployed_total=deployed_spot + collateral,
        collateral_multiple=Fraction(13, 10),
    )


@dataclass(frozen=True)
class AdverseMoveOutcome:
    """The short leg under a declared adverse move ([G p.19], PD16 v2/D84)."""

    price_move: Fraction
    short_leg_pnl: Fraction
    collateral_after: Fraction
    maintenance_margin_after: Fraction
    margin_surplus_after: Fraction
    survives: bool


def adverse_move(
    *,
    matched_quantity: Fraction,
    entry_price: Fraction,
    move_fraction: Fraction,
    collateral: Fraction,
    margin: MarginModel | None = None,
) -> AdverseMoveOutcome:
    """The short leg's P&L under a declared adverse move, with the collateral that must survive.

    [G p.19]/PD16 v2: the short leg must survive a large adverse price move with **no transfers from
    the spot account**. ``move_fraction`` is signed and adverse for the short when positive (the
    price rises).
    """
    model = margin or MarginModel()
    price_move = entry_price * move_fraction
    pnl = -matched_quantity * price_move  # the short loses when the price rises
    collateral_after = collateral + pnl
    maintenance = model.maintenance_margin(
        quantity=matched_quantity, mark_price=entry_price + price_move
    )
    return AdverseMoveOutcome(
        price_move=price_move,
        short_leg_pnl=pnl,
        collateral_after=collateral_after,
        maintenance_margin_after=maintenance,
        margin_surplus_after=collateral_after - maintenance,
        survives=collateral_after > 0 and collateral_after >= maintenance,
    )


def _floor_to_lot(quantity: Fraction, lot_step: Fraction) -> Fraction:
    """Round a positive quantity toward zero to the lot step (PD9)."""
    if lot_step <= 0:
        raise InputError("a lot step must be positive")
    steps = quantity // lot_step
    return steps * lot_step


def shift_scenario(
    *, base: StressScenarioInput, parameter: str, value: Fraction
) -> StressScenarioInput:
    """A copy of a stress scenario with one parameter changed (a labelled sensitivity)."""
    parameters = dict(base.parameters)
    if parameter not in parameters:
        raise InputError(f"{base.scenario.value}: {parameter!r} is not a declared parameter")
    parameters[parameter] = value
    return StressScenarioInput(
        scenario=base.scenario,
        parameters=MappingProxyType(parameters),
        label=f"{base.label} (sensitivity: {parameter} = {_text(value)})",
    )


def stress_scenarios(*, parameters: Mapping[str, Fraction]) -> Mapping[str, StressScenarioInput]:
    """The five [G p.19] scenarios as one declared input map, keyed by the scenario value."""
    out: dict[str, StressScenarioInput] = {}
    for scenario in StressScenario:
        out[scenario.value] = StressScenarioInput(
            scenario=scenario, parameters=MappingProxyType(dict(parameters))
        )
    return MappingProxyType(out)


def book_fields(book: WeightBook) -> Mapping[str, Fraction]:
    """The gross/net/unallocated triple of a book (a small helper for reports)."""
    return MappingProxyType({"gross": book.gross, "net": book.net, "unallocated": book.unallocated})
