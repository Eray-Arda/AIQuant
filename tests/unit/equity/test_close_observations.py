"""D64: normalized SimFin bars to ``CloseObservation`` (stale from Volume == 0, missing reasons)."""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import polars as pl
import pytest

from aiquant.equity.close_observations import (
    REQUIRED_COLUMNS,
    close_observations_from_bars,
    close_observations_from_rows,
)
from aiquant.factors.lowvol import CloseObservation, compute_lowvol, lowvol_window
from aiquant.factors.tr_index import PriceBasis
from aiquant.storage.reasons import MissingReason

FORMATION = date(2024, 2, 29)
WINDOW = lowvol_window(FORMATION)
SESSIONS = WINDOW.sessions  # 253 closes: the anchor and the 252 return sessions
EXPORT_START = SESSIONS[0]

# one raw row: (date, close, volume, dividend, quote_status, missing_reason)
Row = tuple[date, float | None, int | None, float | None, str, str | None]


def bar(
    day: date,
    close: float | None = 10.0,
    volume: int | None = 1_000,
    dividend: float | None = None,
    status: str = "ok",
    reason: str | None = None,
) -> Row:
    return (day, close, volume, dividend, status, reason)


def alternating_rows(**overrides: Row) -> list[Row]:
    """Closes alternating 10.0 / 11.0 with trades every session (a valid, non-zero variance)."""
    rows: list[Row] = []
    for i, day in enumerate(SESSIONS):
        close = 10.0 if i % 2 == 0 else 11.0
        rows.append(bar(day, close))
    for key, row in overrides.items():
        rows[int(key.removeprefix("i"))] = row
    return rows


def lowvol(observations: dict[date, CloseObservation]):  # type: ignore[no-untyped-def]
    return compute_lowvol(
        "simfin:1",
        observations,
        FORMATION,
        max_gap_sessions=5,
        price_basis=PriceBasis.SPLIT_ADJUSTED,
    )


# ------------------------------------------------------------------------------ usable bars
def test_usable_bar_is_an_exact_decimal_close_not_stale() -> None:
    obs = close_observations_from_rows([bar(SESSIONS[5], 10.2)], [SESSIONS[5]])[SESSIONS[5]]
    assert obs.close_split_adjusted == Fraction(51, 5)  # the vendor decimal, not the binary float
    assert obs.close_split_adjusted != Fraction(10.2)
    assert obs.stale is False
    assert obs.missing_reason is None
    assert obs.dividend_split_adjusted is None


def test_positive_volume_with_unchanged_price_is_a_genuine_valid_zero_return_p_l4() -> None:
    rows = [bar(SESSIONS[5], 10.0, 500), bar(SESSIONS[6], 10.0, 500)]
    obs = close_observations_from_rows(rows, SESSIONS[5:7])
    assert not obs[SESSIONS[6]].stale  # staleness is never inferred from equal prices


def test_volume_zero_is_stale_with_a_carried_close_d64() -> None:
    rows = [bar(SESSIONS[5], 10.0, 500), bar(SESSIONS[6], 10.0, 0), bar(SESSIONS[7], 10.5, 0)]
    obs = close_observations_from_rows(rows, SESSIONS[5:8])
    assert obs[SESSIONS[5]].stale is False
    assert obs[SESSIONS[6]].stale is True
    assert obs[SESSIONS[6]].close_split_adjusted == 10
    # the vendor volume is the evidence: a zero volume is stale even if the price moved
    assert obs[SESSIONS[7]].stale is True
    assert obs[SESSIONS[7]].close_split_adjusted == Fraction(21, 2)
    assert obs[SESSIONS[7]].missing_reason is None


def test_null_volume_gives_no_stale_flag() -> None:
    obs = close_observations_from_rows([bar(SESSIONS[5], 10.0, None)], [SESSIONS[5]])
    assert obs[SESSIONS[5]].stale is False


def test_dividend_is_passed_unchanged_on_the_close_basis() -> None:
    rows = [
        bar(SESSIONS[5], 10.0, 500, 0.25),
        bar(SESSIONS[6], 10.0, 500, None),
        bar(SESSIONS[7], 10.0, 500, 0.0),  # the vendor's cent rounding of a tiny dividend
    ]
    obs = close_observations_from_rows(rows, SESSIONS[5:8])
    assert obs[SESSIONS[5]].dividend_split_adjusted == Fraction(1, 4)
    assert obs[SESSIONS[6]].dividend_split_adjusted is None
    assert obs[SESSIONS[7]].dividend_split_adjusted == 0


def test_usable_close_of_zero_cents_is_passed_on_and_lowvol_invalidates_it() -> None:
    obs = close_observations_from_rows([bar(SESSIONS[5], 0.0, 100)], [SESSIONS[5]])
    assert obs[SESSIONS[5]].close_split_adjusted == 0
    assert obs[SESSIONS[5]].missing_reason is None


def test_non_finite_close_is_missing_schema_error_never_a_number() -> None:
    obs = close_observations_from_rows([bar(SESSIONS[5], float("nan"), 100)], [SESSIONS[5]])
    assert obs[SESSIONS[5]].close_split_adjusted is None
    assert obs[SESSIONS[5]].missing_reason is MissingReason.SCHEMA_ERROR


def test_ok_row_without_a_close_is_missing_schema_error() -> None:
    obs = close_observations_from_rows([bar(SESSIONS[5], None, 100)], [SESSIONS[5]])
    assert obs[SESSIONS[5]].close_split_adjusted is None
    assert obs[SESSIONS[5]].missing_reason is MissingReason.SCHEMA_ERROR


# ------------------------------------------------------------------------------ missing bars
def test_zero_ohlc_rows_are_missing_with_the_normalizer_reason() -> None:
    rows = [
        bar(SESSIONS[5], None, 0, None, "missing", "no_trade"),
        bar(SESSIONS[6], None, 700, None, "missing", "unknown"),
        bar(SESSIONS[7], None, 0, None, "missing", None),  # a null reason is unknown, not zero
    ]
    obs = close_observations_from_rows(rows, SESSIONS[5:8])
    assert obs[SESSIONS[5]].missing_reason is MissingReason.NO_TRADE
    assert obs[SESSIONS[6]].missing_reason is MissingReason.UNKNOWN
    assert obs[SESSIONS[7]].missing_reason is MissingReason.UNKNOWN
    for day in SESSIONS[5:8]:
        assert obs[day].close_split_adjusted is None  # never a price, never 0
        assert obs[day].stale is False


def test_a_dividend_next_to_a_missing_bar_is_kept_when_finite() -> None:
    row = bar(SESSIONS[5], None, 0, 0.5, "missing", "no_trade")
    obs = close_observations_from_rows([row], [SESSIONS[5]])[SESSIONS[5]]
    assert obs.dividend_split_adjusted == Fraction(1, 2)


def test_absent_sessions_pre_listing_before_the_first_row_and_unknown_after() -> None:
    first, last = SESSIONS[10], SESSIONS[20]
    rows = [bar(d, 10.0) for d in SESSIONS[10:21] if d != SESSIONS[15]]
    obs = close_observations_from_rows(rows, SESSIONS)
    assert len(obs) == len(SESSIONS)
    assert obs[SESSIONS[3]].missing_reason is MissingReason.PRE_LISTING
    assert obs[SESSIONS[15]].missing_reason is MissingReason.UNKNOWN  # interior absent row
    assert obs[SESSIONS[30]].missing_reason is MissingReason.UNKNOWN  # after the last row
    assert obs[first].close_split_adjusted == 10
    assert obs[last].close_split_adjusted == 10
    for day in (SESSIONS[3], SESSIONS[15], SESSIONS[30]):
        assert obs[day].close_split_adjusted is None


def test_sessions_before_the_export_start_are_unknown_not_pre_listing_d65() -> None:
    rows = [bar(d, 10.0) for d in SESSIONS[10:]]
    obs = close_observations_from_rows(rows, SESSIONS, history_start_session=SESSIONS[5])
    assert obs[SESSIONS[2]].missing_reason is MissingReason.UNKNOWN
    assert obs[SESSIONS[7]].missing_reason is MissingReason.PRE_LISTING


def test_rows_outside_the_requested_sessions_are_ignored() -> None:
    rows = [bar(date(2020, 1, 2), 99.0), bar(SESSIONS[5], 10.0), bar(date(2030, 1, 2), 77.0)]
    obs = close_observations_from_rows(rows, SESSIONS[5:7])
    assert set(obs) == set(SESSIONS[5:7])
    assert obs[SESSIONS[6]].missing_reason is MissingReason.UNKNOWN  # after the last known row


# ------------------------------------------------------------------------------ input errors
def test_malformed_rows_raise_never_guessed() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        close_observations_from_rows([bar(SESSIONS[5]), bar(SESSIONS[5])], SESSIONS[5:6])
    with pytest.raises(ValueError, match="quote_status"):
        close_observations_from_rows([bar(SESSIONS[5], status="stale")], SESSIONS[5:6])
    with pytest.raises(ValueError, match="missing_reason"):
        close_observations_from_rows([bar(SESSIONS[5], reason="no_trade")], SESSIONS[5:6])
    with pytest.raises(ValueError, match="volume"):
        close_observations_from_rows([bar(SESSIONS[5], volume=-1)], SESSIONS[5:6])
    with pytest.raises(ValueError, match="made_up"):
        close_observations_from_rows(
            [bar(SESSIONS[5], None, 0, None, "missing", "made_up")], SESSIONS[5:6]
        )


# ------------------------------------------------------------------------------ frame level
def frame(rows_by_id: dict[int, list[Row]]) -> pl.DataFrame:
    records = [
        {
            "SimFinId": sid,
            "Date": day,
            "Close": close,
            "Volume": volume,
            "Dividend": dividend,
            "quote_status": status,
            "missing_reason": reason,
        }
        for sid, rows in rows_by_id.items()
        for day, close, volume, dividend, status, reason in rows
    ]
    return pl.DataFrame(
        records,
        schema={
            "SimFinId": pl.Int64,
            "Date": pl.Date,
            "Close": pl.Float64,
            "Volume": pl.Int64,
            "Dividend": pl.Float64,
            "quote_status": pl.Utf8,
            "missing_reason": pl.Utf8,
        },
    )


def test_frame_conversion_groups_by_security_and_is_order_independent() -> None:
    rows_a = alternating_rows()
    rows_b = [bar(d, 20.0, 5) for d in SESSIONS[100:]]
    base = frame({1: rows_a, 2: rows_b})
    shuffled = base.sample(fraction=1.0, shuffle=True, seed=7)
    left = close_observations_from_bars(base, SESSIONS, history_start_session=EXPORT_START)
    right = close_observations_from_bars(shuffled, SESSIONS, history_start_session=EXPORT_START)
    assert left == right
    assert sorted(left) == [1, 2]
    assert left[2][SESSIONS[0]].missing_reason is MissingReason.PRE_LISTING
    assert left[1][SESSIONS[0]].close_split_adjusted == 10


def test_frame_conversion_needs_the_columns() -> None:
    base = frame({1: [bar(SESSIONS[0])]})
    for column in REQUIRED_COLUMNS:
        with pytest.raises(ValueError, match="lacks columns"):
            close_observations_from_bars(base.drop(column), SESSIONS)
    # the extra normalizer columns are not needed and not read
    extra = base.with_columns(pl.lit("x").alias("Ticker"))
    assert close_observations_from_bars(extra, SESSIONS[:1]).keys() == {1}


def test_security_without_rows_is_absent_from_the_result() -> None:
    assert close_observations_from_bars(frame({}).clear(), SESSIONS) == {}


# ------------------------------------------------------------------------------ end to end (P-L3)
def test_stale_bar_invalidates_its_slot_and_the_next_in_the_low_volatility_signal() -> None:
    clean = lowvol(close_observations_from_rows(alternating_rows(), SESSIONS))
    assert clean.valid_observation_count == 252
    assert clean.eligible

    # one session with reported Volume == 0 in the interior of the window
    stale_rows = alternating_rows(i100=bar(SESSIONS[100], 10.0, 0))
    stale = lowvol(close_observations_from_rows(stale_rows, SESSIONS))
    assert stale.valid_observation_count == 250  # P-L3: its own slot and the next
    assert stale.invalid_return_count == 2
    assert [run.length for run in stale.gap_runs] == [2]
    assert stale.eligible  # a gap of 2 is within max_gap_sessions = 5
    assert stale.variance_annualised != clean.variance_annualised

    # the same carried price WITH a trade is a genuine zero return and stays valid
    traded = alternating_rows(i100=bar(SESSIONS[100], 11.0, 1))  # equal to the previous close 11.0
    genuine = lowvol(close_observations_from_rows(traded, SESSIONS))
    assert genuine.valid_observation_count == 252


def test_zero_ohlc_missing_bar_is_not_a_zero_return_in_the_signal() -> None:
    rows = alternating_rows(i100=bar(SESSIONS[100], None, 0, None, "missing", "no_trade"))
    result = lowvol(close_observations_from_rows(rows, SESSIONS))
    assert result.valid_observation_count == 250
    assert result.invalid_return_count == 2


def test_gap_longer_than_the_maximum_excludes_with_the_data_reason() -> None:
    rows = alternating_rows()
    for i in range(100, 106):  # six consecutive zero-volume sessions: a gap of seven slots
        rows[i] = bar(SESSIONS[i], 11.0, 0)
    result = lowvol(close_observations_from_rows(rows, SESSIONS))
    assert not result.eligible
    assert result.reason_code is MissingReason.NO_TRADE


def test_isolated_stale_pattern_valid_count_matches_the_p_l3_rule() -> None:
    stale_positions = list(range(9, 253, 21))  # isolated closes, never adjacent
    rows = alternating_rows()
    for i in stale_positions:
        rows[i] = bar(SESSIONS[i], float(rows[i][1] or 0), 0)
    result = lowvol(close_observations_from_rows(rows, SESSIONS))
    # an isolated stale close at index i invalidates the slots of i and i + 1 (i + 1 <= 252)
    expected_invalid = len(
        {j for i in stale_positions for j in (i, i + 1) if 1 <= j <= 252}  # slot index 1..252
    )
    assert result.invalid_return_count == expected_invalid
    assert result.valid_observation_count == 252 - expected_invalid
