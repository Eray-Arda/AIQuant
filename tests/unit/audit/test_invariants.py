"""Domain invariants [G p.7]: each rule has a positive and a negative case."""

from __future__ import annotations

from datetime import UTC, date, datetime

import polars as pl

from aiquant.audit.invariants import (
    SAMPLE_LIMIT,
    check_availability_order,
    check_high_low,
    check_monotonic_intervals,
    check_no_zero_price_marked_ok,
    check_non_overlapping_intervals,
    check_unique_keys,
    check_volume_nonnegative,
    run_bar_invariants,
)


def _bars(**overrides: list[object]) -> pl.DataFrame:
    base: dict[str, list[object]] = {
        "SimFinId": [1, 1, 2],
        "Ticker": ["A", "A", "B"],
        "Date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 2)],
        "Open": [10.0, 10.0, 20.0],
        "High": [11.0, 11.0, 21.0],
        "Low": [9.0, 9.0, 19.0],
        "Close": [10.5, 10.5, 20.5],
        "Volume": [100, 200, 300],
        "quote_status": ["ok", "ok", "ok"],
    }
    base.update(overrides)
    return pl.DataFrame(base)


def test_clean_bars_pass_every_invariant() -> None:
    results = run_bar_invariants(_bars())
    assert [r.name for r in results] == [
        "ohlc_high",
        "ohlc_low",
        "volume_nonnegative",
        "no_zero_ohlc_marked_usable",
        "unique_simfinid_date",
        "unique_ticker_date",
    ]
    assert all(r.passed for r in results)


def test_high_below_open_or_close_is_a_violation() -> None:
    high, low = check_high_low(_bars(High=[11.0, 10.2, 21.0]))
    assert high.violations == 1
    assert high.sample_keys == ("1|2024-01-03",)
    assert low.passed
    # high below open
    high, _ = check_high_low(_bars(High=[9.9, 11.0, 21.0]))
    assert high.violations == 1


def test_low_above_open_or_close_is_a_violation() -> None:
    _, low = check_high_low(_bars(Low=[9.0, 9.0, 20.2]))
    assert low.violations == 1
    assert low.sample_keys == ("2|2024-01-02",)
    _, low = check_high_low(_bars(Low=[10.2, 9.0, 19.0]))
    assert low.violations == 1


def test_equal_high_low_boundaries_pass() -> None:
    high, low = check_high_low(_bars(High=[10.5, 10.5, 20.5], Low=[10.0, 10.0, 20.0]))
    assert high.passed
    assert low.passed


def test_ohlc_rules_ignore_missing_quotes() -> None:
    bars = _bars(
        High=[0.0, 11.0, 21.0],
        Low=[5.0, 9.0, 19.0],
        Open=[0.0, 10.0, 20.0],
        Close=[0.0, 10.5, 20.5],
        quote_status=["missing", "ok", "ok"],
    )
    high, low = check_high_low(bars)
    assert high.checked == 2
    assert high.passed
    assert low.passed  # the vendor zero row is excluded, not judged


def test_negative_or_null_volume_is_a_violation() -> None:
    assert check_volume_nonnegative(_bars(Volume=[100, -1, 300])).violations == 1
    assert check_volume_nonnegative(_bars(Volume=[100, None, 300])).violations == 1
    assert check_volume_nonnegative(_bars(Volume=[0, 0, 0])).passed  # zero volume is legal


def test_all_zero_ohlc_marked_usable_is_a_violation() -> None:
    bad = _bars(
        Open=[0.0, 10.0, 20.0],
        High=[0.0, 11.0, 21.0],
        Low=[0.0, 9.0, 19.0],
        Close=[0.0, 10.5, 20.5],
    )
    assert check_no_zero_price_marked_ok(bad).violations == 1
    flagged = bad.with_columns(quote_status=pl.Series(["missing", "ok", "ok"]))
    assert check_no_zero_price_marked_ok(flagged).passed


def test_unique_keys_detect_duplicates_and_cap_the_sample() -> None:
    dup = _bars(Date=[date(2024, 1, 2), date(2024, 1, 2), date(2024, 1, 2)], SimFinId=[1, 1, 2])
    result = check_unique_keys(dup, ("SimFinId", "Date"), "k")
    assert result.violations == 2  # the two rows of the duplicated key
    assert result.sample_keys == ("1|2024-01-02",)
    many = pl.DataFrame({"k": [str(i // 2) for i in range(200)]})
    capped = check_unique_keys(many, ("k",), "k")
    assert capped.violations == 200
    assert len(capped.sample_keys) == SAMPLE_LIMIT
    assert list(capped.sample_keys) == sorted(capped.sample_keys)
    assert check_unique_keys(_bars(), ("SimFinId", "Date"), "k").passed


def test_unique_key_treats_null_as_a_value() -> None:
    frame = pl.DataFrame({"a": [None, None, "x"]}, schema={"a": pl.Utf8})
    assert check_unique_keys(frame, ("a",), "k").violations == 2


def _intervals(rows: list[tuple[str, int, date | None, date | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "key": [r[0] for r in rows],
            "id": [r[1] for r in rows],
            "valid_from": [r[2] for r in rows],
            "valid_to": [r[3] for r in rows],
        },
        schema={"key": pl.Utf8, "id": pl.Int64, "valid_from": pl.Date, "valid_to": pl.Date},
    )


def test_monotonic_intervals() -> None:
    good = _intervals(
        [("k", 1, date(2024, 1, 1), date(2024, 1, 5)), ("k", 2, date(2024, 1, 6), date(2024, 1, 9))]
    )
    assert check_monotonic_intervals(good, "valid_from", "valid_to", ("key",), "m").passed
    inverted = _intervals([("k", 1, date(2024, 1, 5), date(2024, 1, 1))])
    result = check_monotonic_intervals(inverted, "valid_from", "valid_to", ("key",), "m")
    assert result.violations == 1
    assert result.sample_keys == ("k",)
    skipped = _intervals([("k", 1, None, None), ("k", 2, date(2024, 1, 1), date(2024, 1, 2))])
    result = check_monotonic_intervals(skipped, "valid_from", "valid_to", ("key",), "m")
    assert result.passed
    assert result.checked == 1  # the null-bound row is skipped, its absence carries a reason code


def test_non_overlapping_intervals() -> None:
    ok = _intervals(
        [("k", 1, date(2024, 1, 1), date(2024, 1, 5)), ("k", 2, date(2024, 1, 6), date(2024, 1, 9))]
    )
    assert check_non_overlapping_intervals(ok, "key", "valid_from", "valid_to", "id", "n").passed
    overlap = _intervals(
        [("k", 1, date(2024, 1, 1), date(2024, 1, 5)), ("k", 2, date(2024, 1, 5), date(2024, 1, 9))]
    )
    result = check_non_overlapping_intervals(overlap, "key", "valid_from", "valid_to", "id", "n")
    assert result.violations == 1  # closed intervals touching on one day overlap
    assert result.sample_keys == ("k",)
    other_key = _intervals(
        [("a", 1, date(2024, 1, 1), date(2024, 1, 5)), ("b", 2, date(2024, 1, 2), date(2024, 1, 9))]
    )
    assert check_non_overlapping_intervals(
        other_key, "key", "valid_from", "valid_to", "id", "n"
    ).passed
    same_id = _intervals(
        [("k", 1, date(2024, 1, 1), date(2024, 1, 5)), ("k", 1, date(2024, 1, 3), date(2024, 1, 9))]
    )
    assert check_non_overlapping_intervals(
        same_id, "key", "valid_from", "valid_to", "id", "n"
    ).passed
    null_key = _intervals(
        [("k", 1, date(2024, 1, 1), None), ("k", 2, date(2024, 1, 2), date(2024, 1, 3))]
    )
    assert check_non_overlapping_intervals(
        null_key, "key", "valid_from", "valid_to", "id", "n"
    ).passed


def test_availability_not_before_information_event() -> None:
    dt = lambda d: datetime(2024, 1, d, tzinfo=UTC)  # noqa: E731
    ok = pl.DataFrame(
        {
            "row_id": ["a", "b"],
            "event_time": [dt(1), dt(2)],
            "published_at": [dt(3), dt(3)],
            "available_at": [dt(4), dt(3)],
        }
    )
    assert check_availability_order(ok).passed
    early = ok.with_columns(available_at=pl.Series([dt(2), dt(3)]))  # before published_at
    assert check_availability_order(early).violations == 1
    before_event = ok.with_columns(
        event_time=pl.Series([dt(1), dt(9)]), published_at=pl.Series([dt(1), dt(1)])
    )
    assert check_availability_order(before_event).violations == 1


def test_results_carry_keys_and_no_vendor_values() -> None:
    result = check_high_low(_bars(High=[11.0, 10.2, 21.0]))[0].to_dict()
    text = str(result)
    assert "10.2" not in text
    assert "10.5" not in text
    assert result["passed"] is False
