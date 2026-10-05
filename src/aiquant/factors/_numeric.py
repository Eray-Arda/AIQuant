"""Typed helpers for the two number types of the factor code (internal).

``Fraction`` is the exact path (fixtures, oracle); ``float`` is the float64 path ([G p.7]: "Float64
is normally appropriate for returns and statistics"). The two are never mixed and never converted
silently. Helpers are pure functions; there is no module state.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from fractions import Fraction
from typing import Literal, TypeVar, overload

from aiquant.factors.errors import FactorError, FactorErrorCode

N = TypeVar("N", Fraction, float)

NumberKind = Literal["exact", "float"]


def number_kind(value: object) -> NumberKind:
    """Return ``"exact"`` for ``Fraction`` and ``"float"`` for ``float``.

    Raises:
        TypeError: for anything else, including ``int`` and ``bool`` (no silent conversion).
    """
    if isinstance(value, Fraction):
        return "exact"
    if isinstance(value, float):
        return "float"
    raise TypeError(f"expected Fraction or float, got {type(value).__name__}: {value!r}")


def common_kind(values: Iterable[object], what: str) -> NumberKind | None:
    """Return the one number kind shared by ``values`` (``None`` if there are none).

    Raises:
        TypeError: for a value that is neither ``Fraction`` nor ``float``.
        FactorError: ``MIXED_NUMBER_TYPES`` if both kinds occur.
    """
    kinds = {number_kind(v) for v in values}
    if len(kinds) > 1:
        raise FactorError(
            FactorErrorCode.MIXED_NUMBER_TYPES,
            f"{what} mixes Fraction and float; use one number type per call",
        )
    return next(iter(kinds), None)


def require_exact(values: Iterable[object], what: str) -> None:
    """Refuse float64 values where a decision is taken (D53, D33).

    Signals, eligibility, ranking and legs are decided on exact ``Fraction`` numbers; the float64
    path is for statistics only and must never choose leg members.

    Raises:
        TypeError: for a value that is neither ``Fraction`` nor ``float``.
        FactorError: ``MIXED_NUMBER_TYPES`` if both kinds occur; ``EXACT_PATH_REQUIRED`` for floats.
    """
    if common_kind(values, what) == "float":
        raise FactorError(
            FactorErrorCode.EXACT_PATH_REQUIRED,
            f"{what} is float64; ranking, eligibility and legs are decided on exact Fraction "
            "numbers (D53, D33). Convert vendor prices with "
            "aiquant.factors.exact.exact_from_vendor_float; float64 is for statistics only",
        )


def is_positive_finite(value: Fraction | float) -> bool:
    """True if ``value`` is strictly positive and (for floats) finite."""
    if isinstance(value, Fraction):
        return value > 0
    return math.isfinite(value) and value > 0


def is_finite(value: Fraction | float) -> bool:
    """True if ``value`` is finite (every ``Fraction`` is)."""
    if isinstance(value, Fraction):
        return True
    return math.isfinite(value)


@overload
def sum_values(values: list[Fraction]) -> Fraction: ...
@overload
def sum_values(values: list[float]) -> float: ...
def sum_values(values: list[Fraction] | list[float]) -> Fraction | float:
    """Sum of non-empty ``values``: exact for ``Fraction``, ``math.fsum`` for float.

    ``math.fsum`` is exactly rounded and therefore independent of the order of ``values``.

    Raises:
        ValueError: if ``values`` is empty (the type of the sum would be undefined).
    """
    if not values:
        raise ValueError("cannot sum an empty list")
    if isinstance(values[0], float):
        return math.fsum(float(v) for v in values)
    total = Fraction(0)
    for v in values:
        total += Fraction(v)
    return total
