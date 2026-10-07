"""The synthetic-input entry point: fixture loading, injected types, classes and splits."""

from __future__ import annotations

import dataclasses
import shutil
from datetime import date
from pathlib import Path

import polars as pl
import pytest
import yaml

from aiquant.runs.errors import RunnerError
from aiquant.runs.synthetic import (
    BarRecord,
    FixtureInputs,
    FixtureSecurity,
    load_fixture_inputs,
    synthetic_bar_frame,
    synthetic_world,
)
from aiquant.runs.world import month_universe

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "runner"


def test_the_fixture_is_loaded_without_any_expected_value(inputs: FixtureInputs) -> None:
    assert len(inputs.securities) == 123
    assert len(inputs.bars) == 39939
    assert [d.isoformat() for d in inputs.decision_dates] == [
        "2024-01-31",
        "2024-02-29",
        "2024-03-28",
        "2024-04-30",
    ]
    by_id = {s.security_id: s for s in inputs.securities}
    assert by_id["ETF1"] == FixtureSecurity("ETF1", "etf", None)
    assert by_id["BANK"].financial_class == "bank"
    assert by_id["INSU"].financial_class == "insurer"
    assert {s.security_id: s.factor for s in inputs.declared_splits} == {"SPL1": 2, "SPL2": 2}
    spl2 = next(s for s in inputs.declared_splits if s.security_id == "SPL2")
    assert spl2.effective_date == date(2024, 2, 5)
    assert spl2.uncertain_from_date == date(2024, 1, 22)
    assert spl2.date_uncertainty_rows == 10
    first = inputs.bars[0]
    assert (first.security_id, first.close, first.volume, first.dividend) == (
        "B239",
        "131.30",
        0,
        None,
    )


def test_zero_ohlc_rows_are_missing_quotes_with_the_wp4_reason() -> None:
    ids = {"A": 1}
    frame = synthetic_bar_frame(
        [
            BarRecord("A", date(2024, 1, 2), "10.00", 5, None),
            BarRecord("A", date(2024, 1, 3), "0.00", 0, None),
            BarRecord("A", date(2024, 1, 4), "0.00", 77, "0.25"),
            BarRecord("A", date(2024, 1, 5), "10.00", 0, None),
        ],
        ids,
    )
    rows = frame.sort("Date").to_dicts()
    assert [r["quote_status"] for r in rows] == ["ok", "missing", "missing", "ok"]
    assert rows[1]["missing_reason"] == "no_trade"
    assert rows[1]["missing_detail"] == "zero_ohlc_zero_volume"
    assert rows[2]["missing_reason"] == "unknown"
    assert rows[2]["missing_detail"] == "zero_ohlc_with_positive_volume"
    assert rows[2]["Dividend"] == 0.25
    assert rows[3]["quote_status"] == "ok"  # a usable bar with volume 0 is a stale bar, not missing
    assert rows[3]["Volume"] == 0
    assert frame.schema["Close"] == pl.Float64


def test_row_order_never_matters(inputs: FixtureInputs) -> None:
    ids = {
        s.security_id: i + 1
        for i, s in enumerate(sorted(inputs.securities, key=lambda s: s.security_id))
    }
    forward = synthetic_bar_frame(inputs.bars[:500], ids)
    backward = synthetic_bar_frame(list(reversed(inputs.bars[:500])), ids)
    assert forward.equals(backward)


def test_a_bar_of_an_undeclared_security_is_refused() -> None:
    with pytest.raises(RunnerError, match="undeclared"):
        synthetic_bar_frame([BarRecord("ZZ", date(2024, 1, 2), "1.00", 1, None)], {"A": 1})


def test_a_world_needs_bars(inputs: FixtureInputs) -> None:
    with pytest.raises(RunnerError, match="at least one bar"):
        synthetic_world(inputs, [])


def test_declared_type_and_financial_class_are_injected(inputs: FixtureInputs) -> None:
    world = synthetic_world(inputs)
    month = month_universe(world, date(2024, 1, 31))
    records = {r.security_id: r for r in month.records}
    assert records["ETF1"].base_exclusion_reason == "security_type_etf"
    assert records["BANK"].financial_class == "bank"
    assert records["INSU"].financial_class == "insurer"
    assert records["K001"].financial_class is None
    declared = dataclasses.replace(
        inputs,
        securities=tuple(
            FixtureSecurity(
                s.security_id,
                "fund" if s.security_id == "K001" else s.security_type,
                s.financial_class,
            )
            for s in inputs.securities
        ),
    )
    other = {
        r.security_id: r
        for r in month_universe(synthetic_world(declared), date(2024, 1, 31)).records
    }
    assert other["K001"].base_exclusion_reason == "security_type_fund"


def _copy_fixture(tmp_path: Path) -> Path:
    target = tmp_path / "fixture"
    target.mkdir(parents=True)
    shutil.copy(FIXTURE_DIR / "bars.csv", target / "bars.csv")
    shutil.copy(FIXTURE_DIR / "00_inputs.yaml", target / "00_inputs.yaml")
    return target


def _edit(directory: Path, edit: object) -> None:
    path = directory / "00_inputs.yaml"
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert callable(edit)
    edit(loaded)
    path.write_text(yaml.safe_dump(loaded), encoding="utf-8")


def test_loader_refuses_unknown_types_classes_and_non_accepted_splits(tmp_path: Path) -> None:
    directory = _copy_fixture(tmp_path)
    _edit(directory, lambda d: d["securities"][0].update(security_type="spac"))
    with pytest.raises(RunnerError, match="unknown declared security type"):
        load_fixture_inputs(directory)
    directory = _copy_fixture(tmp_path / "b")
    _edit(directory, lambda d: d["securities"][0].update(financial_class="broker"))
    with pytest.raises(RunnerError, match="unknown declared financial class"):
        load_fixture_inputs(directory)
    directory = _copy_fixture(tmp_path / "c")
    _edit(directory, lambda d: d["split_events_expected"][0].update(status="unsupported"))
    with pytest.raises(RunnerError, match="only accepted"):
        load_fixture_inputs(directory)


def test_loader_accepts_a_split_without_an_uncertainty_window(tmp_path: Path) -> None:
    directory = _copy_fixture(tmp_path)

    def edit(d: dict[str, object]) -> None:
        events = d["split_events_expected"]
        assert isinstance(events, list)
        for event in events:
            event["uncertain_from_date"] = None
            event["date_uncertainty_rows"] = None

    _edit(directory, edit)
    loaded = load_fixture_inputs(directory)
    assert all(s.uncertain_from_date is None for s in loaded.declared_splits)
    assert all(s.date_uncertainty_rows is None for s in loaded.declared_splits)
