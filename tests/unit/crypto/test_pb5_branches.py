"""PB5 branch tests: the validators, the refusal paths and the record helpers."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml
from tests.unit.crypto.pb5_world import FIRST_DAY, tiny_world

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines import report as report_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import venue_benchmark as benchmark_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.exact import exact_text
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    TargetPrecision,
    load_daily_bars_csv,
    load_instruments_yaml,
    return_window,
)
from aiquant.crypto.baselines.pb5_fixture import (
    load_pb5_fixture,
    pb5_calendar_decisions,
    pb5_carry_decision_days,
)
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.radical import Radical
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb5"


@pytest.fixture(scope="module")
def parameters() -> BaselineParameters:
    return BaselineParameters.from_spec(load_crypto_spec(SPEC_PATH), spec_path=SPEC_PATH)


@pytest.fixture(scope="module")
def inputs(parameters: BaselineParameters) -> BaselineInputs:
    return tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))


def _copy_world(tmp_path: Path) -> Path:
    for name in (
        "00_inputs.yaml",
        "instruments.yaml",
        "bars_daily.csv",
        "funding.csv",
        "hourly_fill_bars.csv",
    ):
        (tmp_path / name).write_bytes((FIXTURE_DIR / name).read_bytes())
    return tmp_path


def test_fixture_loader_structural_refusals(tmp_path: Path) -> None:
    """Every structural violation of the fixture world is refused with its key named."""
    spec = load_crypto_spec(SPEC_PATH)
    root = tmp_path / "world"
    root.mkdir()
    _copy_world(root)
    document = yaml.safe_load((root / "00_inputs.yaml").read_text(encoding="utf-8"))

    def rewrite(payload: object) -> None:
        (root / "00_inputs.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")

    def load() -> BaselineInputs:
        return load_pb5_fixture(
            root,
            spec=spec,
            spec_path=SPEC_PATH,
            precision=TargetPrecision.exact(),
        )

    # a non-mapping eligible_ids_at entry
    broken = {**document, "universe": {"eligible_ids_at": ["TD"], "note": "x"}}
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    # a non-list universe block
    broken = {**document, "universe": {"eligible_ids_at": {"TD": ["x"]}}}
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    # no universe block
    broken = {key: value for key, value in document.items() if key != "universe"}
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    # no calendar block
    broken = {key: value for key, value in document.items() if key != "calendar"}
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    # a calendar without decisions
    broken = {**document, "calendar": {"first_day": "2026-05-01T00:00:00.000Z"}}
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    with pytest.raises(InputError):
        pb5_calendar_decisions(root)
    with pytest.raises(InputError):
        pb5_carry_decision_days(root)
    # a decisions list entry that is not a mapping
    broken = {
        **document,
        "calendar": {**document["calendar"], "decisions": ["TD"]},
    }
    rewrite(broken)
    with pytest.raises(InputError):
        load()
    with pytest.raises(InputError):
        pb5_calendar_decisions(root)
    with pytest.raises(InputError):
        pb5_carry_decision_days(root)
    # a top-level document that is not a mapping
    (root / "00_inputs.yaml").write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(InputError):
        load()
    with pytest.raises(InputError):
        pb5_calendar_decisions(root)
    # metadata that does not cover every instrument
    rewrite(document)
    (root / "instruments.yaml").write_text("instruments: []\n", encoding="utf-8")
    with pytest.raises(InputError):
        load()


def test_instruments_yaml_refusals(tmp_path: Path) -> None:
    """The metadata reader refuses a non-mapping document, a missing list and a bad row."""
    path = tmp_path / "instruments.yaml"
    path.write_text("- a\n", encoding="utf-8")
    with pytest.raises(InputError):
        load_instruments_yaml(path)
    path.write_text("other: []\n", encoding="utf-8")
    with pytest.raises(InputError):
        load_instruments_yaml(path)
    path.write_text("instruments: ['x']\n", encoding="utf-8")
    with pytest.raises(InputError):
        load_instruments_yaml(path)


def test_csv_loader_refusals(tmp_path: Path) -> None:
    """A malformed daily or hourly row is refused, never parsed best-effort."""
    daily = tmp_path / "bars.csv"
    daily.write_text(
        "instrument_id,symbol,day,date,close,quote_volume,hours\n"
        "binance_usdm:AAAUSDT,AAAUSDT,0,2026-01-01,not-a-number,1,24\n"
    )
    with pytest.raises(InputError):
        load_daily_bars_csv(daily)
    daily.write_text(
        "instrument_id,symbol,day,date,close,quote_volume,hours\n"
        "binance_usdm:AAAUSDT,AAAUSDT,0,2026-01-01,1,1/0,24\n"
    )
    with pytest.raises(InputError):
        load_daily_bars_csv(daily)
    hourly = tmp_path / "hourly.csv"
    hourly.write_text(
        "instrument_id,symbol,open_time,close_time,open,close,quote_volume\n"
        "binance_usdm:AAAUSDT,AAAUSDT,2026-01-03T01:00:00.000Z,"
        "2026-01-03T01:59:59.999Z,1,1,1\n"
    )
    from aiquant.crypto.baselines.panels import load_hourly_bars_csv

    assert load_hourly_bars_csv(hourly)[0].close_usd == 1


def test_parameter_integer_path_validation(
    parameters: BaselineParameters, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A baseline parameter that is not an integer is refused by path."""
    spec = load_crypto_spec(SPEC_PATH)
    tree = {**spec.tree, "baselines": {**spec.tree["baselines"]}}
    tree["baselines"]["trend_lookback_days"] = {"value": "ninety", "source": "test"}
    broken = type(spec)(tree=tree, sha256=spec.sha256)
    with pytest.raises(InputError):
        BaselineParameters.from_spec(broken, spec_path=SPEC_PATH)


def test_eligibility_day_accepts_a_calendar_day(parameters: BaselineParameters) -> None:
    """A calendar-day key with a non-empty set is accepted (the calendar check is defensive)."""
    inputs = BaselineInputs(
        daily_bars={},
        eligibility={date(2026, 1, 3): ("x",)},
        parameters=parameters,
    )
    assert inputs.eligible_on(date(2026, 1, 3)) == ("x",)


def test_return_window_missing_and_unknown_reasons(parameters: BaselineParameters) -> None:
    """A gap after a listing is `unknown`; a zero-return day is a genuine zero (PD23)."""
    world = tiny_world(parameters, days=10, signed=("AAAUSDT", "BBBUSDT"))
    daily = dict(world.daily_bars)
    bars = list(daily["binance_usdm:AAAUSDT"])
    bars[4] = DailyBar(
        "binance_usdm:AAAUSDT",
        FIRST_DAY + timedelta(days=4),
        Fraction(1),
        Fraction(1),
        23,
        False,
        "outage",
    )
    daily["binance_usdm:AAAUSDT"] = tuple(bars)
    gapped = BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    window = return_window(gapped, "binance_usdm:AAAUSDT", FIRST_DAY + timedelta(days=9), 6)
    assert window.returns is None
    assert window.reason_code == "outage"
    # a day with no bar at all after the first bar is `unknown`
    without = {
        name: tuple(bar for bar in values if bar.day_utc != FIRST_DAY + timedelta(days=4))
        for name, values in daily.items()
    }
    holed = BaselineInputs(
        daily_bars=MappingProxyType(without),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    assert (
        return_window(holed, "binance_usdm:AAAUSDT", FIRST_DAY + timedelta(days=9), 6).reason_code
        == "unknown"
    )


def test_trend_signal_validators() -> None:
    """A signal's status and its skip reason are validated."""
    with pytest.raises(InputError):
        trend_module.TrendSignal(
            instrument_id="x",
            decision_day=date(2026, 1, 1),
            status="NOPE",
            sign=0,
            compounded_cumulative=None,
            arithmetic_cumulative=None,
            usable_closes=0,
            closes_required=91,
            returns=None,
        )
    with pytest.raises(InputError):
        trend_module.TrendSignal(
            instrument_id="x",
            decision_day=date(2026, 1, 1),
            status=trend_module.IN_BOOK,
            sign=1,
            compounded_cumulative=None,
            arithmetic_cumulative=None,
            usable_closes=0,
            closes_required=91,
            returns=None,
        )
    with pytest.raises(InputError):
        trend_module.TrendSignal(
            instrument_id="x",
            decision_day=date(2026, 1, 1),
            status=trend_module.SKIPPED_INCOMPLETE_WINDOW,
            sign=0,
            compounded_cumulative=None,
            arithmetic_cumulative=None,
            usable_closes=0,
            closes_required=91,
            returns=None,
        )


def test_trend_execution_unfilled_and_cost_guards(parameters: BaselineParameters) -> None:
    """A target with no PD20 bar is unfilled; a bad cost multiplier and a bad lot step refuse."""
    world = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    book = trend_module.trend_book(world, world.decision_days()[-1])
    trimmed = BaselineInputs(
        daily_bars=world.daily_bars,
        hourly_bars=MappingProxyType({}),
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    execution = trend_module.trend_execution(trimmed, book)
    assert execution.fills == ()
    assert execution.unfilled == book.in_book
    assert execution.total_filled_notional_usd == 0
    with pytest.raises(InputError):
        execution.cost_usd(0)
    with pytest.raises(InputError):
        trend_module._floor_to_lot(Fraction(1), Fraction(0))
    # a missing decision-day close refuses (the forbidden price must still be recorded)
    no_daily = BaselineInputs(
        daily_bars=MappingProxyType({}),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    with pytest.raises(InputError):
        trend_module.trend_execution(no_daily, book)


def test_trend_execution_reports_the_zero_latency_counterfactual(
    parameters: BaselineParameters,
) -> None:
    """The forbidden zero-latency notional and the unfilled list are part of the record.

    The notional is asserted on the **exact value** and on its rendering: this world compounds 100
    days of 1 % steps, so the notional's exact text is longer than the class-7 limit and the record
    carries its digest form (`aiquant.crypto.baselines.exact`), never a raw ``str`` of the value.
    """
    world = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    book = trend_module.trend_book(world, world.decision_days()[-1])
    execution = trend_module.trend_execution(world, book)
    mapping = execution.as_mapping()
    assert mapping["no_fill_at_the_signal_price"] is True
    assert execution.zero_latency_notional_usd > 0
    assert mapping["zero_latency_notional_usd"] == exact_text(execution.zero_latency_notional_usd)
    assert all(
        fill.fill_price_usd != fill.decision_price_usd
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    )


def test_trend_account_validators(parameters: BaselineParameters) -> None:
    """A held position without a mark refuses; an empty account reports the starting equity."""
    world = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    book = trend_module.trend_book(world, world.decision_days()[-1])
    execution = trend_module.trend_execution(world, book)
    account = trend_module.trend_account(world, execution, days=1)
    assert account.final_equity_usd == account.days[-1].equity_end_usd
    assert len(account.equity_series()) == 1
    mapping = account.as_mapping()
    assert mapping["denominator_label"] == trend_module.TREND_DENOMINATOR_LABEL
    empty = trend_module.TrendAccount(
        days=(),
        starting_equity_usd=Fraction(100),
        denominator_usd=Fraction(100),
        denominator_label="x",
        cost_scenarios=MappingProxyType({}),
        no_cost_returns=(),
        precision_text="x",
    )
    assert empty.final_equity_usd == 100
    # a missing close for a held position refuses
    holed = BaselineInputs(
        daily_bars=MappingProxyType(
            {
                name: tuple(bar for bar in bars if bar.day_utc != account.days[0].day_utc)
                for name, bars in world.daily_bars.items()
            }
        ),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    with pytest.raises(InputError):
        trend_module.trend_account(holed, execution, days=1)


def test_weight_is_zero_helper(inputs: BaselineInputs) -> None:
    """The flat-weight helper decides exactly."""
    assert trend_module.weight_is_zero(Fraction(0)) is True
    assert trend_module.weight_is_zero(Radical.of_square(Fraction(2))) is False


def test_xsmom_ranking_empty_and_signal_validators(parameters: BaselineParameters) -> None:
    """An empty ranking suspends; the ranking record maps faithfully."""
    world = tiny_world(parameters, days=5, signed=("AAAUSDT", "BBBUSDT"))
    ranking = xsmom_module.xsmom_ranking(world, world.decision_days()[-1])
    assert ranking.ranked == ()
    mapping = ranking.as_mapping()
    assert mapping["ranked_count"] == 0
    assert mapping["skipped"]
    legs = xsmom_module.xsmom_legs(ranking, min_per_leg=4, leg_weight=Fraction(1, 2))
    assert legs.as_mapping()["available"] is False
    assert legs.gross_weight == 0
    assert legs.net_weight == 0
    ranked_world = tiny_world(parameters, days=33, signed=("AAAUSDT", "BBBUSDT"))
    ranked = xsmom_module.xsmom_ranking(ranked_world, ranked_world.decision_days()[-1])
    assert ranked.as_mapping()["ranked"][0]["rank"] == 1


def test_xsmom_zero_growth_refuses(parameters: BaselineParameters) -> None:
    """A book whose growth factor is zero cannot be reweighted or revalued."""
    world = tiny_world(parameters, days=40, signed=("AAAUSDT", "BBBUSDT"))
    day = world.decision_days()[-1]
    # a weight whose day-return product is exactly -1 makes the growth factor zero
    day_return = xsmom_module.day_return(world, "binance_usdm:AAAUSDT", day)
    with pytest.raises(InputError):
        xsmom_module.drifted_weights(world, {"binance_usdm:AAAUSDT": -1 / day_return}, day)


def test_xsmom_day_return_refuses_a_missing_close(parameters: BaselineParameters) -> None:
    """A day in an unarchived month is an acquisition hole: the held book refuses, never fills."""
    world = tiny_world(parameters, days=40, signed=("AAAUSDT", "BBBUSDT"))
    holed = BaselineInputs(
        daily_bars=MappingProxyType(
            {
                name: tuple(bar for bar in bars if bar.day_utc != FIRST_DAY + timedelta(days=35))
                for name, bars in world.daily_bars.items()
            }
        ),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    # this world declares no archive coverage, so the missing day cannot be a venue no-trade day:
    # it is an acquisition hole (the class-9 disambiguation) and refuses loudly
    with pytest.raises(InputError, match="acquisition hole"):
        xsmom_module.day_return(holed, "binance_usdm:AAAUSDT", FIRST_DAY + timedelta(days=36))
    with pytest.raises(InputError, match="acquisition hole"):
        xsmom_module.day_return(world, "nope", FIRST_DAY + timedelta(days=36))
    # an empty book revalues to exactly 1 and no contributions
    assert xsmom_module.revalue(world, {}, FIRST_DAY + timedelta(days=35)) == (
        Fraction(1),
        Fraction(0),
        Fraction(0),
    )


def test_benchmark_membership_and_turnover_guards(parameters: BaselineParameters) -> None:
    """An empty membership has no weight; a missing close refuses; the records map faithfully."""
    empty = benchmark_module.BenchmarkMembership(
        comparison_day=FIRST_DAY, membership_decision_day=FIRST_DAY, ids=()
    )
    assert empty.n == 0
    with pytest.raises(InputError):
        _ = empty.weight
    world = tiny_world(parameters, days=6, signed=("AAAUSDT", "BBBUSDT"))
    days = world.decision_days()
    benchmark = benchmark_module.venue_benchmark(world, days[1:])
    assert benchmark.as_mapping()["days"]
    assert benchmark_module.cash_comparator(days).as_mapping()["cumulative_return"] == "0"
    btc = benchmark_module.btc_buy_and_hold(
        world,
        instrument_id="binance_usdm:AAAUSDT",
        information_day=FIRST_DAY,
        valuation_day=days[-1],
    )
    assert btc.as_mapping()["two_point_return"] == str(btc.two_point_return)
    with pytest.raises(InputError):
        benchmark_module.btc_buy_and_hold(
            world,
            instrument_id="nope",
            information_day=FIRST_DAY,
            valuation_day=days[-1],
        )
    # a comparison day needs its lagged membership AND the members' closes
    with pytest.raises(InputError):
        benchmark_module.venue_benchmark(world, (FIRST_DAY,))
    missing_lag = tiny_world(parameters, days=6, signed=("AAAUSDT", "BBBUSDT"))
    with pytest.raises(InputError):
        benchmark_module.lagged_membership(missing_lag, FIRST_DAY)
    holed = BaselineInputs(
        daily_bars=MappingProxyType({}),
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    with pytest.raises(InputError):
        benchmark_module.venue_benchmark(holed, days)


def test_benchmark_missing_close_excludes_and_records(parameters: BaselineParameters) -> None:
    """A member with no usable close is EXCLUDED from that day and recorded, not a run-killer.

    The real run died on ``binance_usdm:FILUSDT 2022-02-26: the closes needed to value the
    benchmark are unavailable`` (the PB1 archive's own holes, D106). The skip-and-record discipline
    applies: the valued members are equal-weighted among themselves (never 1/n with a zero), the
    exclusion carries its [G p.7] reason, and only a day with NO valued member refuses.
    """
    world = tiny_world(parameters, days=8, signed=("AAAUSDT", "BBBUSDT"))
    days = sorted(world.eligibility)[1:]
    benchmark = benchmark_module.venue_benchmark(world, days)
    full = benchmark.days[1]
    assert full.valued_n == full.n == 2
    assert full.excluded == ()
    # drop BBBUSDT's daily bar on the comparison day: it cannot be valued, AAAUSDT can
    holed_day = days[1]
    daily = dict(world.daily_bars)
    daily["binance_usdm:BBBUSDT"] = tuple(
        bar for bar in daily["binance_usdm:BBBUSDT"] if bar.day_utc != holed_day
    )
    holed = replace(world, daily_bars=MappingProxyType(daily))
    trimmed = benchmark_module.venue_benchmark(holed, days)
    day = trimmed.days[1]
    assert day.valued_n == 1
    assert day.n == 2
    assert day.excluded == (("binance_usdm:BBBUSDT", "no_trade"),)
    assert list(day.contributions) == ["binance_usdm:AAAUSDT"]
    # the single valued member carries the whole equal weight (1/m, not 1/n)
    assert day.contributions["binance_usdm:AAAUSDT"] == day.benchmark_return
    # the hole is a two-day fact (the day of the missing bar and the day after, whose previous
    # close it is): both record the exclusion, and the day after that values both members again
    assert trimmed.days[2].valued_n == 1
    assert trimmed.days[2].excluded == (("binance_usdm:BBBUSDT", "no_trade"),)
    assert trimmed.days[3].valued_n == 2
    # a day where NO member can be valued refuses: the benchmark has no return to report
    stripped = replace(
        holed,
        daily_bars=MappingProxyType(
            {
                name: tuple(
                    bar
                    for bar in bars
                    if bar.day_utc not in (holed_day, holed_day - timedelta(days=1))
                )
                for name, bars in holed.daily_bars.items()
            }
        ),
    )
    with pytest.raises(InputError, match="no member of the lagged membership"):
        benchmark_module.venue_benchmark(stripped, days)


def test_carry_records_and_guards(parameters: BaselineParameters) -> None:
    """The carry's records map faithfully and its guards refuse a bad lot step or exit bar."""
    world = tiny_world(parameters, days=40, symbols=("BTCUSDT",), with_spot=True)
    opened = carry_module.carry_open(
        world,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=world.decision_days()[0],
    )
    assert opened.as_mapping()["matched_quantity"] == str(opened.matched_quantity)
    close = carry_module.carry_close(world, opened, exit_day=world.decision_days()[20])
    payments = carry_module.carry_payments(world, opened, until_utc=close.exit_instant_utc)
    assert payments
    assert carry_module.funding_sum_text(payments) != "0"
    # a zero-length window has no payments at all
    same_day = carry_module.carry_payments(world, opened, until_utc=opened.fill_instant_utc)
    assert same_day == ()
    assert carry_module.funding_sum_text(same_day) == "0"
    flows = carry_module.carry_ledger_flows(opened, close, payments)
    assert flows.as_mapping()["denominator_label"] == carry_module.CARRY_DENOMINATOR_LABEL
    assert carry_module.RESEARCH_FRAMING in str(flows.as_mapping()["research_framing"])
    with pytest.raises(InputError):
        carry_module._floor_to_lot(Fraction(1), Fraction(0))
    # a missing fill bar refuses the open
    stripped = BaselineInputs(
        daily_bars=world.daily_bars,
        hourly_bars=MappingProxyType({}),
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=parameters,
        mark_source=world.mark_source,
    )
    with pytest.raises(InputError):
        carry_module.carry_open(
            stripped,
            instrument_id="binance_usdm:BTCUSDT",
            spot_instrument_id="binance_spot:BTCUSDT_SPOT",
            decision_day=world.decision_days()[0],
        )


def test_daily_driver_guards(parameters: BaselineParameters) -> None:
    """The driver's typed refusals: parameters, a day gap, a missing book, a missing cap median."""
    world = tiny_world(parameters, days=5, symbols=("BTCUSDT",), with_spot=True)
    parameterless = BaselineInputs(
        daily_bars=world.daily_bars,
        hourly_bars=world.hourly_bars,
        funding=world.funding,
        terms=world.terms,
        eligibility=world.eligibility,
        parameters=None,
        mark_source=world.mark_source,
    )
    with pytest.raises(InputError):
        daily_module.run_trend(parameterless, sorted(world.eligibility))
    # the once-daily schedule is refused when a decision day is missing between two decisions
    with pytest.raises(InputError, match="consecutive"):
        daily_module.consecutive_days([FIRST_DAY, FIRST_DAY + timedelta(days=2)])
    with pytest.raises(InputError, match="at least one decision day"):
        daily_module.consecutive_days([])
    # a world whose whole sample is the build-up records warm-up skips (design section 4.1.2:
    # PD22 skips the instrument, and with no book ever built there is nothing to carry forward),
    # never a run-killing refusal - see the daily suite's warm-up/mid-run split test
    warmup = daily_module.run_trend(world, sorted(world.eligibility))
    assert warmup
    assert all("warm-up" in record.note for record in warmup)
    # a trend execution whose PD27 median is not sourced refuses that order, never fills uncapped
    warm = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    warm_days = daily_module.consecutive_days(_warm_trend_days(warm))
    refused = daily_module.run_trend(warm, warm_days, participation_medians=MappingProxyType({}))
    assert refused[-1].skipped
    assert any("participation_volume_missing" in record.note for record in refused)
    # nothing is ever filled, so no position is ever held: no P&L and no cost anywhere
    assert all(record.gross_pnl_usd == 0 for record in refused)
    assert all(record.trading_costs_usd == 0 for record in refused)
    # an actual cap: a zero-volume world caps every order to zero, so nothing is ever filled
    zero_volume = {name: Fraction(0) for name in warm.terms}
    capped = daily_module.run_trend(
        warm,
        warm_days,
        participation_medians=MappingProxyType(dict.fromkeys(warm_days, zero_volume)),
    )
    assert all(record.trading_costs_usd == 0 for record in capped)
    assert any(fill_capped(record) for record in capped)
    # a world that declares the [G p.16] arm (a perpetual with its spot leg) whose carry the run
    # does not pass REFUSES: the arm is never silently omitted from a run whose denominators name
    # it (the round-2 defect this test supersedes codified the omission)
    spot_world = tiny_world(
        parameters, days=120, symbols=("BTCUSDT",), signed=("AAAUSDT", "BBBUSDT"), with_spot=True
    )
    days = _warm_trend_days(spot_world)
    with pytest.raises(InputError, match="declares the carry arm"):
        daily_module.run_all(spot_world, days)
    series = daily_module.run_all(
        spot_world, days, arms={"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"}
    )
    assert set(series) == {"trend", "xsmom", "venue_benchmark", "carry"}
    # a world that declares no spot leg declares no arm, so its three baselines are complete ...
    no_spot = tiny_world(parameters, days=100, symbols=("BTCUSDT",), signed=("AAAUSDT", "BBBUSDT"))
    no_spot_days = _warm_trend_days(no_spot)
    assert set(daily_module.run_all(no_spot, no_spot_days)) == {
        "trend",
        "xsmom",
        "venue_benchmark",
    }
    # ... and an arm the world does not declare is never invented
    with pytest.raises(InputError, match="does not declare"):
        daily_module.run_all(
            no_spot,
            no_spot_days,
            arms={"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"},
        )
    del world


def _warm_trend_days(inputs: BaselineInputs) -> tuple[date, ...]:
    """The decision days whose book builds (the real run's post-warm-up sample)."""
    from aiquant.crypto.baselines import trend as trend_module

    out: list[date] = []
    for day in sorted(inputs.eligibility):
        try:
            trend_module.trend_book(inputs, day)
        except InputError:
            continue
        out.append(day)
    return tuple(out)


def fill_capped(record: daily_module.DailyBaselineRecord) -> bool:
    """True iff the record's note says the PD27 cap bound that day."""
    return "capped at 0.1 %" in record.note


def test_xsmom_funding_interval_settles_before_the_decision(parameters: BaselineParameters) -> None:
    """A settlement exactly at the previous decision belongs to the previous record ([G p.17]).

    The xsmom's interval is ``(previous decision, this decision]``: the settlement at exactly the
    previous decision instant settled on the book held **before** that decision (charged by the
    previous record), never on the book this record holds; the settlement exactly at this decision's
    instant IS charged here (the fill is still an hour away). The superseded calendar-day read
    charged the left-edge settlement to the new book and dropped the right-edge one.
    """
    inputs = _interval_world(parameters)
    days = sorted(inputs.eligibility)[-2:]
    decisions = [xsmom_module.xsmom_decision(inputs, day) for day in days]
    account = xsmom_module.xsmom_account(inputs, decisions)
    second = account.days[1]
    # the world carries one settlement at exactly each decision instant and one 8 h later
    book = {name: weight for name, weight in account.days[0].target_weights.items() if weight != 0}
    assert book
    from aiquant.crypto.baselines.xsmom import decision_instant_utc

    start = decision_instant_utc(days[0])
    end = decision_instant_utc(days[1])
    expected = Fraction(0)
    for name, weight in book.items():
        for row in inputs.funding_rows(name):
            if start < row.calc_time_utc <= end:
                expected += weight * second.equity_start_usd * row.rate_decimal
    assert second.funding_usd == expected
    # the settlement at exactly the second decision instant is charged here ...
    at_second = [
        row for name in book for row in inputs.funding_rows(name) if row.calc_time_utc == end
    ]
    assert at_second, "the synthetic world declares the boundary settlement"
    # ... and the one at exactly the first decision instant is not
    at_first = [
        row for name in book for row in inputs.funding_rows(name) if row.calc_time_utc == start
    ]
    assert at_first, "the previous decision instant's settlement is not in this interval"
    # the first record has no book of its own (it sets one), so it charges no settlement at all
    assert account.days[0].funding_usd == 0


def _interval_world(parameters: BaselineParameters) -> BaselineInputs:
    """A world with one funding settlement exactly at each decision instant and one at 08:00."""
    from aiquant.crypto.baselines.panels import FundingRow, HourlyBar, InstrumentTerms

    # enough instruments for the xsmom min-4 legs, each with its own amplitude so the ranking is
    # deterministic
    ids = tuple(f"binance_usdm:X{index:02d}USDT" for index in range(23))
    daily: dict[str, list[DailyBar]] = {}
    hourly: dict[str, list[HourlyBar]] = {}
    funding: dict[str, list[FundingRow]] = {}
    terms: dict[str, InstrumentTerms] = {}
    for position, instrument_id in enumerate(ids):
        close = Fraction(100)
        bars: list[DailyBar] = []
        hours: list[HourlyBar] = []
        rows: list[FundingRow] = []
        for offset in range(40):
            up = Fraction(101 + position, 100)
            close = close * (up if offset % 2 == 0 else Fraction(102, 100))
            day = FIRST_DAY + timedelta(days=offset)
            bars.append(
                DailyBar(
                    instrument_id=instrument_id,
                    day_utc=day,
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                    hours_present=24,
                    usable=True,
                )
            )
            for hour in (0, 1, 8):
                hours.append(
                    HourlyBar(
                        instrument_id=instrument_id,
                        open_time_utc=datetime.combine(day, time(hour), tzinfo=UTC),
                        close_time_utc=datetime.combine(day, time(hour, 59, 59), tzinfo=UTC),
                        open_usd=close,
                        close_usd=close,
                        quote_volume_usd=Fraction(1_000_000),
                    )
                )
                if hour in (0, 8):
                    # a distinct rate per instrument: the long and short legs must not cancel, so
                    # the interval's edges are actually observable in the total
                    rows.append(
                        FundingRow(
                            instrument_id=instrument_id,
                            calc_time_utc=datetime.combine(day, time(hour), tzinfo=UTC),
                            interval_hours=8,
                            rate_decimal=Fraction(1 + position, 10_000),
                        )
                    )
        daily[instrument_id] = bars
        hourly[instrument_id] = hours
        funding[instrument_id] = rows
        terms[instrument_id] = InstrumentTerms(
            instrument_id=instrument_id,
            symbol=instrument_id.split(":")[1],
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            funding_interval_hours=8,
        )
    return BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(
            {FIRST_DAY + timedelta(days=offset): ids for offset in range(1, 40)}
        ),
        parameters=parameters,
        mark_source="daily",
    )


def test_report_record_helpers(tmp_path: Path) -> None:
    """The report's small helpers cover their degenerate paths."""
    assert report_module.max_drawdown(()) == (Fraction(0), 0, None, None)
    assert report_module.worst_week((), ()) == (Fraction(0), None)
    assert report_module._integer_sqrt(0) == 0
    assert report_module._sqrt_fraction(Fraction(0)) == 0
    with pytest.raises(InputError):
        report_module._integer_sqrt(-1)
    assert report_module._jsonable(Fraction(1, 2)) == "1/2"
    assert report_module._jsonable(date(2026, 1, 1)) == "2026-01-01"
    assert report_module._jsonable({"a": (Fraction(1),)}) == {"a": ["1"]}
    assert report_module._jsonable("text") == "text"
    assert isinstance(report_module._jsonable(7), int)
    # a source whose days are unordered is refused
    with pytest.raises(InputError):
        report_module.BaselineSource(
            name="x",
            label="x",
            denominator_usd=Fraction(1),
            denominator_label="1.0",
            precision_text="x",
            days=(date(2026, 1, 2), date(2026, 1, 1)),
            net_returns=(Fraction(0), Fraction(0)),
            no_cost_returns=(Fraction(0), Fraction(0)),
            gross_pnl_usd=(Fraction(0), Fraction(0)),
            funding_usd=(Fraction(0), Fraction(0)),
            trading_costs_usd=(Fraction(0), Fraction(0)),
            gross_exposure=(Fraction(0), Fraction(0)),
            net_exposure=(Fraction(0), Fraction(0)),
            turnover=(Fraction(0), Fraction(0)),
            starting_equity_usd=Fraction(1),
            equity_usd=(Fraction(1), Fraction(1)),
        )
    # a packet of an empty source is well defined
    source = report_module.BaselineSource(
        name="empty",
        label="x",
        denominator_usd=Fraction(1),
        denominator_label="1.0",
        precision_text="x",
        days=(),
        net_returns=(),
        no_cost_returns=(),
        gross_pnl_usd=(),
        funding_usd=(),
        trading_costs_usd=(),
        gross_exposure=(),
        net_exposure=(),
        turnover=(),
        starting_equity_usd=Fraction(1),
        equity_usd=(),
    )
    packet = report_module.baseline_packet(source)
    assert packet.n_days == 0
    assert packet.max_drawdown == 0
    assert packet.worst_day_date is None
    assert packet.as_mapping()["cumulative_equity"]["usd"] == "1"
    assert (
        report_module.BaselineReport(
            header=MappingProxyType({}),
            sources=MappingProxyType({}),
            packets=MappingProxyType({}),
        ).label_set
        == benchmark_module.LABELS
    )


def test_report_renders_the_comparators_and_exceptions(tmp_path: Path) -> None:
    """A report with only a comparator still renders its packet section and the exceptions."""
    world = tiny_world(
        BaselineParameters.from_spec(load_crypto_spec(SPEC_PATH), spec_path=SPEC_PATH),
        days=6,
        signed=("AAAUSDT", "BBBUSDT"),
    )
    benchmark = benchmark_module.venue_benchmark(world, world.decision_days()[1:])
    source = report_module.venue_benchmark_source(benchmark)
    report = report_module.baseline_report(header={"report": "test"}, sources=(source,))
    markdown = report_module.render_markdown(report)
    assert "venue_benchmark" in markdown
    assert "E4" in markdown
    assert "E5" in markdown
    assert "VENUE ADAPTATION" in markdown


def test_hourly_bar_record_mapping(parameters: BaselineParameters) -> None:
    """An hourly bar's fields are validated and a funding row maps to its day."""
    start = datetime(2026, 1, 1, 1, tzinfo=UTC)
    bar = HourlyBar("x", start, start + timedelta(hours=1), Fraction(1), Fraction(1), Fraction(0))
    assert bar.close_time_utc == start + timedelta(hours=1)
    row = FundingRow("x", start, 8, Fraction(1))
    assert row.calc_time_utc == start
    terms = InstrumentTerms("x", "X", Fraction(1, 100), Fraction(10))
    assert terms.symbol == "X"
    del parameters


def test_held_mark_uses_the_incomplete_days_own_last_close(
    parameters: BaselineParameters,
) -> None:
    """Class 8: a held position is valued at the incomplete day's OWN last traded close.

    The controller's decision: that close is a fresh, real venue observation - D68's prohibition
    targets carrying an OLD day's mark forward without a fresh quote, and PD23's complete-day rule
    governs usability for signals, fills, eligibility and the benchmark composition. The valuation
    records its provenance (``incomplete_day_last_close`` with the hour count); the incomplete bar
    stays unusable everywhere a *signal* is consumed; the next complete day reverts; and a day with
    no traded close at all still refuses.
    """
    from dataclasses import replace as dataclass_replace

    world = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT", "CCCUSDT"))
    days = daily_module.consecutive_days(_warm_trend_days(world))
    holed_day = days[2]
    instrument_id = "binance_usdm:AAAUSDT"
    bars = world.daily_bars[instrument_id]
    patched = tuple(
        dataclass_replace(bar, hours_present=23, usable=False, reason="no_trade")
        if bar.day_utc == holed_day
        else bar
        for bar in bars
    )
    daily = dict(world.daily_bars)
    daily[instrument_id] = patched
    # the synthetic world has no mark tape, so a settlement on the holed day would read the daily
    # fallback and refuse (the real run's D98 marks come from the markPriceKlines tape); that one
    # day's settlement rows are dropped so the class-8 mark is what this test measures
    funding = dict(world.funding)
    funding[instrument_id] = tuple(
        row for row in funding[instrument_id] if row.calc_time_utc.date() != holed_day
    )
    holed = dataclass_replace(
        world, daily_bars=MappingProxyType(daily), funding=MappingProxyType(funding)
    )
    last_close = next(bar.close_usd for bar in bars if bar.day_utc == holed_day)
    value, provenance = trend_module.held_mark(holed, instrument_id, holed_day)
    assert value == last_close
    assert provenance == "incomplete_day_last_close(hours=23,reason=no_trade)"
    # the incomplete bar stays unusable where a signal, a fill or a window consumes a close
    with pytest.raises(InputError, match="stale mark is never carried"):
        trend_module.close_on(holed, instrument_id, holed_day)
    # the incomplete day never enters a signal window: the next decision's window covers it and
    # the instrument is skipped for that decision (PD22), never silently zero-filled
    later = next(
        item
        for item in trend_module.trend_signals(holed, days[3])
        if item.instrument_id == instrument_id
    )
    assert later.status != trend_module.IN_BOOK
    # the benchmark composition excludes the member that day (the complete-day rule holds there)
    benchmark = benchmark_module.venue_benchmark(holed, (holed_day,))
    assert benchmark.days[0].excluded
    assert benchmark.days[0].excluded[0][0] == instrument_id
    # a day with no traded close at all refuses
    holed_bar = next(bar for bar in patched if bar.day_utc == holed_day)
    zero = dataclass_replace(
        holed_bar, hours_present=0, close_usd=Fraction(0), usable=False, reason="no_trade"
    )
    zeroed = dataclass_replace(
        holed,
        daily_bars=MappingProxyType(
            {
                **daily,
                instrument_id: tuple(zero if bar.day_utc == holed_day else bar for bar in patched),
            }
        ),
    )
    with pytest.raises(InputError, match="no traded close"):
        trend_module.held_mark(zeroed, instrument_id, holed_day)
    # the driver values the held position at that close, records the provenance, and reverts the
    # next day (whose bar is complete)
    records = daily_module.run_trend(holed, days[:4])
    held_record = records[2]
    assert held_record.mark_provenance == {
        instrument_id: "incomplete_day_last_close(hours=23,reason=no_trade)"
    }
    assert records[3].mark_provenance == {}


def test_venue_no_trade_day_holds_the_prior_mark(parameters: BaselineParameters) -> None:
    """Class 9: a venue no-trade day holds the prior mark (recorded); holes still refuse.

    One hard disambiguation: a day whose month the manifest carries no entry for is an
    ACQUISITION hole and refuses loudly; a row-less day inside an archived month is a venue
    no-trade day - the venue produced no new information, so the truthful value change is zero
    and the position keeps its last observed mark, recorded as ``venue_no_trade_day``.
    """
    from dataclasses import replace as dataclass_replace

    world = tiny_world(parameters, days=140, signed=("AAAUSDT", "BBBUSDT", "CCCUSDT"))
    days = daily_module.consecutive_days(_warm_trend_days(world))
    quiet = days[2]
    instrument_id = "binance_usdm:AAAUSDT"
    bars = world.daily_bars[instrument_id]
    remaining = tuple(bar for bar in bars if bar.day_utc != quiet)
    periods = {(bar.day_utc.year, bar.day_utc.month) for bar in bars}
    # a row-less venue day has NO klines rows at all: the hourly tape too, so nothing fills that day
    hours = tuple(
        bar for bar in world.hourly_bars[instrument_id] if bar.open_time_utc.date() != quiet
    )
    # the synthetic world has no mark tape, so that day's settlement rows are dropped (a real
    # run reads its D98 marks from the markPriceKlines tape)
    funding = dict(world.funding)
    funding[instrument_id] = tuple(
        row for row in funding[instrument_id] if row.calc_time_utc.date() != quiet
    )
    covered = dataclass_replace(
        world,
        daily_bars=MappingProxyType({**dict(world.daily_bars), instrument_id: remaining}),
        hourly_bars=MappingProxyType({**dict(world.hourly_bars), instrument_id: hours}),
        funding=MappingProxyType(funding),
        archive_periods=MappingProxyType({instrument_id: frozenset(periods)}),
    )
    prior_day = next(bar.day_utc for bar in reversed(remaining) if bar.day_utc < quiet)
    prior_close = next(
        bar.close_usd for bar in remaining if bar.day_utc == quiet - timedelta(days=1)
    )
    value, provenance = trend_module.held_mark(covered, instrument_id, quiet)
    assert value == prior_close
    assert provenance == f"venue_no_trade_day(prior_mark={prior_day.isoformat()})"
    # the unchanged mark makes the day's P&L contribution exactly zero
    records = daily_module.run_trend(covered, days[:4])
    day_record = records[2]
    assert day_record.mark_provenance == {
        instrument_id: f"venue_no_trade_day(prior_mark={prior_day.isoformat()})"
    }
    assert day_record.contributions.get(instrument_id, Fraction(0)) == 0
    # (a) the same missing day in a month the manifest has no entry for: an ACQUISITION hole
    uncovered = dataclass_replace(
        covered,
        archive_periods=MappingProxyType(
            {
                instrument_id: frozenset(
                    (y, m) for y, m in periods if (y, m) != (quiet.year, quiet.month)
                )
            }
        ),
    )
    with pytest.raises(InputError, match="acquisition hole"):
        trend_module.held_mark(uncovered, instrument_id, quiet)
    # (a) with no declared coverage at all the missing day is treated as an acquisition hole too
    with pytest.raises(InputError, match="acquisition hole"):
        trend_module.held_mark(
            dataclass_replace(
                world,
                daily_bars=MappingProxyType({**dict(world.daily_bars), instrument_id: remaining}),
                funding=MappingProxyType(funding),
            ),
            instrument_id,
            quiet,
        )
    # (c) no prior observation exists: the first day of an instrument cannot be held through
    first_day = bars[0].day_utc
    with pytest.raises(InputError, match="no prior observed mark"):
        trend_module.held_mark(
            dataclass_replace(
                covered,
                daily_bars=MappingProxyType(
                    {
                        **dict(covered.daily_bars),
                        instrument_id: tuple(bar for bar in remaining if bar.day_utc != first_day),
                    }
                ),
            ),
            instrument_id,
            first_day,
        )


def test_a_terminated_instrument_closes_at_its_last_observed_mark(
    parameters: BaselineParameters,
) -> None:
    """Class 10: the venue ENDED the instrument - the held position closes at its last mark.

    A month strictly after the symbol's last archived period is a venue FACT (the archive ends),
    never an acquisition hole (a hole inside the traded span). The held position is realized at
    the last observed close - the D52/D55 last-valid-close convention - with no cost (the venue no
    longer trades, so there is no executed order to charge; [G p.18]'s actual traded notional is
    zero by construction) and is gone from the book afterwards.
    """
    world = tiny_world(parameters, days=140, signed=("AAAUSDT", "BBBUSDT", "CCCUSDT"))
    days = daily_module.consecutive_days(_warm_trend_days(world))
    instrument_id = "binance_usdm:AAAUSDT"
    ended = next(day for day in days if day.month == 5)
    bars = world.daily_bars[instrument_id]
    observed = tuple(bar for bar in bars if bar.day_utc < ended)
    last_day = observed[-1].day_utc
    hours = tuple(
        bar for bar in world.hourly_bars[instrument_id] if bar.open_time_utc.date() < ended
    )
    funding = dict(world.funding)
    # a terminated venue has no further settlements: the funding tape ends with the instrument
    funding[instrument_id] = tuple(
        row for row in funding[instrument_id] if row.calc_time_utc.date() < ended
    )
    covered = replace(
        world,
        daily_bars=MappingProxyType({**dict(world.daily_bars), instrument_id: observed}),
        hourly_bars=MappingProxyType({**dict(world.hourly_bars), instrument_id: hours}),
        funding=MappingProxyType(funding),
        archive_periods=MappingProxyType(
            {instrument_id: frozenset((bar.day_utc.year, bar.day_utc.month) for bar in observed)}
        ),
    )
    assert trend_module.held_mark(covered, instrument_id, ended) == (
        observed[-1].close_usd,
        f"terminated({last_day.isoformat()})",
    )
    index = days.index(ended)
    records = daily_module.run_trend(covered, days[: index + 2])
    closing = records[index]
    # the position was held into the terminating day: it is closed at the last observed close
    assert closing.terminations == ((instrument_id, last_day.isoformat()),)
    assert closing.mark_provenance == {instrument_id: f"terminated({last_day.isoformat()})"}
    assert closing.contributions.get(instrument_id, Fraction(0)) == 0
    assert "no cost" in closing.note
    # ... and it is GONE from the book afterwards: no contribution, no mark, no carry
    after = records[index + 1]
    assert after.terminations == ()
    assert after.mark_provenance == {}
    assert instrument_id not in after.contributions
    # the same missing day inside the traded span is an ACQUISITION hole and refuses (the
    # disambiguation: the archive ENDS after the last period, a hole sits inside it)
    inside = replace(
        covered,
        archive_periods=MappingProxyType(
            {
                instrument_id: frozenset(
                    (year, month)
                    for year, month in ((bar.day_utc.year, bar.day_utc.month) for bar in observed)
                    if (year, month) != (ended.year, ended.month)
                )
                | {(ended.year + 1, ended.month)}
            }
        ),
    )
    with pytest.raises(InputError, match="acquisition hole"):
        trend_module.held_mark(inside, instrument_id, ended)


def test_xsmom_closes_a_terminated_held_name(parameters: BaselineParameters) -> None:
    """Class 10, xsmom path: the terminated held name is closed and leaves the book."""
    symbols = tuple(f"X{index:02d}USDT" for index in range(23))
    world = tiny_world(parameters, days=80, signed=("AAAUSDT", "BBBUSDT", *symbols))
    days = sorted(world.eligibility)
    instrument_id = "binance_usdm:AAAUSDT"
    bars = world.daily_bars[instrument_id]
    ended = next(bar.day_utc for bar in bars if bar.day_utc.month == 3)
    observed = tuple(bar for bar in bars if bar.day_utc < ended)
    last_day = observed[-1].day_utc
    hours = tuple(
        bar for bar in world.hourly_bars[instrument_id] if bar.open_time_utc.date() < ended
    )
    funding = dict(world.funding)
    funding[instrument_id] = tuple(
        row for row in funding[instrument_id] if row.calc_time_utc.date() < ended
    )
    covered = replace(
        world,
        daily_bars=MappingProxyType({**dict(world.daily_bars), instrument_id: observed}),
        hourly_bars=MappingProxyType({**dict(world.hourly_bars), instrument_id: hours}),
        funding=MappingProxyType(funding),
        archive_periods=MappingProxyType(
            {instrument_id: frozenset((bar.day_utc.year, bar.day_utc.month) for bar in observed)}
        ),
    )
    decisions = [xsmom_module.xsmom_decision(covered, day) for day in days]
    account = xsmom_module.xsmom_account(covered, decisions)
    # the xsmom marks the PREVIOUS decision's day, so the first decision whose marked day falls
    # past the archive's end is the one that closes the position
    index = next(
        position
        for position, day in enumerate(days)
        if (day - timedelta(days=1)).month > last_day.month
    )
    marked = days[index] - timedelta(days=1)
    assert instrument_id in account.days[index].pretrade_weights
    # the mark is the last observed close, the day's return is exactly zero, and the name is gone
    # from the book carried past the terminating day
    _, provenance = trend_module.held_mark(covered, instrument_id, marked)
    assert provenance == f"terminated({last_day.isoformat()})"
    assert xsmom_module.day_return(covered, instrument_id, marked) == 0
    assert xsmom_module.terminated_names(
        covered, account.days[index].pretrade_weights, marked
    ) == frozenset({instrument_id})
    assert instrument_id not in account.days[index + 1].pretrade_weights
    records = daily_module.run_xsmom(covered, days[: index + 1])
    closing = records[index]
    assert closing.terminations == ((instrument_id, last_day.isoformat()),)
    assert closing.mark_provenance == {instrument_id: f"terminated({last_day.isoformat()})"}
    assert closing.contributions[instrument_id] == 0


def test_xsmom_held_book_marks_a_venue_no_trade_day_unchanged(
    parameters: BaselineParameters,
) -> None:
    """Class 9, xsmom path: the held book's mark-return is exactly zero on a row-less venue day.

    The same venue-level rule as the trend path: the xsmom book held through the day is valued
    from the positions' own held marks, so a day the archive documents as archived-but-row-less
    (a venue no-trade day) leaves the mark unchanged - the day's return, drift and P&L
    contribution are exactly zero - while an acquisition hole (no manifest entry for the month)
    and a day with no prior observation still refuse.
    """
    symbols = tuple(f"X{index:02d}USDT" for index in range(23))
    world = tiny_world(parameters, days=80, signed=("AAAUSDT", "BBBUSDT", *symbols))
    days = sorted(world.eligibility)
    decisions = [xsmom_module.xsmom_decision(world, day) for day in days]
    account = xsmom_module.xsmom_account(world, decisions)
    index = next(
        position
        for position, row in enumerate(account.days)
        if position > 0 and any(weight != 0 for weight in row.pretrade_weights.values())
    )
    held = account.days[index].pretrade_weights
    instrument_id = sorted(name for name, weight in held.items() if weight != 0)[0]
    weight = held[instrument_id]
    marked = account.days[index].day_utc - timedelta(days=1)
    assert marked != FIRST_DAY, "the mark's walk-back needs a prior observation to exist"
    bars = world.daily_bars[instrument_id]
    remaining = tuple(bar for bar in bars if bar.day_utc != marked)
    periods = {(bar.day_utc.year, bar.day_utc.month) for bar in bars}
    # a row-less venue day has no rows of any tape: the hourly tape and the settlements too (the
    # synthetic world carries no markPriceKlines tape; a real run reads its D98 marks from it)
    hours = tuple(
        bar for bar in world.hourly_bars[instrument_id] if bar.open_time_utc.date() != marked
    )
    funding = dict(world.funding)
    funding[instrument_id] = tuple(
        row for row in funding[instrument_id] if row.calc_time_utc.date() != marked
    )
    covered = replace(
        world,
        daily_bars=MappingProxyType({**dict(world.daily_bars), instrument_id: remaining}),
        hourly_bars=MappingProxyType({**dict(world.hourly_bars), instrument_id: hours}),
        funding=MappingProxyType(funding),
        archive_periods=MappingProxyType({instrument_id: frozenset(periods)}),
    )
    prior_day = next(bar.day_utc for bar in reversed(remaining) if bar.day_utc < marked)
    # the mark is unchanged: the day's return and the book's drift are exactly zero ...
    assert xsmom_module.day_return(covered, instrument_id, marked) == 0
    assert dict(xsmom_module.drifted_weights(covered, {instrument_id: weight}, marked)) == {
        instrument_id: weight
    }
    # ... and the driver records the provenance and the zero contribution
    records = daily_module.run_xsmom(covered, days[: index + 1])
    assert records[index].mark_provenance == {
        instrument_id: f"venue_no_trade_day(prior_mark={prior_day.isoformat()})"
    }
    assert records[index].contributions[instrument_id] == 0
    # an ACQUISITION hole - the marked month is not in the manifest - refuses loudly
    uncovered = replace(
        covered,
        archive_periods=MappingProxyType(
            {
                instrument_id: frozenset(
                    (year, month)
                    for year, month in periods
                    if (year, month) != (marked.year, marked.month)
                )
            }
        ),
    )
    with pytest.raises(InputError, match="acquisition hole"):
        xsmom_module.day_return(uncovered, instrument_id, marked)
    # no prior observation exists: the first day of the tape cannot be held through
    with pytest.raises(InputError, match="no prior observed mark"):
        xsmom_module.day_return(
            replace(
                covered,
                daily_bars=MappingProxyType(
                    {
                        **dict(covered.daily_bars),
                        instrument_id: tuple(
                            bar for bar in remaining if bar.day_utc > FIRST_DAY + timedelta(days=1)
                        ),
                    }
                ),
            ),
            instrument_id,
            FIRST_DAY,
        )


def test_a_settlement_whose_mark_the_venue_does_not_publish_is_recorded(
    parameters: BaselineParameters,
) -> None:
    """Class 13: a settlement with no published D98 mark is skipped, recorded and published.

    The venue's mark tape genuinely does not carry the hour (the class-13 re-acquisition filled
    everything it publishes), so the settlement is never valued at a guessed number: a run that
    carries a ledger skips it and records the [G p.7] code, while a caller with no ledger keeps
    the D98 refusal (nothing observable is never invented).
    """
    from dataclasses import replace as dataclass_replace
    from datetime import UTC

    from aiquant.crypto.baselines.panels import HourlyBar, SettlementLedger, format_instant

    world = tiny_world(parameters, days=12, symbols=("BTCUSDT",), mark_source="hourly")
    instrument_id = "binance_usdm:BTCUSDT"
    settlements = [row.calc_time_utc for row in world.funding[instrument_id]]
    assert len(settlements) >= 3
    marks = {
        instrument_id: tuple(
            HourlyBar(
                instrument_id=instrument_id,
                open_time_utc=instant,
                close_time_utc=instant + timedelta(hours=1),
                open_usd=Fraction(100),
                close_usd=Fraction(100),
                quote_volume_usd=Fraction(1_000_000),
            )
            for instant in settlements
        )
    }
    holed_instant = settlements[-2]
    holed = dataclass_replace(
        world,
        mark_bars=MappingProxyType(
            {
                instrument_id: tuple(
                    bar for bar in marks[instrument_id] if bar.open_time_utc != holed_instant
                )
            }
        ),
    )
    instant = (
        settlements[-1].replace(tzinfo=UTC) if settlements[-1].tzinfo is None else settlements[-1]
    )
    ledger = SettlementLedger()
    condition = carry_module.carry_condition(
        holed, instrument_id, instant, window_hours=48, ledger=ledger
    )
    # the hole is recorded with its [G p.7] code and never charged; the other settlements are read
    assert ledger.as_holes() == ((instrument_id, format_instant(holed_instant), "outage"),)
    assert ledger.marks_read == 1
    assert condition.rate_sum is not None
    assert len(condition.settlements) == 1
    # a caller without a ledger keeps the D98 refusal (the default discipline is unchanged)
    with pytest.raises(InputError, match="cannot be read and is never guessed"):
        carry_module.carry_condition(holed, instrument_id, instant, window_hours=48)
