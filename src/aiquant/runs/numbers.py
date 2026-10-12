"""Exact numbers for the reports: ``Fraction`` to JSON, square roots, and the U-R7 summaries.

Conventions (``tests/fixtures/hand/runner/SCHEMA.md`` section 1, D78 U-R7):

* a computed non-count number is ``{fraction, decimal, decimal_is_exact}``: ``fraction`` is the
  exact reduced fraction (``"33/130"``, an integer as ``"8"``); ``decimal`` is exact when the
  fraction terminates, otherwise rounded to 15 significant digits. A fraction whose text is longer
  than the caller's limit is published as ``fraction_chars`` + ``fraction_sha256`` instead: the
  decision is made from the integers' bit lengths, never by converting a huge integer to text
  (D104 follow-up), and a fraction whose text cannot be produced at all — the cumulative series of
  the real run reaches thousands of digits — is digested from its bytes;
* a **scalar** field whose text is not wanted in full (a plain ``"n/d"`` string in a report that
  carries one value per day, not an encoded number) is published through :func:`exact_text`: the
  exact text while it is at most the caller's limit, else the digest of the value. The full-span
  PB5 report carries millions of above-the-limit values (a compounded equity's exact terms), so
  the digest form deliberately does **not** carry ``fraction_chars``: counting decimal digits
  exactly costs powers of ten (~0.15 s at 300,000 digits, superlinear) while the digest is linear
  in the value's bytes;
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
import sys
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
    "exact_fraction_chars",
    "exact_number_json",
    "exact_text",
    "fraction_bytes_sha256",
    "fraction_sha256",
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
#: CPython's default int-to-str digit guard (Python 3.11+): a decimal text with more digits than
#: this cannot be produced at all. The interpreter's own limit is used when it is lower (it is
#: never changed here: no ``sys.set_int_max_str_digits`` call exists in this package).
_DEFAULT_INT_STR_DIGIT_GUARD: Final = 4300
#: Domain separator of the byte digest of a fraction whose decimal text cannot be produced.
_FRACTION_DIGEST_DOMAIN: Final = b"exact-fraction-v1\x00"


def fraction_text(value: Fraction) -> str:
    """``"n/d"`` of a reduced fraction, ``"n"`` for an integer.

    Raises:
        ValueError: an integer part longer than CPython's int-to-str digit guard (Python 3.11+).
            Use :func:`exact_number_json` to publish such a value: it decides from the bit lengths
            and publishes the digest form instead of this text.
    """
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def sha256_text(text: str) -> str:
    """SHA-256 (hex) of the UTF-8 bytes of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digit_bounds(value: int) -> tuple[int, int]:
    """A lower and an upper bound on the decimal digit count of ``abs(value)`` (no ``str``).

    ``digits(n) = floor(log10(abs(n))) + 1`` and ``2**(b-1) <= abs(n) < 2**b`` for
    ``b = abs(n).bit_length()``; ``log10(2)`` lies strictly between the fixed-point rationals
    0.30102 and 0.30103 used here, so both bounds hold for every integer and no conversion of a
    huge integer to text ever runs. The integer 0 has one decimal digit.
    """
    bits = abs(value).bit_length()
    if bits == 0:
        return 1, 1
    return (bits - 1) * 30102 // 100000 + 1, bits * 30103 // 100000 + 1


def _decimal_digits(value: int) -> int:
    """The exact decimal digit count of ``abs(value)``, by comparisons with powers of ten.

    No ``str`` conversion of ``value`` happens, so the count is available for integers above
    CPython's int-to-str digit guard.
    """
    magnitude = abs(value)
    low, high = _digit_bounds(magnitude)
    while low < high:
        middle = (low + high + 1) // 2
        if magnitude >= 10 ** (middle - 1):
            low = middle
        else:
            high = middle - 1
    return low


def exact_fraction_chars(value: Fraction) -> int:
    """The character count of :func:`fraction_text`, without converting a huge integer to text."""
    chars = _decimal_digits(value.numerator)
    if value.numerator < 0:
        chars += 1
    if value.denominator == 1:
        return chars
    return chars + 1 + _decimal_digits(value.denominator)


def _int_bytes(value: int) -> bytes:
    """Minimal big-endian magnitude bytes of an integer (``b"\\x00"`` for 0)."""
    magnitude = abs(value)
    width = (magnitude.bit_length() + 7) // 8
    return magnitude.to_bytes(width or 1, "big")


def fraction_bytes_sha256(value: Fraction) -> str:
    """SHA-256 of the documented byte encoding of a fraction (no integer text conversion).

    Encoding, fixed-width and length-prefixed so that it is unambiguous and stable::

        payload = b"exact-fraction-v1\\x00"
                + (b"\\x01" if value.numerator < 0 else b"\\x00")          # numerator sign
                + len(numerator bytes).to_bytes(8, "big") + numerator bytes
                + len(denominator bytes).to_bytes(8, "big") + denominator bytes

    where the magnitude bytes are the minimal big-endian representation of ``abs(value.numerator)``
    and of ``value.denominator`` (a ``Fraction`` always has a positive denominator). This is the
    digest of the fractions whose decimal text cannot be produced at all (the phase-2a cumulative
    series), documented as a NEW definition: those values had none before, because the previous
    implementation raised ``ValueError`` on them.
    """
    numerator = _int_bytes(value.numerator)
    denominator = _int_bytes(value.denominator)
    payload = (
        _FRACTION_DIGEST_DOMAIN
        + (b"\x01" if value.numerator < 0 else b"\x00")
        + len(numerator).to_bytes(8, "big")
        + numerator
        + len(denominator).to_bytes(8, "big")
        + denominator
    )
    return hashlib.sha256(payload).hexdigest()


def _text_within(value: Fraction, max_chars: int) -> bool:
    """Whether ``fraction_text(value)`` is at most ``max_chars`` characters (no huge ``str``)."""
    numerator_low, numerator_high = _digit_bounds(value.numerator)
    sign = 1 if value.numerator < 0 else 0
    if value.denominator == 1:
        low, high = numerator_low + sign, numerator_high + sign
    else:
        denominator_low, denominator_high = _digit_bounds(value.denominator)
        low = numerator_low + sign + 1 + denominator_low
        high = numerator_high + sign + 1 + denominator_high
    if high <= max_chars:
        return True
    if low > max_chars:
        return False
    return exact_fraction_chars(value) <= max_chars  # the bounds are ambiguous: count exactly


def fraction_sha256(value: Fraction) -> str:
    """The digest of a fraction, never converting a huge integer to text.

    The text digest ``sha256_text(fraction_text(value))`` when that text is producible, else the
    documented byte digest of :func:`fraction_bytes_sha256` (the case that used to raise
    ``ValueError: Exceeds the limit``). These are exactly the two definitions
    :func:`exact_number_json` publishes.
    """
    if _text_producible(value):
        return sha256_text(fraction_text(value))
    return fraction_bytes_sha256(value)


def _digits_within(value: int, limit: int) -> bool:
    """Whether ``abs(value)`` has at most ``limit`` decimal digits (no huge integer conversion).

    The bit-length bounds answer it outright whenever they do not straddle ``limit``; only the
    ambiguous band (a handful of digit counts wide) is counted exactly. Without this short-circuit
    a value far above the limit pays for the full exact count — thousands of digits of powers of
    ten — which the full-span reports cannot afford (millions of such values).
    """
    low, high = _digit_bounds(value)
    if high <= limit:
        return True
    if low > limit:
        return False
    return _decimal_digits(value) <= limit


def _text_producible(value: Fraction) -> bool:
    """Whether CPython can build the fraction text at all (both integers inside the str guard)."""
    limit = sys.get_int_max_str_digits()
    guard = limit if 0 < limit < _DEFAULT_INT_STR_DIGIT_GUARD else _DEFAULT_INT_STR_DIGIT_GUARD
    return _digits_within(value.numerator, guard) and _digits_within(value.denominator, guard)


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
    SHA-256 (``fraction_chars``, ``fraction_sha256``): the real-data low-volatility variances and
    the cumulative series have thousands of digits (design 4.3). The decimal stays.

    The route is decided WITHOUT converting a huge integer to text: the character count is bounded
    from the integers' bit lengths and, in the ambiguous band, compared with powers of ten. Two
    digest definitions exist and both are stable:

    * a fraction whose decimal text is producible (each integer inside CPython's int-to-str digit
      guard) is published as the SHA-256 of that text, exactly as before;
    * a fraction whose text cannot be produced at all (the real-run cumulative series: the case
      that used to raise ``ValueError: Exceeds the limit (4300 digits)``) is published as the
      SHA-256 of :func:`fraction_bytes_sha256`'s documented byte encoding, with ``fraction_chars``
      the exact character count of the text it would have had. That definition is new; those
      values had none before.
    """
    decimal, exact = decimal_text(value)
    out: dict[str, Any] = {"decimal": decimal, "decimal_is_exact": exact}
    if max_fraction_chars is None or _text_within(value, max_fraction_chars):
        out["fraction"] = fraction_text(value)
        return out
    out["fraction_chars"] = exact_fraction_chars(value)
    out["fraction_sha256"] = fraction_sha256(value)
    return out


def exact_text(value: Fraction, *, max_fraction_chars: int | None = None) -> str | dict[str, Any]:
    """The scalar text of an exact fraction: ``"n/d"``, or its digest above ``max_fraction_chars``.

    This is the plain-string sibling of :func:`exact_number_json`: a report field stays the
    fraction text while that text fits ``max_fraction_chars`` (the established convention, e.g.
    ``recon.packet.MAX_FRACTION_CHARS`` and ``runs.phase2b.MAX_FRACTION_CHARS``), and above it the
    value is replaced by ``{"fraction_sha256": ...}`` — the same digest definition the encoded form
    publishes (:func:`fraction_sha256`). The route is decided from the integers' bit lengths and
    the digest is computed from the documented byte encoding, so no path here converts a huge
    integer to decimal text; two renders of one value are identical, which is what lets two
    full-span runs byte-compare.

    ``fraction_chars`` is deliberately absent: on the full-span reports the above-the-limit values
    number in the millions and the exact character count costs a superlinear powers-of-ten
    comparison per value (~0.15 s at 300,000 digits), while the digest is linear in the value's
    bytes. The count stays available, and affordable, exactly where the values are few:
    :func:`exact_number_json` publishes it for the encoded reports.

    With ``max_fraction_chars`` ``None`` the exact text is always returned (the pre-existing
    rendering), so a caller that wants it keeps it.
    """
    if max_fraction_chars is None or _text_within(value, max_fraction_chars):
        return fraction_text(value)
    return {"fraction_sha256": fraction_sha256(value)}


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
