"""D41 split detection from adjusted-volume divisibility (synthetic, fictional values).

The generator in ``conftest.py`` builds vendor-style series: adjusted volume = raw volume x the
cumulative factor of the splits still to come, adjusted close = raw price / factor in cents.
All series use ``min_run=20`` to stay short; the production default is 60.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from datetime import date

import polars as pl
import pytest

from aiquant.equity.corporate_actions import (
    DATE_UNCERTAINTY_ALPHA,
    MIN_DIVISIBLE_RUN,
    SPLIT_EVENT_SCHEMA,
    SecuritySplits,
    detect_security_splits,
    detect_splits,
    divisibility_false_positive_profile,
)

from .conftest import Synthetic, business_days, frame_from

K = 20
SeriesFactory = Callable[..., Synthetic]


def _detect(syn: Synthetic, *, min_run: int = K) -> SecuritySplits:
    return detect_security_splits(
        1, "SYN", syn.dates, syn.adj_close, syn.adj_volume, min_run=min_run
    )


def _first_non_divisible(syn: Synthetic, start: int, factor: int) -> int:
    return next(i for i in range(start, len(syn.dates)) if syn.adj_volume[i] % factor)


def test_default_minimum_run_is_the_documented_engineering_default() -> None:
    assert MIN_DIVISIBLE_RUN == 60
    assert math.isclose(DATE_UNCERTAINTY_ALPHA, 1e-3)


def test_single_forward_split_is_detected_with_factor_and_date(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    result = _detect(syn)
    assert result.assessable
    assert len(result.events) == 1
    event = result.events[0]
    assert event.status == "accepted"
    assert event.event_kind == "forward_split"
    assert event.factor == 5
    assert (event.cum_factor_before, event.cum_factor_after) == (5, 1)
    # the first post-split row that breaks divisibility is the detected date (upper bound)
    assert event.effective_date == syn.dates[_first_non_divisible(syn, 90, 5)]
    assert syn.dates[90] <= event.effective_date
    assert event.pre_run_rows == 90 + (_first_non_divisible(syn, 90, 5) - 90)
    assert event.post_window_rows == K
    assert event.post_window_gcd == 1
    assert event.post_window_non_divisible_rows is not None
    assert event.log10_p_chance_pre_run == pytest.approx(-event.pre_run_rows * math.log10(5))
    assert event.p_effective_date_earlier == pytest.approx(1 / 5)
    assert event.close_n_fold_step is False
    assert event.close_min_ratio_in_window is not None
    assert event.close_min_ratio_in_window > 0.9  # the adjusted close is continuous


def test_date_uncertainty_rows_follow_the_chance_of_divisible_post_rows(
    series: SeriesFactory,
) -> None:
    for factor, expected in ((2, 10), (3, 7), (10, 3), (50, 2)):
        syn = series(n=160, splits=[(90, factor)], seed=3)
        event = _detect(syn).events[0]
        assert event.date_uncertainty_rows == expected
        assert factor**-expected <= DATE_UNCERTAINTY_ALPHA < factor ** -(expected - 1)
        assert event.uncertain_from_date is not None
        assert event.uncertain_from_date <= event.effective_date  # type: ignore[operator]


def test_series_without_a_split_has_no_events(series: SeriesFactory) -> None:
    syn = series(n=200, seed=5)
    result = _detect(syn)
    assert result.assessable
    assert result.events == ()


def test_two_splits_give_cumulative_factors(series: SeriesFactory) -> None:
    syn = series(n=260, splits=[(80, 2), (170, 3)], seed=9)
    events = _detect(syn).events
    assert [(e.status, e.factor, e.cum_factor_before, e.cum_factor_after) for e in events] == [
        ("accepted", 2, 6, 3),
        ("accepted", 3, 3, 1),
    ]
    assert events[0].effective_date is not None
    assert events[1].effective_date is not None
    assert events[0].effective_date < events[1].effective_date


def test_post_export_split_is_an_undated_terminal_factor(series: SeriesFactory) -> None:
    syn = series(n=120, post_export_factor=4, seed=2)
    (event,) = _detect(syn).events
    assert event.event_kind == "post_export_split"
    assert event.status == "accepted"
    assert event.effective_date is None
    assert event.effective_date_basis == "after_export_last_date_undated"
    assert (event.factor, event.cum_factor_before, event.cum_factor_after) == (4, 4, 1)


def test_split_followed_by_a_post_export_split_chains(series: SeriesFactory) -> None:
    syn = series(n=200, splits=[(100, 2)], post_export_factor=3, seed=21)
    events = _detect(syn).events
    assert [(e.event_kind, e.factor, e.cum_factor_before, e.cum_factor_after) for e in events] == [
        ("forward_split", 2, 6, 3),
        ("post_export_split", 3, 3, 1),
    ]


def test_unadjusted_close_with_a_split_is_flagged_not_accepted(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 4)], seed=14, adjust_close=False)
    assert _first_non_divisible(syn, 90, 4) == 90  # the break row is the split row itself
    (event,) = _detect(syn).events
    assert event.status == "unsupported_split_pattern"
    assert event.unsupported_reason == "close_n_fold_step"
    assert event.close_n_fold_step is True
    assert event.close_min_ratio_in_window is not None
    assert event.close_min_ratio_in_window * event.close_min_ratio_in_window * 4 <= 1.0


def test_round_lot_factor_is_ambiguous_not_a_split() -> None:
    rng = random.Random(4)  # noqa: S311
    dates = business_days(120)
    volume = [100 * rng.randint(30, 900) for _ in range(70)] + [
        rng.randint(3_000, 90_000) for _ in range(50)
    ]
    result = detect_security_splits(1, "LOT", dates, [10.0] * 120, volume, min_run=K)
    (event,) = result.events
    assert event.status == "unsupported_split_pattern"
    assert event.unsupported_reason == "round_lot_ambiguous"
    assert event.factor == 100


def test_too_few_rows_after_the_break_is_unsupported(series: SeriesFactory) -> None:
    syn = series(n=120, splits=[(105, 5)], seed=17)
    start = _first_non_divisible(syn, 105, 5)
    assert len(syn.dates) - start < K
    (event,) = _detect(syn).events
    assert event.status == "unsupported_split_pattern"
    assert event.unsupported_reason == "insufficient_post_window"
    assert event.post_window_rows == len(syn.dates) - start


def test_levels_going_up_over_time_is_unsupported() -> None:
    rng = random.Random(8)  # noqa: S311
    dates = business_days(180)
    odd = [rng.randrange(20_001, 900_001, 2) for _ in range(70)]
    even = [2 * rng.randint(10_000, 450_000) for _ in range(60)]
    after = [rng.randint(20_000, 900_000) for _ in range(50)]
    result = detect_security_splits(1, "UP", dates, [10.0] * 180, odd + even + after, min_run=K)
    assert [(e.status, e.unsupported_reason) for e in result.events] == [
        ("unsupported_split_pattern", "level_increase")
    ]
    assert (
        result.events[0].effective_date
        == dates[130 + next(i for i, v in enumerate(after) if v % 2)]
    )


def test_post_window_that_stays_divisible_is_not_a_split() -> None:
    rng = random.Random(6)  # noqa: S311
    dates = business_days(170)
    even = [2 * rng.randint(10_000, 450_000) for _ in range(80)]
    # after the break (one odd row) 97 rows in 100 are still even: divisibility is a trait of the
    # series, not a split
    after = [rng.randrange(20_001, 900_001, 2)] + [
        rng.randrange(20_001, 900_001, 2)
        if rng.random() < 0.03
        else 2 * rng.randint(10_000, 450_000)
        for _ in range(89)
    ]
    result = detect_security_splits(1, "TRAIT", dates, [10.0] * 170, even + after, min_run=K)
    flagged = [e for e in result.events if e.detection_basis == "volume_divisibility"]
    assert flagged
    assert all(e.status == "unsupported_split_pattern" for e in flagged)
    assert flagged[0].unsupported_reason == "post_window_too_divisible"


def test_zero_volume_rows_carry_no_divisibility_evidence(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    volume = list(syn.adj_volume)
    for i in (10, 40, 70):  # zero is divisible by everything: it must neither extend nor break
        volume[i] = 0
    with_zero = detect_security_splits(1, "SYN", syn.dates, syn.adj_close, volume, min_run=K)
    base = _detect(syn)
    assert [e.effective_date for e in with_zero.events] == [e.effective_date for e in base.events]
    assert with_zero.events[0].pre_run_rows == base.events[0].pre_run_rows - 3


def test_short_history_is_not_assessable(series: SeriesFactory) -> None:
    syn = series(n=K - 1, seed=3)
    result = _detect(syn)
    assert not result.assessable
    assert result.events == ()
    assert result.evidence_rows == K - 1


def test_reverse_split_price_parity_is_flagged_never_used() -> None:
    rng = random.Random(12)  # noqa: S311
    dates = business_days(140)
    # a 1:10 reverse split multiplies every earlier adjusted price by 10: cents are multiples of 10
    pre = [10 * rng.randint(150, 400) / 100.0 for _ in range(80)]
    post = [rng.randint(1_500, 4_000) / 100.0 for _ in range(60)]
    volume = [rng.randint(20_000, 900_000) for _ in range(140)]
    result = detect_security_splits(1, "REV", dates, pre + post, volume, min_run=K)
    reverse = [e for e in result.events if e.detection_basis == "close_price_parity"]
    assert len(reverse) == 1
    event = reverse[0]
    assert event.status == "unsupported_split_pattern"
    assert event.event_kind == "reverse_split_signature"
    assert event.unsupported_reason == "reverse_split_price_parity"
    assert event.pre_run_gcd is not None
    assert event.pre_run_gcd % 10 == 0
    assert event.factor is None
    first_off = next(i for i in range(80, 140) if round((pre + post)[i] * 100) % event.pre_run_gcd)
    assert event.effective_date == dates[first_off]


@pytest.mark.parametrize(
    ("dates", "close", "volume", "message"),
    [
        ([date(2024, 1, 2)], [1.0, 2.0], [1], "same length"),
        ([date(2024, 1, 3), date(2024, 1, 2)], [1.0, 1.0], [1, 1], "ascending"),
        ([date(2024, 1, 2), date(2024, 1, 2)], [1.0, 1.0], [1, 1], "ascending"),
        ([date(2024, 1, 2)], [1.0], [-1], "non-negative"),
    ],
)
def test_bad_input_is_rejected(
    dates: list[date], close: list[float], volume: list[int], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        detect_security_splits(1, "X", dates, close, volume, min_run=K)


def test_min_run_below_two_is_rejected() -> None:
    with pytest.raises(ValueError, match="min_run"):
        detect_security_splits(1, "X", [date(2024, 1, 2)], [1.0], [1], min_run=1)


# --- table level -----------------------------------------------------------------------------


def _two_names(series: SeriesFactory) -> pl.DataFrame:
    split = series(simfin_id=1, ticker="SPL", n=160, splits=[(90, 5)], seed=11)
    plain = series(simfin_id=2, ticker="PLN", n=160, seed=5)
    return pl.concat([split.frame, plain.frame])


def test_detect_splits_table_schema_and_assessment(series: SeriesFactory) -> None:
    detection = detect_splits(_two_names(series), min_run=K)
    assert dict(detection.events.schema) == SPLIT_EVENT_SCHEMA
    assert detection.events.height == 1
    row = detection.events.row(0, named=True)
    assert row["security_id"] == "simfin:1"
    assert row["ticker"] == "SPL"
    assert row["factor"] == 5
    assert detection.assessment.sort("simfin_id").to_dicts() == [
        {
            "simfin_id": 1,
            "evidence_rows": 160,
            "assessable": True,
            "n_accepted": 1,
            "n_unsupported": 0,
        },
        {
            "simfin_id": 2,
            "evidence_rows": 160,
            "assessable": True,
            "n_accepted": 0,
            "n_unsupported": 0,
        },
    ]


def test_detect_splits_ignores_zero_ohlc_rows(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    frame = syn.frame.with_columns(
        quote_status=pl.when(pl.int_range(pl.len()).is_in([20, 21, 22, 60]))
        .then(pl.lit("missing"))
        .otherwise(pl.lit("ok")),
        # a missing row carries a volume that is NOT a multiple of the factor: it must not break
        # the pre-split run
        Volume=pl.when(pl.int_range(pl.len()).is_in([20, 21, 22, 60]))
        .then(pl.lit(7))
        .otherwise(pl.col("Volume")),
    )
    detection = detect_splits(frame, min_run=K)
    (event,) = detection.events.to_dicts()
    assert event["status"] == "accepted"
    assert event["factor"] == 5
    assert event["pre_run_rows"] == _first_non_divisible(syn, 90, 5) - 4


def test_detection_is_deterministic(series: SeriesFactory) -> None:
    frame = _two_names(series)
    first = detect_splits(frame, min_run=K).events
    second = detect_splits(frame.reverse(), min_run=K).events
    assert first.equals(second)


def test_false_positive_profile_counts_windows_without_a_split(series: SeriesFactory) -> None:
    detection_frame = pl.concat(
        [
            series(simfin_id=1, ticker="A", n=150, seed=1).frame,
            series(simfin_id=2, ticker="B", n=150, seed=2).frame,
            series(simfin_id=3, ticker="C", n=200, splits=[(100, 4)], seed=3).frame,
        ]
    )
    detection = detect_splits(detection_frame, min_run=K)
    profile = divisibility_false_positive_profile(detection_frame, detection, (5, 10, K, 30))
    by_k = {int(str(p["run_length"])): p for p in profile}
    # clean zones: all of A and B, and C from its (detected) split date on
    c_events = detection.events.filter(pl.col("simfin_id") == 3)
    assert c_events.height == 1
    c_start = c_events["effective_date"][0]
    c_rows = int(
        detection_frame.filter((pl.col("SimFinId") == 3) & (pl.col("Date") >= c_start)).height
    )
    for k in (5, 10, K, 30):
        expected = sum(max(0, n - k + 1) for n in (150, 150, c_rows))
        assert by_k[k]["split_free_windows"] == expected
    assert by_k[5]["false_positive_rate"] is not None
    # at and above the detection run length the count is zero by construction: only a bound
    assert by_k[K]["false_positive_rate"] is None
    assert by_k[K]["windows_with_common_factor"] == 0
    assert by_k[K]["rule_of_three_upper_bound_95"] == pytest.approx(
        3.0 / by_k[K]["split_free_windows"]
    )  # type: ignore[operator]
    assert by_k[30]["false_positive_rate"] is None


def test_false_positive_profile_rate_is_the_share_of_windows_with_a_common_factor() -> None:
    rng = random.Random(1)  # noqa: S311
    dates = business_days(60)
    # every volume of EVN is even, so every one of its windows shares the factor 2
    even_volume = [2 * rng.randint(1, 10**6) for _ in range(60)]
    odd_volume = [2 * rng.randint(1, 10**6) + 1 for _ in range(60)]
    frame = pl.concat(
        [
            frame_from(1, "EVN", dates, [5.0] * 60, even_volume),
            frame_from(2, "ODD", dates, [5.0] * 60, odd_volume),
        ]
    )
    # 60 rows are fewer than min_run=100: nothing is assessable, every row is split-free
    detection = detect_splits(frame, min_run=100)
    assert detection.events.height == 0
    (entry,) = divisibility_false_positive_profile(frame, detection, (5,))
    windows = 2 * (60 - 5 + 1)
    expected = sum(
        1
        for volume in (even_volume, odd_volume)
        for i in range(60 - 5 + 1)
        if math.gcd(*volume[i : i + 5]) >= 2
    )
    assert entry["split_free_windows"] == windows
    assert entry["windows_with_common_factor"] == expected
    assert expected >= 56
    assert entry["false_positive_rate"] == pytest.approx(expected / windows)


def test_duplicated_date_keys_are_left_out_of_the_evidence(series: SeriesFactory) -> None:
    syn = series(n=160, splits=[(90, 5)], seed=11)
    # a conflicting duplicate of one pre-split row (odd volume): ambiguous, so it must neither
    # break the run nor raise
    duplicate = syn.frame.slice(20, 1).with_columns(Volume=pl.lit(7, dtype=pl.Int64))
    frame = pl.concat([syn.frame, duplicate])
    (event,) = detect_splits(frame, min_run=K).events.to_dicts()
    assert event["status"] == "accepted"
    assert event["pre_run_rows"] == _first_non_divisible(syn, 90, 5) - 1  # row 20 is unused
