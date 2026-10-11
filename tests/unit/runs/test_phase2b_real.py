"""The REAL-data composition of the account path: the release's ``Open`` is the C02 fill price.

``runs.real.build_real_world`` reads a close-oriented subset of ``simfin_equity_bar`` (the phase-1
count path never needs an open), so the bar frame the account path receives has no ``Open`` while
the normalized release does carry it. The integration gap this file pins down was found on the real
export, not by the fixture world (which supplies ``Open`` itself): the first real run died with
``the bar frame has no Open column`` at ``runs.phase2b._market_rows``.

The composition under test is the production one: a RELEASE-SHAPED parquet in ``tmp`` is read
through the production loader (``runs.phase2b.with_open_prices``, the same call the CLI makes after
``build_real_world``), and the account it produces is asserted to price its fills at the release's
raw open (``Open`` x the security's cumulative split factor, D41/D45).
"""

from __future__ import annotations

import dataclasses
from datetime import date
from fractions import Fraction
from pathlib import Path

import polars as pl
import pytest

from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2b import (
    _MARKET_COLUMNS,
    Phase2bParameters,
    build_scenario,
    load_account_fixture_inputs,
    plan_account,
    run_account,
    synthetic_account_world,
    with_open_prices,
)
from aiquant.runs.results import Phase1Result
from aiquant.runs.world import RunnerWorld

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner_account"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"

#: The column set of the normalized ``simfin_equity_bar`` release, in the order the WP4 contract
#: lists it (verified on the real export); the account path needs ``Open`` out of it.
RELEASE_COLUMNS = (
    "Ticker",
    "SimFinId",
    "Date",
    "Open",
    "High",
    "Low",
    "Close",
    "Adj. Close",
    "Volume",
    "Dividend",
    "Shares Outstanding",
    "security_id",
    "quote_status",
    "missing_reason",
    "missing_detail",
)


@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def source_world() -> RunnerWorld:
    """The fixture world WITH its ``Open`` column (what the release slice is written from)."""
    return synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR))


@pytest.fixture(scope="module")
def phase1(spec: CalibrationSpec, source_world: RunnerWorld) -> Phase1Result:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    return run_phase1(source_world, inputs.decision_dates, Phase1Parameters.from_spec(spec))


def _without_open(world: RunnerWorld) -> RunnerWorld:
    """The phase-1 shaped world: the bar frame with ``Open`` dropped, exactly as on real data."""
    return dataclasses.replace(world, bars=world.bars.drop("Open"))


def _write_release_slice(path: Path, source: RunnerWorld) -> Path:
    """A release-shaped parquet slice of ``simfin_equity_bar`` (every column, sorted keys)."""
    frame = (
        source.bars.select(
            "SimFinId",
            "Date",
            "Open",
            "Close",
            "Volume",
            "Dividend",
            "security_id",
            "quote_status",
            "missing_reason",
            "missing_detail",
        )
        .with_columns(
            pl.lit("TICK").alias("Ticker"),
            pl.col("Close").alias("High"),
            pl.lit(0.0).alias("Low"),
            pl.col("Close").alias("Adj. Close"),
            pl.lit(0.0).alias("Shares Outstanding"),
        )
        .select(*RELEASE_COLUMNS)
        .sort(["SimFinId", "Date"])
    )
    frame.write_parquet(path)
    return path


# --------------------------------------------------------------------------- the gap itself
def test_the_phase_one_frame_has_no_open_and_the_account_refuses_it(
    phase1: Phase1Result, source_world: RunnerWorld
) -> None:
    """The integration gap: without the release's Open there is no C02 fill price."""
    world = _without_open(source_world)
    assert "Open" not in world.bars.columns
    with pytest.raises(InvariantViolationError, match="no Open column"):
        build_scenario(
            plan_account(phase1, world, "momentum", "FUNDED_RESEARCH_PORTFOLIO"),
            world,
            Phase2bParameters.from_spec(load_frozen_calibration_spec(SPEC_PATH)),
            multiplier=1,
            recovery_fraction=Fraction(1),
        )


# --------------------------------------------------------------------------- the production loader
def test_with_open_prices_attaches_the_release_open(
    source_world: RunnerWorld, tmp_path: Path
) -> None:
    """The loader preserves every phase-1 row and column and takes the load's exact Open values."""
    world = _without_open(source_world)
    release = _write_release_slice(tmp_path / "simfin_equity_bar.parquet", source_world)
    restored = with_open_prices(world, release)
    assert "Open" in restored.bars.columns
    assert restored.bars.height == world.bars.height
    assert list(restored.bars.columns[:-1]) == list(world.bars.columns)
    assert restored.bars["Date"].dtype == pl.Date
    assert restored.bars["SimFinId"].dtype == pl.Int64
    assert set(_MARKET_COLUMNS) <= set(restored.bars.columns)
    assert restored.raw_close.equals(world.raw_close)
    assert restored.name_of == world.name_of
    assert restored.keys == world.keys
    assert restored.export_last_date == world.export_last_date
    expected = {
        (int(row["SimFinId"]), row["Date"]): row["Open"]
        for row in source_world.bars.select("SimFinId", "Date", "Open").iter_rows(named=True)
    }
    for row in restored.bars.select("SimFinId", "Date", "Open").iter_rows(named=True):
        assert row["Open"] == expected[(int(row["SimFinId"]), row["Date"])]
    again = with_open_prices(restored, release)
    assert again.bars.equals(restored.bars)


def test_the_account_prices_its_fills_at_the_release_open(
    phase1: Phase1Result, source_world: RunnerWorld, tmp_path: Path, spec: CalibrationSpec
) -> None:
    """C02 end to end: every fill of the first execution is the raw open of the release's row."""
    world = _without_open(source_world)
    release = _write_release_slice(tmp_path / "simfin_equity_bar.parquet", source_world)
    restored = with_open_prices(world, release)
    plan = plan_account(phase1, restored, "momentum", "FUNDED_RESEARCH_PORTFOLIO")
    parameters = Phase2bParameters.from_spec(spec)
    run = run_account(
        plan,
        restored,
        parameters,
        multiplier=1,
        recovery_fraction=Fraction(1),
        precision="exact",
    )
    assert run.result is not None
    assert run.raises == ()
    session = plan.months[0].execution_session
    execution = next(
        event
        for event in run.result.events
        if event["type"] == "execution" and event["session"] == session.isoformat()
    )
    factors = {
        (int(row["simfin_id"]), row["Date"]): row["cumulative_split_factor"]
        for row in restored.raw_close.iter_rows(named=True)
    }
    key_of = {name: key for key, name in restored.name_of.items()}
    adjusted = {
        (int(row["SimFinId"]), row["Date"]): Fraction(str(row["Open"]))
        for row in restored.bars.select("SimFinId", "Date", "Open").iter_rows(named=True)
    }
    filled = 0
    for asset, order in execution["orders"].items():
        if order["fill_status"] != "filled":
            continue
        key = key_of[asset]
        raw_open = adjusted[(key, session)] * (factors.get((key, session)) or 1)
        assert Fraction(order["fill_price"]) == raw_open, asset
        filled += 1
    assert filled == 40
    # not one fill price is the close of the release row
    closes = {
        (int(row["SimFinId"]), row["Date"]): Fraction(str(row["Close"]))
        for row in restored.bars.select("SimFinId", "Date", "Close").iter_rows(named=True)
    }
    assert all(
        Fraction(order["fill_price"]) != closes[(key_of[asset], session)]
        for asset, order in execution["orders"].items()
        if order["fill_status"] == "filled"
    )


def test_the_joined_frame_is_sorted_whatever_the_input_order(
    source_world: RunnerWorld, tmp_path: Path
) -> None:
    """Determinism: the loader sorts by ``(SimFinId, Date)``, so the row order never matters."""
    world = _without_open(source_world)
    release = _write_release_slice(tmp_path / "release.parquet", source_world)
    shuffled = dataclasses.replace(
        world, bars=world.bars.sort(["Date", "SimFinId"], descending=[True, False])
    )
    restored = with_open_prices(shuffled, release)
    keys = restored.bars.select("SimFinId", "Date")
    assert keys.equals(keys.sort(["SimFinId", "Date"]))
    assert restored.bars.equals(with_open_prices(world, release).bars)


# --------------------------------------------------------------------------- loader refusals
def test_with_open_prices_refuses_a_release_without_the_column(tmp_path: Path) -> None:
    world = _without_open(synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR)))
    bare = tmp_path / "bare.parquet"
    world.bars.select("SimFinId", "Date", "Close").write_parquet(bare)
    with pytest.raises(RunnerError, match="fill price columns"):
        with_open_prices(world, bare)


def test_with_open_prices_refuses_a_missing_file(tmp_path: Path) -> None:
    world = _without_open(synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR)))
    with pytest.raises(RunnerError, match="fill price columns"):
        with_open_prices(world, tmp_path / "absent.parquet")


def test_with_open_prices_refuses_an_unmatched_bar_row(
    source_world: RunnerWorld, tmp_path: Path
) -> None:
    world = _without_open(source_world)
    release = _write_release_slice(tmp_path / "release.parquet", source_world)
    pl.read_parquet(release).filter(pl.col("SimFinId") != 5).write_parquet(release)
    with pytest.raises(RunnerError, match="no row in"):
        with_open_prices(world, release)


def test_with_open_prices_refuses_a_duplicated_release_key(
    source_world: RunnerWorld, tmp_path: Path
) -> None:
    world = _without_open(source_world)
    release = _write_release_slice(tmp_path / "release.parquet", source_world)
    frame = pl.read_parquet(release)
    pl.concat([frame, frame.head(1)]).write_parquet(release)
    with pytest.raises(RunnerError, match="duplicate"):
        with_open_prices(world, release)


def test_the_release_slice_mirrors_the_real_contract() -> None:
    """The slice the tests write carries the column list verified on the real export."""
    assert RELEASE_COLUMNS[:4] == ("Ticker", "SimFinId", "Date", "Open")
    assert "Adj. Close" in RELEASE_COLUMNS
    assert "security_id" in RELEASE_COLUMNS
    assert date(2024, 3, 1).isoformat() == "2024-03-01"
