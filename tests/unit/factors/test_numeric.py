"""WP9 internal number helpers: the two number types are never mixed or converted silently."""

from __future__ import annotations

import math
from fractions import Fraction

import pytest

from aiquant.factors._numeric import (
    common_kind,
    is_finite,
    is_positive_finite,
    number_kind,
    sum_values,
)
from aiquant.factors.errors import FactorError, FactorErrorCode


def test_number_kind() -> None:
    assert number_kind(Fraction(1, 3)) == "exact"
    assert number_kind(0.5) == "float"
    for bad in (1, True, "1", None, 1 + 2j):
        with pytest.raises(TypeError):
            number_kind(bad)


def test_common_kind() -> None:
    assert common_kind([], "x") is None
    assert common_kind([Fraction(1), Fraction(2)], "x") == "exact"
    assert common_kind([1.0, 2.0], "x") == "float"
    with pytest.raises(FactorError) as caught:
        common_kind([Fraction(1), 2.0], "x")
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


def test_positive_and_finite_tests() -> None:
    assert is_positive_finite(Fraction(1, 10**9))
    assert is_positive_finite(1e-300)
    for bad in (Fraction(0), Fraction(-1), 0.0, -0.0, -1.0, math.nan, math.inf):
        assert not is_positive_finite(bad)
    assert is_finite(Fraction(-5))
    assert is_finite(0.0)
    assert not is_finite(math.nan)
    assert not is_finite(-math.inf)


def test_sum_values_exact_and_float() -> None:
    assert sum_values([Fraction(1, 3)] * 3) == 1
    assert sum_values([0.1] * 10) == 1.0  # math.fsum is exactly rounded
    assert sum([0.1] * 10) != 1.0  # the naive sum is not


def test_sum_of_nothing_is_undefined_not_zero() -> None:
    with pytest.raises(ValueError, match="empty"):
        sum_values([])
