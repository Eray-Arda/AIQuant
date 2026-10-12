"""The published text of an exact value: the class-7 full-span serialization rule (PB5).

The PB5 report publishes exact ``Fraction`` values as plain strings — one string per day, one per
instrument — and the real full-span run compounds price **ratios** (the xsmom growth factor, the
venue benchmark's returns) day after day, so the exact form of a late-span value is a fraction
whose terms run to hundreds of thousands of digits (the class-7 family: the run died serializing a
2,376th-day equity at CPython's 200,000-digit ``int <-> str`` bound). CPython's ``int -> str`` is
also quadratic, so even the values that *fit* under the run's raised guard made the report phase of
a 634-day probe run for hours without finishing.

This module is the single place the PB5 paths decide how such a value is rendered. It routes
through the shared exact-number vocabulary of :mod:`aiquant.runs.numbers` (the runner/equity
reports' existing conventions, D104 follow-up) — never through ``str(Fraction)`` on a value that may
be huge. A value whose exact text is at most :data:`MAX_FRACTION_CHARS` characters is published as
that text, byte-for-byte what ``str(Fraction)`` renders (``"n/d"``, an integer as ``"n"``), so
every value the fixtures and the earlier runs rendered keeps its exact bytes. Above the limit there
are two published forms, chosen per site:

* the **digest** form, ``{"fraction_sha256": <hex>}`` (:func:`exact_text`) — the default for the
  internal and high-volume sites (the per-instrument record maps, the detail rows, the equity path
  of the published sources). The digest is :func:`~aiquant.runs.numbers.fraction_sha256`: the
  SHA-256 of the fraction text when that text is producible, else of the documented byte encoding
  of :func:`~aiquant.runs.numbers.fraction_bytes_sha256` — the definition
  :func:`~aiquant.runs.numbers.exact_number_json` publishes;
* the **encoded readable** form (:func:`exact_number`), the controller's ruling (2026-10-12, option
  (b)) for the fields a consumed series needs as *numbers*: the packet's per-day
  ``daily_net_account_returns``, ``no_cost_daily_net_returns``, ``funding`` and ``trading_costs``
  series, every ``cost_scenarios`` scenario, and the daily record's ``equity_start_usd`` /
  ``equity_end_usd``. It is exactly :func:`~aiquant.runs.numbers.exact_number_json`'s
  above-threshold branch — the shape C0b's committed MERNE reader (``aiquant.search.merne``,
  C0b-18) accepts, re-verifies and refuses otherwise:
  ``{"decimal": <fixed-point reading>, "decimal_is_exact": <bool>, "fraction_chars": <exact text
  length>, "fraction_sha256": <the exact value's documented digest>}``. The decimal is the
  15-significant-digit reading (or, for a terminating expansion, the exact value itself) and the
  digest keeps the entry **injective**, so two runs still byte-compare and two different exact
  values can never share an entry.

Both forms are pure functions of the value, so two runs of the same inputs render identical bytes.
The route is decided from the integers' bit lengths and never converts a huge integer to text; the
digest is linear in the value's bytes, the encoded decimal is rendered by integer arithmetic
(:func:`_significant_decimal`) and the character count is powers-of-ten arithmetic, so nothing here
pays the quadratic ``int -> Decimal`` or ``int -> str`` rounding (the xsmom record alone carries
hundreds of thousands of above-the-limit values per book). The report stays small: ~90 bytes per
digest or ~250 bytes per encoded value, where the text it replaces can be hundreds of kilobytes.

**A reader that parses a published series as numbers must know these forms.** The full-span
report's per-day series above are encoded (or exact text), so a reader of the frozen report — C0b's
MERNE reader (PD46), PB6's checks — must accept the encoded object (its ``decimal`` is a number;
its digest identifies the exact value) and any series outside that enumeration must be treated as
*not* a number above the limit. The measured boundary on the real archive is early (a completed
200-day probe already has 72 of 200 xsmom net-return entries above the limit; the last is 4,777
characters), so this is the normal late-span case, not a corner. Do not "fix" a consumer by
lowering the limit: the pair's byte comparison rests on it.

Note for the encoded sites: :func:`~aiquant.runs.numbers.decimal_text`'s terminating branch renders
through ``Decimal.scaleb``, which honours the *ambient* context precision (28 significant digits by
default), so an exact expansion longer than that comes back truncated while still flagged exact —
an item C0b's reader refuses (``NUMBER_DIGEST_MISMATCH``). :func:`_significant_decimal` therefore
renders the terminating case itself, exactly, at any length. The runners' own encoded reports are
unaffected (their terminating values are far shorter than the context precision), and their pinned
values are not touched here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import Any, Final, TypeAlias

from aiquant.crypto.ledger.errors import InputError
from aiquant.engine.canonical import format_int
from aiquant.runs.numbers import _digit_bounds, _terminating_scale, exact_fraction_chars
from aiquant.runs.numbers import exact_text as _exact_text

__all__ = [
    "MAX_FRACTION_CHARS",
    "ExactText",
    "ExactValue",
    "exact_number",
    "exact_number_list",
    "exact_text",
    "exact_text_list",
    "exact_text_map",
]

#: The established project convention (the same 200 characters as ``recon.packet``,
#: ``runs.phase2b``, ``runs.counts_cli``, ``runs.performance_cli`` and ``search.eval.packet``): a
#: fraction text longer than this is published as its digest instead. The pb5 fixture's longest
#: published fraction is 188 characters, so every fixture-scale value renders exactly as before.
MAX_FRACTION_CHARS: Final = 200

#: Significant digits of the encoded form's decimal reading (``runs/numbers.decimal_text``).
_SIGNIFICANT_DIGITS: Final = 15

#: The published text of one exact value: the fraction text, or its digest form above the limit.
ExactText: TypeAlias = str | dict[str, Any]
#: The encoded readable form of one exact value (:func:`exact_number`).
ExactValue: TypeAlias = str | dict[str, Any]


def exact_text(value: Fraction) -> ExactText:
    """The published text of one exact value (:data:`MAX_FRACTION_CHARS`, never ``str`` on huge)."""
    return _exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)


def exact_text_list(values: Iterable[Fraction]) -> list[ExactText]:
    """Every value of a per-day exact series, each rendered by :func:`exact_text`."""
    return [exact_text(value) for value in values]


def exact_text_map(values: Mapping[str, Fraction]) -> dict[str, ExactText]:
    """A per-instrument exact map, keys sorted (the report's deterministic order).

    The callers all rendered these maps ``sorted`` before this module existed; sorting here keeps
    every map's key order, and so every rendered byte, exactly as it was.
    """
    return {name: exact_text(values[name]) for name in sorted(values)}


def exact_number(value: Fraction) -> ExactValue:
    """The published value of a consumed series: exact text, or the encoded readable form.

    Above :data:`MAX_FRACTION_CHARS` the value is published as the documented encoded form of
    :func:`~aiquant.runs.numbers.exact_number_json`: ``{"decimal", "decimal_is_exact",
    "fraction_chars", "fraction_sha256"}``. This is the exact contract C0b's MERNE reader
    (``aiquant.search.merne``, C0b-18) accepts and re-verifies: the keys are exactly that
    vocabulary (an unknown key is refused), the digest is
    :func:`~aiquant.runs.numbers.fraction_sha256` of the exact value (for a
    ``decimal_is_exact: true`` item the reader re-derives it from the published decimal, which
    *is* the value then), and the same value renders the same shape in every series that carries
    it (``daily_net_account_returns`` and ``cost_scenarios.<scenario>`` are compared element-wise
    by the reader's 1x guard). The count is the exact character count of the text the digest
    stands in for — powers-of-ten arithmetic, never a conversion of the huge integer to text.
    """
    rendered = _exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
    if isinstance(rendered, str):
        return rendered
    decimal, is_exact = _significant_decimal(value)
    return {
        "decimal": decimal,
        "decimal_is_exact": is_exact,
        "fraction_chars": exact_fraction_chars(value),
        "fraction_sha256": rendered["fraction_sha256"],
    }


def exact_number_list(values: Iterable[Fraction]) -> list[ExactValue]:
    """Every value of a consumed per-day series, each rendered by :func:`exact_number`."""
    return [exact_number(value) for value in values]


def _significant_decimal(value: Fraction) -> tuple[str, bool]:
    """``(text, exact)`` — :func:`~aiquant.runs.numbers.decimal_text`'s meaning, for any size.

    The encoded form's decimal must carry that function's documented semantics: rounded half-even
    at 15 significant digits and fixed-point ("f") text, and **exact** (with all its digits,
    however many) when the expansion terminates — C0b's reader re-derives the digest from the
    decimal of an exact item and refuses a disagreement, so "the decimal IS the exact value" has
    to hold literally:

    * a terminating expansion is rendered exactly by integer arithmetic (the denominator divides
      ``10**scale``, so the digits are the value's own; ``format_int`` builds them at any size,
      outside CPython's int-to-str guard). :func:`~aiquant.runs.numbers.decimal_text` itself is
      *not* called: its ``Decimal.scaleb`` respects the ambient context precision, so an exact
      expansion longer than 28 significant digits would come back truncated while still flagged
      exact (see the note in this module's docstring);
    * every other value (the real run's compounded terms have arbitrary primes in the denominator)
      is rendered by the same integer arithmetic, with the rounding decision made on the *exact*
      discarded part — ``discarded * denominator + remainder``, doubled, against one unit in the
      kept place — so the 15 kept digits are rounded once and correctly, with no double rounding
      and no approximation (a tie rounds to even, as the decimal context does). The scale comes
      from the **bit-length bounds** of the two integers plus a self-scaling guard, so the quotient
      carries at least 15 digits; the guard's size is free (one division serves any precision).

    The equivalence of the rounded branch with
    :func:`~aiquant.runs.numbers.decimal_text` (terminating and non-terminating, both signs,
    magnitudes from ``1e-25`` to ``1e+25``, exact ties) is pinned by the tests; the measured cost
    is ~20x lower at 200,000 digits (0.001 s against 2.0 s), which keeps the encoded fields
    affordable where a plain ``decimal_text`` per value would add hours to the report phase.
    """
    if value == 0:
        return "0", True
    sign = "-" if value < 0 else ""
    numerator = abs(value.numerator)
    denominator = value.denominator
    scale = _terminating_scale(denominator)
    if scale is not None:
        scaled = numerator * (10**scale // denominator)  # exact: denominator divides 10**scale
        digits = format_int(scaled)
        if scale == 0:
            return sign + digits, True
        if len(digits) <= scale:
            digits = "0" * (scale - len(digits) + 1) + digits
        return f"{sign}{digits[:-scale]}.{digits[-scale:]}", True
    numerator_low, numerator_high = _digit_bounds(numerator)
    denominator_low, denominator_high = _digit_bounds(denominator)
    # the bounds straddle the true digit counts by at most ~1e-5 of their size each; the guard
    # below leaves room for both plus eight digits, so the quotient carries >= 23 digits for any
    # magnitude the bounds can describe
    guard = (numerator_high - numerator_low) + (denominator_high - denominator_low) + 8
    shift = _SIGNIFICANT_DIGITS + denominator_low - numerator_high + guard
    if shift >= 0:
        scaled_numerator, scaled_denominator = numerator * 10**shift, denominator
    else:
        scaled_numerator, scaled_denominator = numerator, denominator * 10 ** (-shift)
    quotient, remainder = divmod(scaled_numerator, scaled_denominator)
    dropped = len(str(quotient)) - _SIGNIFICANT_DIGITS
    if dropped < 0:  # pragma: no cover - the guard makes this unreachable
        raise InputError(
            "the significant-digit scale did not reach the requested precision "
            f"({_SIGNIFICANT_DIGITS} digits): the bit-length bounds are inconsistent"
        )
    unit = 10**dropped
    keep, discarded = divmod(quotient, unit)
    discarded_part = 2 * (discarded * scaled_denominator + remainder)
    half = unit * scaled_denominator
    if discarded_part > half or (discarded_part == half and keep % 2):
        keep += 1
    digits = str(keep)
    point = len(digits) + dropped - shift
    if point <= 0:
        text = "0." + "0" * (-point) + digits
    elif point >= len(digits):
        text = digits + "0" * (point - len(digits))
    else:
        text = digits[:point] + "." + digits[point:]
    return sign + text, False
