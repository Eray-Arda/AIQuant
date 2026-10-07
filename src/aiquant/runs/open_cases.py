"""Data-level precounts of the account-path open cases D74/U26 and U23 (counts, never decisions).

The WP3 account path (phase 2) raises a typed error on four retry situations (D74, ``U26``) and on a
corporate action inside a flat segment (D77, ``U23``). Phase 1 has no engine run, so it cannot say
whether the engine WILL raise; it can count, from the data alone, how often the situations the
engine would meet occur. These are the builder's READINGS (``specs/runner_design.md`` section 7,
readings R-3) of D63, D69, D72, D74, D77 and conventions C28 / U23 / U26, published as precounts:

* A FLAT MONTH of a factor is a decision whose rebalance is unavailable (D63: positions are closed
  at the next session open and held as cash). The names HELD when it starts are the winners and
  losers of the previous month's rebalance if that one was available (else nothing is held). The
  flat target executes at ``next_session(d)`` (``execution_session``); the flat period runs to the
  execution session of the next AVAILABLE rebalance (``period_end_session``) or, if there is none
  inside the data, to the last data session.
* ``flat_exit_blocked`` (the D72 precondition): held names without a usable quote at the flat
  execution session. ``blocked_at_retry`` (U26 (b)): of those, names also without a usable quote at
  the retry session (the next session). ``pending_at_next_decision`` (U26 (a)): held names without a
  usable quote at EVERY session from the flat execution session through the execution session of
  the next available rebalance (a new decision would meet a pending retry).
  ``stale_until_end_of_sample`` (U26 (d)): held names without a usable quote at any session from the
  flat execution session to the end of the data. U26 (c) (retry after an ``unfilled`` input
  override) is 0 by construction: a data-driven run supplies no override.
* U23 (D77): over the flat period, for the assets of the factor (the union of the leg names of every
  available rebalance of the factor in the run): dividend events (a non-null vendor ``Dividend``),
  accepted dated split events and terminal events (a name whose last row is before the data end; the
  event date is the session after its last row) with a date in
  ``[execution_session, period_end_session]``. The end-of-sample liquidation that U23 also names is
  not a data count and is not published.

Sessions beyond the data are never counted as blocked or as events: counts use the data that exist.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from aiquant.calendar.nyse import CalendarBoundsError, next_session
from aiquant.runs.holding import BarIndex

__all__ = [
    "STATUS_COUNTED",
    "STATUS_EXECUTION_BEYOND_DATA",
    "FlatPeriodPrecount",
    "flat_period_precounts",
]

STATUS_COUNTED = "counted"
STATUS_EXECUTION_BEYOND_DATA = "execution_beyond_data"


@dataclass(frozen=True)
class FlatPeriodPrecount:
    """The precounts of one flat month of one factor (see the module docstring)."""

    decision_date: date
    status: str
    execution_session: date | None
    period_end_session: date | None
    next_available_decision: date | None
    held_names: tuple[str, ...]
    flat_exit_blocked: tuple[str, ...]
    blocked_at_retry: tuple[str, ...]
    pending_at_next_decision: tuple[str, ...]
    stale_until_end_of_sample: tuple[str, ...]
    unfilled_override_retries: int
    u23_dividends: int
    u23_splits: int
    u23_terminal_events: int


def _next_or_none(day: date) -> date | None:
    try:
        return next_session(day)
    except CalendarBoundsError:
        return None


def _without_usable(
    index: BarIndex, names: Sequence[str], start: date, end: date
) -> tuple[str, ...]:
    counts = index.usable_session_counts(names, start, end)
    return tuple(name for name in sorted(names) if counts[name] == 0)


def flat_period_precounts(
    decision_dates: Sequence[date],
    available: Sequence[bool],
    legs: Sequence[Sequence[str]],
    index: BarIndex,
    accepted_splits: Mapping[str, tuple[date, ...]],
    export_last_date: date,
) -> dict[date, FlatPeriodPrecount]:
    """The precounts of every flat month of one factor, keyed by decision date.

    Args:
        decision_dates: ascending decision dates of the run.
        available: whether the rebalance of each date is available.
        legs: winners plus losers of each date (empty for an unavailable rebalance).
        index: usable-quote lookups of the data.
        accepted_splits: accepted dated split effective dates by security name.
        export_last_date: the last date of the data.
    """
    assets = sorted(
        {name for names, ok in zip(legs, available, strict=True) if ok for name in names}
    )
    out: dict[date, FlatPeriodPrecount] = {}
    for i, decision in enumerate(decision_dates):
        if available[i]:
            continue
        held = tuple(sorted(legs[i - 1])) if i > 0 and available[i - 1] else ()
        execution = _next_or_none(decision)
        if execution is None or execution > export_last_date:
            out[decision] = FlatPeriodPrecount(
                decision,
                STATUS_EXECUTION_BEYOND_DATA,
                None,
                None,
                None,
                held,
                (),
                (),
                (),
                (),
                0,
                0,
                0,
                0,
            )
            continue
        next_decision: date | None = None
        period_end = export_last_date
        for j in range(i + 1, len(decision_dates)):
            if available[j]:
                candidate = _next_or_none(decision_dates[j])
                if candidate is not None and candidate <= export_last_date:
                    next_decision = decision_dates[j]
                    period_end = candidate
                break
        blocked = _without_usable(index, held, execution, execution)
        retry = _next_or_none(execution)
        at_retry: tuple[str, ...] = ()
        if retry is not None and retry <= export_last_date:
            at_retry = _without_usable(index, blocked, execution, retry)
        pending: tuple[str, ...] = ()
        if next_decision is not None:
            pending = _without_usable(index, held, execution, period_end)
        until_end = _without_usable(index, held, execution, export_last_date)
        dividends = index.dividend_event_count(assets, execution, period_end)
        splits = sum(
            1
            for name in assets
            for day in accepted_splits.get(name, ())
            if execution <= day <= period_end
        )
        terminals = 0
        for name in assets:
            last_row = index.last_row_date(name)
            if last_row is None or last_row >= export_last_date:
                continue
            event_day = _next_or_none(last_row)
            if event_day is not None and execution <= event_day <= period_end:
                terminals += 1
        out[decision] = FlatPeriodPrecount(
            decision_date=decision,
            status=STATUS_COUNTED,
            execution_session=execution,
            period_end_session=period_end,
            next_available_decision=next_decision,
            held_names=held,
            flat_exit_blocked=blocked,
            blocked_at_retry=at_retry,
            pending_at_next_decision=pending,
            stale_until_end_of_sample=until_end,
            unfilled_override_retries=0,
            u23_dividends=dividends,
            u23_splits=splits,
            u23_terminal_events=terminals,
        )
    return out
