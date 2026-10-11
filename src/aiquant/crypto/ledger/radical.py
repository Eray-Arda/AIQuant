"""Exact surds of the risk layer: ``rational + coefficient x sqrt(radicand)`` (PB4).

The pb4 risk fixture ([G p.19]; ``tests/fixtures/hand/pb4/SCHEMA.md`` section 1) rules that "a
number that is an exact fraction TIMES an irrational root is never silently rounded into a
fraction". The
volatility-target pipeline produces exactly such numbers: the scalar is
``k = 0.10 / (sigma_daily . sqrt(365))``, which is irrational whenever ``sigma_daily`` is, and the
scaled weights are ``k`` times rational weights. A caps pipeline over such weights also produces
sums of a rational and a surd (a capped excess is ``|w| - limit``).

:class:`Radical` is that closed algebra: ``rational + coefficient x sqrt(radicand)`` with
``radicand`` a positive squarefree rational (``radicand == 1`` means the value is rational).
Addition and
multiplication are exact and closed; a sum of two *different* irrational radicands has no such
form and refuses rather than rounding. Comparison against a :class:`~fractions.Fraction` or another
surd is decided by exact rational arithmetic - signs first, then squaring - never by a decimal, and
the published decimal is a 25-significant-digit rendering of the true value (the fixture's
convention),
never the input of a later computation.

The decomposition of ``sqrt(x)`` into ``c.sqrt(r)`` factors ``numerator x denominator`` is a trial
division, whose cost grows as the square root of the operand: a fixture-scale operand (a handful of
assets, a 30-return covariance of small exact fractions) is decomposed exactly and fast, while a
**real archive's** daily variance is a fraction whose numerator x denominator runs to hundreds of
decimal digits (measured on the 2020-05 slice: 743..1,950 bits, i.e. a trial division of up to
2**975 divisors) and cannot be factored at all. D113(b) puts the production path on declared
engineering precision, so :meth:`Radical.of_square` selects, deterministic and by operand size
(:data:`_EXACT_FACTORISATION_MAX_BITS`): at or below the threshold the exact algebra of the fixtures
runs unchanged (every fixture value stays bit-identical), above it the square root is evaluated by
``Decimal.sqrt`` at :data:`_DECIMAL_ROOT_PRECISION` significant decimal digits and converted with
D53's ``Fraction(Decimal(...))`` convention (D121's irrational-gross precedent) - the algebra stays
closed in rationals and the D113(b) 12-significant-digit target keeps a 48-digit margin over the
rounding error. The run records which path the module applies
(:func:`square_root_reading`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from math import gcd, isqrt
from typing import Final, TypeAlias

from aiquant.crypto.ledger.errors import InputError
from aiquant.runs.numbers import SQRT_SIGNIFICANT_DIGITS, decimal_text

__all__ = [
    "Radical",
    "Weight",
    "balanced_sum",
    "square_root_reading",
    "weight_abs",
    "weight_abs_sum",
    "weight_compare",
    "weight_is_above",
    "weight_normalise",
    "weight_ratio",
    "weight_scale",
    "weight_sign",
    "weight_sum",
    "weight_text",
]

#: Working precision of the decimal rendering (well above the 25 reported digits; the convention of
#: `aiquant.runs.numbers`).
_WORKING_PRECISION: Final = 80

#: The largest ``square.numerator * square.denominator`` (in bits) whose square root
#: :meth:`Radical.of_square` decomposes **exactly** by trial division: the fixture-scale contract.
#: Every operand the hand fixtures and their oracles exercise is well below it (the measured maximum
#: over the crypto suite's 4,173 decompositions is 72 bits), while a real archive's daily variance
#: is three orders of magnitude above it (the 2020-05 slice: 743..1,950 bits, the smallest operand
#: measured at full-real scale), so the exact path is the fixture path and the decimal path is the
#: real-data path, decided by size and never by a clock.
_EXACT_FACTORISATION_MAX_BITS: Final = 96

#: Working precision of the decimal square root taken above the threshold (D53's
#: ``Fraction(Decimal(...))`` conversion; D121's 34-digit irrational-gross precedent widened to 60
#: so the D113(b) 12-significant-digit production target keeps a 48-digit margin over the rounding
#: error, and the 25-digit published renderings keep 35).
_DECIMAL_ROOT_PRECISION: Final = 60


def square_root_reading() -> str:
    """The square-root selection this module applies, for the run's precision records ([G p.16]).

    One line: the exact fixture-scale path (operand within :data:`_EXACT_FACTORISATION_MAX_BITS`
    bits) and the declared-precision path above it, with the working precision named.
    """
    return (
        "square roots: exact factorisation while numerator x denominator is at most "
        f"{_EXACT_FACTORISATION_MAX_BITS} bits (the fixture scale), else a "
        f"{_DECIMAL_ROOT_PRECISION}-significant-digit Decimal square root converted with "
        "Fraction(Decimal(...)) (the D121 precedent)"
    )


@dataclass(frozen=True, eq=False)
class Radical:
    """``rational + coefficient x sqrt(radicand)`` in canonical form (PB4's exact surd)."""

    coefficient: Fraction
    radicand: Fraction = Fraction(1)
    rational: Fraction = Fraction(0)

    def __post_init__(self) -> None:
        if not (
            isinstance(self.coefficient, Fraction)
            and isinstance(self.radicand, Fraction)
            and isinstance(self.rational, Fraction)
        ):
            raise InputError(
                "a surd is built from exact Fractions (got coefficient="
                f"{self.coefficient!r}, radicand={self.radicand!r}, rational={self.rational!r})"
            )
        if self.radicand <= 0:
            raise InputError("a surd radicand must be positive")
        if self.radicand == 1:
            # one canonical form: a surd without a root IS the rational term (fold it in place)
            object.__setattr__(self, "rational", self.rational + self.coefficient)
            object.__setattr__(self, "coefficient", Fraction(0))
            return
        if self.coefficient == 0:
            raise InputError("a surd without a root carries radicand 1 (one canonical form)")
        if not (_squarefree(self.radicand.numerator) and _squarefree(self.radicand.denominator)):
            raise InputError(
                f"the radicand {_fraction_text(self.radicand)} is not squarefree: build the value "
                "with Radical.of_square or Radical.from_fraction (one canonical form)"
            )

    # -- constructors -----------------------------------------------------------------------
    @classmethod
    def build(cls, coefficient: Fraction, radicand: Fraction, rational: Fraction) -> Radical:
        """The canonical surd of the three parts (a vanished root folds into the rational term)."""
        if coefficient == 0 or radicand == 1:
            return cls(Fraction(0), Fraction(1), rational + coefficient)
        return cls(coefficient, radicand, rational)

    @classmethod
    def of_square(cls, square: Fraction, *, negative: bool = False) -> Radical:
        """The canonical surd whose square is ``square`` (``sqrt(square)``, no rational term).

        The operand's ``numerator x denominator`` decides the path: within
        :data:`_EXACT_FACTORISATION_MAX_BITS` bits (the fixture scale) the factorization is exact,
        so every fixture value stays bit-identical; above it the root is evaluated at
        :data:`_DECIMAL_ROOT_PRECISION` significant decimal digits and returned in the rational
        canonical form (``radicand == 1``), the D113(b) production reading - the algebra stays
        closed instead of trial-dividing a real variance's hundreds-of-digits product forever.
        ``negative`` negates the root either way.

        Raises:
            InputError: a negative ``square`` or a non-``Fraction`` input.
        """
        if not isinstance(square, Fraction):
            raise InputError(f"a square must be a Fraction, got {square!r}")
        if square < 0:
            raise InputError("a square root needs a non-negative square")
        if square == 0:
            return cls(Fraction(0))
        product = square.numerator * square.denominator
        if product.bit_length() > _EXACT_FACTORISATION_MAX_BITS:
            return cls(Fraction(0), Fraction(1), cls._decimal_root(square, negative=negative))
        # sqrt(a/b) = sqrt(a.b)/b: factor a.b once, then move the square part out of the root.
        root, remainder = _square_parts(product)
        coefficient = Fraction(-root if negative else root, square.denominator)
        if remainder == 1:
            return cls(Fraction(0), Fraction(1), coefficient)
        return cls(coefficient, Fraction(remainder))

    @staticmethod
    def _decimal_root(square: Fraction, *, negative: bool) -> Fraction:
        """``sqrt(square)`` at :data:`_DECIMAL_ROOT_PRECISION` digits, as an exact fraction (D53).

        ``Decimal.sqrt`` is correctly rounded at the context precision, so the relative error is
        below ``10**(1 - _DECIMAL_ROOT_PRECISION)``; ``Fraction(Decimal(...))`` keeps that decimal
        exactly (D53's house conversion, D121's irrational-gross precedent). No clock, no float,
        no cache: the same operand always takes the same path to the same value.
        """
        with localcontext() as ctx:
            ctx.prec = _DECIMAL_ROOT_PRECISION
            root = (Decimal(square.numerator) / Decimal(square.denominator)).sqrt()
        value = Fraction(root)
        return -value if negative else value

    @classmethod
    def from_fraction(cls, value: Fraction) -> Radical:
        """A rational value as a surd with ``radicand == 1``."""
        if not isinstance(value, Fraction):
            raise InputError(f"a rational value must be a Fraction, got {value!r}")
        return cls(Fraction(0), Fraction(1), value)

    @classmethod
    def of(cls, value: Fraction | Radical) -> Radical:
        """Coerce a rational or a surd into the surd form."""
        return value if isinstance(value, Radical) else cls.from_fraction(value)

    @classmethod
    def scaled(cls, *, square: Fraction, factor: Fraction) -> Radical:
        """``factor x sqrt(square)`` in canonical form (the scaled-weight construction)."""
        return cls.of_square(square) * factor

    # -- properties -------------------------------------------------------------------------
    @property
    def squared(self) -> Radical:
        """The exact square ``(r + c.sqrt(x))^2 = r^2 + c^2.x + 2.r.c.sqrt(x)``."""
        return Radical.build(
            2 * self.rational * self.coefficient,
            self.radicand,
            self.rational * self.rational + self.coefficient * self.coefficient * self.radicand,
        )

    @property
    def is_rational(self) -> bool:
        """True iff the value is rational (no root term)."""
        return self.coefficient == 0

    @property
    def rational_value(self) -> Fraction | None:
        """The value when it is rational, else ``None`` (never a rounded stand-in)."""
        return self.rational if self.coefficient == 0 else None

    @property
    def sign(self) -> int:
        """-1, 0 or 1 (decided exactly)."""
        if self.coefficient == 0:
            return (self.rational > 0) - (self.rational < 0)
        if self.rational == 0:
            return (self.coefficient > 0) - (self.coefficient < 0)
        return _sign_of_surd(self.rational, self.coefficient, self.radicand)

    @property
    def decimal(self) -> str:
        """The true value as a 25-significant-digit decimal (PB4's published convention)."""
        if self.coefficient == 0:
            return decimal_text(self.rational)[0]
        with localcontext() as ctx:
            ctx.prec = _WORKING_PRECISION
            coefficient = Decimal(self.coefficient.numerator) / Decimal(
                self.coefficient.denominator
            )
            root = (Decimal(self.radicand.numerator) / Decimal(self.radicand.denominator)).sqrt()
            value = (
                Decimal(self.rational.numerator) / Decimal(self.rational.denominator)
            ) + coefficient * root
            if value == 0:
                return "0"
            quantum = Decimal(1).scaleb(value.adjusted() - (SQRT_SIGNIFICANT_DIGITS - 1))
            return format(value.quantize(quantum), "f")

    def as_mapping(self) -> dict[str, str]:
        """The fixture's radical node: coefficient, radicand, decimal (+ the rational term)."""
        out = {
            "coefficient": _fraction_text(self.coefficient),
            "radicand": _fraction_text(self.radicand),
            "decimal": self.decimal,
        }
        if self.rational != 0:
            out["rational"] = _fraction_text(self.rational)
        return out

    # -- arithmetic -------------------------------------------------------------------------
    def __mul__(self, other: Fraction | int | Radical) -> Radical:
        if isinstance(other, (Fraction, int)):
            other = Fraction(other)
            return Radical.build(self.coefficient * other, self.radicand, self.rational * other)
        # (a + b.sqrt(x))(c + d.sqrt(x)) = (a.c + b.d.x) + (a.d + b.c).sqrt(x)
        if self.radicand != other.radicand and self.coefficient != 0 and other.coefficient != 0:
            raise InputError(
                "cannot multiply surds with different radicands "
                f"({_fraction_text(self.radicand)}, {_fraction_text(other.radicand)}) exactly"
            )
        radicand = other.radicand if self.coefficient == 0 else self.radicand
        return Radical.build(
            self.rational * other.coefficient + self.coefficient * other.rational,
            radicand,
            self.rational * other.rational + self.coefficient * other.coefficient * radicand,
        )

    def __rmul__(self, other: Fraction | int | Radical) -> Radical:
        return self.__mul__(other)

    def __truediv__(self, other: Fraction | int) -> Radical:
        other = Fraction(other)
        if other == 0:
            raise InputError("division by zero")
        return Radical.build(self.coefficient / other, self.radicand, self.rational / other)

    def inverse(self) -> Radical:
        """``1 / value`` exactly: ``1/(r + c.sqrt(x)) = (r - c.sqrt(x))/(r^2 - c^2.x)``.

        Raises:
            InputError: the value is zero (no inverse).
        """
        if self.sign == 0:
            raise InputError("zero has no inverse")
        denominator = (
            self.rational * self.rational - self.coefficient * self.coefficient * self.radicand
        )
        return Radical.build(
            -self.coefficient / denominator, self.radicand, self.rational / denominator
        )

    def __neg__(self) -> Radical:
        return Radical(-self.coefficient, self.radicand, -self.rational)

    def __abs__(self) -> Radical:
        return -self if self.sign < 0 else self

    def __add__(self, other: Fraction | Radical) -> Weight:
        return weight_sum((self, other))

    def __radd__(self, other: Fraction | Radical) -> Weight:
        return weight_sum((other, self))

    def __sub__(self, other: Fraction | Radical) -> Weight:
        return weight_sum((self, -Radical.of(other)))

    # -- comparison -------------------------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Radical):
            return (
                self.coefficient == other.coefficient
                and self.radicand == other.radicand
                and self.rational == other.rational
            )
        if isinstance(other, bool):
            return NotImplemented
        if isinstance(other, (Fraction, int)):
            return self.coefficient == 0 and self.rational == other
        return NotImplemented

    def __hash__(self) -> int:
        if self.coefficient == 0:
            return hash(self.rational)
        return hash((self.coefficient, self.radicand, self.rational))

    def __lt__(self, other: object) -> bool:
        return weight_compare(self, _as_weight(other)) < 0

    def __le__(self, other: object) -> bool:
        return weight_compare(self, _as_weight(other)) <= 0

    def __gt__(self, other: object) -> bool:
        return weight_compare(self, _as_weight(other)) > 0

    def __ge__(self, other: object) -> bool:
        return weight_compare(self, _as_weight(other)) >= 0

    def __repr__(self) -> str:
        if self.coefficient == 0:
            return f"Radical({_fraction_text(self.rational)})"
        root = f"{_fraction_text(self.coefficient)}.sqrt({_fraction_text(self.radicand)})"
        if self.rational == 0:
            return f"Radical({root})"
        return f"Radical({_fraction_text(self.rational)} + {root})"


#: An exact weight: a rational, or a rational plus a rational times one square root.
Weight: TypeAlias = Fraction | Radical


def _as_weight(value: object) -> Fraction | Radical:
    """Coerce a comparison operand.

    Raises:
        TypeError: the operand is neither a Fraction, an int nor a Radical.
    """
    if isinstance(value, Radical):
        return value
    if isinstance(value, bool):
        raise TypeError("a bool is not a weight")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    raise TypeError(f"{value!r} is not a weight (Fraction, int or Radical)")


def weight_compare(left: Fraction | Radical, right: Fraction | Radical) -> int:
    """Exact comparison: -1, 0 or 1 (never a decimal approximation).

    ``a + b.sqrt(x)`` against ``c + d.sqrt(x)`` reduces to the sign of ``p + q.sqrt(x)`` with
    ``p = a - c``, ``q = b - d``: a zero ``q`` compares ``p``, a zero ``p`` compares ``q``, agreeing
    signs give that sign, and a mixed-sign pair is decided by squaring.
    """
    left, right = _as_weight(left), _as_weight(right)
    left_radical, right_radical = Radical.of(left), Radical.of(right)
    if left_radical.radicand != right_radical.radicand:
        if left_radical.coefficient == 0:
            return -_sign_of_surd(
                right_radical.rational - left_radical.rational,
                right_radical.coefficient,
                right_radical.radicand,
            )
        if right_radical.coefficient == 0:
            return _sign_of_surd(
                left_radical.rational - right_radical.rational,
                left_radical.coefficient,
                left_radical.radicand,
            )
        raise InputError(f"cannot compare {left!r} with {right!r}: different irrational radicands")
    p = left_radical.rational - right_radical.rational
    q = left_radical.coefficient - right_radical.coefficient
    return _sign_of_surd(p, q, left_radical.radicand)


def _sign_of_surd(rational: Fraction, coefficient: Fraction, radicand: Fraction) -> int:
    """The exact sign of ``rational + coefficient.sqrt(radicand)``."""
    if coefficient == 0:
        return (rational > 0) - (rational < 0)
    if rational == 0:
        return (coefficient > 0) - (coefficient < 0)
    if rational > 0 and coefficient > 0:
        return 1
    if rational < 0 and coefficient < 0:
        return -1
    # mixed signs: rational + coefficient.sqrt(x) > 0 iff rational^2 > coefficient^2.x
    left_square = rational * rational
    right_square = coefficient * coefficient * radicand
    if rational > 0:
        return 1 if left_square > right_square else -1
    return 1 if left_square < right_square else -1


def balanced_sum(values: Iterable[Fraction]) -> Fraction:
    """The exact sum of fractions, accumulated **pairwise** (still a pure left-fold value).

    Exact addition is associative and commutative, so a balanced tree returns the identical reduced
    fraction a left fold returns: this is an implementation change, never a new reading. It is much
    cheaper on the real archive's quadratic form, which sums thousands of large-denominator terms
    (the 2020-05 slice at n = 50: ~2,500 terms whose common denominator reaches millions of bits):
    a left fold adds every term against an ever-growing lcm (n reductions of a multi-million-bit
    integer), while the tree doubles the operand size ~log2(n) times.
    """
    layer = list(values)
    if not layer:
        return Fraction(0)
    while len(layer) > 1:
        merged: list[Fraction] = []
        iterator = iter(layer)
        for left in iterator:
            right = next(iterator, None)
            merged.append(left if right is None else left + right)
        layer = merged
    return layer[0]


def weight_sum(values: Iterable[Fraction | Radical]) -> Fraction | Radical:
    """The exact sum of weights.

    Rational terms stay exact; surds with the same radicand add. Two nonzero terms with different
    irrational radicands have no single-surd form, so the sum refuses rather than rounding (the risk
    pipeline never needs one: a book's terms share the scalar's radicand). The two exact parts are
    accumulated with :func:`balanced_sum` (value-identical; the reason is stated there).

    Raises:
        InputError: two nonzero terms with different irrational radicands.
    """
    rationals: list[Fraction] = []
    coefficients: list[Fraction] = []
    radicand: Fraction | None = None
    for value in values:
        surd = Radical.of(value)
        if (
            surd.radicand == 1
        ):  # a folded root (or a plain rational): everything is the rational term
            rationals.append(surd.rational + surd.coefficient)
            continue
        if surd.coefficient != 0:
            if radicand is None:
                radicand = surd.radicand
            elif radicand != surd.radicand:
                raise InputError(
                    f"surds with different radicands ({_fraction_text(radicand)}, "
                    f"{_fraction_text(surd.radicand)}) have no single-surd sum; the risk layer "
                    "never rounds them"
                )
            coefficients.append(surd.coefficient)
        rationals.append(surd.rational)
    rational = balanced_sum(rationals)
    coefficient = balanced_sum(coefficients)
    if radicand is None or coefficient == 0:
        return rational
    return Radical(coefficient, radicand, rational)


def weight_normalise(value: Fraction | Radical) -> Fraction | Radical:
    """The canonical weight: a surd without a root term becomes a plain fraction."""
    rational = Radical.of(value).rational_value
    return value if rational is None else rational


def weight_scale(value: Fraction | Radical, factor: Fraction | Radical) -> Fraction | Radical:
    """``value x factor`` in canonical form (a scale factor may itself be irrational)."""
    if isinstance(value, Fraction) and isinstance(factor, Fraction):
        return value * factor
    return weight_normalise(Radical.of(value) * Radical.of(factor))


def weight_ratio(
    numerator: Fraction | Radical, denominator: Fraction | Radical
) -> Fraction | Radical:
    """``numerator / denominator`` in canonical form (a scale factor that may be irrational).

    Raises:
        InputError: a zero denominator.
    """
    if isinstance(numerator, Fraction) and isinstance(denominator, Fraction):
        if denominator == 0:
            raise InputError("division by zero")
        return numerator / denominator
    if Radical.of(denominator).sign == 0:
        raise InputError("division by zero")
    return weight_normalise(Radical.of(numerator) * Radical.of(denominator).inverse())


def weight_abs_sum(values: Iterable[Fraction | Radical]) -> Fraction | Radical:
    """``sum |value|`` (a book's gross exposure)."""
    return weight_sum(weight_abs(value) for value in values)


def weight_abs(value: Fraction | Radical) -> Fraction | Radical:
    """``|value|``."""
    if isinstance(value, Fraction):
        return abs(value)
    return abs(value)


def weight_sign(value: Fraction | Radical) -> int:
    """-1, 0 or 1."""
    if isinstance(value, Fraction):
        return (value > 0) - (value < 0)
    return value.sign


def weight_is_above(value: Fraction | Radical, limit: Fraction) -> bool:
    """``|value| > limit`` decided exactly (the cap-binding test; never a float)."""
    return weight_compare(weight_abs(value), limit) > 0


def weight_text(value: Fraction | Radical) -> str:
    """The decimal display of a weight (exact when terminating, else 15 significant digits)."""
    if isinstance(value, Fraction):
        return decimal_text(value)[0]
    if value.is_rational:
        return decimal_text(value.rational)[0]
    return value.decimal


def _fraction_text(value: Fraction) -> str:
    """``"p/q"`` (``"p"`` when the denominator is 1), the fixture's convention."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


#: Deterministic Miller-Rabin bases (Sorenson-Webster: exact for every n < 3.3e24; the same fixed
#: bases keep the test deterministic above that range, and a false prime would only cost time -
#: the factorisation stays exact because a wrongly-"prime" composite is carried as one factor).
_MILLER_RABIN_BASES: Final[tuple[int, ...]] = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)


def _is_prime(value: int) -> bool:
    """Whether ``abs(value)`` is prime (Miller-Rabin on the fixed bases)."""
    n = abs(value)
    if n < 2:
        return False
    for prime in _MILLER_RABIN_BASES:
        if n % prime == 0:
            return n == prime
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for base in _MILLER_RABIN_BASES:
        x = pow(base, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


#: The factorization's work budget (Brent iterations): a real decimal-priced variance can have
#: hundreds of digits whose factors cannot be found in any runtime budget, and a bounded,
#: named refusal beats a silent 20-minute spin (the first real span probe hit exactly that).
_FACTOR_STEP_BUDGET: Final[int] = 200_000

#: One mutable cell (a list) instead of a module global, so no ``global`` statement is needed.
_FACTOR_STEPS: list[int] = [0]


def _spend_factor_steps(steps: int, value: int) -> None:
    """Charge factorization work against the budget and refuse loudly when it is exhausted."""
    _FACTOR_STEPS[0] += steps
    if _FACTOR_STEPS[0] > _FACTOR_STEP_BUDGET:
        raise InputError(
            f"a {len(str(value))}-digit value cannot be decomposed into square-free parts "
            f"within the {_FACTOR_STEP_BUDGET}-step factoring budget; the exact surd form of "
            "this variance is not computable in the run's budget (the design's exact-radical "
            "requirement needs a decision for real decimal prices)"
        )


def _pollard_brent(n: int) -> int:
    """A non-trivial factor of the composite ``n`` (Brent's variant, a fixed parameter sequence).

    The trial division this replaced (``divisor * divisor <= value``) is quadratic in the square
    root of the value and hangs on the large-denominator variances real decimal prices produce
    (the D122 queue item). The sequence is fixed, so the factorisation is deterministic.
    """
    if n % 2 == 0:
        return 2
    for c in (1, 2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67):
        y, r, q, g, ys = 2, 1, 1, 1, 2
        m = 128
        x = y
        while g == 1:
            x = y
            for _ in range(r):
                y = (y * y + c) % n
            k = 0
            while k < r and g == 1:
                ys = y
                for _ in range(min(m, r - k)):
                    y = (y * y + c) % n
                    q = q * abs(x - y) % n
                _spend_factor_steps(min(m, r - k), n)
                g = gcd(q, n)
                k += m
            r *= 2
        if g == n:
            g = 1
            while g == 1:
                ys = (ys * ys + c) % n
                g = gcd(abs(x - ys), n)
        if 1 < g < n:
            return g
    raise InputError(  # pragma: no cover - the fixed sequence splits every input this ledger meets
        f"{n}: no factor found by the fixed Pollard-Brent sequence"
    )


#: The small primes divided out before Pollard-Brent (every fixture-sized value is fully factored
#: by this stage, so the fixtures' canonical forms are produced by exactly the same arithmetic).
_SMALL_PRIMES: Final[tuple[int, ...]] = tuple(value for value in range(2, 1000) if _is_prime(value))


def _factor(value: int) -> dict[int, int]:
    """``{prime: exponent}`` of ``abs(value)`` (small primes, then exact Pollard-Brent)."""
    factors: dict[int, int] = {}
    remaining = abs(value)
    _FACTOR_STEPS[0] = 0  # the budget is per value: one pathological number never poisons the run
    _spend_factor_steps(1, remaining)
    for prime in _SMALL_PRIMES:
        if remaining % prime:
            continue
        exponent = 0
        while remaining % prime == 0:
            remaining //= prime
            exponent += 1
        factors[prime] = exponent
    stack = [remaining] if remaining > 1 else []
    while stack:
        candidate = stack.pop()
        if candidate == 1:
            continue
        if _is_prime(candidate):
            factors[candidate] = factors.get(candidate, 0) + 1
            continue
        root = isqrt(candidate)
        if root * root == candidate:  # a perfect square: split without Pollard-Brent
            stack.extend((root, root))
            continue
        divisor = _pollard_brent(candidate)
        stack.extend((divisor, candidate // divisor))
    return factors


def _squarefree(value: int) -> bool:
    """True iff every prime of ``value`` appears at most once (``0`` and ``1`` are squarefree)."""
    if abs(value) < 2:
        return True
    return all(exponent == 1 for exponent in _factor(value).values())


def _square_parts(product: int) -> tuple[int, int]:
    """``(root, remainder)`` with ``product = root^2 . remainder`` and ``remainder`` squarefree."""
    if product == 0:
        return 1, 0
    root, remainder = 1, 1
    for prime, exponent in sorted(_factor(product).items()):
        root *= prime ** (exponent // 2)
        if exponent % 2:
            remainder *= prime
    return root, remainder
