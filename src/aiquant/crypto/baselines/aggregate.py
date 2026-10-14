"""Threshold-gated cross-day aggregation for the PB5 report (the full-span contingency).

The PB5 report aggregates exact ``Fraction`` values across days and instruments: one
E-proportional contribution per instrument and day in ``report._contributions`` (each instrument's
``contribution`` sum, its ``mean_weight``, the long-only and short-only totals), the cost-component
totals, the packet's constant-denominator return / turnover / funding sums, the compounded cost
scenarios, the daily mean and standard deviation, the first autocorrelation, the drawdown read off
the equity curve and the monthly panels. On the real full span every one of those folds runs on
fractions whose terms reach 10^5-10^6 decimal digits (the class-7 family): one ``Fraction``
addition at ~112,000 digits costs ~60 ms and at ~224,000 digits ~240 ms (measured; the reduction
runs two gcds of huge integers), so a fold whose digit count grows day by day is cubic in the span
— the pair's report phases had run 22+ hours when the live ``sample`` capture showed 100% of
samples inside ``Fraction.__mul__ -> math_gcd -> _PyLong_GCD -> x_divrem``.

This module is the single place the PB5 report decides how one aggregate is accumulated:

* **exact mode** — every operand's numerator and denominator is within
  :data:`MAX_EXACT_AGGREGATION_DIGITS` decimal digits: the fold runs the pre-existing exact
  ``Fraction`` arithmetic (``sum(values, Fraction(0))``, the same products and ratios), so every
  byte of every aggregate below the limit is what it was before this module existed;
* **bounded mode** — at least one operand exceeds the limit: the fold is accumulated in
  ``decimal.Decimal`` at the declared :data:`BOUNDED_AGGREGATION_PRECISION` significant digits
  under an explicit, local ``decimal.localcontext()`` (never the ambient context), and the report
  publishes the reading together with the ``aggregation`` record naming the mode and the precision
  (:func:`aggregate_text`).

The mode is a pure function of the aggregate's own operands, tested through the bit-length bounds
of :mod:`aiquant.runs.numbers` (a huge integer is never converted to text to measure it; the same
bounds the class-7 rule uses): the same inputs always give the same mode, and a fold never
switches modes midway — a value already in the bounded form (:class:`Bounded`) keeps every
aggregate derived from it bounded.

Converting one huge exact value to the bounded precision is integer arithmetic — the same route as
``exact._significant_decimal`` with a configurable digit count (measured 1.5 ms at 200,000 digits
for an operand whose numerator and denominator are both huge, against ~106 ms for
``Decimal(n) / Decimal(d)``, which converts the huge integers through the quadratic C route). The
rounding decision is made on the exact discarded part (``discarded x denominator + remainder``,
doubled, against one unit in the kept place, ties to even), so an operand is correctly rounded to
the declared precision, never truncated.

One further measurement shaped the conversion: for an operand whose magnitude is small but whose
terms are huge (a P&L over a compounded equity — the real fold's shape), building ``10**shift``
from scratch dominated (16.9 ms of 17.2 ms at 199,579 digits). :class:`_PowerOfTen` therefore
caches one ``10**n`` per fold and steps it by the exact difference (the integers are exactly the
powers either way, so no reading changes); the full-span benchmark's fold then converts 118,800
operands in 52 s (0.44 ms/operand, sizes growing to 199,584 digits).

Error model of a bounded fold: each accumulation step rounds the partial value to the declared
precision (round-half-even), so for a fold whose terms share one sign the reading differs from the
exact value by at most ``steps x 10**(adjusted(exact) - precision + 1)``; the tests pin that bound
against the exactly computed value on a mid-size case. The published full-span readings are 8-25
significant digits, far below the declared 30.

The two thresholds below are PROPOSED DEFAULTS of this contingency work package (the controller's
brief proposes ~2,000 digits and 30 significant digits). They are not in a frozen spec: the PB5
spec (``specs/crypto_spec.yaml``) is FROZEN_v2 and its canonical hash is measured into every run,
so amending it moves fixture bytes and requires the [G p.9] new-version procedure; the controller
must land these two values in the spec (a D-row decision) before this path is used on a real run.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Any, Final, TypeAlias

from aiquant.crypto.baselines.exact import exact_text
from aiquant.crypto.ledger.errors import InputError
from aiquant.runs.numbers import _digit_bounds, _digits_within

__all__ = [
    "BOUNDED_AGGREGATION_NOTE",
    "BOUNDED_AGGREGATION_PRECISION",
    "MAX_EXACT_AGGREGATION_DIGITS",
    "Aggregation",
    "Bounded",
    "Exact",
    "aggregate_text",
    "derived_aggregation",
    "exceeds_exact_limit",
    "is_zero",
    "product_aggregate",
    "ratio_minus_one",
    "scale_aggregate",
    "sum_aggregate",
]

#: An operand whose numerator or denominator carries more decimal digits than this moves its
#: aggregate to the bounded mode. PROPOSED DEFAULT of the contingency work package (the
#: controller's brief proposes "~2,000"); the digit count is tested through the bit-length bounds
#: of :mod:`aiquant.runs.numbers`, never by converting a huge integer to text.
MAX_EXACT_AGGREGATION_DIGITS: Final = 2000

#: Significant digits of the bounded mode's decimal accumulation. PROPOSED DEFAULT of the
#: contingency work package (the brief proposes 30); the published readings are 8-25 significant
#: digits, far below it.
BOUNDED_AGGREGATION_PRECISION: Final = 30

#: The note every bounded aggregate's ``aggregation`` record carries (one fixed text, so two runs
#: of the same inputs render identical bytes).
BOUNDED_AGGREGATION_NOTE: Final = (
    "operand(s) above the exact aggregation digit limit: accumulated in decimal arithmetic at the "
    "declared precision (round-half-even, explicit local context); the reading is not an exact "
    "value and no exact-value digest exists for it"
)


def exceeds_exact_limit(value: Fraction) -> bool:
    """Whether an operand's numerator or denominator is above the declared digit limit.

    The count comes from the bit-length bounds of :func:`aiquant.runs.numbers._digits_within`
    (which count exactly only inside the narrow ambiguous band), so no huge integer is ever
    converted to text to measure it.
    """
    return not (
        _digits_within(value.numerator, MAX_EXACT_AGGREGATION_DIGITS)
        and _digits_within(value.denominator, MAX_EXACT_AGGREGATION_DIGITS)
    )


class _PowerOfTen:
    """One fold's cache of ``10**exponent`` (a pure performance device: exact integers either way).

    Measured on the full-span shape: building ``10**shift`` from scratch dominates a conversion
    (16.9 ms of 17.2 ms at 199,579 digits), and a fold's operands have smoothly growing digit
    counts, so the cached power is stepped by the exact difference — ``10**delta`` is a small
    integer (tens to hundreds of digits) and the multiply is linear in the cached power. The
    returned integer is exactly ``10**exponent``, so no result changes: the cache only removes the
    repeated construction.
    """

    __slots__ = ("_exponent", "_value")

    def __init__(self) -> None:
        self._exponent = 0
        self._value = 1

    def of(self, exponent: int) -> int:
        """The exact ``10**exponent`` (as the cached power, grown or shrunk by the difference)."""
        if exponent >= self._exponent:
            self._value *= 10 ** (exponent - self._exponent)
        else:
            self._value //= 10 ** (self._exponent - exponent)  # exact: 10**a is 10**b's multiple
        self._exponent = exponent
        return self._value


def _rounded_decimal(value: Fraction, digits: int, powers: _PowerOfTen | None = None) -> Decimal:
    """``value`` as a ``Decimal`` of ``digits`` significant digits, correctly rounded half-even.

    Integer arithmetic only (the same route as ``exact._significant_decimal``, parameterized by
    the digit count): the scale is derived from the bit-length bounds of the two integers, the
    quotient is taken with a small guard, and the rounding decision is made on the exact discarded
    part — ``2 x (discarded x denominator + remainder)`` against ``unit x denominator`` — so the
    result is the correctly rounded reading, with ties to even (the ``decimal`` context's own
    rule). Nothing here converts a huge integer to decimal text, and the construction from the
    kept digits is context-free, so no ambient ``decimal`` state can influence the value.

    ``powers`` is the calling fold's power-of-ten cache (:class:`_PowerOfTen`); the scaled
    numerator (or denominator) is exactly the same integer with or without it.
    """
    if value == 0:
        return Decimal(0)
    numerator, denominator = abs(value.numerator), value.denominator
    numerator_low, numerator_high = _digit_bounds(numerator)
    denominator_low, denominator_high = _digit_bounds(denominator)
    # the bounds straddle the true digit counts by at most ~1e-5 of their size each; the guard
    # below leaves room for both plus eight digits (the same bound exact._significant_decimal uses)
    guard = (numerator_high - numerator_low) + (denominator_high - denominator_low) + 8
    shift = digits + denominator_low - numerator_high + guard
    power = powers.of(abs(shift)) if powers is not None else 10 ** abs(shift)
    if shift >= 0:
        scaled_numerator, scaled_denominator = numerator * power, denominator
    else:
        scaled_numerator, scaled_denominator = numerator, denominator * power
    quotient, remainder = divmod(scaled_numerator, scaled_denominator)
    dropped = len(str(quotient)) - digits
    if dropped < 0:  # pragma: no cover - the guard makes this unreachable
        raise InputError(
            "the significant-digit scale did not reach the requested precision "
            f"({digits} digits): the bit-length bounds are inconsistent"
        )
    unit = 10**dropped
    keep, discarded = divmod(quotient, unit)
    discarded_part = 2 * (discarded * scaled_denominator + remainder)
    half = unit * scaled_denominator
    if discarded_part > half or (discarded_part == half and keep % 2):
        keep += 1
    sign = "-" if value.numerator < 0 else ""
    return Decimal(f"{sign}{keep}e{dropped - shift}")


@dataclass(frozen=True, slots=True)
class Bounded:
    """One aggregate accumulated at the declared bounded precision (never an exact value).

    ``decimal`` is the accumulated reading (at most ``precision`` significant digits, every
    operation having rounded to that precision under an explicit local context); ``precision`` is
    the declared significant-digit count the report's ``aggregation`` record publishes.
    """

    decimal: Decimal
    precision: int

    def __post_init__(self) -> None:
        if not isinstance(self.decimal, Decimal):
            raise InputError(
                f"a bounded aggregate needs a Decimal reading, got {type(self.decimal)}"
            )
        if self.precision < 2:
            raise InputError(
                f"a bounded aggregate needs at least two significant digits, got {self.precision}"
            )


#: One value of the gated aggregation layer: an exact fraction, or a bounded reading produced by
#: an aggregation whose operands exceeded the limit.
Exact: TypeAlias = Fraction | Bounded

#: One operand inside an aggregation's own arithmetic (``Fraction`` in the exact mode,
#: ``Decimal`` in the bounded mode).
Number: TypeAlias = Fraction | Decimal

#: Anything an operation of this module accepts: the two exact/bounded value forms, a ``Decimal``
#: that a bounded fold is already carrying, and a plain ``int`` (a count or a scenario
#: multiplier: ``x / days_held`` stays the pre-existing exact expression below the limit).
Operand: TypeAlias = Fraction | Decimal | Bounded | int


def is_zero(value: Exact) -> bool:
    """Whether an aggregate's value is exactly zero (works for both modes; never ambient)."""
    if isinstance(value, Bounded):
        return value.decimal == 0
    return value == 0


class Aggregation:
    """The arithmetic of one aggregate: exact Fractions, or Decimals at the declared precision.

    Build one instance per aggregate — :meth:`for_values` (the mode from the aggregate's own
    operands), :meth:`exact` or :meth:`bounded` — and run the whole fold through it: the mode is
    fixed for the fold's lifetime, so an aggregation never switches modes midway. Every bounded
    operation runs under an explicit, local ``decimal`` context at the declared precision, so no
    ambient context state can influence a published value.
    """

    __slots__ = ("_powers", "_precision")

    def __init__(self, precision: int | None) -> None:
        if precision is not None and precision < 2:
            raise InputError(
                f"a bounded aggregation needs at least two significant digits, got {precision}"
            )
        self._precision = precision
        #: The fold's power-of-ten cache: the bounded conversions step one shared 10**n instead of
        #: rebuilding it per operand (measured 16.9 ms of a 17.2 ms conversion at 199,579 digits).
        #: The integers returned are exactly the powers either way, so no result changes.
        self._powers = _PowerOfTen()

    @classmethod
    def exact(cls) -> Aggregation:
        """The exact mode: today's ``Fraction`` arithmetic, byte for byte."""
        return cls(None)

    @classmethod
    def bounded(cls, precision: int = BOUNDED_AGGREGATION_PRECISION) -> Aggregation:
        """The bounded mode at an explicit precision."""
        return cls(precision)

    @classmethod
    def for_values(cls, values: Iterable[Operand]) -> Aggregation:
        """The mode of one aggregate, from its own operands (bit-length bounds only).

        The exact mode iff every operand is an exact ``Fraction`` within
        :data:`MAX_EXACT_AGGREGATION_DIGITS` (numerator and denominator alike); any operand above
        the limit, an already-bounded operand, or a carried ``Decimal``, selects the bounded mode
        for the whole fold. ``values`` is consumed (a scan), never modified.
        """
        precision: int | None = None
        for operand in values:
            value = operand if isinstance(operand, (Bounded, Decimal)) else Fraction(operand)
            if isinstance(value, Bounded):
                if precision is None:
                    precision = value.precision
                elif precision != value.precision:
                    raise InputError(
                        "bounded aggregates of different declared precisions cannot be combined "
                        f"({precision} and {value.precision})"
                    )
            elif isinstance(value, Decimal):
                precision = precision or BOUNDED_AGGREGATION_PRECISION
            elif precision is None and exceeds_exact_limit(value):
                precision = BOUNDED_AGGREGATION_PRECISION
        return cls(precision)

    @property
    def precision(self) -> int | None:
        """The declared significant-digit count, or ``None`` in the exact mode."""
        return self._precision

    @property
    def mode(self) -> str:
        """``"exact"`` or ``"bounded"`` (the mode the published record names)."""
        return "bounded" if self._precision is not None else "exact"

    def convert(self, value: Operand) -> Number:
        """One operand in this aggregation's arithmetic (a no-op in the exact mode)."""
        if self._precision is None:
            return self._require_fraction(value)
        if isinstance(value, Bounded):
            if value.precision != self._precision:
                raise InputError(
                    "a bounded value of a different declared precision cannot enter this "
                    f"aggregation ({value.precision} against {self._precision})"
                )
            return value.decimal
        if isinstance(value, Decimal):
            if len(value.as_tuple().digits) > self._precision:
                raise InputError(
                    "a decimal operand carries more significant digits than the declared "
                    f"precision ({len(value.as_tuple().digits)} against {self._precision})"
                )
            return value
        return _rounded_decimal(Fraction(value), self._precision, self._powers)

    def one(self) -> Number:
        """The fold's ``1`` in this aggregation's arithmetic."""
        return Fraction(1) if self._precision is None else Decimal(1)

    def zero(self) -> Number:
        """The fold's ``0`` in this aggregation's arithmetic."""
        return Fraction(0) if self._precision is None else Decimal(0)

    @staticmethod
    def _require_fraction(value: Operand) -> Fraction:
        """Narrow an exact-mode operand (a ``Bounded``/``Decimal`` here is a programming error).

        A plain ``int`` operand (a count, a scenario multiplier) is carried as the exactly equal
        ``Fraction``, so the exact-mode arithmetic is the pre-existing Fraction expression.
        """
        if isinstance(value, (Bounded, Decimal)):
            raise InputError("a bounded value reached an exact aggregation's operation")
        return Fraction(value)

    def _decimal(self, value: Operand) -> Decimal:
        """One operand as a Decimal of this aggregation's declared precision (bounded mode)."""
        converted = self.convert(value)
        if isinstance(converted, Fraction):  # pragma: no cover - the bounded branch decides
            raise InputError("an exact operand reached a bounded operation")
        return converted

    def add(self, left: Operand, right: Operand) -> Number:
        """``left + right`` (today's expression in the exact mode)."""
        if self._precision is None:
            return self._require_fraction(left) + self._require_fraction(right)
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            return self._decimal(left) + self._decimal(right)

    def sub(self, left: Operand, right: Operand) -> Number:
        """``left - right`` (today's expression in the exact mode)."""
        if self._precision is None:
            return self._require_fraction(left) - self._require_fraction(right)
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            return self._decimal(left) - self._decimal(right)

    def mul(self, left: Operand, right: Operand) -> Number:
        """``left * right`` (today's expression in the exact mode)."""
        if self._precision is None:
            return self._require_fraction(left) * self._require_fraction(right)
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            return self._decimal(left) * self._decimal(right)

    def div(self, left: Operand, right: Operand) -> Number:
        """``left / right`` (exact mode as today; the caller guards a zero divisor)."""
        if self._precision is None:
            return self._require_fraction(left) / self._require_fraction(right)
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            return self._decimal(left) / self._decimal(right)

    def square(self, value: Operand) -> Number:
        """``value ** 2`` (today's expression in the exact mode)."""
        if self._precision is None:
            fraction = self._require_fraction(value)
            return fraction * fraction
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            converted = self._decimal(value)
            return converted * converted

    def root(self, value: Operand) -> Number:
        """``sqrt(value)`` at the declared precision (bounded mode only; the exact mode uses
        ``report._sqrt_fraction``'s own perfect-square route)."""
        if self._precision is None:
            raise InputError("the exact mode's square root is report._sqrt_fraction")
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            converted = self.convert(value)
            if isinstance(converted, Fraction):  # pragma: no cover - the branch above decides
                raise InputError("a bounded square root needs a decimal value")
            return converted.sqrt()

    def sum(self, values: Iterable[Operand]) -> Number:
        """The fold ``sum(values, 0)``: today's expression in the exact mode."""
        if self._precision is None:
            # exactly ``sum(values, Fraction(0))``: the same additions in the same order
            exact_total = Fraction(0)
            for value in values:
                exact_total += self._require_fraction(value)
            return exact_total
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            total = Decimal(0)
            for value in values:
                total = total + self._decimal(value)
            return total

    def product(self, values: Iterable[Operand]) -> Number:
        """The fold ``product(values)``: today's expression in the exact mode."""
        if self._precision is None:
            exact_product = Fraction(1)
            for value in values:
                exact_product *= self._require_fraction(value)
            return exact_product
        with localcontext() as context:
            context.prec = self._precision
            context.rounding = ROUND_HALF_EVEN
            decimal_product = Decimal(1)
            for value in values:
                decimal_product = decimal_product * self._decimal(value)
            return decimal_product

    def wrap(self, value: Number) -> Exact:
        """The final value of a fold: the fraction in the exact mode, a :class:`Bounded` else."""
        if self._precision is None:
            if not isinstance(value, Fraction):
                raise InputError(f"an exact aggregation must end on a Fraction, got {type(value)}")
            return value
        if not isinstance(value, Decimal):
            raise InputError(f"a bounded aggregation must end on a Decimal, got {type(value)}")
        return Bounded(value, self._precision)


def derived_aggregation(*operands: Operand) -> Aggregation:
    """The mode of a derived value (a ratio, a scaled mean) from its own operands."""
    return Aggregation.for_values(operands)


def sum_aggregate(values: Iterable[Operand]) -> Exact:
    """One cross-day sum: exact below the operand limit, bounded at the declared precision above.

    The mode is decided from the operands before the fold starts (``values`` is materialized once)
    and never switches; an empty fold is the mode's zero (``Fraction(0)`` in the exact mode, as
    today's ``sum(values, Fraction(0))`` returns).
    """
    items = values if isinstance(values, tuple) else tuple(values)
    aggregation = Aggregation.for_values(items)
    return aggregation.wrap(aggregation.sum(items))


def product_aggregate(factors: Iterable[Operand]) -> Exact:
    """One cross-day product (the compounded cost scenarios): gated like :func:`sum_aggregate`."""
    items = factors if isinstance(factors, tuple) else tuple(factors)
    aggregation = Aggregation.for_values(items)
    return aggregation.wrap(aggregation.product(items))


def ratio_minus_one(numerator: Operand, denominator: Operand) -> Exact:
    """``numerator / denominator - 1`` (today's expression in the exact mode)."""
    aggregation = derived_aggregation(numerator, denominator)
    return aggregation.wrap(
        aggregation.sub(aggregation.div(numerator, denominator), aggregation.one())
    )


def scale_aggregate(value: Operand, factor: int) -> Exact:
    """``value * factor`` for an integer factor (the annualized mean): gated from the operand."""
    aggregation = derived_aggregation(value)
    return aggregation.wrap(aggregation.mul(value, Fraction(factor)))


def aggregate_text(value: Exact) -> Any:
    """The published form of one aggregate: today's class-7 text, or the bounded reading record.

    A ``Fraction`` renders exactly as every report value does today (``exact_text``: the fraction
    text, or its digest above the class-7 limit) — the exact mode gains no key and no byte. A
    :class:`Bounded` renders as ``{"decimal": <fixed-point reading>, "aggregation": {"mode":
    "bounded", "precision": <n>, "note": <the declared note>}}``: the reading is the accumulated
    decimal itself (already at the declared precision) and the record names the mode, so a reader
    can never mistake a bounded reading for an exact value.
    """
    if isinstance(value, Bounded):
        return {
            "decimal": format(value.decimal, "f"),
            "aggregation": {
                "mode": "bounded",
                "precision": value.precision,
                "note": BOUNDED_AGGREGATION_NOTE,
            },
        }
    return exact_text(value)
