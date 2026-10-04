"""Factor sign/weight conventions: published factors are never RF-subtracted again."""

from __future__ import annotations

import polars as pl
import pytest

from aiquant.adapters.errors import ConventionError
from aiquant.adapters.french import FACTOR_CONVENTIONS, excess_return_over_rf


@pytest.mark.parametrize("name", ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom", "RF"])
def test_published_factor_columns_refuse_rf_subtraction(name: str) -> None:
    ret = pl.Series([0.01, 0.02])
    rf = pl.Series([0.001, 0.001])
    with pytest.raises(ConventionError, match="refusing to subtract RF"):
        excess_return_over_rf(name, ret, rf)


def test_long_only_portfolio_column_may_be_converted_to_excess() -> None:
    ret = pl.Series([0.01, 0.02])
    rf = pl.Series([0.001, 0.005])
    assert excess_return_over_rf("SMALL LoPRIOR", ret, rf).to_list() == pytest.approx(
        [0.009, 0.015]
    )


def test_convention_table_documents_kinds_and_sources() -> None:
    assert FACTOR_CONVENTIONS["Mkt-RF"].kind == "excess_return_over_rf"
    for name in ("SMB", "HML", "RMW", "CMA", "Mom"):
        assert FACTOR_CONVENTIONS[name].kind == "long_short_zero_cost"
    for convention in FACTOR_CONVENTIONS.values():
        assert convention.source_note
