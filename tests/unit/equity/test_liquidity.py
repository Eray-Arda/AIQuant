"""Dollar-volume helper: usable quotes only, trailing sessions, missing is never zero (D41)."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import date

import polars as pl
import pytest

from aiquant.equity.liquidity import (
    DOLLAR_VOLUME_SCREEN_MINIMUM_USD,
    TRAILING_SESSIONS,
    dollar_volume,
    dollar_volume_screen_status,
    trailing_median_dollar_volume,
)

from .conftest import Synthetic, business_days, frame_from

SeriesFactory = Callable[..., Synthetic]


def test_constants_are_the_guide_values() -> None:
    assert TRAILING_SESSIONS == 60  # [G p.9]
    assert DOLLAR_VOLUME_SCREEN_MINIMUM_USD == 1_000_000.0  # [G p.9]


def test_dollar_volume_is_continuous_across_a_split(series: SeriesFactory) -> None:
    """Adjusted Close x adjusted Volume equals raw price x raw volume up to the cent rounding."""
    syn = series(n=160, splits=[(90, 5)], seed=11)
    dv = dollar_volume(syn.frame)
    for i, value in enumerate(dv["dollar_volume"].to_list()):
        raw_price = syn.raw_close_cents[i] / 100.0
        raw_volume = syn.adj_volume[i] // syn.cum_factor[i]
        assert syn.adj_volume[i] == raw_volume * syn.cum_factor[i]
        # |adjusted close - raw/F| <= half a cent, so the product errs by at most 0.005 x volume
        assert abs(value - raw_price * raw_volume) <= 0.005 * syn.adj_volume[i] + 1e-6
    pre = statistics.median(dv["dollar_volume"].to_list()[:90])
    post = statistics.median(dv["dollar_volume"].to_list()[90:])
    # no step of the size of the factor: the raw series (price down, volume up by 5) would show
    # a 1.0 ratio too, and the adjusted one must agree with it, not with 1/5 or 5
    assert 0.5 < post / pre < 2.0


def test_zero_ohlc_row_with_volume_is_missing_not_a_dollar_volume() -> None:
    dates = business_days(5)
    status = ["ok", "missing", "ok", "ok", "ok"]
    frame = frame_from(
        1, "A", dates, [0.0, 0.0, 10.0, 10.0, 10.0], [100, 9_999_999, 100, 100, 100], status
    )
    dv = dollar_volume(frame)["dollar_volume"].to_list()
    assert dv[1] is None
    assert dv[0] is None or dv[0] == 0.0  # the first row is a usable quote whose close is 0.0
    assert dv[2:] == [1000.0, 1000.0, 1000.0]


def test_usable_quote_with_zero_volume_has_a_real_zero() -> None:
    frame = frame_from(1, "A", business_days(2), [10.0, 10.0], [0, 100])
    assert dollar_volume(frame)["dollar_volume"].to_list() == [0.0, 1000.0]


def _bars(dv_by_day: dict[int, float | None], n: int = 70) -> tuple[pl.DataFrame, list[date]]:
    """Security 1 with ``Close = 1`` so that ``Volume`` equals the dollar volume; ``None`` means
    a zero-OHLC row that still carries a large volume; days not in the dict have no row."""
    dates = business_days(n)
    rows = []
    for i, d in enumerate(dates):
        if i not in dv_by_day:
            continue
        value = dv_by_day[i]
        rows.append(
            (
                d,
                1.0 if value is not None else 0.0,
                int(value) if value is not None else 5_000_000,
                "ok" if value is not None else "missing",
            )
        )
    frame = frame_from(
        1,
        "A",
        [r[0] for r in rows],
        [r[1] for r in rows],
        [r[3 - 1] for r in rows],
        [r[3] for r in rows],
    )
    return frame, dates


def test_median_uses_only_usable_sessions_and_counts_the_missing() -> None:
    values: dict[int, float | None] = {i: float(1000 + i) for i in range(60, 70)}
    # window = the last 60 sessions up to index 69 = indices 10..69
    for i in range(10, 60):
        values[i] = float(100 + i)
    values[20] = None  # zero-OHLC row with a 5,000,000 volume: excluded, never read as 0 or 5M
    del values[30]  # no row at all: also missing
    frame, dates = _bars(values)
    out = trailing_median_dollar_volume(frame, dates, [dates[69]])
    row = out.row(0, named=True)
    usable = [v for i, v in values.items() if 10 <= i <= 69 and v is not None]
    assert row["n_sessions"] == 60
    assert row["n_usable"] == len(usable) == 58
    assert row["n_missing"] == 2
    assert row["median_dollar_volume"] == statistics.median(usable)
    assert row["window_first_session"] == dates[10]
    assert row["window_last_session"] == dates[69]
    assert row["missing_reason"] is None


def test_the_window_includes_the_decision_session_and_never_reads_later_ones() -> None:
    values = dict.fromkeys(range(70), 100.0)
    values[69] = 400.0  # the decision session itself counts
    values[9] = 1e12  # just before the window
    frame, dates = _bars(values)
    at69 = trailing_median_dollar_volume(frame, dates, [dates[69]]).row(0, named=True)
    assert at69["median_dollar_volume"] == 100.0
    assert at69["n_usable"] == 60
    # a spike AFTER the decision date is never used
    later = {**dict.fromkeys(range(65), 100.0), 65: 1e12, 66: 1e12, 67: 1e12, 68: 1e12, 69: 1e12}
    frame2, dates2 = _bars(later)
    early = trailing_median_dollar_volume(frame2, dates2, [dates2[64]]).row(0, named=True)
    assert early["median_dollar_volume"] == 100.0
    assert early["window_last_session"] == dates2[64]


def test_even_count_median_is_the_mean_of_the_middle_pair() -> None:
    values: dict[int, float | None] = {i: float(i) for i in range(70)}
    frame, dates = _bars(values)
    row = trailing_median_dollar_volume(frame, dates, [dates[69]]).row(0, named=True)
    assert row["median_dollar_volume"] == statistics.median(range(10, 70))  # 39.5


def test_all_missing_window_gives_null_with_a_reason_never_zero() -> None:
    values: dict[int, float | None] = dict.fromkeys(range(70))
    frame, dates = _bars(values)
    row = trailing_median_dollar_volume(frame, dates, [dates[69]]).row(0, named=True)
    assert row["n_usable"] == 0
    assert row["n_missing"] == 60
    assert row["median_dollar_volume"] is None
    assert row["missing_reason"] == "unknown"
    assert row["missing_detail"] == "no_usable_quote_in_window"


def test_several_decisions_and_securities_are_sorted_and_independent() -> None:
    a, dates = _bars({i: float(i + 1) for i in range(70)})
    b = frame_from(2, "B", dates, [1.0] * 70, [10] * 70)
    out = trailing_median_dollar_volume(pl.concat([a, b]), dates, [dates[69], dates[64]])
    assert out.select("decision_date", "simfin_id").rows() == [
        (dates[64], 1),
        (dates[64], 2),
        (dates[69], 1),
        (dates[69], 2),
    ]
    assert out.filter(pl.col("simfin_id") == 2)["median_dollar_volume"].to_list() == [10.0, 10.0]


def test_a_decision_must_be_a_session_with_a_full_window() -> None:
    frame, dates = _bars(dict.fromkeys(range(70), 1.0))
    with pytest.raises(ValueError, match="not a session"):
        trailing_median_dollar_volume(frame, dates, [date(2030, 1, 1)])
    with pytest.raises(ValueError, match="fewer than 60 sessions"):
        trailing_median_dollar_volume(frame, dates, [dates[58]])
    with pytest.raises(ValueError, match="window_sessions"):
        trailing_median_dollar_volume(frame, dates, [dates[69]], window_sessions=0)
    with pytest.raises(ValueError, match="ascending"):
        trailing_median_dollar_volume(frame, [*dates, dates[0]], [dates[69]])


def test_screen_status_never_reads_missing_as_zero() -> None:
    assert dollar_volume_screen_status(1_000_000.0) == "pass"
    assert dollar_volume_screen_status(999_999.99) == "fail"
    assert dollar_volume_screen_status(None) == "missing"
    assert dollar_volume_screen_status(5.0, 5.0) == "pass"
