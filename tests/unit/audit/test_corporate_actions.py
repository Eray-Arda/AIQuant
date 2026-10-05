"""Audit items 1 to 3 helpers: split evidence, Adj. Close reconstruction, share-count profile."""

from __future__ import annotations

from datetime import date, timedelta

import polars as pl
import pytest

from aiquant.equity.corporate_actions import (
    assess_split_unadjustment,
    compare_adj_close,
    max_price_decimals,
    reconstruct_adj_close,
    share_count_change_profile,
    split_probe_continuity,
    usable_quotes,
)

REAL_COLUMNS = [
    "Ticker",
    "SimFinId",
    "Date",
    "Open",
    "High",
    "Low",
    "Close",
    "Adj. Close",
    "Volume",
    "Dividend",
    "Shares Outstanding",
]


def _days(n: int) -> list[date]:
    return [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]


# --- item 1 -----------------------------------------------------------------------------------


def test_no_split_column_means_exact_unadjustment_is_not_possible() -> None:
    evidence = assess_split_unadjustment(REAL_COLUMNS, price_decimals=2)
    assert evidence.exact_unadjustment_possible is False
    assert evidence.approximate_reconstruction_possible is True  # Volume and Close are present
    assert evidence.split_columns_found == ()
    # review MAJOR-1 wording: exact un-adjustment is impossible, an approximate reconstruction
    # within a cent-rounding band is possible
    assert evidence.verdict.startswith("exact un-adjustment impossible")
    assert "approximate reconstruction within a cent-rounding band is possible" in evidence.verdict
    assert any("half a unit" in r for r in evidence.reasons)
    assert any("no split event or split factor column" in r for r in evidence.reasons)
    assert evidence.price_decimals == 2


def test_without_volume_or_close_nothing_can_be_reconstructed() -> None:
    evidence = assess_split_unadjustment(["Ticker", "Date", "Open"], price_decimals=2)
    assert evidence.exact_unadjustment_possible is False
    assert evidence.approximate_reconstruction_possible is False
    assert "no volume column" in evidence.verdict


@pytest.mark.parametrize(
    "name", ["Split Factor", "split_ratio", "Corporate Action", "Cumulative Factor"]
)
def test_a_split_column_is_detected_but_still_needs_verification(name: str) -> None:
    evidence = assess_split_unadjustment([*REAL_COLUMNS, name], price_decimals=2)
    assert evidence.split_columns_found == (name,)
    assert evidence.exact_unadjustment_possible is True
    assert "must be verified" in evidence.verdict
    assert not any("no split event" in r for r in evidence.reasons)


def test_adj_close_is_not_mistaken_for_a_split_column() -> None:
    assert (
        assess_split_unadjustment(["Close", "Adj. Close"], price_decimals=2).split_columns_found
        == ()
    )


def test_max_price_decimals_measures_the_precision() -> None:
    assert max_price_decimals(pl.Series([1.0, 2.5, 3.25])) == 2
    assert max_price_decimals(pl.Series([1.0, 2.0])) == 0
    assert max_price_decimals(pl.Series([1.0, 2.5])) == 1
    assert max_price_decimals(pl.Series([0.001234567])) == 6  # capped
    assert max_price_decimals(pl.Series([None, None], dtype=pl.Float64)) == 0


def test_usable_quotes_nulls_prices_of_missing_rows() -> None:
    bars = pl.DataFrame(
        {
            "Open": [1.0, 0.0],
            "High": [2.0, 0.0],
            "Low": [0.5, 0.0],
            "Close": [1.5, 0.0],
            "Adj. Close": [1.4, 0.0],
            "quote_status": ["ok", "missing"],
        }
    )
    out = usable_quotes(bars)
    assert out["Close"].to_list() == [1.5, None]
    assert out["Adj. Close"].to_list() == [1.4, None]
    assert out["quote_status"].to_list() == ["ok", "missing"]


def test_split_probe_continuity_percentile() -> None:
    dates = _days(6)
    close = [100.0, 101.0, 100.5, 101.5, 100.0, 50.0]  # last day halves: the largest move
    assert split_probe_continuity(dates, close, dates[5]) == 100.0
    assert split_probe_continuity(dates, close, dates[1]) is not None
    smallest = split_probe_continuity(dates, close, dates[2])
    assert smallest is not None
    assert smallest < 100.0
    assert split_probe_continuity(dates, close, date(2030, 1, 1)) is None  # date absent
    assert split_probe_continuity(dates[:1], close[:1], dates[0]) is None  # no predecessor


def test_split_probe_ignores_nonpositive_closes() -> None:
    dates = _days(4)
    assert split_probe_continuity(dates, [10.0, 0.0, 10.0, 11.0], dates[2]) is None
    assert split_probe_continuity(dates, [10.0, 0.0, 10.0, 11.0], dates[3]) == 100.0


# --- item 2: Adj. Close -----------------------------------------------------------------------


def test_reconstruction_hand_example() -> None:
    # 100, 100, 100 with a dividend of 1 on row 1: factor 1 - 1/100 = 0.99 applies to row 0 only
    adj, used, zero, unusable = reconstruct_adj_close([100.0, 100.0, 100.0], [None, 1.0, None])
    assert adj == pytest.approx([99.0, 100.0, 100.0])
    assert (used, zero, unusable) == (1, 0, 0)


def test_reconstruction_two_dividends_compound() -> None:
    adj, used, _, _ = reconstruct_adj_close([100.0, 50.0, 25.0, 25.0], [None, 5.0, 2.5, None])
    # factors: row1 = 1 - 5/100 = 0.95, row2 = 1 - 2.5/50 = 0.95
    assert used == 2
    assert adj[3] == pytest.approx(25.0)
    assert adj[2] == pytest.approx(25.0)  # the dividend at row 2 adjusts rows 0 and 1
    assert adj[1] == pytest.approx(50.0 * 0.95)
    assert adj[0] == pytest.approx(100.0 * 0.95 * 0.95)


def test_zero_and_unusable_dividends_are_counted_not_applied() -> None:
    close = [10.0, 10.0, 10.0, 10.0]
    adj, used, zero, unusable = reconstruct_adj_close(close, [3.0, 0.0, 10.0, -1.0])
    assert adj == close  # nothing applied
    assert (used, zero, unusable) == (0, 1, 3)  # first row, not below prior close, negative


def test_reconstruction_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="same length"):
        reconstruct_adj_close([1.0, 2.0], [None])


def test_compare_exact_match_after_scale() -> None:
    close = [100.0, 100.0, 100.0, 100.0]
    dividend = [None, 1.0, None, 2.0]
    adj, *_ = reconstruct_adj_close(close, dividend)
    vendor = [a * 0.97 for a in adj]  # the vendor series anchored later: one constant scale
    cmp_ = compare_adj_close(_days(4), close, dividend, vendor)
    assert cmp_.scale == pytest.approx(0.97)
    assert cmp_.max_abs_dev == pytest.approx(0.0, abs=1e-9)
    assert cmp_.max_rel_dev == pytest.approx(0.0, abs=1e-12)
    assert cmp_.n_dividend_events_used == 2
    assert cmp_.last_row_vendor_over_close == pytest.approx(0.97)
    assert cmp_.max_ratio_step_rel == pytest.approx(0.0, abs=1e-12)
    assert cmp_.max_dividend_over_prior_close == pytest.approx(0.02)


def test_compare_flags_a_vendor_adjustment_the_rule_does_not_reproduce() -> None:
    # a large "dividend" (spin-off) listed in Dividend that the vendor series does not follow
    close = [100.0] * 6
    dividend: list[float | None] = [None, None, None, 17.0, None, None]
    vendor = [100.0] * 6  # the vendor did not adjust for it
    dates = _days(6)
    cmp_ = compare_adj_close(dates, close, dividend, vendor)
    assert cmp_.max_ratio_step_rel == pytest.approx(0.17)
    assert cmp_.max_ratio_step_date == dates[3]
    assert cmp_.max_dividend_over_prior_close == pytest.approx(0.17)
    assert cmp_.max_abs_dev > 1.0


def test_compare_without_dividends_is_the_identity_scale() -> None:
    cmp_ = compare_adj_close(_days(3), [10.0, 11.0, 12.0], [None, None, None], [10.0, 11.0, 12.0])
    assert cmp_.scale == pytest.approx(1.0)
    assert cmp_.max_abs_dev == 0.0
    assert cmp_.max_ratio_step_date is None


def test_compare_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="same length"):
        compare_adj_close(_days(2), [1.0, 2.0], [None, None], [1.0])
    with pytest.raises(ValueError, match="no usable"):
        compare_adj_close(_days(2), [0.0, 0.0], [None, None], [0.0, 0.0])


# --- item 3: share counts ---------------------------------------------------------------------


def _bars(shares: list[int | None], close: list[float]) -> pl.DataFrame:
    n = len(shares)
    return pl.DataFrame(
        {
            "SimFinId": [1] * n,
            "Date": _days(n),
            "Close": close,
            "Open": close,
            "High": close,
            "Low": close,
            "Adj. Close": close,
            "Shares Outstanding": shares,
            "quote_status": ["ok"] * n,
        },
        schema_overrides={"Shares Outstanding": pl.Int64},
    )


def test_share_count_profile_buckets_and_continuity() -> None:
    shares = [100, 100, 210, 210, 90, None, 90, 5, 5, 11]
    close = [10.0, 10.0, 10.1, 10.0, 10.0, 10.0, 10.0, 10.0, 5.0, 5.0]
    profile = share_count_change_profile(_bars(shares, close))
    assert profile.rows == 10
    assert profile.null_rows == 1
    assert profile.ids_with_any_value == 1
    assert profile.ids_with_change == 1
    # changes: 100->210 (2.1), 210->90 (0.43), 90->5 (0.056), 5->11 (2.2); the null row is skipped
    assert profile.change_events == 4
    assert profile.ratio_buckets == {
        "lt_0.5": 2,
        "0.5_to_0.9": 0,
        "0.9_to_1.1": 0,
        "1.1_to_2": 0,
        "ge_2": 2,
    }
    # all four are large (<0.5 or >=2); the price was within a factor of two on every such day
    assert profile.large_changes_with_continuous_price == 4


def test_a_price_that_moves_with_the_change_is_not_continuous() -> None:
    shares = [100, 300]
    close = [30.0, 10.0]  # the price falls to a third: a split-like move, not "continuous"
    assert share_count_change_profile(_bars(shares, close)).large_changes_with_continuous_price == 0


def test_missing_quotes_do_not_enter_the_profile() -> None:
    bars = _bars([100, 300], [10.0, 10.0]).with_columns(quote_status=pl.Series(["ok", "missing"]))
    profile = share_count_change_profile(bars)
    assert profile.change_events == 1  # the share change is real data, whatever the quote
    assert profile.large_changes_with_continuous_price == 0  # no usable price to call it continuous
