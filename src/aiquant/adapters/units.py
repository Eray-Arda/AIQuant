"""Percent/decimal guard: percentage values are converted to decimals exactly once [G p.12].

A :class:`UnitFrame` carries its unit with the frame. :func:`percent_to_decimal` is the only
conversion and refuses any frame that is not marked ``percent``, so a second conversion (or the
conversion of a count) raises instead of silently shrinking returns by another factor of 100.

A :class:`UnitFrame` also carries a :class:`SeriesConvention` tag that says what kind of series
the value columns are. Risk-free-rate subtraction is an allow-list over that tag (only
``LONG_ONLY_PORTFOLIO_RETURN`` may be RF-adjusted); every factor or long-short series, and any
frame whose tag is unknown, refuses ([G p.12]).

Benchmark frames (French, OSAP, JKP) have NO ``available_at``: they are published research series
with revision history, not point-in-time observations. They must never feed decision logic. A
frame with an ``available_at`` column is refused here so a benchmark frame cannot masquerade as
point-in-time data.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import polars as pl

from aiquant.adapters.errors import UnitsError

__all__ = [
    "BENCHMARK_FRAMES_HAVE_AVAILABLE_AT",
    "SeriesConvention",
    "UnitFrame",
    "ValueUnit",
    "mark_decimal",
    "mark_percent",
    "percent_to_decimal",
]

_PERCENT_DIVISOR = 100.0

# Documentation constant: benchmark frames carry no ``available_at`` and are not decision inputs.
BENCHMARK_FRAMES_HAVE_AVAILABLE_AT: Final = False


class ValueUnit(StrEnum):
    """Unit of the value columns of a frame."""

    PERCENT = "percent"
    DECIMAL = "decimal"
    COUNT = "count"
    UNSPECIFIED = "unspecified"


class SeriesConvention(StrEnum):
    """What kind of series the value columns are (decides whether RF may be subtracted)."""

    LONG_ONLY_PORTFOLIO_RETURN = "long_only_portfolio_return"
    FACTOR_OR_LONG_SHORT = "factor_or_long_short"
    NOT_A_RETURN = "not_a_return"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True, slots=True)
class UnitFrame:
    """A Polars frame plus the unit and convention of its ``value_columns`` (others are keys)."""

    frame: pl.DataFrame
    unit: ValueUnit
    value_columns: tuple[str, ...]
    convention: SeriesConvention = SeriesConvention.UNSPECIFIED

    def __post_init__(self) -> None:
        missing = [c for c in self.value_columns if c not in self.frame.columns]
        if missing:
            raise ValueError(f"value columns not in frame: {missing}")
        if "available_at" in self.frame.columns:
            raise ValueError(
                "benchmark frames have no available_at and must not feed decision logic; "
                "refusing a frame that carries an 'available_at' column"
            )


def mark_percent(
    frame: pl.DataFrame,
    value_columns: tuple[str, ...],
    convention: SeriesConvention = SeriesConvention.UNSPECIFIED,
) -> UnitFrame:
    """Declare that ``value_columns`` hold percent values (not yet converted)."""
    return UnitFrame(
        frame=frame, unit=ValueUnit.PERCENT, value_columns=value_columns, convention=convention
    )


def mark_decimal(
    frame: pl.DataFrame,
    value_columns: tuple[str, ...],
    convention: SeriesConvention = SeriesConvention.UNSPECIFIED,
) -> UnitFrame:
    """Declare that ``value_columns`` already hold decimal returns (never convert again)."""
    return UnitFrame(
        frame=frame, unit=ValueUnit.DECIMAL, value_columns=value_columns, convention=convention
    )


def percent_to_decimal(unit_frame: UnitFrame) -> UnitFrame:
    """Divide the value columns by 100.0 once; null stays null; the convention tag is kept.

    Raises:
        UnitsError: if the frame is not marked ``percent`` (already decimal, a count, ...).
    """
    if unit_frame.unit is not ValueUnit.PERCENT:
        raise UnitsError(
            f"refusing percent-to-decimal conversion: frame unit is {unit_frame.unit.value!r}, "
            "only 'percent' frames may be converted (and only once)"
        )
    # Plain IEEE true division of the parsed double by 100.0, one value at a time. A Polars
    # expression is not used: the engine may rewrite division by a constant into a
    # multiplication by its reciprocal, which differs from x / 100.0 in the last bit.
    converted = unit_frame.frame.with_columns(
        [
            pl.Series(
                c,
                [
                    None if v is None else v / _PERCENT_DIVISOR
                    for v in unit_frame.frame[c].to_list()
                ],
                dtype=pl.Float64,
            )
            for c in unit_frame.value_columns
        ]
    )
    return UnitFrame(
        frame=converted,
        unit=ValueUnit.DECIMAL,
        value_columns=unit_frame.value_columns,
        convention=unit_frame.convention,
    )
