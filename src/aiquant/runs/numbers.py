"""Exact numbers for the reports: ``Fraction`` to JSON, square roots, and the U-R7 summaries.

Conventions (``tests/fixtures/hand/runner/SCHEMA.md`` section 1, D78 U-R7):

* a computed non-count number is ``{fraction, decimal, decimal_is_exact}``: ``fraction`` is the
  exact reduced fraction (``"33/130"``, an integer as ``"8"``); ``decimal`` is exact when the
  fraction terminates, otherwise rounded to 15 significant digits;
* a square root of a non-square rational (the low-volatility ``vol``) is
  ``{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}`` plus
  ``sign: "negative"`` for the signal ``-vol``; a perfect square is given in the rational form;
* the median of an even count is the mean of the two middle ordered values (exact for rationals;
  for the low-volatility signal the two exact squares are published and the mean of the two square
  roots is a 25-significant-digit decimal).

Everything here is pure and deterministic (no clock, no randomness, no floats).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from math import isqrt
from typing import Any, Final

__all__ = [
    "DECIMAL_SIGNIFICANT_DIGITS",
    "SQRT_SIGNIFICANT_DIGITS",
    "ExactSummary",
    "decimal_text",
    "exact_number_json",
    "fraction_text",
    "sha256_text",
    "sqrt_decimal_text",
    "sqrt_json",
    "sqrt_mean_decimal_text",
    "summarize_exact",
]

#: Significant digits of the display decimal of an inexact rational (SCHEMA.md section 1).
DECIMAL_SIGNIFICANT_DIGITS: Final = 15
#: Significant digits of the decimal of an irrational square root (SCHEMA.md section 1).
SQRT_SIGNIFICANT_DIGITS: Final = 25
#: Working precision of the square-root arithmetic (well above the 25 reported digits).
_SQRT_WORKING_PRECISION: Final = 80


def fraction_text(value: Fraction) -> str:
    """``"n/d"`` of a reduced fraction, ``"n"`` for an integer."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def sha256_text(text: str) -> str:
    """SHA-256 (hex) of the UTF-8 bytes of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _terminating_scale(denominator: int) -> int | None:
    """``k`` with ``denominator`` dividing ``10**k``, or ``None`` if the expansion does not end."""
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return None
    return max(twos, fives)


def decimal_text(value: Fraction) -> tuple[str, bool]:
    """``(display decimal, is_exact)``: exact if it terminates, else 15 significant digits."""
    scale = _terminating_scale(value.denominator)
    if scale is not None:
        scaled = value.numerator * (10**scale // value.denominator)
        text = format(Decimal(scaled).scaleb(-scale), "f")
        return text, True
    with localcontext() as ctx:
        ctx.prec = DECIMAL_SIGNIFICANT_DIGITS
        quotient = Decimal(value.numerator) / Decimal(value.denominator)
    return format(quotient, "f"), False


def exact_number_json(value: Fraction, *, max_fraction_chars: int | None = None) -> dict[str, Any]:
    """``{fraction, decimal, decimal_is_exact}`` of an exact number.

    With ``max_fraction_chars`` set, a fraction whose text is longer is replaced by its length and
    SHA-256 (``fraction_chars``, ``fraction_sha256``): the real-data low-volatility variances have
    thousands of digits (design 4.3). The decimal stays.
    """
    decimal, exact = decimal_text(value)
    text = fraction_text(value)
    out: dict[str, Any] = {"decimal": decimal, "decimal_is_exact": exact}
    if max_fraction_chars is not None and len(text) > max_fraction_chars:
        out["fraction_chars"] = len(text)
        out["fraction_sha256"] = sha256_text(text)
    else:
        out["fraction"] = text
    return out


def _sqrt_decimal(square: Fraction) -> Decimal:
    """Square root of a non-negative rational at the working precision."""
    with localcontext() as ctx:
        ctx.prec = _SQRT_WORKING_PRECISION
        return (Decimal(square.numerator) / Decimal(square.denominator)).sqrt()


def _quantize_significant(value: Decimal, digits: int) -> Decimal:
    if value == 0:
        return value
    with localcontext() as ctx:
        ctx.prec = _SQRT_WORKING_PRECISION
        return value.quantize(Decimal(1).scaleb(value.adjusted() - (digits - 1)))


def sqrt_decimal_text(square: Fraction) -> str:
    """``sqrt(square)`` as a plain decimal string with 25 significant digits (zero is ``"0"``).

    Raises:
        ValueError: for a negative square.
    """
    if square < 0:
        raise ValueError("a square root needs a non-negative square")
    if square == 0:
        return "0"
    return format(_quantize_significant(_sqrt_decimal(square), SQRT_SIGNIFICANT_DIGITS), "f")


def _perfect_square_root(square: Fraction) -> Fraction | None:
    num_root, den_root = isqrt(square.numerator), isqrt(square.denominator)
    if num_root * num_root == square.numerator and den_root * den_root == square.denominator:
        return Fraction(num_root, den_root)
    return None


def sqrt_json(square: Fraction, *, negative: bool = False) -> dict[str, Any]:
    """JSON of ``+-sqrt(square)``: rational for a perfect square, else exact square + digits.

    ``negative=True`` is the low-volatility signal ``-vol`` (``sign: "negative"``).
    """
    root = _perfect_square_root(square)
    if root is not None:
        return exact_number_json(-root if negative else root)
    text = sqrt_decimal_text(square)
    out: dict[str, Any] = {
        "exact_square": fraction_text(square),
        "decimal": f"-{text}" if negative else text,
        "decimal_is_exact": False,
        "decimal_significant_digits": SQRT_SIGNIFICANT_DIGITS,
    }
    if negative:
        out["sign"] = "negative"
    return out


def sqrt_mean_decimal_text(first_square: Fraction, second_square: Fraction) -> str:
    """Mean of ``sqrt(first)`` and ``sqrt(second)`` as a 25-significant-digit decimal string."""
    mean = (_sqrt_decimal(first_square) + _sqrt_decimal(second_square)) / 2
    if mean == 0:
        return "0"
    return format(_quantize_significant(mean, SQRT_SIGNIFICANT_DIGITS), "f")


@dataclass(frozen=True)
class ExactSummary:
    """Count, minimum, maximum and median of exact values (D78 U-R7).

    ``median_rule`` is ``"odd"`` (the middle value) or ``"even"`` (the mean of the two middle
    ordered values, which are listed in ``middle_values``); an empty sample has count 0 and no
    statistics (undefined is never 0).
    """

    count: int
    minimum: Fraction | None
    maximum: Fraction | None
    median: Fraction | None
    median_rule: str | None
    middle_values: tuple[Fraction, ...]


def summarize_exact(values: Sequence[Fraction]) -> ExactSummary:
    """The U-R7 summary of ``values`` (any order; the input is not modified)."""
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return ExactSummary(0, None, None, None, None, ())
    if count % 2 == 1:
        return ExactSummary(count, ordered[0], ordered[-1], ordered[count // 2], "odd", ())
    low, high = ordered[count // 2 - 1], ordered[count // 2]
    return ExactSummary(count, ordered[0], ordered[-1], (low + high) / 2, "even", (low, high))
