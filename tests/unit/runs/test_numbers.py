"""Exact numbers of the reports: decimals, square roots, the U-R7 summaries."""

from __future__ import annotations

import time
from fractions import Fraction

import pytest

from aiquant.runs.numbers import (
    ExactSummary,
    decimal_text,
    exact_number_json,
    exact_text,
    fraction_bytes_sha256,
    fraction_sha256,
    fraction_text,
    sha256_text,
    sqrt_decimal_text,
    sqrt_json,
    sqrt_mean_decimal_text,
    summarize_exact,
)


@pytest.mark.parametrize(
    ("value", "text", "exact"),
    [
        (Fraction(0), "0", True),
        (Fraction(13105363), "13105363", True),
        (Fraction(1, 10), "0.1", True),
        (Fraction(1, 200), "0.005", True),
        (Fraction(-1, 20), "-0.05", True),
        (Fraction(7, 8), "0.875", True),
        (Fraction(9, 119), "0.0756302521008403", False),
        (Fraction(-55, 102), "-0.539215686274510", False),
        (Fraction(1, 3), "0.333333333333333", False),
    ],
)
def test_decimal_text(value: Fraction, text: str, exact: bool) -> None:
    assert decimal_text(value) == (text, exact)


def test_decimal_text_of_a_large_inexact_value_keeps_15_significant_digits() -> None:
    shown, exact = decimal_text(Fraction(10**30 + 1, 3))
    assert exact is False
    assert shown == "333333333333333000000000000000"


def test_fraction_text_and_sha() -> None:
    assert fraction_text(Fraction(33, 130)) == "33/130"
    assert fraction_text(Fraction(8)) == "8"
    assert fraction_text(Fraction(-5, 42)) == "-5/42"
    assert sha256_text("a") == sha256_text("a") != sha256_text("b")
    assert len(sha256_text("")) == 64


def test_exact_number_json_exact_and_limited() -> None:
    assert exact_number_json(Fraction(1, 4)) == {
        "decimal": "0.25",
        "decimal_is_exact": True,
        "fraction": "1/4",
    }
    big = Fraction(10**300 + 1, 3**200)
    full = exact_number_json(big)
    assert full["fraction"] == fraction_text(big)
    limited = exact_number_json(big, max_fraction_chars=200)
    assert "fraction" not in limited
    assert limited["fraction_chars"] == len(fraction_text(big))
    assert limited["fraction_sha256"] == sha256_text(fraction_text(big))
    assert limited["decimal"] == full["decimal"]
    small = exact_number_json(Fraction(2, 3), max_fraction_chars=200)
    assert small["fraction"] == "2/3"


def test_exact_text_renders_the_fraction_text_under_the_limit() -> None:
    """Under the limit the scalar form is byte-for-byte ``str(Fraction)`` (the old rendering)."""
    for value in (
        Fraction(0),
        Fraction(8),
        Fraction(-5, 42),
        Fraction(33, 130),
        Fraction(10**199),  # exactly 200 characters: "1" followed by 199 zeros
    ):
        assert exact_text(value, max_fraction_chars=200) == str(value)
    assert len(str(Fraction(10**199))) == 200


def test_exact_text_switches_to_the_documented_digest_above_the_limit() -> None:
    over = Fraction(10**200)  # 201 characters
    assert exact_text(over, max_fraction_chars=200) == {
        "fraction_sha256": sha256_text(str(over))  # text-producible: the text digest
    }
    assert exact_text(over, max_fraction_chars=200) == {"fraction_sha256": fraction_sha256(over)}


def test_exact_text_without_a_limit_keeps_the_pre_existing_rendering() -> None:
    """No limit: the caller keeps exactly the old ``fraction_text`` behaviour, raise included."""
    value = Fraction(10**5000)
    with pytest.raises(ValueError, match="Exceeds the limit"):
        exact_text(value)
    with pytest.raises(ValueError, match="Exceeds the limit"):
        fraction_text(value)


def test_exact_text_of_an_unproducible_value_is_the_byte_digest_and_is_fast() -> None:
    """A >300,000-digit numerator routes in well under a second and never becomes text.

    The value is built by exponentiation and is never converted to text here (that conversion is
    the defect this route exists to avoid): the assertion is on the digest form and on the time.
    """
    huge = Fraction(3**628_000, 7**210_000)
    started = time.perf_counter()
    rendered = exact_text(huge, max_fraction_chars=200)
    elapsed = time.perf_counter() - started
    assert isinstance(rendered, dict)  # a str would mean the huge text was built
    assert list(rendered) == ["fraction_sha256"]
    assert rendered == {"fraction_sha256": fraction_bytes_sha256(huge)}
    assert isinstance(rendered["fraction_sha256"], str)
    assert len(rendered["fraction_sha256"]) == 64
    assert elapsed < 1.0


def test_exact_text_is_deterministic() -> None:
    huge = Fraction(3**628_000, 7**210_000)
    assert exact_text(huge, max_fraction_chars=200) == exact_text(huge, max_fraction_chars=200)
    assert exact_text(huge, max_fraction_chars=200) == exact_text(
        Fraction(3**628_000, 7**210_000), max_fraction_chars=200
    )


def test_sqrt_decimal_text_25_significant_digits() -> None:
    assert sqrt_decimal_text(Fraction(0)) == "0"
    assert sqrt_decimal_text(Fraction(2)) == "1.414213562373095048801689"
    assert sqrt_decimal_text(Fraction(1, 2)) == "0.7071067811865475244008444"
    assert sqrt_decimal_text(Fraction(4, 9)) == "0.6666666666666666666666667"
    with pytest.raises(ValueError, match="non-negative"):
        sqrt_decimal_text(Fraction(-1))


def test_sqrt_json_forms() -> None:
    assert sqrt_json(Fraction(1, 4)) == {
        "decimal": "0.5",
        "decimal_is_exact": True,
        "fraction": "1/2",
    }
    assert sqrt_json(Fraction(9), negative=True) == {
        "decimal": "-3",
        "decimal_is_exact": True,
        "fraction": "-3",
    }
    assert sqrt_json(Fraction(0), negative=True) == {
        "decimal": "0",
        "decimal_is_exact": True,
        "fraction": "0",
    }
    irrational = sqrt_json(Fraction(2))
    assert irrational == {
        "exact_square": "2",
        "decimal": "1.414213562373095048801689",
        "decimal_is_exact": False,
        "decimal_significant_digits": 25,
    }
    signal = sqrt_json(Fraction(2, 3), negative=True)
    assert signal["sign"] == "negative"
    assert signal["decimal"].startswith("-0.816496580927726")
    assert signal["exact_square"] == "2/3"


def test_sqrt_mean_decimal_text() -> None:
    assert sqrt_mean_decimal_text(Fraction(0), Fraction(0)) == "0"
    mean = sqrt_mean_decimal_text(Fraction(1), Fraction(4))
    assert mean == "1.500000000000000000000000"
    assert sqrt_mean_decimal_text(Fraction(2), Fraction(8)).startswith("2.1213203435596425732")


def test_summarize_exact_empty_odd_even() -> None:
    assert summarize_exact([]) == ExactSummary(0, None, None, None, None, ())
    odd = summarize_exact([Fraction(3), Fraction(1), Fraction(2)])
    assert (odd.count, odd.minimum, odd.maximum, odd.median) == (3, 1, 3, 2)
    assert odd.median_rule == "odd"
    assert odd.middle_values == ()
    even = summarize_exact([Fraction(4), Fraction(1), Fraction(2), Fraction(10)])
    assert (even.count, even.minimum, even.maximum) == (4, 1, 10)
    assert even.median == Fraction(3)
    assert even.median_rule == "even"
    assert even.middle_values == (Fraction(2), Fraction(4))
    one = summarize_exact([Fraction(-5, 7)])
    assert one.median == one.minimum == one.maximum == Fraction(-5, 7)


def test_summarize_exact_does_not_modify_its_input() -> None:
    values = [Fraction(3), Fraction(1)]
    summarize_exact(values)
    assert values == [Fraction(3), Fraction(1)]
