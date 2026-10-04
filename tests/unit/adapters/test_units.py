"""Percent/decimal guard: conversion happens exactly once (property tests, fixed seed)."""

from __future__ import annotations

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.adapters.errors import UnitsError
from aiquant.adapters.french import parse_french_csv
from aiquant.adapters.units import (
    UnitFrame,
    ValueUnit,
    mark_decimal,
    mark_percent,
    percent_to_decimal,
)

PROFILE = settings(derandomize=True, max_examples=200, deadline=None)

_values = st.lists(
    st.one_of(st.none(), st.floats(min_value=-99.0, max_value=1.0e4, allow_nan=False)),
    min_size=1,
    max_size=30,
)


def _frame(values: list[float | None]) -> pl.DataFrame:
    return pl.DataFrame(
        {"k": list(range(len(values))), "v": values}, schema={"k": pl.Int64, "v": pl.Float64}
    )


@PROFILE
@given(values=_values)
def test_conversion_is_one_division_by_100_and_preserves_null(values: list[float | None]) -> None:
    converted = percent_to_decimal(mark_percent(_frame(values), ("v",)))
    assert converted.unit is ValueUnit.DECIMAL
    expected = [None if v is None else v / 100.0 for v in values]
    assert converted.frame["v"].to_list() == expected  # bit-identical: exactly one division
    assert converted.frame["k"].to_list() == list(range(len(values)))  # key column untouched


@PROFILE
@given(values=_values)
def test_second_conversion_raises(values: list[float | None]) -> None:
    once = percent_to_decimal(mark_percent(_frame(values), ("v",)))
    with pytest.raises(UnitsError, match="decimal"):
        percent_to_decimal(once)


@PROFILE
@given(values=_values)
def test_frame_marked_decimal_cannot_be_converted(values: list[float | None]) -> None:
    with pytest.raises(UnitsError):
        percent_to_decimal(mark_decimal(_frame(values), ("v",)))


def test_count_and_unspecified_frames_cannot_be_converted() -> None:
    frame = _frame([1.0, 2.0])
    for unit in (ValueUnit.COUNT, ValueUnit.UNSPECIFIED):
        with pytest.raises(UnitsError):
            percent_to_decimal(UnitFrame(frame=frame, unit=unit, value_columns=("v",)))


def test_unknown_value_column_is_rejected() -> None:
    with pytest.raises(ValueError, match="value columns"):
        mark_percent(_frame([1.0]), ("nope",))


@PROFILE
@given(cents=st.lists(st.integers(min_value=-9990, max_value=99999), min_size=1, max_size=40))
def test_parser_converts_once_and_refuses_a_second_conversion(cents: list[int]) -> None:
    """End to end: percent text in the file -> decimals exactly once in the parsed block."""
    rows = "".join(f"{209801 + i:6d}, {c / 100:8.2f}\n" for i, c in enumerate(cents))
    # a 12-month run keeps keys valid: use sequential months of year 2098 then 2099
    rows = "".join(
        f"{2098 + i // 12:04d}{i % 12 + 1:02d}, {c / 100:8.2f}\n" for i, c in enumerate(cents)
    )
    text = (
        "This file was created using the 209901 CRSP database.\n\n,Mom\n"
        + rows
        + "\nCopyright 2099 Synthetic\n"
    )
    block = parse_french_csv(text).blocks[0]
    assert block.values.unit is ValueUnit.DECIMAL
    parsed = block.frame["Mom"].to_list()
    assert parsed == [float(f"{c / 100:.2f}") / 100.0 for c in cents]
    with pytest.raises(UnitsError):
        percent_to_decimal(block.values)
