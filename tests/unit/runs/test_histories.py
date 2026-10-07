"""Month-end TR histories and daily observations from bar rows."""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import polars as pl
import pytest

from aiquant.calendar import nyse
from aiquant.factors.months import month_ordinal
from aiquant.factors.tr_index import MissingMonth
from aiquant.runs.errors import InvariantViolationError
from aiquant.runs.histories import BarRow, daily_observations, iter_security_rows, month_end_history
from aiquant.storage.reasons import MissingReason

START = date(2024, 1, 2)
JAN, FEB, MAR, APR = (month_ordinal(2024, m) for m in (1, 2, 3, 4))
JAN_END, FEB_END, MAR_END = date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 28)


def ok(day: date, close: float, dividend: float | None = None, volume: int = 10) -> BarRow:
    return (day, close, volume, dividend, "ok", None)


def missing(day: date, reason: str | None, volume: int = 0) -> BarRow:
    return (day, 0.0, volume, None, "missing", reason)


def history(rows: list[BarRow], months: list[int]) -> dict[int, Fraction | MissingMonth]:
    return month_end_history("X", rows, months, history_start=START)


def test_levels_chain_with_dividends_and_exact_decimals() -> None:
    rows = [
        ok(JAN_END, 10.1),
        ok(date(2024, 2, 15), 11.0, dividend=0.2),
        ok(FEB_END, 10.5),
        ok(MAR_END, 12.6),
    ]
    levels = history(rows, [JAN, FEB, MAR])
    assert levels[JAN] == 1
    # (P_end + D)/P_start: the dividend of the calendar month is added once, no reinvestment (P1)
    assert levels[FEB] == Fraction(21, 2) / Fraction(101, 10) * 1 + Fraction(1, 5) / Fraction(
        101, 10
    )
    assert levels[MAR] == levels[FEB] * (Fraction(126, 10) / Fraction(21, 2))


def test_a_missing_month_end_has_a_reason_and_restarts_the_chain() -> None:
    rows = [ok(JAN_END, 10.0), missing(FEB_END, "no_trade"), ok(MAR_END, 20.0)]
    levels = history(rows, [JAN, FEB, MAR])
    assert levels[FEB] == MissingMonth(MissingReason.NO_TRADE)
    assert levels[MAR] == 1  # a gap restarts the chain at the base level, nothing is bridged


def test_zero_ohlc_with_positive_volume_keeps_the_wp4_reason() -> None:
    rows = [ok(JAN_END, 10.0), missing(FEB_END, "unknown", volume=5000)]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.UNKNOWN)
    rows = [ok(JAN_END, 10.0), missing(FEB_END, None)]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.UNKNOWN)


def test_absent_month_ends_pre_listing_unknown_and_terminated() -> None:
    # first row in March: January and February are before the first row (pre_listing); April has no
    # row after the last row (terminated, D78 U-R4); an interior absent month-end is unknown
    rows = [ok(date(2024, 3, 1), 5.0), ok(MAR_END, 6.0), ok(date(2024, 5, 2), 7.0)]
    levels = history(rows, [JAN, FEB, MAR, APR, month_ordinal(2024, 5)])
    assert levels[JAN] == MissingMonth(MissingReason.PRE_LISTING)
    assert levels[FEB] == MissingMonth(MissingReason.PRE_LISTING)
    assert levels[MAR] == 1
    assert levels[APR] == MissingMonth(MissingReason.UNKNOWN)  # interior: a row exists later
    # 05-31 lies after the last row (05-02): terminated, unverified (D78 U-R4)
    assert levels[month_ordinal(2024, 5)] == MissingMonth(MissingReason.TERMINATED)
    ended = history([ok(JAN_END, 10.0)], [JAN, FEB])
    assert ended[FEB] == MissingMonth(MissingReason.TERMINATED)
    nothing = history([], [JAN])
    assert nothing[JAN] == MissingMonth(MissingReason.PRE_LISTING)


def test_before_the_export_start_is_unknown() -> None:
    early = date(2023, 12, 29)
    levels = month_end_history(
        "X", [ok(JAN_END, 10.0)], [month_ordinal(2023, 12), JAN], history_start=JAN_END
    )
    assert early < JAN_END
    assert levels[month_ordinal(2023, 12)] == MissingMonth(MissingReason.UNKNOWN)


def test_an_ok_row_without_a_close_is_schema_error_not_zero() -> None:
    rows: list[BarRow] = [ok(JAN_END, 10.0), (FEB_END, None, 10, None, "ok", None)]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.SCHEMA_ERROR)


def test_non_finite_and_negative_values_make_the_month_missing() -> None:
    rows = [ok(JAN_END, 10.0), ok(FEB_END, float("nan"))]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.SCHEMA_ERROR)
    rows = [ok(JAN_END, 10.0), ok(date(2024, 2, 15), 10.0, dividend=-1.0), ok(FEB_END, 11.0)]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.SCHEMA_ERROR)
    rows = [
        ok(JAN_END, 10.0),
        ok(date(2024, 2, 15), 10.0, dividend=float("inf")),
        ok(FEB_END, 11.0),
    ]
    assert history(rows, [JAN, FEB])[FEB] == MissingMonth(MissingReason.SCHEMA_ERROR)


def test_a_dividend_on_a_missing_quote_row_still_counts_in_its_month() -> None:
    rows = [
        ok(JAN_END, 10.0),
        (date(2024, 2, 15), 0.0, 0, 0.5, "missing", "no_trade"),
        ok(FEB_END, 10.0),
    ]
    assert history(rows, [JAN, FEB])[FEB] == 1 + Fraction(1, 20)


def test_an_unknown_missing_reason_is_an_invariant_violation() -> None:
    with pytest.raises(InvariantViolationError, match="unknown missing_reason"):
        history([ok(JAN_END, 10.0), missing(FEB_END, "mystery")], [JAN, FEB])


def _bars() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "SimFinId": [2, 1, 1, 2],
            "Date": [date(2024, 1, 3), date(2024, 1, 3), date(2024, 1, 2), date(2024, 1, 2)],
            "Close": [1.0, 2.0, 3.0, 4.0],
            "Volume": [1, 2, 3, 4],
            "Dividend": [None, None, 0.1, None],
            "quote_status": ["ok"] * 4,
            "missing_reason": [None] * 4,
        },
        schema_overrides={"missing_reason": pl.Utf8, "Dividend": pl.Float64},
    )


def test_iter_security_rows_sorts_and_selects() -> None:
    out = dict(iter_security_rows(_bars(), {1, 2}))
    assert [r[0] for r in out[1]] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert out[1][0] == (date(2024, 1, 2), 3.0, 3, 0.1, "ok", None)
    only_two = dict(iter_security_rows(_bars(), [2]))
    assert list(only_two) == [2]
    assert list(dict(iter_security_rows(_bars(), [99]))) == []


def test_iter_security_rows_refuses_duplicate_keys() -> None:
    duplicated = pl.concat([_bars(), _bars().head(1)])
    with pytest.raises(InvariantViolationError, match="duplicate"):
        list(iter_security_rows(duplicated, [1, 2]))


def test_daily_observations_flag_zero_volume_as_stale_by_volume_only() -> None:
    sessions = nyse.sessions(date(2024, 1, 2), date(2024, 1, 5))
    rows = [
        ok(date(2024, 1, 2), 10.0),
        ok(date(2024, 1, 3), 10.0, volume=0),  # equal price, zero volume: stale (D64)
        ok(date(2024, 1, 4), 10.0, volume=7),  # equal price with trades: a genuine zero return
    ]
    obs = daily_observations(rows, sessions, history_start=START)
    assert obs[date(2024, 1, 2)].stale is False
    assert obs[date(2024, 1, 3)].stale is True
    assert obs[date(2024, 1, 4)].stale is False
    assert obs[date(2024, 1, 5)].close_split_adjusted is None
    assert obs[date(2024, 1, 5)].missing_reason is MissingReason.UNKNOWN
