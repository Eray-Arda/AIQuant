"""Usable-quote lookups, stale-mark / terminal classification, formation-close open cases."""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import polars as pl
import pytest

from aiquant.factors.discontinuity import (
    HOLDING_FLAG_CODE,
    DiscontinuityReadings,
    FlaggedSeries,
    UsableClose,
    flagged_series,
)
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import LegName
from aiquant.runs.errors import InvariantViolationError
from aiquant.runs.holding import (
    STATUS_BEYOND_DATA,
    STATUS_COUNTED,
    STATUS_UNAVAILABLE_REBALANCE,
    BarIndex,
    HoldingDiscontinuity,
    HoldingMonthEvents,
    classify_holding_discontinuity,
    classify_holding_month,
    no_valid_formation_close,
)

JAN, FEB = month_ordinal(2024, 1), month_ordinal(2024, 2)
FEB_END = date(2024, 2, 29)
LAST = date(2024, 3, 15)


def frame(rows: list[tuple[str, date, float | None, str, float | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "security_id": [r[0] for r in rows],
            "Date": [r[1] for r in rows],
            "Close": [r[2] for r in rows],
            "quote_status": [r[3] for r in rows],
            "Dividend": [r[4] for r in rows],
        },
        schema={
            "security_id": pl.Utf8,
            "Date": pl.Date,
            "Close": pl.Float64,
            "quote_status": pl.Utf8,
            "Dividend": pl.Float64,
        },
    )


BARS = frame(
    [
        # REG quotes at the holding month-end; STALE is missing there but quotes later (halt);
        # TERM stops before it; GONE has a zero-OHLC row at the month-end and nothing later
        ("REG", date(2024, 1, 31), 10.0, "ok", None),
        ("REG", FEB_END, 11.0, "ok", 0.1),
        ("REG", date(2024, 3, 15), 12.0, "ok", None),
        ("STALE", date(2024, 1, 31), 10.0, "ok", None),
        ("STALE", FEB_END, 0.0, "missing", None),
        ("STALE", date(2024, 3, 1), 9.0, "ok", None),
        ("TERM", date(2024, 1, 31), 10.0, "ok", None),
        ("TERM", date(2024, 2, 16), 8.0, "ok", 0.3),
        ("GONE", date(2024, 1, 31), 10.0, "ok", None),
        ("GONE", FEB_END, 0.0, "missing", None),
        ("ZERO", date(2024, 1, 31), 0.0, "ok", None),  # a usable close of 0.00 is not positive
        ("NOCLOSE", date(2024, 1, 31), None, "ok", None),  # an ok row without a close is not usable
    ]
)


def test_bar_index_lookups() -> None:
    index = BarIndex(BARS)
    assert index.usable_names_on(FEB_END) == frozenset({"REG"})
    assert index.usable_names_on(FEB_END) is index.usable_names_on(FEB_END)  # cached
    assert index.usable_names_on(date(2024, 1, 31)) == frozenset(
        {"REG", "STALE", "TERM", "GONE", "ZERO"}
    )
    assert index.positive_close_names_on(date(2024, 1, 31)) == frozenset(
        {"REG", "STALE", "TERM", "GONE"}
    )
    assert index.positive_close_names_on(date(2024, 1, 31)) is index.positive_close_names_on(
        date(2024, 1, 31)
    )
    assert index.last_usable_date("STALE") == date(2024, 3, 1)
    assert index.last_usable_date("GONE") == date(2024, 1, 31)
    assert index.last_usable_date("NOBODY") is None
    assert index.last_row_date("GONE") == FEB_END
    assert index.last_row_date("NOBODY") is None


def test_usable_session_counts_keep_zeros_and_ignore_empty_ranges() -> None:
    index = BarIndex(BARS)
    counts = index.usable_session_counts({"REG", "STALE", "GONE", "NOBODY"}, FEB_END, LAST)
    assert counts == {"GONE": 0, "NOBODY": 0, "REG": 2, "STALE": 1}
    assert index.usable_session_counts([], FEB_END, LAST) == {}
    assert index.usable_session_counts({"REG"}, LAST, FEB_END) == {"REG": 0}


def test_dividend_event_count() -> None:
    index = BarIndex(BARS)
    assert index.dividend_event_count({"REG", "TERM"}, date(2024, 1, 1), LAST) == 2
    assert index.dividend_event_count({"REG", "TERM"}, FEB_END, LAST) == 1
    assert index.dividend_event_count({"TERM"}, FEB_END, LAST) == 0
    assert index.dividend_event_count([], date(2024, 1, 1), LAST) == 0
    assert index.dividend_event_count({"REG"}, LAST, FEB_END) == 0


def test_stale_mark_versus_terminal_event() -> None:
    index = BarIndex(BARS)
    events = classify_holding_month(["REG", "STALE", "TERM", "GONE"], FEB, LAST, index)
    assert events.status == STATUS_COUNTED
    assert events.stale_mark_ids == ("STALE",)  # a later usable quote exists: halt (D68)
    assert events.terminal_event_ids == ("GONE", "TERM")  # the data end: terminal (D55)
    assert (events.stale_mark_count, events.terminal_event_count) == (1, 2)


def test_duplicates_in_the_legs_count_once() -> None:
    index = BarIndex(BARS)
    events = classify_holding_month(["STALE", "STALE"], FEB, LAST, index)
    assert events.stale_mark_ids == ("STALE",)


def test_a_holding_month_beyond_the_data_has_no_count_not_zero() -> None:
    index = BarIndex(BARS)
    events = classify_holding_month(["REG"], FEB, date(2024, 2, 28), index)
    assert events == HoldingMonthEvents(STATUS_BEYOND_DATA, None, None)
    assert events.stale_mark_count is None
    assert events.terminal_event_count is None
    # outside the calendar bounds: also not computable, never an exception
    far = classify_holding_month(["REG"], month_ordinal(2030, 1), date(2035, 1, 1), index)
    assert far.status == STATUS_BEYOND_DATA


def test_an_unavailable_rebalance_has_no_legs_and_zero_is_a_fact() -> None:
    events = classify_holding_month(None, FEB, LAST, BarIndex(BARS))
    assert events == HoldingMonthEvents(STATUS_UNAVAILABLE_REBALANCE, (), ())
    assert (events.stale_mark_count, events.terminal_event_count) == (0, 0)


def test_no_valid_formation_close_counts_unusable_and_non_positive_closes() -> None:
    index = BarIndex(BARS)
    d = date(2024, 1, 31)
    assert no_valid_formation_close(["REG", "STALE"], d, index) == ()
    assert no_valid_formation_close(["REG", "ZERO", "NOCLOSE", "NOBODY", "ZERO"], d, index) == (
        "NOBODY",
        "NOCLOSE",
        "ZERO",
    )
    assert no_valid_formation_close([], d, index) == ()


# ------------------------------------------------------------------ D79 (b) holding flag
def d79_series(rows: list[tuple[str, str]]) -> dict[str, FlaggedSeries]:
    """A flagged-pair cache from ``(session, dollars)`` rows of one security (D79 (b))."""
    return {
        "HELD": flagged_series(
            tuple(UsableClose(date.fromisoformat(s), Fraction(v)) for s, v in rows)
        )
    }


def test_a_leg_name_with_a_holding_pair_is_flagged_and_keeps_all_counts() -> None:
    """D1 HLD_WIN: the x10 pair on 2024-02-13 flags the winner and the month (D79 (b))."""
    closes = d79_series(
        [
            ("2024-01-31", "176.00"),
            ("2024-02-12", "181.00"),
            ("2024-02-13", "1810.00"),
            ("2024-02-29", "1810.00"),
        ]
    )
    result = classify_holding_discontinuity(
        {"HELD": LegName.WINNER},
        date(2024, 1, 31),
        FEB,
        FEB_END,
        closes,
        {},
        DiscontinuityReadings(),
    )
    assert result.status == STATUS_COUNTED
    assert result.month_flag == HOLDING_FLAG_CODE
    assert result.flagged is True
    assert result.flags is not None
    assert [record.security_id for record in result.flags] == ["HELD"]
    assert result.flags[0].leg == "winner"
    assert result.flags[0].first_pair.session == date(2024, 2, 13)
    assert result.flags[0].first_pair.ratio == 10
    assert result.non_leg_flags == ()


def test_a_middle_name_is_listed_and_never_flagged() -> None:
    closes = d79_series(
        [
            ("2024-01-31", "195.00"),
            ("2024-02-13", "195.00"),
            ("2024-02-14", "19.50"),
            ("2024-02-29", "19.50"),
        ]
    )
    result = classify_holding_discontinuity(
        {"HELD": LegName.MIDDLE},
        date(2024, 1, 31),
        FEB,
        FEB_END,
        closes,
        {},
        DiscontinuityReadings(),
    )
    assert result.month_flag is None
    assert result.flags == ()
    assert result.non_leg_flags is not None
    assert [record.security_id for record in result.non_leg_flags] == ["HELD"]


def test_a_pair_ending_on_the_formation_session_or_after_the_month_end_never_flags() -> None:
    """The window is (d, M(t)] with both closes inside [d, M(t)] (R9)."""
    on_d = d79_series([("2024-01-30", "20.00"), ("2024-01-31", "200.00"), ("2024-02-29", "200.00")])
    after = d79_series([("2024-01-31", "20.00"), ("2024-02-29", "20.00"), ("2024-03-01", "200.00")])
    for closes in (on_d, after):
        result = classify_holding_discontinuity(
            {"HELD": LegName.WINNER},
            date(2024, 1, 31),
            FEB,
            date(2024, 3, 15),
            closes,
            {},
            DiscontinuityReadings(),
        )
        assert result.month_flag is None
        assert result.flags == ()
        assert result.non_leg_flags == ()


def test_a_holding_month_beyond_the_data_is_not_computable_never_false() -> None:
    result = classify_holding_discontinuity(
        {"HELD": LegName.WINNER},
        date(2024, 1, 31),
        FEB,
        date(2024, 2, 28),
        {},
        {},
        DiscontinuityReadings(),
    )
    assert result == HoldingDiscontinuity(STATUS_BEYOND_DATA, None, None, None)
    assert result.flagged is False


def test_a_position_mapping_of_another_type_is_refused() -> None:
    with pytest.raises(InvariantViolationError, match="must be a LegName"):
        classify_holding_discontinuity(
            {"HELD": "winner"},  # type: ignore[dict-item]
            date(2024, 1, 31),
            FEB,
            FEB_END,
            d79_series([("2024-01-31", "20.00"), ("2024-02-29", "20.00")]),
            {},
            DiscontinuityReadings(),
        )


def test_an_unavailable_rebalance_has_no_holding_flags() -> None:
    result = classify_holding_discontinuity(
        None, date(2024, 1, 31), FEB, FEB_END, {}, {}, DiscontinuityReadings()
    )
    assert result == HoldingDiscontinuity(STATUS_UNAVAILABLE_REBALANCE, None, (), ())
