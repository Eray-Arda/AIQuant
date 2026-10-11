"""Unit tests of the PB4 fixture-world report: its guards, its synthetic-world paths and hashes.

The report reads a fixture world's **inputs** (:mod:`aiquant.crypto.ledger.pb4_report`); these tests
exercise the failure paths a malformed world would hit (a non-mapping world description, a missing
instrument, no price step after the window, no executable price at a fill hour, no zero-volume
window, an empty settlement series) and the two trend outcomes (the exact single-surd pipeline on a
world with
rational daily vols, and the refusal on one whose vols are irrational with different radicands).

Every synthetic world is built here, deterministically, from declared hourly bars; the report never
sees a clock or a random draw.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto.ledger import pb4_report
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import (
    FixtureWorld,
    load_fixture_world,
    load_ledger_parameters,
)
from aiquant.crypto.ledger.inputs import Bar, InstrumentTerms, MarketWorld

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PB4_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb4"
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)


@pytest.fixture(scope="module")
def parameters() -> Any:
    return load_ledger_parameters(SPEC_PATH)


def _copied_fixture(tmp_path: Path) -> Path:
    target = tmp_path / "pb4"
    shutil.copytree(PB4_FIXTURE_DIR, target)
    return target


def _edit_inputs(directory: Path, mutate: Any) -> None:
    """Rewrite ``00_inputs.yaml`` after applying ``mutate`` (a test-only fixture copy)."""
    path = directory / "00_inputs.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(document)
    path.write_text(yaml.safe_dump(document), encoding="utf-8")


# ------------------------------------------------------------------------------------- guards
def test_world_description_must_be_a_mapping(tmp_path: Path) -> None:
    """A world description that is not a mapping refuses (at the loader and at the read)."""
    directory = _copied_fixture(tmp_path)
    (directory / "00_inputs.yaml").write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(InputError, match="must be mappings"):
        pb4_report.pb4_fixture_report(directory, spec_path=SPEC_PATH)
    with pytest.raises(InputError, match="must be a mapping"):
        pb4_report._read_inputs(directory)


def test_unknown_symbol_refuses(tmp_path: Path) -> None:
    """A case that names an instrument the world does not have refuses."""
    directory = _copied_fixture(tmp_path)
    world = load_fixture_world(directory).world
    with pytest.raises(InputError, match="no such instrument"):
        pb4_report._instrument(world, "ZZZUSDT")


def test_no_price_step_after_the_window_refuses(tmp_path: Path) -> None:
    """A world in which no instrument steps its price after the window has no capacity case."""
    directory = _copied_fixture(tmp_path)

    def mutate(document: dict[str, Any]) -> None:
        for path in document["price_paths"].values():
            path[:] = [step for step in path if int(step["from_hour"]) <= 720]

    _edit_inputs(directory, mutate)
    with pytest.raises(InputError, match="no instrument steps its price"):
        pb4_report.pb4_fixture_report(directory, spec_path=SPEC_PATH)


def test_no_executable_price_at_the_fill_hour_refuses(tmp_path: Path) -> None:
    """A fill hour whose bar has zero volume has no executable price: the replay refuses."""
    directory = _copied_fixture(tmp_path)
    world = load_fixture_world(directory).world
    ccc = pb4_report._instrument(world, "CCCUSDT")
    # the world's own untradeable hour (2026-08-28T01:00Z) - named directly rather than through the
    # price path, so the guard fires
    with pytest.raises(InputError, match="no executable price"):
        pb4_report._rebalance_replay(
            world=world,
            parameters=load_ledger_parameters(SPEC_PATH),
            instrument_id=ccc,
            decision=datetime(2026, 8, 28, 0, 0, tzinfo=UTC),
            extra_bars=0,
            target_weight=Fraction(1, 5),
        )


def test_no_zero_volume_window_and_no_funding_rows() -> None:
    """A world without the scenario's observations refuses instead of inventing them."""
    parameters = load_ledger_parameters(SPEC_PATH)
    world = _synthetic_world(
        returns={
            symbol: [Fraction(1, 100)] * 30
            for symbol in ("AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT")
        }
    )
    # the untradeable case needs the world's own zero-volume window; the synthetic world has none
    with pytest.raises(InputError, match="no untradeable window"):
        pb4_report._untradeable_case(world, parameters)
    # the funding spike needs the world's realized settlements for its instrument
    with pytest.raises(InputError, match="no funding rows"):
        pb4_report._funding_case(world, parameters)
    with pytest.raises(InputError, match="no such instrument"):
        pb4_report._funding_case(_synthetic_world(), parameters)


def test_typical_rate_guards() -> None:
    """The typical-rate helper needs at least one settlement and breaks ties by the smaller rate."""
    with pytest.raises(InputError, match="at least one settlement"):
        pb4_report._typical_rate([])
    assert pb4_report._typical_rate(
        [Fraction(3, 1000), Fraction(1, 1000), Fraction(3, 1000)]
    ) == Fraction(3, 1000)
    assert pb4_report._typical_rate([Fraction(1, 100), Fraction(2, 100)]) == Fraction(1, 100)


# ------------------------------------------------------------------------------ synthetic worlds
def _synthetic_world(
    *,
    days: int = 31,
    returns: Mapping[str, Sequence[Fraction]] | None = None,
    flat: Sequence[str] = (),
    missing_hour: tuple[str, int] | None = None,
    start: datetime = datetime(2026, 7, 31, tzinfo=UTC),
) -> MarketWorld:
    """A small perpetual world whose hourly closes follow a declared daily return path.

    Each instrument's close steps once per day by the declared return; every hour carries the same
    price and a positive volume, so the derived daily bars are complete and their returns are
    exactly the declared ones.
    """
    declared = dict(returns or {"AAAUSDT": [Fraction(2, 100)] * (days - 1)})
    terms = {
        f"binance_usdm:{symbol}": InstrumentTerms(
            instrument_id=f"binance_usdm:{symbol}",
            symbol=symbol,
            venue="binance_usdm",
            base_asset=symbol[:3],
            quote_asset="USDT",
            settlement_currency="USDT",
            multiplier=1,
            lot_step=Fraction(1, 1000),
            tick_size=Fraction(1, 100),
            min_notional=Fraction(10),
            funding_interval_hours=8,
            is_spot=False,
        )
        for symbol in declared
    }
    bars: dict[str, list[Bar]] = {}
    for symbol, path in declared.items():
        instrument_id = f"binance_usdm:{symbol}"
        price = Fraction(100)
        rows: list[Bar] = []
        for day_index in range(days):
            if symbol in flat:
                price = Fraction(100)
            elif day_index > 0:
                price = price * (1 + path[min(day_index - 1, len(path) - 1)])
            for hour in range(24):
                open_time = start + day_index * DAY + hour * HOUR
                if missing_hour is not None and (symbol, day_index * 24 + hour) == missing_hour:
                    continue
                rows.append(
                    Bar(
                        instrument_id=instrument_id,
                        open_time_utc=open_time,
                        close_time_utc=open_time + HOUR - timedelta(milliseconds=1),
                        open=price,
                        high=price,
                        low=price,
                        close=price,
                        volume=Fraction(1000),
                        quote_volume=price * 1000,
                    )
                )
        bars[instrument_id] = rows
    return MarketWorld(instruments=terms, bars=bars, marks={}, funding={}, epoch_start_utc=start)


def _synthetic_fixture(world: MarketWorld, inputs: Mapping[str, Any]) -> FixtureWorld:
    return FixtureWorld(
        directory=Path("synthetic"),
        world=world,
        programs={},
        cost_rate=Fraction(1, 1000),
        inputs=inputs,
    )


def test_trend_case_single_surd_and_skips(parameters: Any) -> None:
    """A world with rational daily vols takes the exact pipeline; flat and gappy ones skip."""
    # AAA and BBB fall net of their round trip; ZERO's cumulative return is exactly 1 (the
    # [G p.16] flat-at-zero case: +1 % then -1/101 % multiplies back to 1 exactly).
    returns = {
        "AAAUSDT": [Fraction(2, 100)] * 15 + [Fraction(-2, 100)] * 15,
        "BBBUSDT": [Fraction(1, 100)] * 15 + [Fraction(-1, 100)] * 15,
        "ZEROUSDT": ([Fraction(1, 100), Fraction(-1, 101)] * 15),
    }
    world = _synthetic_world(returns=returns, flat=("CCCUSDT",))
    # CCCUSDT is flat only when it is declared; declare it explicitly through a second world
    flat_world = _synthetic_world(
        returns={**returns, "CCCUSDT": [Fraction(1, 100)] * 30}, flat=("CCCUSDT",)
    )
    gap_world = _synthetic_world(returns=returns, missing_hour=("BBBUSDT", 5))
    fixture = _synthetic_fixture(world, {"price_paths": {}})
    block = pb4_report._trend_case(fixture, parameters, {"price_paths": {}})
    assert block["exact_form"] == "single_surd"
    assert set(block["steps"]["final_weights"]) == {
        "binance_usdm:AAAUSDT",
        "binance_usdm:BBBUSDT",
        "binance_usdm:ZEROUSDT",
    }
    assert block["signs"]["binance_usdm:AAAUSDT"] == "-1"
    assert block["signs"]["binance_usdm:BBBUSDT"] == "-1"
    assert block["signs"]["binance_usdm:ZEROUSDT"] == "0"
    flat_block = pb4_report._trend_case(
        _synthetic_fixture(flat_world, {}), parameters, {"price_paths": {}}
    )
    assert flat_block["skipped"] == {"binance_usdm:CCCUSDT": "zero_daily_volatility"}
    gap_block = pb4_report._trend_case(
        _synthetic_fixture(gap_world, {}), parameters, {"price_paths": {}}
    )
    assert gap_block["skipped"] == {"binance_usdm:BBBUSDT": "incomplete_daily_window"}
    with pytest.raises(InputError, match="at least two instruments"):
        pb4_report._trend_case(
            _synthetic_fixture(_synthetic_world(flat=("AAAUSDT",)), {}),
            parameters,
            {"price_paths": {}},
        )


def test_trend_case_refuses_different_radicands(parameters: Any) -> None:
    """A world whose two vols are irrational with different radicands refuses (never rounds)."""
    returns = {
        "AAAUSDT": [Fraction(3, 100)] * 10 + [Fraction(-3, 100)] * 10 + [Fraction(3, 100)] * 10,
        "BBBUSDT": [Fraction(2, 100)] * 7 + [Fraction(-2, 100)] * 23,
    }
    world = _synthetic_world(returns=returns)
    block = pb4_report._trend_case(_synthetic_fixture(world, {}), parameters, {"price_paths": {}})
    assert block["exact_form"] == "refused"
    assert "different radicands" in block["refusal_reason"]
    assert "refusal_note" in block


def test_report_digest_is_canonical_and_spec_pinned() -> None:
    """The report's digest is its canonical JSON's hash and carries the frozen spec's hash."""
    report = pb4_report.pb4_fixture_report(PB4_FIXTURE_DIR, spec_path=SPEC_PATH)
    parameters = load_ledger_parameters(SPEC_PATH)
    assert report.spec_sha256 == parameters.spec_sha256
    from aiquant.engine.canonical import events_hash

    assert report.digest == events_hash([dict(report.items)])
    assert '"fixture":"pb4"' in report.as_text()
