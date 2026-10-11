"""The exact-number helper on the phase-2a cumulative shape: a digest, never an int-to-str crash.

The second real-data defect of phase 2a (D104 follow-up): the exact cumulative spread over 59
months accumulates a ``Fraction`` whose integers exceed CPython's int-to-str digit guard, and
``numbers.exact_number_json`` built the full fraction text BEFORE its ``max_fraction_chars`` digest
rule could apply, so the run raised ``ValueError: Exceeds the limit (4300 digits)``. The helper now
decides the route from the integers' bit lengths (and powers of ten in the ambiguous band) and
digests a text that cannot be produced from the fraction's BYTES. These tests pin both definitions:
the historical text digest for everything that used to work, and the documented byte digest for the
values that used to crash.
"""

from __future__ import annotations

import hashlib
import sys
from fractions import Fraction
from types import SimpleNamespace

import pytest

from aiquant.runs import report
from aiquant.runs.numbers import (
    _decimal_digits,
    _digit_bounds,
    _text_within,
    exact_fraction_chars,
    exact_number_json,
    fraction_bytes_sha256,
    fraction_sha256,
    fraction_text,
    sha256_text,
)
from aiquant.runs.phase2a import _num

#: The real shape: 59 monthly economic spreads of two 20-name legs (40 exact returns per month).
MONTHS = 59
NAMES = 40


def _cumulative_spread(months: int = MONTHS, names: int = NAMES) -> Fraction:
    """A deterministic 59-term exact cumulative product of month spreads (the real accumulation)."""
    value = Fraction(0)
    for month in range(months):
        returns = [Fraction(month * names + i + 1, 10_007 + 17 * i) for i in range(names)]
        winners, losers = returns[: names // 2], returns[names // 2 :]
        spread = sum(winners, Fraction(0)) / len(winners) - sum(losers, Fraction(0)) / len(losers)
        value = (1 + value) * (1 + spread) - 1
    return value


def _documented_digest(value: Fraction) -> str:
    """The byte digest recomputed here from its documented encoding (no int-to-str conversion)."""
    numerator = abs(value.numerator)
    denominator = value.denominator
    numerator_bytes = numerator.to_bytes((numerator.bit_length() + 7) // 8 or 1, "big")
    denominator_bytes = denominator.to_bytes((denominator.bit_length() + 7) // 8 or 1, "big")
    payload = (
        b"exact-fraction-v1\x00"
        + (b"\x01" if value.numerator < 0 else b"\x00")
        + len(numerator_bytes).to_bytes(8, "big")
        + numerator_bytes
        + len(denominator_bytes).to_bytes(8, "big")
        + denominator_bytes
    )
    return hashlib.sha256(payload).hexdigest()


@pytest.fixture(scope="module")
def giant() -> Fraction:
    return _cumulative_spread()


def test_the_cumulative_shape_crosses_the_int_to_str_guard(giant: Fraction) -> None:
    """The defect's precondition: the fraction text cannot be produced at all."""
    assert _decimal_digits(giant.numerator) > 4300
    assert _decimal_digits(giant.denominator) > 4300
    with pytest.raises(ValueError, match="Exceeds the limit"):  # the old code path
        f"{giant.numerator}/{giant.denominator}"


def test_the_cumulative_spread_is_published_as_a_digest(giant: Fraction) -> None:
    """The digest form is emitted, with the documented byte encoding and the exact char count."""
    node = exact_number_json(giant, max_fraction_chars=200)
    assert set(node) == {"decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"}
    assert "fraction" not in node
    assert node["fraction_chars"] == exact_fraction_chars(giant)
    assert node["fraction_chars"] > 200
    assert node["fraction_sha256"] == fraction_bytes_sha256(giant)
    assert node["fraction_sha256"] == _documented_digest(giant)
    assert len(node["fraction_sha256"]) == 64
    assert node["decimal_is_exact"] is False
    assert len(str(node["decimal"])) <= 17  # 15 significant digits plus a sign and a point


def test_the_digest_is_stable_across_two_runs(giant: Fraction) -> None:
    first = exact_number_json(giant, max_fraction_chars=200)
    second = exact_number_json(giant, max_fraction_chars=200)
    assert first == second
    assert first["fraction_sha256"] == _documented_digest(giant)
    # the report helper of the defect site returns exactly the same node
    assert _num(giant, 200) == first
    # no global interpreter setting is touched by any of this
    assert sys.get_int_max_str_digits() in (0, 4300)


def test_short_fractions_still_emit_the_exact_text(giant: Fraction) -> None:
    assert exact_number_json(Fraction(33, 130), max_fraction_chars=200)["fraction"] == "33/130"
    assert exact_number_json(Fraction(-1), max_fraction_chars=200)["fraction"] == "-1"
    assert exact_number_json(Fraction(0))["fraction"] == "0"
    # without a limit the text is published for the giant value's neighbours that fit
    assert exact_number_json(Fraction(2) / 3)["fraction"] == "2/3"


def test_a_producible_but_too_long_fraction_keeps_the_historical_text_digest() -> None:
    """Values that worked before produce byte-identical output: the TEXT digest, not the bytes."""
    value = Fraction(10**300 + 1, 7**120)
    node = exact_number_json(value, max_fraction_chars=200)
    text = fraction_text(value)
    assert node == {
        "decimal": node["decimal"],
        "decimal_is_exact": node["decimal_is_exact"],
        "fraction_chars": len(text),
        "fraction_sha256": sha256_text(text),
    }
    assert node["fraction_chars"] > 200
    assert node["fraction_sha256"] != fraction_bytes_sha256(value)  # the two definitions differ
    # the same value below the limit keeps its exact text
    assert exact_number_json(value, max_fraction_chars=len(text))["fraction"] == text


def test_the_ambiguous_band_is_decided_by_the_exact_count() -> None:
    """Where the bit-length bounds straddle the limit, the exact character count decides."""
    value = Fraction(2**14001, 3)
    text = fraction_text(value)
    numerator_low, numerator_high = _digit_bounds(value.numerator)
    denominator_low, denominator_high = _digit_bounds(value.denominator)
    low = numerator_low + 1 + denominator_low
    high = numerator_high + 1 + denominator_high
    assert low < high  # the bounds straddle, so the decision needs the exact count
    assert low == len(text) == exact_fraction_chars(value)
    for limit in range(low - 1, high + 1):
        assert _text_within(value, limit) == (len(text) <= limit)
    # at the straddling limit the text still fits (the count is inclusive) and is published
    assert low <= len(text) == 4217
    assert exact_number_json(value, max_fraction_chars=len(text))["fraction"] == text


def test_a_fraction_just_over_the_int_str_guard_takes_the_byte_digest() -> None:
    """The exact boundary: 4300 digits still produce a text digest, 4301 cannot be produced."""
    at_guard = Fraction(10**4299 + 1, 3)
    over_guard = Fraction(10**4300 + 1, 3)
    assert len(str(at_guard.numerator)) == 4300  # the CPython default guard, read not changed
    with pytest.raises(ValueError, match="Exceeds the limit"):
        str(over_guard.numerator)
    assert fraction_sha256(at_guard) == sha256_text(fraction_text(at_guard))
    assert fraction_sha256(over_guard) == fraction_bytes_sha256(over_guard)
    assert fraction_sha256(over_guard) == _documented_digest(over_guard)
    assert fraction_sha256(over_guard) == fraction_sha256(Fraction(10**4300 + 1, 3))  # stable
    node = exact_number_json(over_guard, max_fraction_chars=200)
    assert node["fraction_sha256"] == fraction_sha256(over_guard)
    assert node["fraction_chars"] == exact_fraction_chars(over_guard)
    assert node["fraction_chars"] == 4303  # 4301 digits, "/", "3"
    assert "fraction" not in node


def test_the_detail_row_digest_of_a_giant_variance_uses_the_guarded_helper() -> None:
    """The fixed call site `report._lowvol_row`: a giant variance is digested, never str()ed."""
    giant = Fraction(10**4300 + 1, 3**10)
    stub = SimpleNamespace(
        security_id="simfin:1",
        status=SimpleNamespace(value="eligible"),
        reason_code=None,
        details=(),
        valid_observation_count=252,
        longest_gap_sessions=1,
        variance_annualised=giant,  # a stub: _lowvol_row reads attributes only
    )
    row = report._lowvol_row(stub, {}, {})
    assert row["lowvol_variance_sha256"] == fraction_sha256(giant)
    assert row["lowvol_variance_sha256"] == _documented_digest(giant)
    assert row["lowvol_annualised_variance_decimal"] is not None


@pytest.mark.parametrize("value", [0, 1, 9, 10, 99, 100, 10**50 - 1, 10**50, 10**50 + 1])
def test_digit_counts_match_str_where_str_is_possible(value: int) -> None:
    """The bit-length bounds bracket the true count and the counter is exact (D104 follow-up)."""
    low, high = _digit_bounds(value)
    assert low <= len(str(value)) <= high
    assert _decimal_digits(value) == len(str(value))


@pytest.mark.parametrize(
    "value",
    [Fraction(0), Fraction(-1), Fraction(1, 3), Fraction(-33, 130), Fraction(10**40, 7**20)],
)
def test_the_character_count_matches_the_text(value: Fraction) -> None:
    assert exact_fraction_chars(value) == len(fraction_text(value))
