"""Cost model of the crypto ledger (PD10/[G p.18]; PB4 owns this file from here on).

[G p.18]: "For each fill, use fee plus half-spread plus slippage/impact as fractions of fill
notional. If the fill price already includes spread/impact, do not deduct those amounts again."
"Funding is a separate realized cash flow." "For a portfolio, traded fraction is
sum(abs(target_weight - pretrade_weight)); a move from +10 % to -10 % trades 20 % of equity."
"Use historical fee schedules where available ... If unavailable, state a conservative fixed
scenario; do not insert today's discounted maker fee."

The frozen scenario (PD10, ``costs.*``) is 5 bp taker fee + 2 bp half-spread + 3 bp slippage/impact
= 10 bp per side of **filled** notional at 1x/2x/3x, with no maker rebate. Every value is read from
crypto spec through :class:`~aiquant.crypto.ledger.inputs.LedgerParameters`; nothing here is a local
default. The impact sensitivity is [G p.18]'s ``Y x daily_vol x sqrt(order_notional/daily_volume)``
with ``Y in {0.5, 1, 2}`` scenario coefficients — never an estimate of this project.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.runs.numbers import SQRT_SIGNIFICANT_DIGITS, sqrt_decimal_text

__all__ = [
    "BP",
    "CostModel",
    "FillCost",
    "FillPriceBasis",
    "ImpactEstimate",
    "LotRounding",
    "ParticipationCap",
    "ScenarioArithmetic",
    "TurnoverCost",
    "execution_cost",
    "impact_estimate",
    "impact_scenarios",
    "lot_round_toward_zero",
    "participation_cap_notional",
    "scenario_arithmetic",
    "turnover",
    "turnover_cost",
]

#: One basis point as an exact fraction (a cost of 10 bp is ``10 * BP``).
BP: Fraction = Fraction(1, 10_000)


@dataclass(frozen=True)
class CostModel:
    """The declared cost scenario, read from the frozen spec (PD10; [G p.18])."""

    taker_fee_bp_per_side: Fraction
    half_spread_bp_per_side: Fraction
    slippage_impact_bp_per_side: Fraction
    scenario_multipliers: tuple[int, ...]
    label: str = "declared conservative cost scenario"
    maker_rebate: str = "none (never insert today's discounted maker fee)"

    @classmethod
    def from_parameters(cls, parameters: LedgerParameters) -> CostModel:
        """Build the cost model from the spec-derived ledger parameters."""
        return cls(
            taker_fee_bp_per_side=parameters.taker_fee_bp_per_side,
            half_spread_bp_per_side=parameters.half_spread_bp_per_side,
            slippage_impact_bp_per_side=parameters.slippage_impact_bp_per_side,
            scenario_multipliers=parameters.cost_scenario_multipliers,
        )

    @property
    def total_bp_per_side(self) -> Fraction:
        """5 + 2 + 3 = 10 bp per side at 1x (``costs.total_bp_per_side``)."""
        return (
            self.taker_fee_bp_per_side
            + self.half_spread_bp_per_side
            + self.slippage_impact_bp_per_side
        )

    def rate_per_side(self, multiplier: int = 1) -> Fraction:
        """The per-side cost fraction at ``multiplier`` x (PD10's 1x/2x/3x stress).

        Raises:
            InputError: the multiplier is not one of the spec's scenario multipliers.
        """
        if isinstance(multiplier, bool) or multiplier not in self.scenario_multipliers:
            raise InputError(
                f"cost multiplier {multiplier!r} is not one of {list(self.scenario_multipliers)} "
                "(costs.cost_scenario_multipliers)"
            )
        return self.total_bp_per_side * multiplier * BP

    def cost_scenarios(self) -> Mapping[str, Fraction]:
        """The per-side rate of every scenario multiplier, keyed ``"1x"``/``"2x"``/``"3x"``."""
        return MappingProxyType({f"{m}x": self.rate_per_side(m) for m in self.scenario_multipliers})

    def fill_cost(
        self,
        *,
        instrument_id: str,
        fill_notional: Fraction,
        multiplier: int = 1,
        spread_impact_already_in_price: bool = False,
    ) -> FillCost:
        """The cost of one fill ([G p.18]; fees on filled notional only, PD9).

        ``spread_impact_already_in_price`` implements the no-double-charge rule: when the fill price
        already carries the half-spread and the impact, only the fee is deducted again.

        Raises:
            InputError: a negative notional.
        """
        if fill_notional < 0:
            raise InputError("a fill notional must not be negative")
        self.rate_per_side(multiplier)  # validates the multiplier before any arithmetic
        fee = self.taker_fee_bp_per_side * multiplier * BP * fill_notional
        if spread_impact_already_in_price:
            half_spread = Fraction(0)
            slippage = Fraction(0)
        else:
            half_spread = self.half_spread_bp_per_side * multiplier * BP * fill_notional
            slippage = self.slippage_impact_bp_per_side * multiplier * BP * fill_notional
        total = fee + half_spread + slippage
        return FillCost(
            instrument_id=instrument_id,
            fill_notional=fill_notional,
            multiplier=multiplier,
            fee=fee,
            half_spread=half_spread,
            slippage_impact=slippage,
            total=total,
            rate_per_side=total / fill_notional if fill_notional else Fraction(0),
            spread_impact_charged=not spread_impact_already_in_price,
        )


@dataclass(frozen=True)
class FillCost:
    """The components of one fill's cost ([G p.18]: fee + half-spread + slippage/impact)."""

    instrument_id: str
    fill_notional: Fraction
    multiplier: int
    fee: Fraction
    half_spread: Fraction
    slippage_impact: Fraction
    total: Fraction
    rate_per_side: Fraction
    spread_impact_charged: bool


class FillPriceBasis(StrEnum):
    """Where a simulated fill price comes from; the basis decides the no-double-charge rule."""

    TRADE_PRICE_EXCLUDES_COSTS = "trade_price_excludes_costs"
    FILL_PRICE_ALREADY_INCLUDES_SPREAD_IMPACT = "fill_price_already_includes_spread_impact"


def execution_cost(
    *,
    model: CostModel,
    instrument_id: str,
    fill_notional: Fraction,
    multiplier: int = 1,
    basis: FillPriceBasis = FillPriceBasis.TRADE_PRICE_EXCLUDES_COSTS,
) -> FillCost:
    """The cost of a fill under a declared price basis ([G p.18]'s double-charge rule).

    The ledgers fill at the traded bar's open (PD20), which excludes spread and impact, so the
    default basis charges all three components. A scenario whose fill price already includes
    spread/impact charges only the fee.
    """
    return model.fill_cost(
        instrument_id=instrument_id,
        fill_notional=fill_notional,
        multiplier=multiplier,
        spread_impact_already_in_price=(
            basis is FillPriceBasis.FILL_PRICE_ALREADY_INCLUDES_SPREAD_IMPACT
        ),
    )


def turnover(
    *,
    pretrade_weights: Mapping[str, Fraction],
    target_weights: Mapping[str, Fraction],
) -> Fraction:
    """``sum abs(target - pretrade)`` over the union of the two weight maps ([G p.18]).

    A move from +10 % to -10 % trades 20 % of equity; an entrant (0 -> w) and an exit (w -> 0) both
    count. The denominator is the caller's: the [G p.18] definition is a fraction of equity, and
    :func:`turnover_cost` applies it to the pre-trade equity (D102's turnover basis).
    """
    names = set(pretrade_weights) | set(target_weights)
    total = Fraction(0)
    for name in names:
        total += abs(
            target_weights.get(name, Fraction(0)) - pretrade_weights.get(name, Fraction(0))
        )
    return total


@dataclass(frozen=True)
class TurnoverCost:
    """The turnover cost of one rebalance (D102: the pre-trade equity denominator)."""

    turnover: Fraction
    equity: Fraction
    rate_per_side: Fraction
    multiplier: int
    cost_usd: Fraction
    per_asset: Mapping[str, Fraction] = field(default_factory=lambda: MappingProxyType({}))


def turnover_cost(
    *,
    model: CostModel,
    pretrade_weights: Mapping[str, Fraction],
    target_weights: Mapping[str, Fraction],
    equity: Fraction,
    multiplier: int = 1,
) -> TurnoverCost:
    """Apply the per-side rate to the traded fraction of the **pre-trade** equity (D102 reading).

    [G p.18] states the turnover as a fraction of equity and the cost as a fraction of fill
    PB4's fixture freezes the denominator as the pre-trade equity. Each side of a weight change is
    charged once (the fee is per side of fill notional, not per round trip).

    Raises:
        InputError: a negative equity.
    """
    if equity < 0:
        raise InputError("the turnover denominator must not be negative")
    rate = model.rate_per_side(multiplier)
    names = sorted(set(pretrade_weights) | set(target_weights))
    per_asset = MappingProxyType(
        {
            name: abs(
                target_weights.get(name, Fraction(0)) - pretrade_weights.get(name, Fraction(0))
            )
            * equity
            * rate
            for name in names
        }
    )
    traded = turnover(pretrade_weights=pretrade_weights, target_weights=target_weights)
    return TurnoverCost(
        turnover=traded,
        equity=equity,
        rate_per_side=rate,
        multiplier=multiplier,
        cost_usd=traded * equity * rate,
        per_asset=per_asset,
    )


@dataclass(frozen=True)
class ImpactEstimate:
    """[G p.18]'s secondary impact sensitivity, exact up to a single square root.

    ``Y x daily_vol x sqrt(order_notional / daily_volume)`` with consistent units. The value is an
    exact fraction times an irrational root in general; ``exact_square`` is the exact fraction whose
    square root IS the impact, so no step of the arithmetic is silently rounded and the 25-digit
    decimal is derived from the exact radicand.
    """

    coefficient_y: Fraction
    daily_volatility: Fraction
    order_notional: Fraction
    daily_volume: Fraction

    def __post_init__(self) -> None:
        if self.daily_volume <= 0:
            raise InputError("the impact denominator (daily volume) must be positive")
        if self.order_notional < 0:
            raise InputError("the order notional must not be negative")

    @property
    def radicand(self) -> Fraction:
        """``order_notional / daily_volume`` (exact)."""
        return self.order_notional / self.daily_volume

    @property
    def exact_square(self) -> Fraction:
        """``Y^2 . vol^2 . (order_notional/daily_volume)``: its square root is the impact."""
        return self.coefficient_y**2 * self.daily_volatility**2 * self.radicand

    @property
    def decimal(self) -> str:
        """The impact as a 25-significant-digit decimal (the pb4 radical convention)."""
        return sqrt_decimal_text(self.exact_square)

    def bp_decimal(self) -> str:
        """The impact in basis points as a decimal string."""
        return sqrt_decimal_text(self.exact_square * (10_000**2))

    def as_radical_mapping(self) -> dict[str, str]:
        """The impact in the pb4 fixture's radical form (coefficient, radicand, decimal)."""
        from aiquant.crypto.ledger.radical import Radical

        return Radical.of_square(self.exact_square).as_mapping()

    @property
    def exact_square_bp(self) -> Fraction:
        """The exact square of the impact in basis points (never a rounded ratio)."""
        return self.exact_square * (10_000**2)

    @property
    def significant_digits(self) -> int:
        """The digits of :attr:`decimal` (one value, one convention)."""
        return SQRT_SIGNIFICANT_DIGITS


def impact_estimate(
    *,
    coefficient_y: Fraction,
    daily_volatility: Fraction,
    order_notional: Fraction,
    daily_volume: Fraction,
) -> ImpactEstimate:
    """Build the [G p.18] impact estimate from declared inputs (never a fitted estimate)."""
    return ImpactEstimate(
        coefficient_y=coefficient_y,
        daily_volatility=daily_volatility,
        order_notional=order_notional,
        daily_volume=daily_volume,
    )


def impact_scenario_coefficients(parameters: LedgerParameters) -> Sequence[Fraction]:
    """The spec's ``capacity.impact_scenario_coefficients_Y`` as exact fractions (read once)."""
    return parameters.impact_scenario_coefficients_y


def impact_scenarios(
    *,
    parameters: LedgerParameters,
    order_notional: Fraction,
    daily_volume: Fraction,
    daily_volatility: Fraction,
) -> Mapping[str, ImpactEstimate]:
    """One :class:`ImpactEstimate` per spec coefficient ``Y``, keyed ``"0.5"``/``"1"``/``"2"``.

    [G p.18]: ``Y`` values "are scenario coefficients, not estimates from this project", so the
    caller never chooses one: every declared coefficient is published side by side.
    """
    return MappingProxyType(
        {
            _rate_text(coefficient): impact_estimate(
                coefficient_y=coefficient,
                daily_volatility=daily_volatility,
                order_notional=order_notional,
                daily_volume=daily_volume,
            )
            for coefficient in impact_scenario_coefficients(parameters)
        }
    )


def _rate_text(value: Fraction) -> str:
    """The fixture's key text of a coefficient (``"0.5"``, ``"1"``, ``"2"``)."""
    from aiquant.runs.numbers import decimal_text

    return decimal_text(value)[0]


@dataclass(frozen=True)
class ScenarioArithmetic:
    """The [G p.18] worked example's arithmetic for one account (a scenario, not a venue quote).

    [G p.18]: "Suppose a $10,000 account trades $4,000 of notional during a day. Assumed per-side
    costs are 5 bp fee, 2 bp half-spread and 3 bp slippage, totaling 10 bp. Cost is
    $4,000 x 0.001 = $4, or 4 bp of account equity. A gross 6 bp account return becomes 2 bp before
    funding. At twice the execution cost, it becomes -2 bp. These are illustrative assumptions,
    not a venue fee quote."
    """

    equity_usd: Fraction
    traded_notional_usd: Fraction
    gross_return_fraction: Fraction
    multiplier: int
    cost_usd: Fraction
    cost_bp_of_equity: Fraction
    fee_usd: Fraction
    half_spread_usd: Fraction
    slippage_impact_usd: Fraction
    net_return_fraction: Fraction
    label: str

    @property
    def cost_bp_text(self) -> str:
        """The cost in basis points as a decimal string."""
        from aiquant.runs.numbers import decimal_text

        return decimal_text(self.cost_bp_of_equity)[0]


def scenario_arithmetic(
    *,
    model: CostModel,
    equity_usd: Fraction,
    traded_notional_usd: Fraction,
    gross_return_fraction: Fraction = Fraction(0),
    multiplier: int = 1,
) -> ScenarioArithmetic:
    """The [G p.18] worked example's arithmetic on a declared account and notional.

    The cost is charged on the traded notional (a fraction of fill notional, [G p.18]) and reported
    in USD **and** in bp of account equity; the net return subtracts the cost from the gross return.

    Raises:
        InputError: a negative equity or notional, or an unknown multiplier.
    """
    if equity_usd <= 0:
        raise InputError("the [G p.18] worked example needs a positive account equity")
    if traded_notional_usd < 0:
        raise InputError("a traded notional must not be negative")
    cost = model.fill_cost(
        instrument_id="the declared example",
        fill_notional=traded_notional_usd,
        multiplier=multiplier,
    )
    return ScenarioArithmetic(
        equity_usd=equity_usd,
        traded_notional_usd=traded_notional_usd,
        gross_return_fraction=gross_return_fraction,
        multiplier=multiplier,
        cost_usd=cost.total,
        cost_bp_of_equity=cost.total / equity_usd * 10_000,
        fee_usd=cost.fee,
        half_spread_usd=cost.half_spread,
        slippage_impact_usd=cost.slippage_impact,
        net_return_fraction=gross_return_fraction - cost.total / equity_usd,
        label=f"{model.label} ({multiplier}x); scenario arithmetic, not a venue fee quote",
    )


# ----------------------------------------------------------------------------------- capacity
@dataclass(frozen=True)
class ParticipationCap:
    """``each order <= 0.1 % of trailing median hourly quote volume`` ([G p.18, 35]; PD27)."""

    median_hourly_quote_volume: Fraction
    participation_max: Fraction
    cap_notional_usd: Fraction

    @property
    def label(self) -> str:
        """The [G p.18] cap and its window constant (PD27), never a liquidity promise."""
        return (
            f"each order at most {_rate_text(self.participation_max)} of the PD27 trailing median "
            "hourly quote volume"
        )


def participation_cap_notional(
    *,
    median_hourly_quote_volume: Fraction,
    participation_max: Fraction,
) -> ParticipationCap:
    """The per-order notional cap from the PD27 window median ([G p.18, 35]).

    Raises:
        InputError: a negative median or a participation fraction outside (0, 1].
    """
    if median_hourly_quote_volume < 0:
        raise InputError("a median quote volume must not be negative")
    if not 0 < participation_max <= 1:
        raise InputError("a participation limit must lie in (0, 1]")
    return ParticipationCap(
        median_hourly_quote_volume=median_hourly_quote_volume,
        participation_max=participation_max,
        cap_notional_usd=participation_max * median_hourly_quote_volume,
    )


@dataclass(frozen=True)
class LotRounding:
    """A quantity rounded toward zero to the lot step (PD9: never over-trade)."""

    quantity: Fraction
    lot_step: Fraction
    rounded: Fraction
    remainder: Fraction


def lot_round_toward_zero(quantity: Fraction, lot_step: Fraction) -> LotRounding:
    """Round a signed quantity toward zero to the lot step (PD9; the same rule the ledger uses).

    Raises:
        InputError: a non-positive lot step.
    """
    if lot_step <= 0:
        raise InputError("a lot step must be positive")
    steps = (abs(quantity) // lot_step) * (1 if quantity >= 0 else -1)
    rounded = steps * lot_step
    return LotRounding(
        quantity=quantity,
        lot_step=lot_step,
        rounded=rounded,
        remainder=abs(quantity) - abs(rounded),
    )
