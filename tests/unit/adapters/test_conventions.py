"""Factor sign/weight conventions: RF subtraction is an allow-list over the series tag.

Only a decimal frame tagged ``long_only_portfolio_return`` may be RF-adjusted. Every published
factor or long-short series (French factors, OSAP long-short, JKP ``ret``) refuses.
"""

from __future__ import annotations

from datetime import date
from types import ModuleType

import polars as pl
import pytest

from aiquant.adapters.errors import ConventionError
from aiquant.adapters.french import FACTOR_CONVENTIONS, excess_return_over_rf, parse_french_csv
from aiquant.adapters.jkp import parse_jkp_zip
from aiquant.adapters.osap import OSAP_SELECTED_SIGNALS, parse_osap_ls_wide
from aiquant.adapters.units import (
    SeriesConvention,
    UnitFrame,
    ValueUnit,
    mark_decimal,
    mark_percent,
)

_MONTHS = [date(2098, 1, 1), date(2098, 2, 1)]


def _rf_frame() -> UnitFrame:
    return mark_decimal(
        pl.DataFrame({"month": _MONTHS, "RF": [0.001, 0.005]}),
        ("RF",),
        SeriesConvention.FACTOR_OR_LONG_SHORT,
    )


def _long_only(columns: dict[str, list[float | None]]) -> UnitFrame:
    return mark_decimal(
        pl.DataFrame({"month": _MONTHS, **columns}),
        tuple(columns),
        SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN,
    )


@pytest.mark.parametrize("name", ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom", "RF"])
def test_published_factor_columns_refuse_rf_subtraction(name: str, syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.three_factor_csv(code_sentence=True))
    five = parse_french_csv(syn.five_factor_csv())
    mom = parse_french_csv(syn.momentum_csv(), fallback_missing_codes=(-99.99, -999.0))
    frames = {
        "Mkt-RF": parsed.blocks[0].values,
        "SMB": five.blocks[0].values,
        "HML": parsed.blocks[0].values,
        "RMW": five.blocks[0].values,
        "CMA": five.blocks[0].values,
        "Mom": mom.blocks[0].values,
        "RF": parsed.blocks[0].values,
    }
    rf = parsed.blocks[0].values
    frame = frames[name]
    assert frame.convention is SeriesConvention.FACTOR_OR_LONG_SHORT
    with pytest.raises(ConventionError, match="refusing to subtract RF"):
        excess_return_over_rf(frame, name, rf)


def test_annual_factor_blocks_refuse_rf_subtraction_too(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.three_factor_csv(code_sentence=True))
    annual = parsed.blocks[1].values
    assert annual.convention is SeriesConvention.FACTOR_OR_LONG_SHORT
    with pytest.raises(ConventionError, match="factor_or_long_short"):
        excess_return_over_rf(annual, "SMB", annual)


def test_long_only_value_weighted_portfolio_block_may_be_rf_adjusted(syn: ModuleType) -> None:
    six = parse_french_csv(syn.six_portfolio_csv())
    vw = six.block("average_value_weighted_returns_monthly").values
    assert vw.convention is SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN
    factors = parse_french_csv(syn.three_factor_csv(code_sentence=True)).blocks[0].values
    result = excess_return_over_rf(vw, "SMALL LoPRIOR", factors)
    # portfolio months 209801..209804; RF has 209801, 209802, 209803 (209804 absent): null
    assert result.name == "SMALL LoPRIOR"
    assert result.to_list() == [
        pytest.approx(0.01 - 0.001),
        pytest.approx(-0.01 - 0.002),
        pytest.approx(0.001 - 0.003),
        None,
    ]


def test_long_only_frame_is_adjusted_and_missing_stays_null() -> None:
    ret = _long_only({"P1": [0.01, None], "P2": [0.02, 0.03]})
    assert excess_return_over_rf(ret, "P1", _rf_frame()).to_list() == [
        pytest.approx(0.009),
        None,
    ]
    assert excess_return_over_rf(ret, "P2", _rf_frame()).to_list() == pytest.approx([0.019, 0.025])


@pytest.mark.parametrize(
    "convention",
    [
        SeriesConvention.FACTOR_OR_LONG_SHORT,
        SeriesConvention.NOT_A_RETURN,
        SeriesConvention.UNSPECIFIED,
    ],
)
def test_every_non_long_only_tag_refuses(convention: SeriesConvention) -> None:
    frame = mark_decimal(pl.DataFrame({"month": _MONTHS, "X": [0.01, 0.02]}), ("X",), convention)
    with pytest.raises(ConventionError, match="refusing to subtract RF"):
        excess_return_over_rf(frame, "X", _rf_frame())


def test_untagged_frame_refuses_by_default() -> None:
    frame = mark_decimal(pl.DataFrame({"month": _MONTHS, "X": [0.01, 0.02]}), ("X",))
    assert frame.convention is SeriesConvention.UNSPECIFIED
    with pytest.raises(ConventionError, match="unspecified"):
        excess_return_over_rf(frame, "X", _rf_frame())


def test_percent_frame_and_bad_rf_and_unknown_column_refuse() -> None:
    percent = mark_percent(
        pl.DataFrame({"month": _MONTHS, "X": [1.0, 2.0]}),
        ("X",),
        SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN,
    )
    with pytest.raises(ConventionError, match="not decimal"):
        excess_return_over_rf(percent, "X", _rf_frame())
    ret = _long_only({"X": [0.01, 0.02]})
    with pytest.raises(ConventionError, match="not a value column"):
        excess_return_over_rf(ret, "Y", _rf_frame())
    with pytest.raises(ConventionError, match="risk-free"):
        excess_return_over_rf(ret, "X", _long_only({"X": [0.0, 0.0]}), rf_column="X")
    rf_percent = UnitFrame(
        frame=pl.DataFrame({"month": _MONTHS, "RF": [0.1, 0.2]}),
        unit=ValueUnit.PERCENT,
        value_columns=("RF",),
    )
    with pytest.raises(ConventionError, match="risk-free"):
        excess_return_over_rf(ret, "X", rf_percent)


def test_quarantined_equal_weight_block_is_never_rf_adjustable(syn: ModuleType) -> None:
    ew = parse_french_csv(syn.six_portfolio_csv()).block("average_equal_weighted_returns_monthly")
    positional = ew.get_values(allow_quarantined=True)
    assert positional.convention is SeriesConvention.UNSPECIFIED
    with pytest.raises(ConventionError, match="refusing to subtract RF"):
        excess_return_over_rf(positional, "field_1", positional)


def test_osap_long_short_series_refuses_rf_subtraction(syn: ModuleType) -> None:
    ls = parse_osap_ls_wide(syn.osap_ls_wide_csv().encode(), OSAP_SELECTED_SIGNALS)
    assert ls.values.convention is SeriesConvention.FACTOR_OR_LONG_SHORT
    with pytest.raises(ConventionError, match="refusing to subtract RF"):
        excess_return_over_rf(ls.values, "Mom12m", _rf_frame())


def test_jkp_return_series_refuses_rf_subtraction(syn: ModuleType) -> None:
    for name, kind in (("momentum", "theme"), ("ret_12_1", "factor")):
        series = parse_jkp_zip(
            syn.jkp_zip(name, kind),
            region="usa",
            name=name,
            frequency="monthly",
            weighting="vw_cap",
            kind=kind,
        )
        assert series.values.convention is SeriesConvention.FACTOR_OR_LONG_SHORT
        with pytest.raises(ConventionError, match="refusing to subtract RF"):
            excess_return_over_rf(series.values, "ret", _rf_frame())


def test_percent_to_decimal_keeps_the_convention_tag() -> None:
    from aiquant.adapters.units import percent_to_decimal

    percent = mark_percent(
        pl.DataFrame({"month": _MONTHS, "X": [1.0, 2.0]}),
        ("X",),
        SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN,
    )
    assert percent_to_decimal(percent).convention is SeriesConvention.LONG_ONLY_PORTFOLIO_RETURN


def test_benchmark_frame_with_available_at_is_refused() -> None:
    frame = pl.DataFrame({"month": _MONTHS, "X": [0.01, 0.02], "available_at": _MONTHS})
    with pytest.raises(ValueError, match="no available_at"):
        mark_decimal(frame, ("X",))


def test_convention_table_documents_kinds_and_sources() -> None:
    assert FACTOR_CONVENTIONS["Mkt-RF"].kind == "excess_return_over_rf"
    for name in ("SMB", "HML", "RMW", "CMA", "Mom"):
        assert FACTOR_CONVENTIONS[name].kind == "long_short_zero_cost"
    for convention in FACTOR_CONVENTIONS.values():
        assert convention.source_note
