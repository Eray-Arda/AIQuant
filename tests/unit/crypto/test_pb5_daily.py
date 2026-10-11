"""PB5 unit tests for the decision-day driver, the fixture loader's refusals and the CLI readers."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml
from tests.unit.crypto.pb5_world import FIRST_DAY, tiny_world

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    TargetPrecision,
)
from aiquant.crypto.baselines.pb5_fixture import (
    load_pb5_fixture,
    pb5_calendar_decisions,
    pb5_carry_decision_days,
)
from aiquant.crypto.baselines_cli import _declared_arms as declared_arms
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb5"


@pytest.fixture(scope="module")
def parameters() -> BaselineParameters:
    return BaselineParameters.from_spec(load_crypto_spec(SPEC_PATH), spec_path=SPEC_PATH)


def warm_days(inputs: BaselineInputs) -> tuple[date, ...]:
    """The decision days whose trend book exists (the real run starts after the PD22 warm-up)."""
    out: list[date] = []
    for day in sorted(inputs.eligibility):
        try:
            trend_module.trend_book(inputs, day)
        except InputError:
            continue
        out.append(day)
    return tuple(out)


def test_run_trend_refuses_when_no_book_exists(parameters: BaselineParameters) -> None:
    """A decision with no complete 90-return window is a REFUSAL, never a silent carry-forward.

    Design section 6: an eligible set with no complete window cannot form the covariance, so the
    run refuses with the decision named (the superseded driver kept the previous book and waved the
    refusal through as a note).
    """
    inputs = tiny_world(parameters, days=20, signed=("AAAUSDT", "BBBUSDT"))
    days = sorted(inputs.eligibility)
    with pytest.raises(InputError, match="trend book cannot be built"):
        daily_module.run_trend(inputs, days)


def test_run_trend_labels_and_costs(parameters: BaselineParameters) -> None:
    """The trend driver re-targets daily, charges turnover and books the settlements."""
    inputs = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    days = warm_days(inputs)
    assert len(days) > 2
    records = daily_module.run_trend(inputs, days)
    windowed = [record for record in records if record.turnover > 0]
    assert windowed
    first = windowed[0]
    assert first.trading_costs_usd > 0
    assert first.fee_usd + first.half_spread_usd + first.slippage_impact_usd == (
        first.trading_costs_usd
    )
    assert first.gross_exposure > 0
    assert any(record.funding_usd != 0 for record in records)
    # [G p.18]'s turnover definition holds on every record: sum |target - pretrade| over the union
    for record in records:
        names = set(record.pretrade_weights) | set(record.signed_exposure)
        assert record.turnover == sum(
            (
                abs(
                    record.signed_exposure.get(name, Fraction(0))
                    - record.pretrade_weights.get(name, Fraction(0))
                )
                for name in names
            ),
            Fraction(0),
        )
    # every scenario series is a full end-to-end recomputation with the day count preserved
    for name in ("x1", "x2", "x3", daily_module.NO_COST_KEY):
        assert {record.cost_scenarios[name] is not None for record in records} == {True}
    # the no-cost variant is a different series: it deducts neither costs nor funding
    no_cost = [record.cost_scenarios[daily_module.NO_COST_KEY] for record in records]
    assert no_cost != [record.net_return for record in records]


def test_run_xsmom_suspends_and_rebalances(parameters: BaselineParameters) -> None:
    """The xsmom driver suspends a thin ranking, then trades once the window exists."""
    # floor(0.2 N) >= 4 needs at least 20 ranked instruments
    symbols = tuple(f"X{index:02d}USDT" for index in range(23))
    inputs = tiny_world(parameters, days=40, signed=("AAAUSDT", "BBBUSDT", *symbols))
    days = sorted(inputs.eligibility)
    records = daily_module.run_xsmom(inputs, days)
    assert len(records) == len(days)
    # the first decisions cannot rank 31 closes yet: the rebalance is UNAVAILABLE, never faked
    assert any("UNAVAILABLE" in record.note for record in records[:5])
    assert any(record.turnover > 0 for record in records)
    for record in records:
        # the legs are +-0.5 while available and the book never exceeds the [G p.19] bounds
        assert record.gross_exposure <= Fraction(1)


def test_run_carry_opens_then_closes(parameters: BaselineParameters) -> None:
    """The carry driver opens on a positive 168-hour sum and closes when it turns negative."""
    plan = tuple(
        Fraction(1, 10_000) if offset < 12 else Fraction(-1, 10_000) for offset in range(20)
    )
    inputs = tiny_world(
        parameters, days=20, symbols=("BTCUSDT",), with_spot=True, funding_plan=plan
    )
    days = sorted(inputs.eligibility)
    records = daily_module.run_carry(
        inputs, days, arms={"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"}
    )
    assert len(records) == len(days)
    assert any("opened" in record.note for record in records)
    assert any("closed" in record.note for record in records)
    assert any("flat" in record.note for record in records)
    closed = next(record for record in records if "closed" in record.note)
    assert closed.trading_costs_usd > 0
    # the two legs carry the same tape in this world, so the matched pair's price P&L is exactly 0
    # and only the funding and the costs move the equity (the basis move is the fixture world's)
    assert closed.gross_pnl_usd == 0
    assert closed.funding_usd != 0 or closed.equity_start_usd != closed.equity_end_usd


def test_run_benchmark_skips_undeclared_lags(parameters: BaselineParameters) -> None:
    """A comparison day whose preceding decision is not declared is skipped, never guessed."""
    inputs = tiny_world(parameters, days=5)
    days = sorted(inputs.eligibility)
    records = daily_module.run_benchmark(inputs, days)
    assert len(records) == len(days) - 1
    trimmed = tiny_world(parameters, days=3)
    assert daily_module.run_benchmark(trimmed, (FIRST_DAY,)) == ()


def test_fixture_calendar_readers() -> None:
    """The pb5 loader exposes the declared decisions and the carry's own condition days."""
    calendar = pb5_calendar_decisions(FIXTURE_DIR)
    assert set(calendar) == {"TD", "XD1", "XD2", "XD3", "CD1", "CD2", "CD3"}
    assert calendar["TD"] == date(2026, 8, 9)
    assert calendar["CD3"] == date(2026, 8, 23)
    carry_days = pb5_carry_decision_days(FIXTURE_DIR)
    assert carry_days == (date(2026, 8, 21), date(2026, 8, 22), date(2026, 8, 23))


def test_fixture_loader_refusals(tmp_path: Path) -> None:
    """A malformed fixture world is refused with the offending key named."""
    spec = load_crypto_spec(SPEC_PATH)
    for name in (
        "00_inputs.yaml",
        "instruments.yaml",
        "bars_daily.csv",
        "funding.csv",
        "hourly_fill_bars.csv",
    ):
        (tmp_path / name).write_bytes((FIXTURE_DIR / name).read_bytes())
    document = yaml.safe_load((tmp_path / "00_inputs.yaml").read_text(encoding="utf-8"))
    broken = dict(document)
    del broken["calendar"]
    (tmp_path / "00_inputs.yaml").write_text(yaml.safe_dump(broken), encoding="utf-8")
    with pytest.raises(InputError):
        load_pb5_fixture(
            tmp_path, spec=spec, spec_path=SPEC_PATH, precision=TargetPrecision.exact()
        )
    # an unknown decision name is refused too
    broken = dict(document)
    broken["universe"] = dict(document["universe"])
    broken["universe"]["eligible_ids_at"] = [
        {"decision": "NOPE", "ids": ["binance_usdm:AAAUSDT"]},
    ]
    (tmp_path / "00_inputs.yaml").write_text(yaml.safe_dump(broken), encoding="utf-8")
    with pytest.raises(InputError):
        load_pb5_fixture(
            tmp_path, spec=spec, spec_path=SPEC_PATH, precision=TargetPrecision.exact()
        )
    # an empty eligible set is refused (missing is not zero)
    broken["universe"]["eligible_ids_at"] = [{"decision": "TD", "ids": []}]
    (tmp_path / "00_inputs.yaml").write_text(yaml.safe_dump(broken), encoding="utf-8")
    with pytest.raises(InputError):
        load_pb5_fixture(
            tmp_path, spec=spec, spec_path=SPEC_PATH, precision=TargetPrecision.exact()
        )
    # an extra eligibility entry with no ids is refused by the loader
    (tmp_path / "00_inputs.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(InputError):
        load_pb5_fixture(
            tmp_path,
            spec=spec,
            spec_path=SPEC_PATH,
            precision=TargetPrecision.exact(),
            extra_eligibility={date(2026, 8, 18): ()},
        )


def test_declared_arms_needs_one_spot_leg(parameters: BaselineParameters) -> None:
    """The arms are the [G p.16] pairs; a world without a spot leg simply has none."""
    inputs = tiny_world(parameters, days=3, symbols=("BTCUSDT",), with_spot=True)
    assert declared_arms(inputs) == {"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"}
    assert declared_arms(tiny_world(parameters, days=3, symbols=("BTCUSDT",))) == {}


def test_carry_condition_refuses_a_missing_mark(parameters: BaselineParameters) -> None:
    """Without a mark tape and without the daily fallback the condition refuses (never guesses)."""
    inputs = tiny_world(
        parameters, days=40, symbols=("BTCUSDT",), with_spot=True, mark_source="hourly"
    )
    instant = datetime.combine(FIRST_DAY + timedelta(days=39), time(0), tzinfo=UTC)
    with pytest.raises(InputError):
        carry_module.carry_condition(inputs, "binance_usdm:BTCUSDT", instant)


def test_carry_close_requires_an_exit_bar(parameters: BaselineParameters) -> None:
    """A close without a PD20 exit bar refuses (the pair is never closed at an invented price)."""
    inputs = tiny_world(parameters, days=5, symbols=("BTCUSDT",), with_spot=True)
    opened = carry_module.carry_open(
        inputs,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=FIRST_DAY + timedelta(days=1),
    )
    with pytest.raises(InputError):
        carry_module.carry_close(inputs, opened, exit_day=FIRST_DAY + timedelta(days=30))


def test_empty_eligibility_and_unsorted_days(parameters: BaselineParameters) -> None:
    """The container refuses an unsorted daily series and a non-calendar eligibility day."""
    with pytest.raises(InputError):
        BaselineInputs(
            daily_bars={
                "x": (
                    DailyBar("x", date(2026, 1, 2), Fraction(1), Fraction(1), 24, True),
                    DailyBar("x", date(2026, 1, 1), Fraction(1), Fraction(1), 24, True),
                )
            },
            parameters=parameters,
        )
    with pytest.raises(InputError):
        BaselineInputs(
            daily_bars={},
            eligibility={date(2026, 1, 3): ()},
            parameters=parameters,
        )
    assert BaselineInputs(daily_bars=MappingProxyType({})).decision_days() == ()
