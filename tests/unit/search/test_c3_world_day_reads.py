"""The world's day readers: one day's rows, in the declared order, with the gate in front.

Authority: ``specs/p2_design.md`` §19 (the measured read path of the complete tape). The four day
readers - and the membership ledger's own per-decision read - used to re-scan their whole table per
call (1.37 billion row tests over one 1,371-day walk on the complete tape) and now serve a per-day
slice built once at load. The contract is unchanged and is what this module pins:

* the same rows, in the same declared order, as the full-table scan they replace (including the
  empty tuple for a day the table does not carry, which is a *measured* empty day, not a missing
  one: the region gate above it still refuses an out-of-region day first);
* the day index by date is the world's own grid, and an unknown date refuses with the same message;
* ``instrument_ids`` is the sorted union of the daily and membership instruments.
"""

from __future__ import annotations

from typing import Any

import eval_support
import pytest

from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.world import WorldTables

#: A day inside the fixture's declared discovery region with no row of its own (the empty case).
EMPTY_DAY = "2026-03-10"
#: A day outside that region (the gate's case: refused before any row is looked at).
OUT_OF_REGION_DAY = "2027-05-01"


@pytest.fixture(scope="module")
def world() -> Any:
    """The C3 hand fixture's world (the evaluator's own read path, gated by its context)."""
    return eval_support.fixture_world()


def test_the_day_readers_return_the_scanned_rows_in_the_same_order(world: WorldTables) -> None:
    """Every reader equals the scan it replaced, day by day, row by row, in order."""
    days = tuple(world.day_dates[index] for index in sorted(world.day_dates))
    for day_iso in days:
        instant = f"{day_iso}T00:00:00.000Z"
        assert world.membership_at(instant) == tuple(
            row for row in world.membership if row.decision_time_iso == instant
        )
        assert world.daily_day(day_iso) == tuple(
            bar for bar in world.daily if bar.date_iso == day_iso
        )
        assert world.hourly_day(day_iso) == tuple(
            bar for bar in world.hourly if bar.open_time_iso.startswith(day_iso)
        )
        assert world.funding_day(day_iso) == tuple(
            row for row in world.funding if row.calc_time_iso.startswith(day_iso)
        )
        assert world.marks_day(day_iso) == tuple(
            mark for mark in world.marks if mark.open_time_iso.startswith(day_iso)
        )
        assert world.daily_day(day_iso), "the fixture declares a daily bar on every day of its grid"


def test_a_day_with_no_row_is_an_empty_tuple_and_not_a_refusal(world: WorldTables) -> None:
    """A day inside the region with no row of its own reads as empty (the scan's own answer)."""
    assert world.daily_day(EMPTY_DAY) == ()
    assert world.hourly_day(EMPTY_DAY) == ()
    assert world.funding_day(EMPTY_DAY) == ()
    assert world.marks_day(EMPTY_DAY) == ()
    assert world.membership_at(f"{EMPTY_DAY}T00:00:00.000Z") == ()


def test_the_gate_still_refuses_before_a_row_is_returned(world: WorldTables) -> None:
    """A read outside the declared region fails closed, exactly as it did over the scans."""
    from aiquant.holdout.seal import SealedAccessError

    for reader in (world.daily_day, world.hourly_day, world.funding_day, world.marks_day):
        with pytest.raises(SealedAccessError):
            reader(OUT_OF_REGION_DAY)


def test_the_day_index_and_the_instrument_set_are_the_worlds_own(world: WorldTables) -> None:
    """The date-to-index map is the grid, and the declared instruments are its sorted union."""
    for index, day_iso in world.day_dates.items():
        assert world.day_index_of(day_iso) == index
    with pytest.raises(EvaluationInputError, match="not a day of this world"):
        world.day_index_of("1999-01-01")
    names: set[str] = {bar.instrument_id for bar in world.daily}
    names.update(row.instrument_id for row in world.membership)
    assert world.instrument_ids() == tuple(sorted(names))
    assert world.instrument_ids() == world.instrument_ids(), "the declared set is a constant"
