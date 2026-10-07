"""D74/U26 and U23 data-level precounts of the flat months (hand-computed small cases)."""

from __future__ import annotations

from datetime import date

import polars as pl

from aiquant.runs.holding import BarIndex
from aiquant.runs.open_cases import (
    STATUS_COUNTED,
    STATUS_EXECUTION_BEYOND_DATA,
    FlatPeriodPrecount,
    flat_period_precounts,
)

D1, D2, D3, D4 = date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 28), date(2024, 4, 30)
LAST = date(2024, 5, 10)
DATES = [D1, D2, D3, D4]


def make_index(rows: list[tuple[str, date, str, float | None]]) -> BarIndex:
    return BarIndex(
        pl.DataFrame(
            {
                "security_id": [r[0] for r in rows],
                "Date": [r[1] for r in rows],
                "Close": [1.0 if r[2] == "ok" else 0.0 for r in rows],
                "quote_status": [r[2] for r in rows],
                "Dividend": [r[3] for r in rows],
            },
            schema={
                "security_id": pl.Utf8,
                "Date": pl.Date,
                "Close": pl.Float64,
                "quote_status": pl.Utf8,
                "Dividend": pl.Float64,
            },
        )
    )


def sessions(
    name: str, days: list[date], status: str = "ok"
) -> list[tuple[str, date, str, float | None]]:
    return [(name, day, status, None) for day in days]


# execution session of the flat decision D2 (2024-02-29) is 2024-03-01; the retry open is 03-04;
# the next available decision D4 (04-30) executes on 05-01
EXEC, RETRY, NEXT_EXEC = date(2024, 3, 1), date(2024, 3, 4), date(2024, 5, 1)


def test_available_months_have_no_precount_and_a_flat_month_without_holdings_counts_u23_only() -> (
    None
):
    index = make_index([*sessions("A", [D1, EXEC, NEXT_EXEC]), ("A", EXEC, "ok", 0.5)])
    out = flat_period_precounts(
        DATES, [False, False, True, True], [(), (), ("A",), ("A",)], index, {}, LAST
    )
    assert set(out) == {D1, D2}
    # nothing is held entering a flat month whose predecessor was not available
    assert out[D1].held_names == ()
    assert out[D2].held_names == ()
    assert out[D2].status == STATUS_COUNTED
    assert out[D2].execution_session == EXEC
    assert out[D2].next_available_decision == D3
    # the flat period of D2 runs to the execution session of D3 (04-01); D1's flat period too
    assert out[D2].period_end_session == date(2024, 4, 1)
    assert out[D2].u23_dividends == 1  # the dividend of A on 03-01 lies in [03-01, 04-01]
    assert out[D2].flat_exit_blocked == ()


def test_blocked_exit_retry_and_stale_until_the_end() -> None:
    held = ("BLK", "OK", "LATE", "NEVER")
    rows = (
        sessions("OK", [D1, EXEC, RETRY, NEXT_EXEC])
        # BLK: no usable quote at the flat execution session but quotes at the retry open
        + sessions("BLK", [D1, RETRY, NEXT_EXEC])
        + sessions("BLK", [EXEC], status="missing")
        # LATE: blocked at the execution and at the retry, quotes again before the next decision
        + sessions("LATE", [D1, date(2024, 3, 5), NEXT_EXEC])
        # NEVER: no usable quote from the execution session to the end of the data
        + sessions("NEVER", [D1])
    )
    index = make_index(rows)
    legs = [held, (), (), ("OK",)]
    out = flat_period_precounts(DATES, [True, False, False, True], legs, index, {}, LAST)
    flat = out[D2]
    assert flat.held_names == tuple(sorted(held))
    assert flat.flat_exit_blocked == ("BLK", "LATE", "NEVER")
    assert flat.blocked_at_retry == ("LATE", "NEVER")  # U26 (b)
    assert flat.stale_until_end_of_sample == ("NEVER",)  # U26 (d)
    assert flat.pending_at_next_decision == ("NEVER",)  # U26 (a): next available is D4
    assert flat.unfilled_override_retries == 0  # U26 (c): no override in a data-driven run
    # D3 is flat too, but its predecessor was not available: nothing held
    assert out[D3].held_names == ()


def test_pending_retry_needs_a_next_available_decision_inside_the_data() -> None:
    rows = sessions("A", [D1]) + sessions("B", [D1, date(2024, 3, 5)])
    index = make_index(rows)
    out = flat_period_precounts(DATES[:2], [True, False], [("A", "B"), ()], index, {}, LAST)
    flat = out[D2]
    assert flat.next_available_decision is None
    assert flat.period_end_session == LAST
    assert flat.pending_at_next_decision == ()
    assert flat.stale_until_end_of_sample == ("A",)


def test_u23_counts_dividends_splits_and_terminal_events_of_the_factor_assets() -> None:
    rows = [
        *sessions("A", [D1, EXEC, NEXT_EXEC]),
        ("A", date(2024, 3, 15), "ok", 0.2),  # dividend inside the flat period
        ("A", date(2024, 2, 1), "ok", 0.9),  # dividend before it: not counted
        *sessions("T", [D1, date(2024, 3, 8)]),  # last row 03-08: terminal event on 03-11
        *sessions("OUT", [D1, EXEC]),  # never in a leg: not an asset of the factor
        ("OUT", date(2024, 3, 15), "ok", 5.0),
        *sessions("E", [D1, date(2024, 6, 1)]),  # a name that ends after the data end: no event
    ]
    index = make_index(rows)
    splits = {"A": (date(2024, 3, 20), date(2024, 5, 1)), "OUT": (date(2024, 3, 20),)}
    legs = [("A", "T", "E"), (), (), ("A",)]
    out = flat_period_precounts(DATES, [True, False, False, True], legs, index, splits, LAST)
    flat = out[D2]
    assert flat.u23_dividends == 1
    # the flat period of D2 ends at the execution session of D4 (05-01), inclusive: both splits
    # of A count; the split of OUT (not an asset of the factor) does not
    assert flat.u23_splits == 2
    assert flat.u23_terminal_events == 1  # T only: the session after its last row, 03-11
    assert flat.flat_exit_blocked == ("E", "T")  # E has no usable quote at 03-01 either


def test_a_flat_month_whose_execution_is_beyond_the_data_is_reported_as_such() -> None:
    index = make_index(sessions("A", [D1, D2]))
    out = flat_period_precounts(
        [D1, D2], [True, False], [("A",), ()], index, {}, D2
    )  # data end = D2: the next session is not in the data
    flat = out[D2]
    assert flat.status == STATUS_EXECUTION_BEYOND_DATA
    assert flat.execution_session is None
    assert flat.period_end_session is None
    assert flat.held_names == ("A",)
    assert (flat.u23_dividends, flat.u23_splits, flat.u23_terminal_events) == (0, 0, 0)
    assert isinstance(flat, FlatPeriodPrecount)


def test_the_calendar_end_is_not_an_exception() -> None:
    end = date(2026, 12, 31)
    index = make_index(sessions("A", [end]))
    out = flat_period_precounts([end], [False], [()], index, {}, end)
    assert out[end].status == STATUS_EXECUTION_BEYOND_DATA


def test_retry_session_beyond_the_data_leaves_the_retry_count_empty() -> None:
    # the data end is the flat execution session itself: the retry open (next session) is not in
    # the data, so U26 (b) cannot be shown and stays empty
    index = make_index(sessions("A", [D1]))
    out = flat_period_precounts([D1, D2], [True, False], [("A",), ()], index, {}, date(2024, 3, 1))
    flat = out[D2]
    assert flat.status == STATUS_COUNTED
    assert flat.flat_exit_blocked == ("A",)
    assert flat.blocked_at_retry == ()
