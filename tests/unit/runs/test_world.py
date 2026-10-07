"""The typed world, the month builder and the declared split evidence."""

from __future__ import annotations

import dataclasses
from datetime import date

import polars as pl
import pytest

from aiquant.calendar.nyse import NotASessionError
from aiquant.equity.universe import UniverseInputError
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.synthetic import FixtureInputs, synthetic_world
from aiquant.runs.world import (
    BAR_COLUMNS,
    DeclaredSplit,
    RunnerWorld,
    accepted_splits_by_name,
    declared_split_detection,
    first_row_dates,
    month_universe,
)

D1 = date(2024, 1, 31)


def test_world_validates_columns_dates_and_names(world: RunnerWorld) -> None:
    with pytest.raises(RunnerError, match="bar frame lacks"):
        dataclasses.replace(world, bars=world.bars.drop("Dividend"))
    with pytest.raises(RunnerError, match="raw-close frame lacks"):
        dataclasses.replace(world, raw_close=world.raw_close.drop("Date"))
    with pytest.raises(RunnerError, match="export_first_date"):
        dataclasses.replace(world, export_first_date=date(2030, 1, 1))
    duplicate = dict.fromkeys(world.keys, "SAME")
    with pytest.raises(RunnerError, match="unique"):
        dataclasses.replace(world, name_of=duplicate)
    assert set(BAR_COLUMNS) <= set(world.bars.columns)


def test_world_facts(world: RunnerWorld, inputs: FixtureInputs) -> None:
    assert len(world.keys) == 123
    assert world.export_first_date == date(2023, 1, 30)
    assert world.export_last_date == date(2024, 5, 31)
    assert world.name_of[world.keys[0]] == "B239"  # keys follow the sorted ids
    firsts = first_row_dates(world.bars)
    by_name = {world.name_of[k]: v for k, v in firsts.items()}
    assert by_name["K001"] == date(2023, 1, 30)
    assert by_name["LTA1"] == date(2024, 2, 1)
    assert dict(world.accepted_splits) == {
        "SPL1": (date(2024, 2, 22),),
        "SPL2": (date(2024, 2, 5),),
    }
    assert inputs.declared_splits[0].security_id in {"SPL1", "SPL2"}


def test_month_universe_is_the_wp8_month(world: RunnerWorld) -> None:
    month = month_universe(world, D1)
    assert month.universe_count == 119
    assert month.eligible_count == 110
    assert month.decision_date == D1
    with pytest.raises(NotASessionError):
        month_universe(world, date(2024, 1, 28))  # a Sunday


def test_a_member_without_raw_close_evidence_is_an_invariant_violation(
    world: RunnerWorld,
) -> None:
    emptied = dataclasses.replace(world, raw_close=world.raw_close.filter(pl.col("Date") != D1))
    with pytest.raises(InvariantViolationError, match="no raw-close row"):
        month_universe(emptied, D1)


def test_an_ok_row_without_a_close_is_a_missing_quote_never_a_price(world: RunnerWorld) -> None:
    key = next(k for k, n in world.name_of.items() if n == "K001")
    mutated = world.bars.with_columns(
        pl.when((pl.col("SimFinId") == key) & (pl.col("Date") == D1))
        .then(None)
        .otherwise(pl.col("Close"))
        .alias("Close")
    )
    month = month_universe(dataclasses.replace(world, bars=mutated), D1)
    record = next(r for r in month.records if r.security_id == "K001")
    assert record.in_universe is False
    assert record.base_exclusion_reason == "no_quote_on_formation_session"
    assert record.base_exclusion_data_reason is not None
    assert record.base_exclusion_data_reason.reason_code == "schema_error"
    assert record.base_exclusion_data_reason.detail == "ok_row_without_close"


def test_a_missing_row_with_a_null_reason_is_unknown(world: RunnerWorld) -> None:
    key = next(k for k, n in world.name_of.items() if n == "K001")
    mutated = world.bars.with_columns(
        pl.when((pl.col("SimFinId") == key) & (pl.col("Date") == D1))
        .then(pl.lit("missing"))
        .otherwise(pl.col("quote_status"))
        .alias("quote_status")
    )
    month = month_universe(dataclasses.replace(world, bars=mutated), D1)
    record = next(r for r in month.records if r.security_id == "K001")
    assert record.base_exclusion_data_reason is not None
    assert record.base_exclusion_data_reason.reason_code == "unknown"


def test_a_row_on_a_non_session_is_outside_the_window(world: RunnerWorld) -> None:
    key = next(k for k, n in world.name_of.items() if n == "K001")
    extra = pl.DataFrame(
        {
            "SimFinId": [key],
            "security_id": ["K001"],
            "Date": [date(2024, 1, 28)],
            "Close": [1.0],
            "Volume": [1],
            "Dividend": [None],
            "quote_status": ["ok"],
            "missing_reason": [None],
            "missing_detail": [None],
        },
        schema=world.bars.schema,
    )
    padded = dataclasses.replace(world, bars=pl.concat([world.bars, extra]))
    assert month_universe(padded, D1).universe_count == 119


# --- declared split evidence -------------------------------------------------------------------
def test_declared_split_factor_must_be_an_integer_of_at_least_two() -> None:
    for bad in (1, 0, -2, True):
        with pytest.raises(RunnerError, match="factor"):
            DeclaredSplit("X", date(2024, 1, 2), bad)


def test_unknown_security_in_a_declared_split_is_refused() -> None:
    with pytest.raises(RunnerError, match="unknown security"):
        declared_split_detection({"A": 1}, [DeclaredSplit("B", date(2024, 1, 2), 2)])


def test_declared_events_chain_the_cumulative_factor() -> None:
    detection = declared_split_detection(
        {"A": 1, "B": 2},
        [
            DeclaredSplit("A", date(2024, 3, 1), 3, date(2024, 2, 20), 5),
            DeclaredSplit("A", date(2024, 1, 10), 2),
        ],
    )
    events = {e.effective_date: e for e in detection.event_objects}
    # F at a date = product of the factors of the splits strictly after it
    assert events[date(2024, 1, 10)].cum_factor_before == 6
    assert events[date(2024, 3, 1)].cum_factor_before == 3
    assert events[date(2024, 3, 1)].uncertain_from_date == date(2024, 2, 20)
    assert events[date(2024, 3, 1)].date_uncertainty_rows == 5
    assert events[date(2024, 1, 10)].uncertain_from_date is None
    assert all(e.status == "accepted" for e in detection.event_objects)
    assessment = {int(r["simfin_id"]): r for r in detection.assessment.iter_rows(named=True)}
    assert assessment[1]["n_accepted"] == 2
    assert assessment[2]["n_accepted"] == 0
    assert all(r["assessable"] for r in assessment.values())
    assert detection.events.height == 2
    assert accepted_splits_by_name(detection, {1: "A", 2: "B"}) == {
        "A": (date(2024, 1, 10), date(2024, 3, 1))
    }


def test_accepted_splits_ignore_unknown_keys_and_undated_events() -> None:
    detection = declared_split_detection({"A": 1}, [DeclaredSplit("A", date(2024, 1, 10), 2)])
    assert accepted_splits_by_name(detection, {}) == {}


def test_the_injected_split_table_moves_the_raw_close(
    inputs: FixtureInputs, world: RunnerWorld
) -> None:
    """With the declared events SPL1 is raw 8.00 at D1 (pass); without them raw 4.00 (fail)."""
    with_events = {r.security_id: r for r in month_universe(world, D1).records}
    assert with_events["SPL1"].price is not None
    assert with_events["SPL1"].price.cumulative_factor == 2
    assert with_events["SPL1"].eligible
    bare = synthetic_world(dataclasses.replace(inputs, declared_splits=()))
    without = {r.security_id: r for r in month_universe(bare, D1).records}
    assert without["SPL1"].primary_reason == "price_below_min"
    assert without["SPL2"].eligible


def test_universe_input_error_is_not_swallowed(world: RunnerWorld) -> None:
    broken = world.bars.with_columns(
        pl.when(pl.col("Date") == D1).then(pl.lit(-1.0)).otherwise(pl.col("Close")).alias("Close")
    )
    with pytest.raises(UniverseInputError, match="negative"):
        month_universe(dataclasses.replace(world, bars=broken), D1)
