"""D41 raw-close reconstruction: raw = Close x cumulative factor, band 0.005 x factor."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import polars as pl
import pytest

from aiquant.equity.corporate_actions import (
    CENT_HALF_WIDTH_USD,
    RAW_CLOSE_SCHEMA,
    detect_splits,
    price_screen_status,
    reconstruct_raw_close,
)

from .conftest import Synthetic, frame_from

K = 20
SeriesFactory = Callable[..., Synthetic]


def _rebuild(syn: Synthetic) -> pl.DataFrame:
    return reconstruct_raw_close(syn.frame, detect_splits(syn.frame, min_run=K))


def _assert_within_band(raw: pl.DataFrame, syn: Synthetic) -> int:
    """Every row not flagged ``split_date_uncertain`` rebuilds the true raw close within the band.

    A flagged row (after the true split, before the detected break) may carry a factor that is too
    large; the factor actually applied is then an upper bound of the true one and the true factor
    reproduces the raw close within ITS band. Returns the number of flagged rows.
    """
    flagged = 0
    for i, row in enumerate(raw.iter_rows(named=True)):
        truth = syn.raw_close_cents[i] / 100.0
        applied = row["cumulative_split_factor"]
        assert row["raw_close_band"] == pytest.approx(CENT_HALF_WIDTH_USD * applied)
        if row["split_date_uncertain"]:
            flagged += 1
            true_factor = syn.cum_factor[i]
            assert true_factor <= applied
            assert (
                abs(syn.adj_close[i] * true_factor - truth)
                <= CENT_HALF_WIDTH_USD * true_factor + 1e-9
            )
        else:
            assert abs(row["raw_close"] - truth) <= row["raw_close_band"] + 1e-9
    return flagged


def test_single_split_rebuilds_the_raw_close_within_the_cent_band(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    raw = _rebuild(syn)
    assert dict(raw.schema) == RAW_CLOSE_SCHEMA
    assert raw["raw_close_status"].to_list() == ["ok"] * 160
    _assert_within_band(raw, syn)
    # the factor applied is the cumulative factor of the splits AFTER the row
    detected = detect_splits(syn.frame, min_run=K).events["effective_date"][0]
    factors = dict(
        zip(raw["Date"].to_list(), raw["cumulative_split_factor"].to_list(), strict=True)
    )
    assert all(f == 5 for d, f in factors.items() if d < detected)
    assert all(f == 1 for d, f in factors.items() if d >= detected)


def test_two_splits_apply_the_cumulative_factor(series: SeriesFactory) -> None:
    syn = series(n=260, splits=[(80, 2), (170, 3)], seed=9)
    raw = _rebuild(syn)
    events = detect_splits(syn.frame, min_run=K).events["effective_date"].to_list()
    by_date = dict(
        zip(raw["Date"].to_list(), raw["cumulative_split_factor"].to_list(), strict=True)
    )
    for d, factor in by_date.items():
        expected = 6 if d < events[0] else 3 if d < events[1] else 1
        assert factor == expected
    _assert_within_band(raw, syn)


def test_post_export_factor_applies_to_every_row_and_is_flagged(series: SeriesFactory) -> None:
    syn = series(n=120, post_export_factor=4, seed=2)
    raw = _rebuild(syn)
    assert set(raw["cumulative_split_factor"].to_list()) == {4}
    assert raw["includes_post_export_factor"].all()
    assert _assert_within_band(raw, syn) == 0


def test_rows_in_the_date_uncertainty_tail_are_flagged(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 2)], seed=11)
    detection = detect_splits(syn.frame, min_run=K)
    event = detection.event_objects[0]
    raw = _rebuild(syn)
    flagged = raw.filter(pl.col("split_date_uncertain"))["Date"].to_list()
    assert flagged
    assert min(flagged) == event.uncertain_from_date
    assert max(flagged) < event.effective_date  # type: ignore[operator]
    assert len(flagged) <= event.date_uncertainty_rows  # type: ignore[operator]


def test_no_split_means_factor_one_and_the_close_itself(series: SeriesFactory) -> None:
    syn = series(n=120, seed=5)
    raw = _rebuild(syn)
    assert set(raw["cumulative_split_factor"].to_list()) == {1}
    assert raw["raw_close"].to_list() == syn.adj_close
    assert not raw["split_date_uncertain"].any()
    assert not raw["includes_post_export_factor"].any()


def test_a_missing_quote_has_no_raw_close_and_keeps_its_reason(series: SeriesFactory) -> None:
    syn = series(n=120, seed=5)
    status = ["ok"] * 120
    status[30] = "missing"
    frame = frame_from(1, "SYN", syn.dates, syn.adj_close, syn.adj_volume, status)
    raw = reconstruct_raw_close(frame, detect_splits(frame, min_run=K))
    row = raw.filter(pl.col("Date") == syn.dates[30]).row(0, named=True)
    assert row["raw_close"] is None
    assert row["raw_close_band"] is None
    assert row["cumulative_split_factor"] is None
    assert row["raw_close_status"] == "quote_missing"
    assert row["raw_close_missing_reason"] == "unknown"
    assert row["raw_close_missing_detail"] == "quote_missing"
    # missing is never zero
    assert raw["raw_close"].null_count() == 1
    assert (raw["raw_close"].drop_nulls() > 0).all()


def test_short_history_is_not_assessable_and_has_no_raw_close(series: SeriesFactory) -> None:
    syn = series(n=K - 1, seed=3)
    raw = _rebuild(syn)
    assert set(raw["raw_close_status"].to_list()) == {"splits_not_assessable"}
    assert raw["raw_close"].null_count() == K - 1
    assert set(raw["raw_close_missing_detail"].to_list()) == {"split_assessment_short_history"}


def test_rows_before_an_unsupported_pattern_have_no_raw_close() -> None:
    # reverse 1:10: the adjusted prices before the break are multiples of 10 cents
    import random

    rng = random.Random(12)  # noqa: S311
    from .conftest import business_days

    dates = business_days(140)
    close = [10 * rng.randint(150, 400) / 100.0 for _ in range(80)] + [
        rng.randint(1_500, 4_000) / 100.0 for _ in range(60)
    ]
    frame = frame_from(1, "REV", dates, close, [rng.randint(20_000, 900_000) for _ in range(140)])
    detection = detect_splits(frame, min_run=K)
    (event,) = [e for e in detection.event_objects if e.status == "unsupported_split_pattern"]
    raw = reconstruct_raw_close(frame, detection)
    cutoff = event.effective_date
    assert cutoff is not None
    before = raw.filter(pl.col("Date") < cutoff)
    after = raw.filter(pl.col("Date") >= cutoff)
    assert set(before["raw_close_status"].to_list()) == {"unsupported_split_pattern"}
    assert before["raw_close"].null_count() == before.height
    assert set(before["raw_close_missing_reason"].to_list()) == {"unknown"}
    assert set(after["raw_close_status"].to_list()) == {"ok"}
    assert after["raw_close"].to_list() == close[before.height :]


def test_reconstruction_never_touches_the_adjusted_close_column(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    before = syn.frame.clone()
    _rebuild(syn)
    assert syn.frame.equals(before)


@pytest.mark.parametrize(
    ("raw", "band", "expected"),
    [
        (5.05, 0.05, "pass"),  # 5.00 .. 5.10: the whole band is at or above $5
        (5.00, 0.00, "pass"),
        (4.95, 0.05, "straddles"),  # band reaches exactly $5.00 from below
        (5.00, 0.05, "straddles"),
        (4.90, 0.05, "fail"),  # 4.85 .. 4.95
        (None, 0.05, "missing"),
        (5.0, None, "missing"),
    ],
)
def test_price_screen_status(raw: float | None, band: float | None, expected: str) -> None:
    assert price_screen_status(raw, band) == expected


def test_price_screen_threshold_is_the_guide_value_and_overridable() -> None:
    assert price_screen_status(10.0, 0.0, 10.0) == "pass"
    assert price_screen_status(9.99, 0.0, 10.0) == "fail"


def test_dates_are_the_input_dates(series: SeriesFactory) -> None:
    syn = series(n=60, seed=5)
    raw = _rebuild(syn)
    assert raw["Date"].to_list() == syn.dates
    assert raw["Date"].dtype == pl.Date
    assert isinstance(raw["Date"][0], date)


def test_vectorized_price_screen_equals_the_scalar_rule() -> None:
    from aiquant.equity.corporate_actions import price_screen_expr

    cases = [
        (5.05, 0.05),
        (5.00, 0.00),
        (4.95, 0.05),
        (5.00, 0.05),
        (4.90, 0.05),
        (None, 0.05),
        (5.0, None),
        (250.0, 0.25),
        (0.04, 0.005),
    ]
    frame = pl.DataFrame(
        {"raw": [c[0] for c in cases], "band": [c[1] for c in cases]},
        schema={"raw": pl.Float64, "band": pl.Float64},
    )
    got = frame.select(s=price_screen_expr(pl.col("raw"), pl.col("band")))["s"].to_list()
    assert got == [price_screen_status(r, b) for r, b in cases]
