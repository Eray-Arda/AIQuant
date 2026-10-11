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
  threats or frequency claims;
* a weight may be an exact surd (:mod:`aiquant.crypto.ledger.radical`): the volatility-target
  scalar is irrational and the pb4 fixture rules that such a value is never rounded into a fraction;
* the "±0.5 per side" leg cap is the **cross-sectional** rule ([G p.19]: "For the cross-sectional
  baseline, target each side at 0.5"): :meth:`RiskLimits.for_book` gives it to ``xsmom`` only. The
  directional trend book obeys the instrument cap, the PD21 buffered gross target (0.98) and the
  volatility scalar ([G p.16, p.19]), and carry is sized by PD16 v2's matched legs, so neither
  carries a caps-pipeline leg cap (PB5 escalation 6, adopted);
* normalisation to the gross target is exact for a rational gross and, for an **irrational** raw
  inverse-vol gross (the general trend case ``(15.sqrt(14)/14).S``), is performed with a 34-digit
  Decimal division (D53's ``Fraction(Decimal(...))`` conversion) with the resulting weights recorded
  at D113(b)'s 12-significant-digit production precision: a book is never refused merely because its
  scalar is irrational (PB5 escalation 5, adopted). Where the algebra cancels a common irrational
  scalar exactly (:func:`trend_book`'s inverse-vol normalisation), that exact path is preferred;
* the carry's traded quantity is PB3's SCHEMA R-5 reading, frozen by **D119**: each leg is sized
  from ``0.5E`` **with the 10 bp cost reserve**, ``q = lot-rounded-down
  min(0.5E/((1+c).spot_ref), 0.5E/((1+c).perp_ref))``, and matched at the smaller quantity, held on
  both legs ([G p.16] "Match base-asset quantities"; the reserve makes each leg's 0.5E budget cover
  its own fee, which the no-reserve reading does not). D99's E-2 shorthand dropped the ``(1+c)``
  factor; D119 corrects the shorthand back to the accepted fixture values (pb3 ``matched``
  1189/1000, pb4 333/200, two independent fixture authors). The one outstanding divergence is the
  pb5 fixture's no-reserve ``matched_qty`` 151/125, which its author is re-deriving to 1207/1000
  (controller-owned); ``tests/unit/crypto/test_pb3_policy.py`` pins it as the single marker.

The module holds the policy only: the PB3 engines consume :class:`RiskLimits`/``carry_capital`` as
declared inputs, and PB4 adds the trend book, the forced-close path, the class-(iii) same-hour
ordering (D99 E-1) and the typed stress outcomes. The class-(iii) path prices its fills from the
world's PD20 read and uses PB4's own cost-basis rule (:class:`_CollisionAccount`), which is the same
add-re-average / reduce-realize / flip-close-and-reopen convention the two PB3 engines now implement
(the former divergence recorded in `specs/pb4_design.md` section 8 was reconciled by D113(a)).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from math import isqrt
from types import MappingProxyType
from typing import Final

from aiquant.crypto.ledger import funding as funding_math
from aiquant.crypto.ledger.errors import InputError, MissingObservationError, ProgramError
from aiquant.crypto.ledger.inputs import (
    LedgerParameters,
    MarketWorld,
    format_instant,
)
from aiquant.crypto.ledger.radical import (
    Radical,
    Weight,
    balanced_sum,
    weight_abs,
    weight_abs_sum,
    weight_compare,
    weight_is_above,
    weight_ratio,
    weight_scale,
    weight_sign,
    weight_sum,
    weight_text,
)
from aiquant.runs.numbers import SQRT_SIGNIFICANT_DIGITS, sqrt_decimal_text
from aiquant.storage.reasons import MissingReason

__all__ = [
    "CAPS_ORDER",
    "CAPS_ORDER_PB4_ALTERNATIVE",
    "LIQUIDATION_REALISM_LABEL",
    "WEIGHT_RECORD_SIGNIFICANT_DIGITS",
    "AdverseFundingScenario",
    "AdverseMoveOutcome",
    "CappedBook",
    "CarryCapital",
    "CarryOpenState",
    "CarryStressOutcome",
    "DepegOutcome",
    "DislocationOutcome",
    "ForcedClose",
    "FundingSettlementEvent",
    "MarginModel",
    "RiskLimits",
    "SameHourCollision",
    "SameHourOrderings",
    "SameHourPathEvent",
    "StressOutcome",
    "StressScenario",
    "StressScenarioInput",
    "TrendBook",
    "UntradeableOutcome",
    "VolTargetScalar",
    "WeightBook",
    "adverse_funding_scenario",
    "adverse_move",
    "apply_caps",
    "apply_stress",
    "book_of",
    "carry_adverse_move",
    "carry_capital",
    "carry_open",
    "collateral_depeg_outcome",
    "fill_instant",
    "first_capacity_instant",
    "forced_close",
    "funding_path",
    "inverse_vol_weights",
    "population_covariance",
    "portfolio_daily_variance",
    "realized_exposure",
    "same_hour_orderings",
    "scale_to_gross",
    "trend_book",
    "untradeable_held_asset_outcome",
    "vol_target_scalar",
    "volume_scaled_world",
]

#: D102's frozen caps order (spec ``risk.caps_applied_after_scaling`` orders scaling first).
CAPS_ORDER: tuple[str, ...] = ("instrument", "leg", "gross")

#: The pb4 fixture's own caps order (``tests/fixtures/hand/pb4/SCHEMA.md`` section 4.3,
#: R-caps-order; escalation E-2 lists "instrument cap before leg cap" as its alternative). D102
#: froze :data:`CAPS_ORDER` as the project's order and PB4 owns the final call (D108(b)), so this
#: reading is **published, not applied**: :func:`apply_caps` computes it on request so a reader can
#: re-check the fixture's intermediates without regenerating the inputs.
CAPS_ORDER_PB4_ALTERNATIVE: tuple[str, ...] = ("leg", "instrument", "gross")

#: [G p.19]/PD8 label of every margin number this module publishes.
LIQUIDATION_REALISM_LABEL = "liquidation realism limited"

#: D113(b): a target weight normalised from an **irrational** gross is recorded at this many
#: significant decimal digits (the declared production precision; every record states it). A
#: rational gross keeps the exact proportional path and is never rounded.
WEIGHT_RECORD_SIGNIFICANT_DIGITS: Final = 12

#: Decimal working precision of the irrational-gross normalisation (D53's
#: ``Fraction(Decimal(...))`` conversion; 34 digits leave a wide margin over the 12 recorded).
_IRRATIONAL_GROSS_PRECISION: Final = 34


@dataclass(frozen=True)
class RiskLimits:
    """The [G p.19] limits of one book, read from the frozen spec.

    ``leg_weight_max`` is ``None`` for a book without a caps-pipeline leg rule: the "±0.5 per side"
    limit is the cross-sectional long-short rule ([G p.19]), the trend book is directional and carry
    is sized by PD16 v2's matched legs.
    """

    instrument_weight_max: Fraction
    leg_weight_max: Fraction | None
    gross_target: Fraction
    gross_hard_max: Fraction
    cash_buffer_fraction: Fraction
    book: str = "xsmom"

    @classmethod
    def for_book(cls, book: str, parameters: LedgerParameters) -> RiskLimits:
        """The limits of one book.

        ``xsmom`` targets gross 1.0 and bounds **each side at 0.5** — the cross-sectional
        long-short rule ([G p.19]: "For the cross-sectional baseline, target each side at 0.5") —
        which is the only book that carries a ``leg_weight_max``. ``trend`` targets the PD21
        buffered 0.98 and obeys the instrument cap, the gross target and the volatility scalar
        ([G p.16, p.19]); it is directional, so no side cap applies (``None``). ``carry`` is sized
        by the PD16 v2 matched-leg structure (0.5E per leg, 0.65E collateral), not by a
        caps-pipeline leg rule, so its ``leg_weight_max`` is ``None`` as well. The hard [G p.19]
        cap stays 1.0 either way, and the PD21 buffer is a target, never a hard cap ([G p.19]
        allows 1.0).

        Raises:
            InputError: an unknown book.
        """
        if book not in ("xsmom", "trend", "carry"):
            raise InputError(f"unknown book {book!r}; expected 'xsmom', 'trend' or 'carry'")
        return cls(
            instrument_weight_max=parameters.instrument_weight_max,
            leg_weight_max=Fraction(1, 2) if book == "xsmom" else None,
            gross_target=(parameters.target_gross_exposure_max if book == "trend" else Fraction(1)),
            gross_hard_max=parameters.gross_exposure_max,
            cash_buffer_fraction=parameters.cash_buffer_fraction,
            book=book,
        )


@dataclass(frozen=True)
class WeightBook:
    """A signed weight book with its gross, net and unallocated (cash) weight ([G p.19]).

    A weight is a rational or a rational times one square root
    (:mod:`aiquant.crypto.ledger.radical`): the volatility-target scalar of the trend book is
    irrational, and the pb4 fixture rules that such
    a value is never silently rounded into a fraction.
    """

    weights: Mapping[str, Weight]
    gross: Weight
    net: Weight
    unallocated: Weight

    def scaled(self, factor: Weight) -> WeightBook:
        """The multiplicatively scaled book (the proportional gross scaling of D102)."""
        return book_of(
            {name: weight_scale(weight, factor) for name, weight in self.weights.items()}
        )

    def as_mapping(self) -> Mapping[str, str]:
        """A JSON-safe summary of the book (decimal strings)."""
        return MappingProxyType(
            {
                "gross": weight_text(self.gross),
                "net": weight_text(self.net),
                "unallocated": weight_text(self.unallocated),
            }
        )


def book_of(weights: Mapping[str, Weight]) -> WeightBook:
    """Summarise a weight map: gross = sum|w|, net = sum w, unallocated = 1 - gross."""
    if not weights:
        raise InputError("a book needs at least one weight")
    gross = weight_abs_sum(weights.values())
    net = weight_sum(weights.values())
    return WeightBook(
        weights=MappingProxyType(dict(weights)),
        gross=gross,
        net=net,
        unallocated=weight_sum((Fraction(1), -gross)),
    )


def scale_to_gross(weights: Mapping[str, Weight], target_gross: Fraction) -> WeightBook:
    """Scale a book proportionally so ``sum|w| = target_gross`` (no shape change, D102).

    A **rational** gross keeps the exact proportional path unchanged. An **irrational** gross (the
    raw inverse-vol gross ``(15.sqrt(14)/14).S`` is the general trend case) is normalised through a
    34-digit Decimal division (D53's ``Fraction(Decimal(...))`` conversion) and every resulting
    weight is recorded at D113(b)'s :data:`WEIGHT_RECORD_SIGNIFICANT_DIGITS` production precision —
    the book is never refused merely because its scalar is irrational (PB5 escalation 5).
    :func:`trend_book` prefers the exact algebra that cancels a common irrational scalar first, so
    the common inverse-vol case does not take this recording path.

    Raises:
        InputError: a negative target or a book that is already flat.
    """
    if target_gross < 0:
        raise InputError("a gross target must not be negative")
    book = book_of(weights)
    if weight_compare(book.gross, Fraction(0)) == 0:
        raise InputError("cannot scale a flat book to a gross target")
    rational_gross = book.gross if isinstance(book.gross, Fraction) else book.gross.rational_value
    if rational_gross is not None:
        return book.scaled(target_gross / rational_gross)
    factor = _irrational_scale_factor(book.gross, target_gross)
    scaled = book.scaled(factor)
    return book_of(
        {
            name: _record_weight(weight, WEIGHT_RECORD_SIGNIFICANT_DIGITS)
            for name, weight in scaled.weights.items()
        }
    )


def _weight_decimal(value: Weight) -> Decimal:
    """``value`` at :data:`_IRRATIONAL_GROSS_PRECISION` digits (exact for a fraction)."""
    with localcontext() as ctx:
        ctx.prec = _IRRATIONAL_GROSS_PRECISION
        if isinstance(value, Fraction):
            return Decimal(value.numerator) / Decimal(value.denominator)
        if value.coefficient == 0:
            return Decimal(value.rational.numerator) / Decimal(value.rational.denominator)
        coefficient = Decimal(value.coefficient.numerator) / Decimal(value.coefficient.denominator)
        root = (Decimal(value.radicand.numerator) / Decimal(value.radicand.denominator)).sqrt()
        rational = Decimal(value.rational.numerator) / Decimal(value.rational.denominator)
        return rational + coefficient * root


def _irrational_scale_factor(gross: Weight, target_gross: Fraction) -> Fraction:
    """``target_gross / gross`` for an irrational gross, at the working precision (a Fraction)."""
    with localcontext() as ctx:
        ctx.prec = _IRRATIONAL_GROSS_PRECISION
        target = Decimal(target_gross.numerator) / Decimal(target_gross.denominator)
        return Fraction(target / _weight_decimal(gross))


def _record_weight(value: Weight, digits: int) -> Fraction:
    """``value`` at ``digits`` significant decimal digits as an exact :class:`Fraction`.

    D113(b): the declared production precision applied before quantity sizing; ROUND_HALF_EVEN at a
    power-of-ten quantum, decided on the value evaluated at :data:`_IRRATIONAL_GROSS_PRECISION`
    digits (D53's Decimal conversion), never on a float.
    """
    with localcontext() as ctx:
        ctx.prec = _IRRATIONAL_GROSS_PRECISION
        decimal_value = _weight_decimal(value)
        if decimal_value == 0:
            return Fraction(0)
        quantum = Decimal(1).scaleb(decimal_value.adjusted() - (digits - 1))
        return Fraction(decimal_value.quantize(quantum, rounding=ROUND_HALF_EVEN))


def _as_fraction(value: Weight, *, what: str) -> Fraction:
    """The rational value of a weight.

    Raises:
        InputError: the weight is irrational (a proportional factor needs a rational gross).
    """
    if isinstance(value, Fraction):
        return value
    rational = value.rational_value
    if rational is None:
        raise InputError(
            f"{what} is irrational ({value!r}): a proportional scale factor must be rational"
        )
    return rational


@dataclass(frozen=True)
class CappedBook:
    """The caps pipeline's result and every intermediate ([G p.19]; D102 order)."""

    candidate: WeightBook
    after_vol_scalar: WeightBook
    after_instrument_cap: WeightBook
    after_leg_cap: WeightBook
    final: WeightBook
    scale_factors: Mapping[str, Weight]
    instrument_excess: Weight
    leg_excess: Weight
    gross_excess: Weight
    excess_to_cash: Weight
    caps_order: tuple[str, ...] = CAPS_ORDER
    stages: Mapping[str, WeightBook] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def instrument_cap_binds(self) -> bool:
        """True iff the instrument cap changed at least one weight ([G p.19])."""
        return weight_compare(self.instrument_excess, Fraction(0)) > 0

    @property
    def leg_cap_binds(self) -> bool:
        """True iff a leg cap changed at least one weight."""
        return weight_compare(self.leg_excess, Fraction(0)) > 0

    @property
    def realized_gross(self) -> Weight:
        """The realized gross exposure after every cap ([G p.19]: report realized exposure)."""
        return self.final.gross

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary of the pipeline (decimal strings)."""
        return MappingProxyType(
            {
                "candidate_gross": weight_text(self.candidate.gross),
                "after_vol_scalar_gross": weight_text(self.after_vol_scalar.gross),
                "after_instrument_cap_gross": weight_text(self.after_instrument_cap.gross),
                "after_leg_cap_gross": weight_text(self.after_leg_cap.gross),
                "final_gross": weight_text(self.final.gross),
                "final_net": weight_text(self.final.net),
                "unallocated_weight": weight_text(self.final.unallocated),
                "excess_to_cash": weight_text(self.excess_to_cash),
                "caps_order": list(self.caps_order),
                "stages": {name: dict(book.as_mapping()) for name, book in self.stages.items()},
            }
        )


def _text(value: Weight) -> str:
    return weight_text(value)


def apply_caps(
    weights: Mapping[str, Weight],
    limits: RiskLimits,
    *,
    vol_scalar: Weight | None = None,
    order: tuple[str, ...] = CAPS_ORDER,
) -> CappedBook:
    """Apply the caps pipeline: excess to cash, **no redistribution** ([G p.19], D102).

    ``vol_scalar`` is the PD22/PD11 volatility-target scalar applied *before* the caps (a scaling
    step: [G p.19] "apply exposure and concentration caps after scaling"); it is an input, never
    re-derived here, so the same function serves both books.

    ``order`` is D102's frozen :data:`CAPS_ORDER` (instrument -> leg -> gross) by default;
    :data:`CAPS_ORDER_PB4_ALTERNATIVE` computes the pb4 fixture's own reading so both are published
    (its b1/b2/b3 sections isolate one rule each and its b4 case is order-insensitive).

    Raises:
        InputError: a non-positive scalar, a weight map of two different irrational radicands, or an
            unknown order.
    """
    if order != CAPS_ORDER and order != CAPS_ORDER_PB4_ALTERNATIVE:
        raise InputError(
            f"unknown caps order {order!r}; expected {CAPS_ORDER} (D102) or "
            f"{CAPS_ORDER_PB4_ALTERNATIVE} (the pb4 fixture's published reading)"
        )
    if vol_scalar is not None and weight_compare(vol_scalar, Fraction(0)) <= 0:
        raise InputError("a volatility scalar must be positive")
    candidate = book_of(weights)
    after_scalar = candidate.scaled(vol_scalar) if vol_scalar is not None else candidate
    stages: dict[str, WeightBook] = {"candidate": candidate, "vol_scalar": after_scalar}
    current = after_scalar
    instrument_excess: Weight = Fraction(0)
    leg_excess: Weight = Fraction(0)
    gross_excess: Weight = Fraction(0)
    leg_factor: Weight = Fraction(1)
    gross_factor: Weight = Fraction(1)
    after_instrument = after_scalar
    after_leg = after_scalar
    for stage in order:
        if stage == "instrument":
            current, instrument_excess = _apply_instrument_cap(current, limits)
            after_instrument = current
        elif stage == "leg":
            current, leg_excess, leg_factor = _apply_leg_cap(current, limits)
            after_leg = current
        elif stage == "gross":
            current, gross_excess, gross_factor = _apply_gross_cap(current, limits)
        else:  # pragma: no cover - the order is validated above
            raise InputError(f"unknown caps stage {stage!r}")
        stages[f"after_{stage}_cap"] = current
    scale_factors = MappingProxyType(
        {
            "vol_scalar": vol_scalar if vol_scalar is not None else Fraction(1),
            "leg": leg_factor,
            "gross": gross_factor,
        }
    )
    excess_to_cash = weight_sum((instrument_excess, leg_excess, gross_excess))
    return CappedBook(
        candidate=candidate,
        after_vol_scalar=after_scalar,
        after_instrument_cap=after_instrument,
        after_leg_cap=after_leg,
        final=current,
        scale_factors=scale_factors,
        instrument_excess=instrument_excess,
        leg_excess=leg_excess,
        gross_excess=gross_excess,
        excess_to_cash=excess_to_cash,
        caps_order=tuple(order),
        stages=MappingProxyType(stages),
    )


def _apply_instrument_cap(book: WeightBook, limits: RiskLimits) -> tuple[WeightBook, Weight]:
    """Cap each instrument at ``risk.instrument_weight_max`` ([G p.19]); the excess stays cash."""
    capped: dict[str, Weight] = {}
    excess: Weight = Fraction(0)
    for name in sorted(book.weights):
        weight = book.weights[name]
        limit = limits.instrument_weight_max
        if weight_is_above(weight, limit):
            excess = weight_sum((excess, weight_abs(weight), -limit))
            capped[name] = limit if weight_sign(weight) > 0 else -limit
        else:
            capped[name] = weight
    return book_of(capped), excess


def _apply_leg_cap(book: WeightBook, limits: RiskLimits) -> tuple[WeightBook, Weight, Weight]:
    """Scale a long or short leg above ``leg_weight_max`` down to it (one factor per side).

    A ``None`` cap means the book has no per-side rule ([G p.19]'s "±0.5 per side" is the
    cross-sectional long-short rule; the trend book is directional and carry is sized by PD16 v2),
    so the stage is a no-op: the book, zero excess and the neutral factor.
    """
    leg_cap = limits.leg_weight_max
    if leg_cap is None:
        return book, Fraction(0), Fraction(1)
    long_names = [n for n, w in book.weights.items() if weight_sign(w) > 0]
    short_names = [n for n, w in book.weights.items() if weight_sign(w) < 0]
    long_leg = weight_sum(book.weights[n] for n in long_names) if long_names else Fraction(0)
    short_leg = (
        weight_sum(weight_abs(book.weights[n]) for n in short_names) if short_names else Fraction(0)
    )
    leg_capped = dict(book.weights)
    excess: Weight = Fraction(0)
    factor: Weight = Fraction(1)
    for names, leg in ((long_names, long_leg), (short_names, short_leg)):
        if weight_compare(leg, leg_cap) > 0:
            side_factor = weight_ratio(leg_cap, leg)
            if weight_compare(side_factor, factor) < 0:
                factor = side_factor
            excess = weight_sum((excess, leg, -leg_cap))
            for name in names:
                leg_capped[name] = weight_scale(leg_capped[name], side_factor)
    return book_of(leg_capped), excess, factor


def _apply_gross_cap(book: WeightBook, limits: RiskLimits) -> tuple[WeightBook, Weight, Weight]:
    """Scale the book proportionally when its gross exceeds the book's target ([G p.19], PD21)."""
    if weight_compare(book.gross, limits.gross_target) > 0:
        gross = _as_fraction(book.gross, what="the book's gross weight")
        excess = weight_sum((book.gross, -limits.gross_target))
        factor = limits.gross_target / gross
        return book.scaled(factor), excess, factor
    return book, Fraction(0), Fraction(1)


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
            # balanced_sum: the same exact cell a left fold gives (exact addition is associative);
            # the pairwise order is cheaper on the real archive's large-denominator products
            total = balanced_sum(
                (a - means[left]) * (b - means[right])
                for a, b in zip(series[left], series[right], strict=True)
            )
            row.append(total / window)
        matrix.append(row)
    return names, tuple(tuple(row) for row in matrix)


def portfolio_daily_variance(
    weights: Mapping[str, Weight], names: Sequence[str], covariance: Sequence[Sequence[Fraction]]
) -> Weight:
    """``w^T Sigma w`` — the exact daily variance of the weighted book (PD11/D102).

    Every term is exact; a book whose weights carry different irrational radicands has no
    single-radical quadratic form and refuses rather than rounding.

    Raises:
        InputError: a weight names an instrument outside the covariance matrix, or two irrational
            radicands meet in the sum.
    """
    index = {name: position for position, name in enumerate(names)}
    for left in weights:
        if left not in index:
            raise InputError(f"{left} is not in the covariance matrix")
    terms: list[Weight] = []
    for left, left_weight in weights.items():
        for right, right_weight in weights.items():
            covariance_term = covariance[index[left]][index[right]]
            if covariance_term == 0:
                continue
            terms.append(weight_scale(weight_mul(left_weight, right_weight), covariance_term))
    return weight_sum(terms)


def weight_mul(left: Weight, right: Weight) -> Weight:
    """The exact product of two weights (rational x rational stays rational)."""
    if isinstance(left, Fraction) and isinstance(right, Fraction):
        return left * right
    product = Radical.of(left) * Radical.of(right)
    rational = product.rational_value
    return product if rational is None else rational


def daily_volatility(returns: Sequence[Fraction], window: int) -> Radical:
    """The population daily volatility ``sqrt(sum (r - mean)^2 / n)`` of one return window.

    PD11/D102 fix the estimator (population, ``n`` = the spec's covariance window) and the lead of
    the window is the caller's (the trailing 30 completed daily returns through the preceding UTC
    day, one-day lag). The root is kept exact.

    Raises:
        InputError: fewer returns than ``window`` (an incomplete window is never silently shrunk).
    """
    values = list(returns)[-window:]
    if len(values) != window:
        raise InputError(f"a volatility window needs exactly {window} returns, got {len(values)}")
    mean = balanced_sum(values) / window
    variance = balanced_sum((value - mean) ** 2 for value in values) / window
    return Radical.of_square(variance)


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
    def radical(self) -> Radical:
        """The scalar as an exact radical: ``sqrt(exact_square)`` in canonical form (PB4)."""
        return Radical.of_square(self.exact_square)

    @property
    def decimal_sigma_daily(self) -> str:
        """``sigma_daily(w)`` as a 25-significant-digit decimal, for the report."""
        return sqrt_decimal_text(self.daily_variance)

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
    *, signs: Mapping[str, Fraction], daily_vols: Mapping[str, Weight]
) -> Mapping[str, Weight]:
    """``sign_i / vol_i`` per instrument (PD22's trend raw weights; exact).

    Raises:
        InputError: a missing or non-positive volatility, or a sign outside {-1, 0, 1}.
    """
    out: dict[str, Weight] = {}
    for name in sorted(signs):
        sign = signs[name]
        if sign not in (Fraction(-1), Fraction(0), Fraction(1)):
            raise InputError(f"{name}: a trend sign must be -1, 0 or +1, got {sign}")
        if name not in daily_vols:
            raise InputError(f"{name}: no volatility for the inverse-vol weight")
        vol = daily_vols[name]
        if weight_compare(vol, Fraction(0)) <= 0:
            raise InputError(f"{name}: a non-positive volatility has no inverse")
        if sign == 0:
            out[name] = Fraction(0)
            continue
        inverse = weight_ratio(Fraction(1), vol)
        out[name] = weight_scale(inverse, sign)
    return MappingProxyType(out)


def _normalise_inverse_vol(
    raw: Mapping[str, Weight], raw_gross: Weight, target_gross: Fraction
) -> WeightBook:
    """Normalise the raw inverse-vol weights to the book's gross target (PD21/D102).

    A rational raw gross takes :func:`scale_to_gross` unchanged. For an irrational gross the first
    choice is the **exact cancellation** the inverse-vol structure admits: ``raw_i / raw_gross``
    divides surds in canonical form, and when every ratio is rational (the general case
    ``vol_i = a_i.sqrt(14)/15`` cancels ``sqrt(14)``, leaving ``w_i = sign_i.0.98/(a_i.S)``) the
    weights are the exact fractions, bit-identical to the composition that divides before scaling.
    Only when that cancellation is not cleanly expressible does the :func:`scale_to_gross`
    D113(b) recording path (34-digit Decimal division, 12 significant digits) run.
    """
    if isinstance(raw_gross, Fraction) or raw_gross.rational_value is not None:
        return scale_to_gross(raw, target_gross)
    exact: dict[str, Fraction] = {}
    for name, weight in raw.items():
        ratio = weight_ratio(weight, raw_gross)
        if isinstance(ratio, Radical):
            return scale_to_gross(raw, target_gross)
        exact[name] = ratio * target_gross
    return book_of(exact)


# ------------------------------------------------------------------------------ the trend book
@dataclass(frozen=True)
class TrendBook:
    """The PD22/PD11 trend construction with every intermediate published ([G p.16, 19]).

    The pipeline, in the fixture's frozen order: inverse-vol raw weights -> proportional scaling to
    the book's gross target -> the lagged population covariance -> the volatility-target scalar
    ``k = target / (sigma_daily . sqrt(annualization))`` -> the caps **after** scaling -> the
    realized exposure. The realized annualized volatility is reported because [G p.19] labels the
    10 % target "a risk convention, not a promised risk outcome": with the instrument cap binding,
    the realized exposure sits below the target and the target is not reachable.
    """

    names: tuple[str, ...]
    signs: Mapping[str, Fraction]
    #: ``sqrt`` of the per-instrument population variance over the declared window.
    daily_vols: Mapping[str, Weight]
    raw_weights: Mapping[str, Weight]
    raw_gross: Weight
    normalized: WeightBook
    covariance: Sequence[Sequence[Fraction]]
    covariance_window: int
    daily_variance: Weight
    scalar: VolTargetScalar
    annualization_years: Fraction
    scaled: WeightBook
    caps: CappedBook
    realized_gross: Weight
    realized_net: Weight
    unallocated: Weight
    realized_annualized_volatility: Radical
    label: str = "a volatility target is a convention, not a promise ([G p.19])"

    @property
    def cap_binds(self) -> bool:
        """True iff the instrument cap changed a weight ([G p.19] "report realized exposure")."""
        return self.caps.instrument_cap_binds

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary of the pipeline."""
        return MappingProxyType(
            {
                "raw_gross": weight_text(self.raw_gross),
                "normalized_gross": weight_text(self.normalized.gross),
                "daily_variance": weight_text(self.daily_variance),
                "sigma_daily": self.scalar.decimal_sigma_daily,
                "sigma_annualized": self.scalar.annualized_volatility_decimal,
                "scalar_k": self.scalar.decimal,
                "scalar_k_radical": self.scalar.radical.as_mapping(),
                "scaled_weights": {
                    name: weight_text(value) for name, value in sorted(self.scaled.weights.items())
                },
                "scaled_gross": weight_text(self.scaled.gross),
                "final_weights": {
                    name: weight_text(value)
                    for name, value in sorted(self.caps.final.weights.items())
                },
                "realized_gross": weight_text(self.realized_gross),
                "realized_net": weight_text(self.realized_net),
                "unallocated": weight_text(self.unallocated),
                "realized_annualized_volatility": self.realized_annualized_volatility.decimal,
                "realized_annualized_volatility_radical": (
                    self.realized_annualized_volatility.as_mapping()
                ),
                "instrument_cap_binds": self.cap_binds,
                "caps_order": list(self.caps.caps_order),
                "label": self.label,
            }
        )


def trend_book(
    *,
    signs: Mapping[str, Fraction],
    returns: Mapping[str, Sequence[Fraction]],
    daily_vols: Mapping[str, Weight] | None = None,
    limits: RiskLimits,
    target_annualized: Fraction,
    covariance_window: int,
    annualization_years: Fraction = Fraction(365),
    order: tuple[str, ...] = CAPS_ORDER,
) -> TrendBook:
    """Build the trend book exactly as PD22/D102 freeze it.

    The raw inverse-vol weights are scaled to the book's gross target with
    :func:`_normalise_inverse_vol`: the general irrational raw gross (``(15.sqrt(14)/14).S``) is
    divided exactly when ``sqrt(14)`` cancels, so the book is built exactly instead of being refused
    or recorded at the D113(b) precision; only a non-cancelling gross takes the recording path.

    ``returns`` are the trailing windows (one per instrument, most recent last); ``daily_vols`` may
    be supplied when the caller already computed ``sqrt`` of the window variance, otherwise they are
    derived from ``returns``. ``annualization_years`` defaults to 365 (D102; the spec's
    ``baselines.baseline_annualization`` fixes the daily-mean-times-365 crypto convention) and is
    the labelled sensitivity knob for the alternative readings.

    Raises:
        InputError: an empty sign set, a window shorter than ``covariance_window``, or a book whose
            terms cannot be summed exactly.
    """
    names = tuple(sorted(signs))
    if not names:
        raise InputError("a trend book needs at least one instrument")
    if len(names) < 2:
        raise InputError("a covariance estimate needs at least two instruments")
    vols: Mapping[str, Weight]
    if daily_vols is None:
        vols = MappingProxyType(
            {name: daily_volatility(returns[name], covariance_window) for name in names}
        )
    else:
        missing = [name for name in names if name not in daily_vols]
        if missing:
            raise InputError(f"no volatility declared for {missing}")
        vols = daily_vols
    raw = inverse_vol_weights(signs=signs, daily_vols=vols)
    raw_gross = weight_abs_sum(raw.values())
    normalized = _normalise_inverse_vol(raw, raw_gross, limits.gross_target)
    _, covariance = population_covariance(
        {name: list(returns[name]) for name in names}, covariance_window
    )
    daily_variance = portfolio_daily_variance(normalized.weights, names, covariance)
    variance_fraction = _as_fraction(daily_variance, what="the portfolio variance")
    scalar = vol_target_scalar(
        daily_variance=variance_fraction,
        target_annualized=target_annualized,
        annualization_years=annualization_years,
    )
    k = scalar.radical
    scaled = normalized.scaled(k)
    caps = apply_caps(normalized.weights, limits, vol_scalar=k, order=order)
    realized_variance = portfolio_daily_variance(caps.final.weights, names, covariance)
    realized_volatility = Radical.of_square(
        _as_fraction(realized_variance, what="the realized portfolio variance")
        * annualization_years
    )
    return TrendBook(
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
        annualization_years=annualization_years,
        scaled=scaled,
        caps=caps,
        realized_gross=caps.final.gross,
        realized_net=caps.final.net,
        unallocated=caps.final.unallocated,
        realized_annualized_volatility=realized_volatility,
    )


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


# ------------------------------------------------------------------ margin: the flat-close path
@dataclass(frozen=True)
class ForcedClose:
    """One forced close at the hour's mark (D102; the label of PD8 rides on it)."""

    instrument_id: str
    quantity: Fraction
    mark_price: Fraction
    entry_price: Fraction
    realized_pnl: Fraction
    cost: Fraction
    wallet_before: Fraction
    wallet_after: Fraction
    equity_after: Fraction
    label: str = LIQUIDATION_REALISM_LABEL


def forced_close(
    *,
    instrument_id: str,
    quantity: Fraction,
    entry_price: Fraction,
    mark_price: Fraction,
    wallet: Fraction,
    cost_rate: Fraction,
) -> ForcedClose:
    """Close a whole position to flat at the mark, paying the flat-close cost (D102).

    [G p.17]'s accounting: the realized P&L of the closed quantity is ``q.(mark - entry)`` and the
    cost is the standard per-side rate on the closed notional at the mark ([G p.18]).

    Raises:
        InputError: a non-positive mark or a negative cost rate.
    """
    if mark_price <= 0:
        raise InputError("a forced close needs a positive mark price")
    if cost_rate < 0:
        raise InputError("a cost rate must not be negative")
    realized = quantity * (mark_price - entry_price)
    cost = abs(quantity) * mark_price * cost_rate
    return ForcedClose(
        instrument_id=instrument_id,
        quantity=quantity,
        mark_price=mark_price,
        entry_price=entry_price,
        realized_pnl=realized,
        cost=cost,
        wallet_before=wallet,
        wallet_after=wallet + realized - cost,
        equity_after=wallet + realized - cost,
    )


# ----------------------------------------------------------- the class-(iii) same-hour collision
@dataclass(frozen=True)
class SameHourCollision:
    """One same-hour liquidation-check / target-change collision ([G p.17], D99 E-1).

    ``opening_quantity`` is held at ``opening_entry_price`` when the case opens;
    ``target_quantity`` is the position the scheduled target change would hold. The two instants are
    declared (the decision and the colliding hour), and the mark/trade prices come from the world.
    """

    instrument_id: str
    decision_instant_utc: datetime
    collision_instant_utc: datetime
    opening_quantity: Fraction
    opening_entry_price: Fraction
    opening_wallet: Fraction
    target_quantity: Fraction
    cost_multiplier: int = 1
    note: str = ""

    def __post_init__(self) -> None:
        if self.collision_instant_utc <= self.decision_instant_utc:
            raise InputError("the collision hour must follow the decision instant")
        if self.opening_quantity == 0:
            raise InputError("a collision needs an opening position")


@dataclass(frozen=True)
class SameHourPathEvent:
    """One published event of a class-(iii) ordering path (exact values at every event)."""

    index: int
    instant_utc: datetime
    kind: str
    wallet: Fraction
    position: Fraction
    equity: Fraction
    threshold: Fraction | None = None
    check: str = ""
    closed_quantity: Fraction = Fraction(0)
    filled_quantity: Fraction = Fraction(0)
    realized_pnl: Fraction = Fraction(0)
    fee: Fraction = Fraction(0)
    note: str = ""


@dataclass(frozen=True)
class SameHourOrderings:
    """Both plausible orderings of one class-(iii) collision and their equity sensitivity.

    [G p.17]: "If the public data do not reveal the order at a shared boundary, compute both
    plausible orderings and report the sensitivity." Ordering A checks the buffer **before** the
    target change (a liquidation may fire and pay its flat-close cost), ordering B applies the
    target change first and checks the reduced position afterwards.
    """

    collision: SameHourCollision
    check_then_target: tuple[SameHourPathEvent, ...]
    target_then_check: tuple[SameHourPathEvent, ...]
    equity_check_then_target: Fraction
    equity_target_then_check: Fraction
    sensitivity: Fraction
    forced_close_cost: Fraction
    liquidation_price: Fraction
    margin_model: MarginModel
    label: str = LIQUIDATION_REALISM_LABEL

    @property
    def equity_differs(self) -> bool:
        """True iff the two orderings end at different equity ([G p.17]: a nonzero sensitivity)."""
        return self.sensitivity != 0

    @property
    def sensitivity_explained(self) -> bool:
        """True iff the difference is exactly the forced-close cost A pays and B avoids."""
        return self.sensitivity == self.forced_close_cost

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary (decimal strings)."""
        return MappingProxyType(
            {
                "equity_check_then_target": _text(self.equity_check_then_target),
                "equity_target_then_check": _text(self.equity_target_then_check),
                "sensitivity": _text(self.sensitivity),
                "forced_close_cost": _text(self.forced_close_cost),
                "liquidation_price": _text(self.liquidation_price),
                "maintenance_fraction": _text(self.margin_model.maintenance_fraction),
                "label": self.label,
            }
        )


@dataclass
class _CollisionAccount:
    """The exact state of one class-(iii) path (PB4's own collision model).

    The world's reads supply the prices (the PD20 fill-bar open and the hour's mark) and the frozen
    parameters supply the cost rate, so the case is priced on the same inputs as the ledger. The
    cost-basis rule is the one the frozen pb4 fixture declares: a fill that reduces the position
    REALIZES ``(price - entry) * closed`` on the lots it closes and leaves the entry untouched, an
    increase re-averages the volume-weighted entry, and a flip realizes the whole old book. Both PB3
    engines now implement the same rule (``reference.fill_arithmetic`` and the fast engine's
    vectorised twin, reconciled by D113(a)); this class remains PB4's own model of the class-(iii)
    path.
    """

    instrument_id: str
    world: MarketWorld
    cost_rate: Fraction
    cost_multiplier: int = 1
    wallet: Fraction = Fraction(0)
    quantity: Fraction = Fraction(0)
    entry: Fraction = Fraction(0)
    realized_cum: Fraction = Fraction(0)
    fees_cum: Fraction = Fraction(0)

    def mark_price(self, instant: datetime) -> Fraction:
        """The mark in force at ``instant`` (the venue's mark, [G p.17])."""
        return self.world.mark_in_force(self.instrument_id, instant)

    def fill_price(self, instant: datetime) -> Fraction:
        """The PD20 fill price at ``instant``: the traded bar's open, never a stale mark.

        Raises:
            MissingObservationError: no executable price exists at the instant.
        """
        read = self.world.executable_read(self.instrument_id, instant)
        if read.price is None:
            raise MissingObservationError(
                instrument_id=self.instrument_id,
                instant_utc=format_instant(instant),
                reason=read.reason or MissingReason.NO_TRADE,
                detail=f"{read.detail}; a collision fill is never priced at a stale mark",
            )
        return read.price

    def equity(self, instant: datetime) -> Fraction:
        """``wallet + q.(mark - entry)`` ([G p.17], the perpetual wallet convention)."""
        if self.quantity == 0:
            return self.wallet
        return self.wallet + self.quantity * (self.mark_price(instant) - self.entry)

    def maintenance(self, margin: MarginModel, instant: datetime) -> Fraction | None:
        """The maintenance requirement of the held position at the instant (``None`` when flat)."""
        if self.quantity == 0:
            return None
        return margin.maintenance_margin(
            quantity=self.quantity, mark_price=self.mark_price(instant)
        )

    def apply_fill(self, *, instant: datetime, quantity: Fraction) -> Mapping[str, Fraction]:
        """Execute one fill and return its components (quantity, price, fee, realized).

        Raises:
            ProgramError: a fill of zero quantity.
        """
        if quantity == 0:
            raise ProgramError("a fill of zero quantity is not an execution")
        price = self.fill_price(instant)
        fee = abs(quantity) * price * self.cost_rate * self.cost_multiplier
        old_quantity, old_entry = self.quantity, self.entry
        new_quantity = old_quantity + quantity
        realized = Fraction(0)
        if old_quantity == 0 or old_quantity * new_quantity > 0:
            weight = abs(old_quantity) + abs(quantity)
            if old_quantity == 0:
                entry = price
            elif abs(new_quantity) > abs(old_quantity):
                entry = (abs(old_quantity) * old_entry + abs(quantity) * price) / weight
            else:  # a partial reduction keeps the trade basis and realizes the closed lots
                closed = min(abs(quantity), abs(old_quantity))
                realized = (price - old_entry) * _sign(old_quantity) * closed
                entry = old_entry
        elif new_quantity == 0:  # a close to flat realizes the whole book
            realized = (price - old_entry) * _sign(old_quantity) * abs(old_quantity)
            entry = price
        else:  # a flip: the old book closes at the price and a new one opens there
            realized = (price - old_entry) * _sign(old_quantity) * abs(old_quantity)
            entry = price
        self.quantity = new_quantity
        self.entry = entry
        self.wallet += realized - fee
        self.realized_cum += realized
        self.fees_cum += fee
        return MappingProxyType(
            {
                "quantity": quantity,
                "price": price,
                "fee": fee,
                "realized": realized,
            }
        )


def _sign(value: Fraction) -> Fraction:
    """-1, 0 or +1 (exact)."""
    return Fraction(1) if value > 0 else (Fraction(-1) if value < 0 else Fraction(0))


def same_hour_orderings(
    *,
    world: MarketWorld,
    parameters: LedgerParameters,
    collision: SameHourCollision,
    margin: MarginModel | None = None,
) -> SameHourOrderings:
    """Compute both class-(iii) orderings and their equity sensitivity ([G p.17], D99 E-1).

    The path is PB4's own collision model (:class:`_CollisionAccount`); its prices come from the
    world's declared reads (the PD20 fill-bar open and the hour's mark) and its cost rate from the
    frozen parameters, so nothing is a local default. The margin policy decides whether the forced
    close is inserted (D102: ``mm = 1/80``, liquidation at the mark, the flat-close cost charged).
    """
    model = margin or MarginModel()
    cost_rate = parameters.cost_rate_per_side
    check_first = _walk_collision(
        world=world,
        collision=collision,
        margin=model,
        cost_rate=cost_rate,
        check_before_target=True,
    )
    target_first = _walk_collision(
        world=world,
        collision=collision,
        margin=model,
        cost_rate=cost_rate,
        check_before_target=False,
    )
    equity_a = check_first[-1].equity
    equity_b = target_first[-1].equity
    liquidation_mark = world.mark_in_force(collision.instrument_id, collision.collision_instant_utc)
    return SameHourOrderings(
        collision=collision,
        check_then_target=check_first,
        target_then_check=target_first,
        equity_check_then_target=equity_a,
        equity_target_then_check=equity_b,
        sensitivity=equity_b - equity_a,
        forced_close_cost=model.forced_close_cost(
            quantity=collision.opening_quantity,
            mark_price=liquidation_mark,
            cost_rate=cost_rate * collision.cost_multiplier,
        ),
        liquidation_price=liquidation_mark,
        margin_model=model,
    )


def _walk_collision(
    *,
    world: MarketWorld,
    collision: SameHourCollision,
    margin: MarginModel,
    cost_rate: Fraction,
    check_before_target: bool,
) -> tuple[SameHourPathEvent, ...]:
    """One ordering's path: the decision mark, the collision hour, and the target change.

    Ordering A checks the buffer **before** the target change (a failure liquidates the whole
    position and pays its flat-close cost); ordering B applies the target change first and checks
    the reduced position afterwards ([G p.17]: both plausible orderings, sensitivity reported).
    """
    account = _CollisionAccount(
        instrument_id=collision.instrument_id,
        world=world,
        cost_rate=cost_rate,
        cost_multiplier=collision.cost_multiplier,
        wallet=collision.opening_wallet,
        quantity=collision.opening_quantity,
        entry=collision.opening_entry_price,
    )
    events: list[SameHourPathEvent] = []

    def record(
        kind: str,
        instant: datetime,
        *,
        check: str = "",
        closed_quantity: Fraction = Fraction(0),
        filled_quantity: Fraction = Fraction(0),
        realized_pnl: Fraction = Fraction(0),
        fee: Fraction = Fraction(0),
        note: str = "",
    ) -> None:
        events.append(
            SameHourPathEvent(
                index=len(events),
                instant_utc=instant,
                kind=kind,
                wallet=account.wallet,
                position=account.quantity,
                equity=account.equity(instant),
                threshold=account.maintenance(margin, instant),
                check=check,
                closed_quantity=closed_quantity,
                filled_quantity=filled_quantity,
                realized_pnl=realized_pnl,
                fee=fee,
                note=note,
            )
        )

    def fires() -> bool:
        return margin.liquidation_required(
            equity=account.equity(collision.collision_instant_utc),
            quantity=account.quantity,
            mark_price=account.mark_price(collision.collision_instant_utc),
        )

    def apply_target() -> None:
        delta = collision.target_quantity - account.quantity
        if delta == 0:
            record(
                "target_fill",
                collision.collision_instant_utc,
                check="target already held",
                note=f"target position {collision.target_quantity}",
            )
            return
        components = account.apply_fill(instant=collision.collision_instant_utc, quantity=delta)
        record(
            "target_fill",
            collision.collision_instant_utc,
            check="target applied",
            filled_quantity=components["quantity"],
            realized_pnl=components["realized"],
            fee=components["fee"],
            note=f"target position {collision.target_quantity}",
        )

    def check(kind: str) -> None:
        firing = fires()
        record(kind, collision.collision_instant_utc, check="FIRES" if firing else "passes")
        if not firing:
            return
        closed = account.quantity
        components = account.apply_fill(instant=collision.collision_instant_utc, quantity=-closed)
        record(
            "liquidation_close",
            collision.collision_instant_utc,
            check="liquidation",
            closed_quantity=abs(components["quantity"]),
            realized_pnl=components["realized"],
            fee=components["fee"],
            note=f"the whole position closed to flat ({LIQUIDATION_REALISM_LABEL})",
        )

    opening_fires = margin.liquidation_required(
        equity=account.equity(collision.decision_instant_utc),
        quantity=account.quantity,
        mark_price=account.mark_price(collision.decision_instant_utc),
    )
    record(
        "mark",
        collision.decision_instant_utc,
        check="FIRES" if opening_fires else "passes",
        note="the decision instant's mark; the collision hour acts on a failure",
    )
    if check_before_target:
        check("mark_update")
        apply_target()
    else:
        apply_target()
        check("mark_update_and_check")
    return tuple(events)


# ------------------------------------------------------------------------- dislocation / funding
@dataclass(frozen=True)
class DislocationOutcome:
    """A mark/trade-price dislocation ([G p.19]'s second scenario; [G p.17] marking)."""

    position: Fraction
    entry_price: Fraction
    trade_price: Fraction
    mark_price: Fraction
    wallet: Fraction
    equity_marked: Fraction
    equity_at_trade_close: Fraction
    marking_sensitivity: Fraction
    instrument_weight_marked: Fraction
    instrument_weight_trade: Fraction
    variance_margin_requirement: Fraction | None = None
    label: str = "project stress scenario, not a historical frequency claim"

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary (decimal strings)."""
        return MappingProxyType(
            {
                "equity_marked": _text(self.equity_marked),
                "equity_at_trade_close": _text(self.equity_at_trade_close),
                "marking_sensitivity": _text(self.marking_sensitivity),
                "instrument_weight_marked": _text(self.instrument_weight_marked),
                "instrument_weight_trade": _text(self.instrument_weight_trade),
                "label": self.label,
            }
        )


def mark_trade_dislocation(
    *,
    position: Fraction,
    entry_price: Fraction,
    trade_price: Fraction,
    mark_price: Fraction,
    wallet: Fraction,
    margin: MarginModel | None = None,
) -> DislocationOutcome:
    """Both marking readings of one held book at a dislocation ([G p.17, 19]).

    [G p.17] marks positions at the venue's mark while P&L on a fill uses the traded bar; this
    scenario publishes both equities and the sensitivity ``q.(mark - trade)`` so the difference is
    never hidden. A margin check against the marked equity is published alongside (information: the
    [G p.19] buffer of the same book).

    Raises:
        InputError: a non-positive price.
    """
    for name, price in (
        ("trade_price", trade_price),
        ("mark_price", mark_price),
        ("entry", entry_price),
    ):
        if price <= 0:
            raise InputError(f"the dislocation needs a positive {name}")
    model = margin or MarginModel()
    equity_marked = wallet + position * (mark_price - entry_price)
    equity_trade = wallet + position * (trade_price - entry_price)
    threshold = model.maintenance_margin(quantity=position, mark_price=mark_price)
    return DislocationOutcome(
        position=position,
        entry_price=entry_price,
        trade_price=trade_price,
        mark_price=mark_price,
        wallet=wallet,
        equity_marked=equity_marked,
        equity_at_trade_close=equity_trade,
        marking_sensitivity=equity_marked - equity_trade,
        instrument_weight_marked=abs(position) * mark_price / equity_marked,
        instrument_weight_trade=abs(position) * trade_price / equity_trade,
        variance_margin_requirement=threshold,
    )


@dataclass(frozen=True)
class FundingSettlementEvent:
    """One settled funding event of a fixed-quantity book ([G p.17], [G p.18])."""

    index: int
    instant_utc: datetime
    rate: Fraction
    charged: Fraction
    wallet_after: Fraction
    cumulative_charged: Fraction
    equity: Fraction
    valuation_mark: Fraction


def funding_path(
    *,
    quantity: Fraction,
    entry_price: Fraction,
    settlements: Sequence[tuple[datetime, Fraction]],
    starting_wallet: Fraction,
    settlement_marks: Sequence[Fraction] | None = None,
) -> tuple[FundingSettlementEvent, ...]:
    """The wallet path of a fixed-quantity position through its actual settlements.

    [G p.18]: "Several settlements in a day must be added using their actual rates and notionals; do
    not impose an eight-hour schedule on every contract." Each event's cash flow is
    ``q . M . f`` with the settlement mark ``M`` ([G p.17], the D98 venue convention) and the equity
    marks the position at the settlement mark.

    Raises:
        InputError: a missing settlement mark, or marks of a different length than the settlements.
    """
    marks = list(settlement_marks) if settlement_marks is not None else [None] * len(settlements)
    if len(marks) != len(settlements):
        raise InputError("one settlement mark per settlement is required")
    wallet = starting_wallet
    cumulative = Fraction(0)
    path: list[FundingSettlementEvent] = []
    for index, ((instant, rate), mark) in enumerate(zip(settlements, marks, strict=True)):
        settlement_mark = entry_price if mark is None else mark
        charged = funding_math.funding_charged(
            quantity=quantity, settlement_mark_price=settlement_mark, rate=rate
        )
        wallet -= charged
        cumulative += charged
        path.append(
            FundingSettlementEvent(
                index=index,
                instant_utc=instant,
                rate=rate,
                charged=charged,
                wallet_after=wallet,
                cumulative_charged=cumulative,
                equity=wallet + quantity * (settlement_mark - entry_price),
                valuation_mark=settlement_mark,
            )
        )
    return tuple(path)


@dataclass(frozen=True)
class AdverseFundingScenario:
    """The separately adverse funding scenario ([G p.18]; never the signed rate doubled).

    [G p.18]: "Do not multiply signed funding mechanically by two: that can increase profits for a
    receiver. Use a separately adverse funding scenario that increases payments or reduces
    receipts." The refused doubling is computed and published **as a refused reading** so the trap
    is visible, never applied.
    """

    quantity: Fraction
    settlement_mark_price: Fraction
    typical_rate: Fraction
    adverse_rate: Fraction
    magnitude_multiple: Fraction
    charged_at_typical: Fraction
    charged_at_adverse: Fraction
    payment_increase: Fraction
    receiver_flipped: bool
    refused_signed_doubling_charged: Fraction
    label: str = "project stress scenario, not a historical frequency claim"

    @property
    def refuses_doubling(self) -> bool:
        """True iff the refused doubling would have *increased* a receipt ([G p.18]'s trap)."""
        return self.refused_signed_doubling_charged < self.charged_at_typical


def adverse_funding_scenario(
    *,
    quantity: Fraction,
    settlement_mark_price: Fraction,
    typical_rate: Fraction,
    adverse_rate: Fraction,
    magnitude_multiple: Fraction = Fraction(10),
) -> AdverseFundingScenario:
    """Build the adverse funding scenario from a declared adverse rate and the typical magnitude.

    Raises:
        InputError: a non-positive settlement mark or a magnitude multiple <= 1, or an adverse rate
            whose magnitude is not the declared multiple of the typical rate.
    """
    if settlement_mark_price <= 0:
        raise InputError("a funding settlement mark must be positive")
    if magnitude_multiple <= 1:
        raise InputError("an adverse funding magnitude must exceed the typical one")
    if typical_rate == 0:
        raise InputError("the typical rate must be nonzero to define the adverse magnitude")
    ratio = abs(adverse_rate) / abs(typical_rate)
    if ratio != magnitude_multiple:
        raise InputError(
            f"the adverse rate {adverse_rate} is {ratio} x the typical {typical_rate}, not the "
            f"declared {magnitude_multiple} x"
        )
    charged_typical = funding_math.funding_charged(
        quantity=quantity, settlement_mark_price=settlement_mark_price, rate=typical_rate
    )
    charged_adverse = funding_math.funding_charged(
        quantity=quantity, settlement_mark_price=settlement_mark_price, rate=adverse_rate
    )
    return AdverseFundingScenario(
        quantity=quantity,
        settlement_mark_price=settlement_mark_price,
        typical_rate=typical_rate,
        adverse_rate=adverse_rate,
        magnitude_multiple=magnitude_multiple,
        charged_at_typical=charged_typical,
        charged_at_adverse=charged_adverse,
        payment_increase=charged_adverse - charged_typical,
        receiver_flipped=(charged_typical < 0 < charged_adverse),
        refused_signed_doubling_charged=2 * charged_typical,
    )


# ------------------------------------------------------------------- untradeable held asset
@dataclass(frozen=True)
class UntradeableOutcome:
    """A held asset that cannot be traded through a rebalance ([G p.19], [G p.14], PD24)."""

    instrument_id: str
    decision_instant_utc: datetime
    fill_instant_utc: datetime
    target_weight: Fraction
    reason: MissingReason
    intended_quantity: Fraction
    filled_quantity: Fraction
    fee: Fraction
    position: Fraction
    equity: Fraction
    stale_flag: bool
    first_capacity_instant_utc: datetime | None
    auto_retry: bool
    detail: str
    label: str = "project stress scenario, not a historical frequency claim"


def untradeable_held_asset_outcome(
    *,
    world: MarketWorld,
    instrument_id: str,
    held_quantity: Fraction,
    entry_price: Fraction,
    starting_wallet: Fraction,
    decision_instant_utc: datetime,
    fill_instant_utc: datetime,
    target_weight: Fraction,
) -> UntradeableOutcome:
    """One rebalance whose fill hour cannot trade ([G p.19], [G p.14], PD24).

    The refusal is read from the world: a zero-volume hour has **no executable price**, so the order
    cannot fill at all ([G p.14]: "a stale valuation can be carried with a flag, but do not create
    executable prices or nonzero capacity by forward-filling"). Nothing is filled, no fee is
    charged, the position is carried with the stale flag, and no automatic retry happens (PD24); the
    first hour with real capacity is listed for the record.

    Raises:
        InputError: the fill hour is tradeable (then this is not the untradeable case).
    """
    read = world.executable_read(instrument_id, fill_instant_utc)
    if read.price is not None:
        raise InputError(
            f"{instrument_id} has an executable price at {format_instant(fill_instant_utc)}: this "
            "is not the untradeable held asset case"
        )
    mark = world.mark_in_force(instrument_id, fill_instant_utc)
    equity = starting_wallet + held_quantity * (mark - entry_price)
    intended = target_weight * equity / mark - held_quantity
    first_capacity = first_capacity_instant(world, instrument_id, after=fill_instant_utc)
    return UntradeableOutcome(
        instrument_id=instrument_id,
        decision_instant_utc=decision_instant_utc,
        fill_instant_utc=fill_instant_utc,
        target_weight=target_weight,
        reason=read.reason or MissingReason.NO_TRADE,
        intended_quantity=intended,
        filled_quantity=Fraction(0),
        fee=Fraction(0),
        position=held_quantity,
        equity=equity,
        stale_flag=True,
        first_capacity_instant_utc=first_capacity,
        auto_retry=False,
        detail=(
            f"{read.detail}; the position is carried with a stale flag and the unfilled remainder "
            "is cancelled until the next scheduled decision (PD24)"
        ),
    )


# --------------------------------------------------------------------- collateral depeg
@dataclass(frozen=True)
class DepegOutcome:
    """A stablecoin collateral depeg with both figures published ([G p.19], PD12/PD28)."""

    collateral_native: Fraction
    spot_leg_native: Fraction
    depeg_factor: Fraction
    collateral_at_par_usd: Fraction
    collateral_depegged_usd: Fraction
    total_committed_at_par_usd: Fraction
    total_committed_depegged_usd: Fraction
    loss_usd: Fraction
    loss_fraction: Fraction
    currency_limitation: str = (
        "a stablecoin-denominated return is not automatically a USD return during a depeg "
        "([G p.19]); no FX conversion series is acquired in 0B (PD12)"
    )
    label: str = "project stress scenario, not a historical frequency claim"


def collateral_depeg_outcome(
    *,
    collateral_native: Fraction,
    spot_leg_native: Fraction,
    depeg_factor: Fraction,
) -> DepegOutcome:
    """Mark a stablecoin collateral down by the declared factor ([G p.19]; PD12/PD28 both figures).

    Raises:
        InputError: a negative amount or a factor outside (0, 1].
    """
    if collateral_native < 0 or spot_leg_native < 0:
        raise InputError("collateral amounts must not be negative")
    if not 0 < depeg_factor <= 1:
        raise InputError("a depeg factor must lie in (0, 1]")
    at_par = collateral_native + spot_leg_native
    marked = collateral_native * depeg_factor + spot_leg_native
    return DepegOutcome(
        collateral_native=collateral_native,
        spot_leg_native=spot_leg_native,
        depeg_factor=depeg_factor,
        collateral_at_par_usd=collateral_native,
        collateral_depegged_usd=collateral_native * depeg_factor,
        total_committed_at_par_usd=at_par,
        total_committed_depegged_usd=marked,
        loss_usd=at_par - marked,
        loss_fraction=(at_par - marked) / at_par if at_par else Fraction(0),
    )


# -------------------------------------------------------------------- delay and volume stress
def fill_instant(decision_instant_utc: datetime, *, extra_bars: int = 0) -> datetime:
    """The PD20 fill instant: the open of the bar one hour after the decision, plus stress bars.

    [G p.16, 17] with D83: the baseline fill opens one hour after the decision, the stress variant
    one bar later (``extra_bars=1``), so no fill can occur at the signal price.

    Raises:
        InputError: a negative number of extra bars.
    """
    if isinstance(extra_bars, bool) or extra_bars < 0:
        raise InputError("the extra delay must be a non-negative number of bars")
    return decision_instant_utc + timedelta(hours=1 + extra_bars)


def first_capacity_instant(
    world: MarketWorld, instrument_id: str, *, after: datetime | None = None
) -> datetime | None:
    """The first bar at or after ``after`` whose volume is positive (the re-entry instant).

    [G p.14]: a zero-volume hour is not capacity; this lists the first instant at which the
    instrument could trade again, without creating any price or retrying automatically (PD24).
    """
    for bar in world.bars_of(instrument_id):
        if bar.volume > 0 and (after is None or bar.open_time_utc >= after):
            return bar.open_time_utc
    return None


def volume_scaled_world(world: MarketWorld, factor: Fraction) -> MarketWorld:
    """A copy of the world whose hourly volumes are scaled by ``factor`` ([G p.18] "cut volume").

    The stress "cuts available volume": the trailing median, the quote median and the participation
    cap all scale with it. Marks and funding are untouched (they are not liquidity facts).

    Raises:
        InputError: a negative factor.
    """
    if factor < 0:
        raise InputError("a volume factor must not be negative")
    bars = {
        instrument_id: [
            replace(bar, volume=bar.volume * factor, quote_volume=bar.quote_volume * factor)
            for bar in world.bars_of(instrument_id)
        ]
        for instrument_id in world.instrument_ids()
        if world.bars_of(instrument_id)
    }
    return MarketWorld(
        instruments={name: world.instrument(name) for name in world.instrument_ids()},
        bars=bars,
        marks={
            name: list(world.mark_bars_of(name))
            for name in world.instrument_ids()
            if world.mark_bars_of(name)
        },
        funding={
            name: list(world.funding_rows_of(name))
            for name in world.instrument_ids()
            if world.funding_rows_of(name)
        },
        epoch_start_utc=world.epoch_start_utc,
    )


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

    Each leg is sized from ``0.5E`` **with the cost reserve** — ``0.5E/((1+c).P)``, the PB3 SCHEMA
    R-5 reading frozen by D119 — lot-rounded toward zero (PD9), and the traded quantity is the
    **smaller** of the two so the base-asset quantities match exactly ([G p.16] "Match base-asset
    quantities"; D99 E-2's shorthand dropped the ``(1+c)`` factor and D119 corrects it). The
    reserve is what makes each leg's 0.5E budget cover its own fee. The unallocated remainder stays
    cash. The derivative collateral budget is ``1.3 x the short leg's notional`` (PD16) and is never
    netted against the spot account; the budget totals ``1.15E`` with no borrowed capital.
    """
    if starting_equity <= 0:
        raise InputError("the carry needs a positive starting equity")
    for price in (spot_reference_price, perp_reference_price):
        if price <= 0:
            raise InputError("carry reference prices must be positive")
    legacy = starting_equity / 2
    # PB3 SCHEMA R-5, frozen by D119: size each leg at 0.5E/((1+c).P) with the 10 bp cost reserve,
    # then match at the smaller lot-rounded leg (D99 E-2's shorthand dropped the (1+c) factor).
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
    """Round a signed quantity **toward zero** to the lot step (PD9, "never over-trade").

    Python's floor division rounds a negative quantity *away from* zero (``-1.2`` lots -> ``-2``);
    PD9 truncates toward zero (``-1.2`` -> ``-1``, ``-0.7`` -> ``0``), which is what
    :func:`aiquant.crypto.ledger.costs.lot_round_toward_zero` and the fast engine's
    ``_truncate_to_lot`` implement (PB5 escalation 2 fix). The carry legs here are positive
    magnitudes, so no carry value changes.
    """
    if lot_step <= 0:
        raise InputError("a lot step must be positive")
    steps = abs(quantity) // lot_step
    scaled = steps * lot_step
    return scaled if quantity >= 0 else -scaled


@dataclass(frozen=True)
class CarryOpenState:
    """The two accounts of a matched long-spot / short-perpetual carry at entry (PD16 v2/D84).

    Each leg is 0.5E, the derivative collateral is 0.65E **held separately and never netted**, and
    both execution legs are charged ([G p.16]).
    """

    capital: CarryCapital
    perp_entry_fee: Fraction
    spot_entry_fee: Fraction
    perp_wallet: Fraction
    spot_cash: Fraction
    perp_equity: Fraction
    spot_equity: Fraction
    combined_equity: Fraction
    fees_cum: Fraction
    committed_capital: Fraction

    @property
    def spot_position(self) -> Fraction:
        """The matched base quantity of the spot leg ([G p.16]: matched base quantities)."""
        return self.capital.matched_quantity

    @property
    def perp_position(self) -> Fraction:
        """The matched base quantity of the short perpetual leg."""
        return -self.capital.matched_quantity


def carry_open(
    *,
    starting_equity: Fraction,
    spot_reference_price: Fraction,
    perp_reference_price: Fraction,
    spot_lot_step: Fraction,
    perp_lot_step: Fraction,
    cost_rate: Fraction,
) -> CarryOpenState:
    """Open the two-leg carry at the declared reference prices (PD16 v2/D84/D99).

    The legs are sized by :func:`carry_capital` (the smaller lot-rounded quantity on both legs), the
    spot purchase is funded from the 0.5E spot account, the collateral wallet starts at 0.65E, and
    both entry fees are charged. ``committed_capital`` is the PD16 v2 1.15E denominator.
    """
    capital = carry_capital(
        starting_equity=starting_equity,
        spot_reference_price=spot_reference_price,
        perp_reference_price=perp_reference_price,
        spot_lot_step=spot_lot_step,
        perp_lot_step=perp_lot_step,
        cost_rate=cost_rate,
    )
    quantity = capital.matched_quantity
    perp_fee = quantity * perp_reference_price * cost_rate
    spot_fee = quantity * spot_reference_price * cost_rate
    perp_wallet = capital.collateral_budget - perp_fee
    spot_cash = capital.spot_budget - quantity * spot_reference_price - spot_fee
    perp_equity = perp_wallet
    spot_equity = spot_cash + quantity * spot_reference_price
    return CarryOpenState(
        capital=capital,
        perp_entry_fee=perp_fee,
        spot_entry_fee=spot_fee,
        perp_wallet=perp_wallet,
        spot_cash=spot_cash,
        perp_equity=perp_equity,
        spot_equity=spot_equity,
        combined_equity=perp_equity + spot_equity,
        fees_cum=perp_fee + spot_fee,
        committed_capital=capital.budget_denominator,
    )


@dataclass(frozen=True)
class CarryStressOutcome:
    """The short leg's collateral under a declared adverse move ([G p.19], PD16 v2/D84).

    [G p.19]: "For a two-leg carry position, simulate the short-leg collateral under a large adverse
    price move without assuming instantaneous transfers from the spot account." The outcome
    publishes both accounts, the maintenance threshold, the margin surplus, the 1.3 x initial-ratio
    figure as
    information, and ``transfer_from_spot`` fixed at zero.
    """

    opening: CarryOpenState
    entry_price: Fraction
    adverse_mark: Fraction
    move_fraction: Fraction
    perp_unrealized: Fraction
    perp_equity: Fraction
    maintenance_threshold: Fraction
    margin_surplus: Fraction
    initial_ratio_requirement: Fraction
    initial_ratio_top_up: Fraction
    spot_equity: Fraction
    spot_cash: Fraction
    combined_equity: Fraction
    loss_inside_equity: Fraction
    transfer_from_spot: Fraction
    survives: bool
    label: str = LIQUIDATION_REALISM_LABEL

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary (decimal strings)."""
        return MappingProxyType(
            {
                "move_fraction": _text(self.move_fraction),
                "perp_unrealized": _text(self.perp_unrealized),
                "perp_equity": _text(self.perp_equity),
                "maintenance_threshold": _text(self.maintenance_threshold),
                "margin_surplus": _text(self.margin_surplus),
                "initial_ratio_requirement": _text(self.initial_ratio_requirement),
                "initial_ratio_top_up": _text(self.initial_ratio_top_up),
                "spot_equity": _text(self.spot_equity),
                "combined_equity": _text(self.combined_equity),
                "loss_inside_equity": _text(self.loss_inside_equity),
                "transfer_from_spot": _text(self.transfer_from_spot),
                "survives": self.survives,
                "label": self.label,
            }
        )


def carry_adverse_move(
    *,
    opening: CarryOpenState,
    entry_price: Fraction,
    adverse_mark: Fraction,
    margin: MarginModel | None = None,
) -> CarryStressOutcome:
    """The short perp leg under an adverse mark move, with the spot account untouched.

    The maintenance check uses the same model as the rest of the layer
    (:class:`MarginModel`; D102's ``mm = 1/80``) and the survival verdict requires the collateral to
    stay above the maintenance margin **without any transfer from the spot account** (PD16 v2).

    Raises:
        InputError: a non-positive price or a move that is not adverse for a short (negative).
    """
    if entry_price <= 0 or adverse_mark <= 0:
        raise InputError("the carry stress needs positive prices")
    move_fraction = (adverse_mark - entry_price) / entry_price
    if move_fraction < 0:
        raise InputError("the adverse move must raise the price for a short leg")
    model = margin or MarginModel()
    quantity = opening.capital.matched_quantity
    moved = adverse_move(
        matched_quantity=quantity,
        entry_price=entry_price,
        move_fraction=move_fraction,
        collateral=opening.perp_wallet,
        margin=model,
    )
    initial_requirement = opening.capital.collateral_multiple * quantity * adverse_mark
    spot_equity = opening.spot_cash + quantity * adverse_mark
    return CarryStressOutcome(
        opening=opening,
        entry_price=entry_price,
        adverse_mark=adverse_mark,
        move_fraction=move_fraction,
        perp_unrealized=moved.short_leg_pnl,
        perp_equity=moved.collateral_after,
        maintenance_threshold=moved.maintenance_margin_after,
        margin_surplus=moved.margin_surplus_after,
        initial_ratio_requirement=initial_requirement,
        initial_ratio_top_up=initial_requirement - moved.collateral_after,
        spot_equity=spot_equity,
        spot_cash=opening.spot_cash,
        combined_equity=moved.collateral_after + spot_equity,
        loss_inside_equity=-moved.short_leg_pnl,
        transfer_from_spot=Fraction(0),
        survives=moved.survives,
    )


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


def book_fields(book: WeightBook) -> Mapping[str, Weight]:
    """The gross/net/unallocated triple of a book (a small helper for reports)."""
    return MappingProxyType({"gross": book.gross, "net": book.net, "unallocated": book.unallocated})
