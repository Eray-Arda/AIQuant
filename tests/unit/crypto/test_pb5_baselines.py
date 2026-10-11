"""PB5 unit tests: the panel contract, the window rule, the precision, the report and the driver.

These tests exercise the failure modes and the small pure helpers the fixture suite does not reach:
the input validators, the PD6/D86 window edges, the D113(b) precision, the metric helpers, the
decision-day driver (``daily.py``) and the CLI's real-data readers on tiny synthetic inputs.
"""

from __future__ import annotations

import gzip
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines import report as report_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import venue_benchmark as benchmark_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.panels import (
    DAILY_HOURS,
    PRODUCTION_SIGNIFICANT_DIGITS,
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    NestedRoot,
    TargetPrecision,
    arithmetic_return,
    compounded_return,
    fill_instant_utc,
    index_by_instrument,
    load_daily_bars_csv,
    load_funding_csv,
    load_hourly_bars_csv,
    load_instruments_yaml,
    return_window,
    settlement_mark_read,
    significant_decimal_text,
    usable_closes,
    window_days,
)
from aiquant.crypto.baselines_cli import main as cli_main
from aiquant.crypto.baselines_cli import read_eligibility_log
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.radical import Radical
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb5"


@pytest.fixture(scope="module")
def spec() -> object:
    return load_crypto_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def parameters(spec: object) -> BaselineParameters:
    return BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------- the precision
def test_target_precision_text_and_quantize(parameters: BaselineParameters) -> None:
    """D113(b): production rounds to 12 significant digits; the exact path keeps the weight."""
    production = TargetPrecision.production()
    assert production.significant_digits == PRODUCTION_SIGNIFICANT_DIGITS
    assert production.significant_digits == 12
    assert "12 significant decimal digits" in production.text
    exact = TargetPrecision.exact()
    assert exact.significant_digits is None
    assert "exact target weights" in exact.text
    value = Radical.of_square(Fraction(2))  # sqrt(2) = 1.41421356237...
    sized = production.quantize(value)
    assert sized == Fraction("1.41421356237")
    sized_exact = exact.quantize(value)
    assert significant_decimal_text(sized_exact, 30).startswith("1.4142135623730950488016887242")
    assert production.quantize(Fraction(0)) == 0
    assert exact.quantize(Fraction(3, 7)) == Fraction(3, 7)
    with pytest.raises(InputError):
        TargetPrecision(0)


def test_significant_decimal_text() -> None:
    """The published decimal width is 25 significant digits (PB4's convention)."""
    assert significant_decimal_text(Fraction(1, 3)).startswith("0.3333333333333333333333333")
    assert significant_decimal_text(Fraction(0)) == "0"
    assert significant_decimal_text(Radical.of_square(Fraction(2))).startswith("1.41421356237309")
    assert significant_decimal_text(Radical.of(Fraction(5)), 3) == "5.00"
    assert significant_decimal_text(Radical.of_square(Fraction(2)).squared, 8) == "2.0000000"


def test_nested_root_carries_the_decimal_and_the_exact_form() -> None:
    """E-PB5-3: a nested radical is published as a 25-digit decimal beside its exact form."""
    root = NestedRoot(Fraction(2))
    assert root.decimal(8) == "1.4142136"  # ROUND_HALF_EVEN of 1.41421356...
    assert root.exact_form == "sqrt(2)"
    two_term = Radical.build(Fraction(1, 100), Fraction(2), Fraction(3))
    nested = NestedRoot(two_term)
    assert nested.exact_form.startswith("sqrt(3 + 1/100*sqrt(2))")
    assert nested.as_mapping()["decimal_is_exact"] == "false"
    with pytest.raises(InputError):
        NestedRoot(Fraction(-1))
    with pytest.raises(InputError):
        NestedRoot(Radical.build(Fraction(-1, 100), Fraction(2), Fraction(0)))


# -------------------------------------------------------------------------------- the panels
def test_daily_bar_validators() -> None:
    """A usable bar needs 24/24 hours and a positive close; an unusable one needs a reason."""
    bar = DailyBar(
        instrument_id="binance_usdm:AAAUSDT",
        day_utc=date(2026, 8, 9),
        close_usd=Fraction(10),
        quote_volume_usd=Fraction(1000),
        hours_present=DAILY_HOURS,
        usable=True,
    )
    assert bar.usable
    assert bar.reason is None
    with pytest.raises(InputError):
        DailyBar("x", date(2026, 8, 9), Fraction(1), Fraction(1), 23, True)
    with pytest.raises(InputError):
        DailyBar("x", date(2026, 8, 9), Fraction(0), Fraction(1), 24, True)
    with pytest.raises(InputError):
        DailyBar("x", date(2026, 8, 9), Fraction(1), Fraction(1), 23, False)
    with pytest.raises(InputError):
        DailyBar("x", date(2026, 8, 9), Fraction(1), Fraction(1), 25, False, "no_trade")
    with pytest.raises(InputError):
        DailyBar("x", date(2026, 8, 9), Fraction(1), Fraction(1), 23, False, "not_a_code")


def test_hourly_and_funding_validators() -> None:
    """The hourly bar's ordering/prices and the funding row's floor/interval are checked."""
    start = datetime(2026, 8, 9, 1, tzinfo=UTC)
    bar = HourlyBar("x", start, start + timedelta(hours=1), Fraction(1), Fraction(1), Fraction(0))
    assert bar.open_usd == 1
    with pytest.raises(InputError):
        HourlyBar("x", start, start, Fraction(1), Fraction(1), Fraction(0))
    with pytest.raises(InputError):
        HourlyBar("x", start, start + timedelta(hours=1), Fraction(0), Fraction(1), Fraction(0))
    row = FundingRow("x", start, 8, Fraction(1, 10000))
    assert row.interval_hours == 8
    with pytest.raises(InputError):
        FundingRow("x", start, 0, Fraction(1, 10000))
    with pytest.raises(InputError):
        FundingRow("x", start + timedelta(minutes=1), 8, Fraction(1, 10000))


def test_instrument_terms_validators() -> None:
    """The terms refuse a non-positive lot step or a negative minimum notional."""
    terms = InstrumentTerms("x", "X", Fraction(1, 1000), Fraction(10))
    assert terms.lot_step == Fraction(1, 1000)
    with pytest.raises(InputError):
        InstrumentTerms("x", "X", Fraction(0), Fraction(10))
    with pytest.raises(InputError):
        InstrumentTerms("x", "X", Fraction(1), Fraction(-1))


def test_parameters_validators(spec: object) -> None:
    """The parameters refuse the wrong shapes and carry the spec's citations."""
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)  # type: ignore[arg-type]
    assert parameters.trend_closes_required == parameters.trend_lookback_days + 1
    assert parameters.xsmom_closes_required == parameters.xsmom_lookback_days + 1
    assert "baselines.trend_lookback_days" in parameters.citation_paths.values()
    assert parameters.spec_status == "FROZEN_v2"
    with pytest.raises(InputError):
        BaselineParameters(
            ledger=parameters.ledger,
            trend_lookback_days=1,
            xsmom_lookback_days=30,
            xsmom_min_instruments_per_leg=4,
            carry_window_hours=168,
            spec_path="x",
            spec_status="FROZEN_v2",
            spec_sha256="a" * 64,
        )
    with pytest.raises(InputError):
        BaselineParameters(
            ledger=parameters.ledger,
            trend_lookback_days=90,
            xsmom_lookback_days=30,
            xsmom_min_instruments_per_leg=0,
            carry_window_hours=168,
            spec_path="x",
            spec_status="FROZEN_v2",
            spec_sha256="a" * 64,
        )
    with pytest.raises(InputError):
        BaselineParameters(
            ledger=parameters.ledger,
            trend_lookback_days=90,
            xsmom_lookback_days=30,
            xsmom_min_instruments_per_leg=4,
            carry_window_hours=100,
            spec_path="x",
            spec_status="FROZEN_v2",
            spec_sha256="a" * 64,
        )
    with pytest.raises(InputError):
        BaselineParameters(
            ledger=parameters.ledger,
            trend_lookback_days=90,
            xsmom_lookback_days=30,
            xsmom_min_instruments_per_leg=4,
            carry_window_hours=168,
            spec_path="x",
            spec_status="FROZEN_v2",
            spec_sha256="a" * 64,
            xsmom_leg_weight=Fraction(3, 4),
        )


def test_return_window_edges(parameters: BaselineParameters) -> None:
    """The PD6/D86 window: 91 closes for 90 returns, a gap skips, a stale day is a zero."""
    inputs = _tiny_world(parameters, days=8)
    decision = inputs.decision_days()[-1]  # the 8th day, with 7 usable closes before it
    window = return_window(inputs, "binance_usdm:AAAUSDT", decision, 5)
    assert window.complete
    assert window.returns is not None
    assert len(window.returns) == 5
    assert window.compounded == compounded_return(window.returns)
    assert window.arithmetic == arithmetic_return(window.returns)
    assert usable_closes(inputs, "binance_usdm:AAAUSDT", decision) == 7
    assert len(window_days(decision, 2)) == 2
    # a window that reaches before the first bar is incomplete, with pre_listing
    early = return_window(inputs, "binance_usdm:AAAUSDT", date(2026, 1, 2), 5)
    assert early.returns is None
    assert early.reason_code == "pre_listing"
    assert early.missing_days
    with pytest.raises(InputError):
        return_window(inputs, "binance_usdm:AAAUSDT", decision, 0)
    # an unknown instrument has no closes at all (never a silent zero)
    assert usable_closes(inputs, "nope", decision) == 0


def test_inputs_accessors_and_validators(parameters: BaselineParameters) -> None:
    """The input container's accessors refuse an unknown day, instrument or unsorted series."""
    inputs = _tiny_world(parameters, days=3)
    assert inputs.days("binance_usdm:AAAUSDT") == (
        date(2026, 1, 1),
        date(2026, 1, 2),
        date(2026, 1, 3),
    )
    assert inputs.daily_bar("binance_usdm:AAAUSDT", date(2026, 1, 2)) is not None
    assert inputs.daily_bar("binance_usdm:AAAUSDT", date(2026, 1, 9)) is None
    assert inputs.daily_bar("nope", date(2026, 1, 2)) is None
    assert inputs.terms_of("binance_usdm:AAAUSDT").lot_step == Fraction(1, 1000)
    with pytest.raises(InputError):
        inputs.terms_of("nope")
    assert inputs.parameters_or_raise is parameters
    assert inputs.decision_days() == (date(2026, 1, 2), date(2026, 1, 3))
    with pytest.raises(InputError):
        inputs.eligible_on(date(2026, 2, 4))
    assert inputs.mark_source == "daily"
    assert inputs.hourly_bar("binance_usdm:AAAUSDT", datetime(2026, 1, 10, 1, tzinfo=UTC)) is None
    assert (
        inputs.hourly_bar("binance_usdm:AAAUSDT", datetime(2026, 1, 2, 1, tzinfo=UTC)) is not None
    )
    assert inputs.funding_rows("nope") == ()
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
    with pytest.raises(InputError):
        BaselineInputs(
            daily_bars={},
            funding={
                "x": (
                    FundingRow("x", datetime(2026, 1, 2, tzinfo=UTC), 8, Fraction(0)),
                    FundingRow("x", datetime(2026, 1, 2, tzinfo=UTC), 8, Fraction(0)),
                )
            },
            parameters=parameters,
        )
    with pytest.raises(InputError):
        BaselineInputs(daily_bars={}, mark_source="weekly", parameters=parameters)
    empty = BaselineInputs(daily_bars={})
    with pytest.raises(InputError):
        _ = empty.parameters_or_raise


def test_settlement_mark_read_edges(parameters: BaselineParameters) -> None:
    """The D98 read needs a mark bar (or the declared daily fallback) and never guesses."""
    inputs = _tiny_world(parameters, days=3)
    instant = datetime(2026, 1, 3, tzinfo=UTC)
    read = settlement_mark_read(inputs, "binance_usdm:AAAUSDT", instant)
    # the world's mark tape is its daily closes (mark_source 'daily'): the settlement day's close
    assert (
        read.venue_mark_usd == inputs.daily_bar("binance_usdm:AAAUSDT", date(2026, 1, 3)).close_usd
    )
    assert read.readings_agree is True
    with pytest.raises(InputError):
        settlement_mark_read(
            _tiny_world(parameters, days=3, mark_source="hourly"), "binance_usdm:AAAUSDT", instant
        )
    with pytest.raises(InputError):
        settlement_mark_read(inputs, "nope", instant)


def test_fill_instant_is_one_hour_after_the_decision() -> None:
    """PD20/D83: the fill instant is the open of the hourly bar one hour after the decision."""
    decision = datetime(2026, 8, 9, 0, tzinfo=UTC)
    assert fill_instant_utc(decision) == datetime(2026, 8, 9, 1, tzinfo=UTC)


def test_csv_loaders(tmp_path: Path, parameters: BaselineParameters) -> None:
    """The CSV loaders read the fixture shapes and refuse malformed rows."""
    daily = tmp_path / "bars.csv"
    daily.write_text(
        "instrument_id,symbol,day,date,close,quote_volume,hours\n"
        "binance_usdm:AAAUSDT,AAAUSDT,0,2026-01-01,1000,960000000.00,24\n"
        "binance_usdm:AAAUSDT,AAAUSDT,1,2026-01-02,1000,960000000.00,23\n"
    )
    rows = load_daily_bars_csv(daily)
    assert len(rows) == 2
    assert rows[0].usable
    assert not rows[1].usable
    assert rows[1].reason == "no_trade"
    hourly = tmp_path / "hourly.csv"
    hourly.write_text(
        "instrument_id,symbol,open_time,close_time,open,high,low,close,volume,quote_volume,kind\n"
        "binance_usdm:AAAUSDT,AAAUSDT,2026-01-03T01:00:00.000Z,2026-01-03T01:59:59.999Z,"
        "10,10,10,11,1,4000,trend\n"
    )
    bars = load_hourly_bars_csv(hourly)
    assert bars[0].open_usd == 10
    assert bars[0].kind == "trend"
    funding = tmp_path / "funding.csv"
    funding.write_text(
        "instrument_id,calc_time,funding_interval_hours,rate,settlement_mark\n"
        "binance_usdm:AAAUSDT,2026-01-03T00:00:00.000Z,8,1/10000,10\n"
    )
    assert load_funding_csv(funding)[0].rate_decimal == Fraction(1, 10000)
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "instrument_id,calc_time,funding_interval_hours,rate\n"
        "binance_usdm:AAAUSDT,not-an-instant,8,1/10000\n"
    )
    with pytest.raises(InputError):
        load_funding_csv(bad)
    instruments = tmp_path / "instruments.yaml"
    instruments.write_text(
        "instruments:\n"
        "- instrument_id: binance_usdm:AAAUSDT\n"
        "  symbol: AAAUSDT\n"
        "  lot_step: 1/1000\n"
        "  min_notional: '10'\n"
        "  funding_interval_hours: 8\n"
        "- instrument_id: binance_spot:BTCUSDT_SPOT\n"
        "  symbol: BTCUSDT_SPOT\n"
        "  lot_step: 1/1000\n"
        "  min_notional: '10'\n"
        "  contract_type: SPOT\n"
    )
    terms = load_instruments_yaml(instruments)
    assert terms[0].is_spot is False
    assert terms[1].is_spot is True
    with pytest.raises(FileNotFoundError):
        load_instruments_yaml(tmp_path / "missing.yaml")
    grouped = index_by_instrument(rows)
    assert list(grouped) == ["binance_usdm:AAAUSDT"]


# ------------------------------------------------------------------------- the rule invariants
def test_trend_book_refuses_an_empty_or_thin_book(parameters: BaselineParameters) -> None:
    """A book needs at least two instruments with a finite weight."""
    one = _tiny_world(parameters, days=100, symbols=("AAAUSDT",))
    with pytest.raises(InputError):
        trend_module.trend_book(one, one.decision_days()[-1])
    two = _tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    book = trend_module.trend_book(two, two.decision_days()[-1])
    assert set(book.in_book) == {"binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT"}
    # with two names the 10 % instrument cap binds and the excess stays in cash (no redistribution)
    assert book.book.cap_binds is True
    for instrument_id, weight in book.final_weights.items():
        value = weight if isinstance(weight, Fraction) else weight.rational_value
        assert value is None or abs(value) <= Fraction(1, 10) + Fraction(1, 10**12), instrument_id
    # every weight is finite and the gross respects the PD21 buffer
    gross = sum((abs(float(item)) for item in book.final_weights.values()), 0.0)
    assert gross <= 0.98 + 1e-12
    contract = trend_module.trend_limits(parameters.ledger)
    assert contract.leg_weight_max == Fraction(1)
    assert contract.gross_target == Fraction(49, 50)


def test_trend_zero_volatility_with_a_non_zero_sign_refuses(
    parameters: BaselineParameters,
) -> None:
    """E-PB5-1's other half: a flat tape with a non-zero signal has no inverse-vol weight."""
    flat_world = _tiny_world(parameters, days=100, signed=("AAAUSDT", "CCCUSDT"), flat=("BBBUSDT",))
    decision = flat_world.decision_days()[-1]
    signals = trend_module.trend_signals(flat_world, decision)
    by_id = {signal.instrument_id: signal for signal in signals}
    assert by_id["binance_usdm:BBBUSDT"].sign == 0
    assert by_id["binance_usdm:BBBUSDT"].compounded_cumulative == 0
    flat_book = trend_module.trend_book(flat_world, decision, signals=tuple(signals))
    assert flat_book.flat == ("binance_usdm:BBBUSDT",)
    assert flat_book.final_weights["binance_usdm:BBBUSDT"] == 0
    assert flat_book.normalized_weights["binance_usdm:BBBUSDT"] == 0
    assert flat_book.scaled_weights["binance_usdm:BBBUSDT"] == 0
    # the other half of E-PB5-1: a zero 30-day volatility with a NON-ZERO signal refuses
    stepped = _tiny_world(
        parameters, days=100, signed=("AAAUSDT", "CCCUSDT"), old_step=("BBBUSDT",)
    )
    stepped_signals = trend_module.trend_signals(stepped, stepped.decision_days()[-1])
    stepped_by_id = {signal.instrument_id: signal for signal in stepped_signals}
    assert stepped_by_id["binance_usdm:BBBUSDT"].sign != 0
    with pytest.raises(InputError):
        trend_module.trend_book(
            stepped, stepped.decision_days()[-1], signals=tuple(stepped_signals)
        )


def test_xsmom_suspension_and_readings(parameters: BaselineParameters) -> None:
    """The min-4 rule suspends a rebalance and the two readings are comparable."""
    inputs = _tiny_world(parameters, days=33, symbols=("AAAUSDT", "BBBUSDT"))
    ranking = xsmom_module.xsmom_ranking(inputs, inputs.decision_days()[-1])
    assert ranking.ranked_count == 2
    legs = xsmom_module.xsmom_legs(ranking, min_per_leg=4, leg_weight=Fraction(1, 2))
    assert legs.available is False
    assert legs.target_weights == {}
    assert "UNAVAILABLE" in str(legs.suspension_reason)
    assert xsmom_module.compare_readings(ranking) in {True, False}
    with pytest.raises(InputError):
        xsmom_module.xsmom_legs(ranking, min_per_leg=0, leg_weight=Fraction(1, 2))
    decision = xsmom_module.xsmom_decision(inputs, inputs.decision_days()[-1])
    assert decision.legs.available is False


def test_xsmom_account_requires_increasing_days(parameters: BaselineParameters) -> None:
    """An out-of-order decision sequence refuses (determinism over convenience)."""
    inputs = _tiny_world(parameters, days=33, symbols=("AAAUSDT", "BBBUSDT"))
    days = inputs.decision_days()
    first = xsmom_module.xsmom_decision(inputs, days[20])
    second = xsmom_module.xsmom_decision(inputs, days[19])
    with pytest.raises(InputError):
        xsmom_module.xsmom_account(inputs, (first, second))


def _warm_days(inputs: BaselineInputs) -> tuple[date, ...]:
    """The decision days whose trend book builds (the real run's post-warm-up sample)."""
    from aiquant.crypto.baselines import trend as trend_module

    out: list[date] = []
    for day in sorted(inputs.eligibility):
        try:
            trend_module.trend_book(inputs, day)
        except InputError:
            continue
        out.append(day)
    return tuple(out)


def test_daily_driver_runs_every_baseline(parameters: BaselineParameters) -> None:
    """The decision-day driver produces one record per day per baseline and keeps the identity."""
    inputs = _tiny_world(
        parameters,
        days=100,
        symbols=("AAAUSDT", "BBBUSDT", "CCCUSDT"),
        signed=("AAAUSDT", "BBBUSDT"),
    )
    days = _warm_days(inputs)
    series = daily_module.run_all(inputs, days)
    assert set(series) == {"trend", "xsmom", "venue_benchmark"}
    # a comparison day whose PRECEDING decision is not declared is skipped, never guessed: the
    # sample's first declared day has no declared eve
    assert daily_module.run_benchmark(inputs, (min(inputs.eligibility),)) == ()
    for name, records in series.items():
        assert len(records) == len(days), name
        for record in records:
            assert (
                record.equity_start_usd
                + record.gross_pnl_usd
                - record.funding_usd
                - record.trading_costs_usd
                == record.equity_end_usd
            ), name
            if name == "venue_benchmark":
                # a return-space comparator: its denominator is 1.0 and its equity compounds
                assert (
                    record.net_return
                    == (record.equity_end_usd - record.equity_start_usd) / record.equity_start_usd
                )
            elif name == "trend":
                assert (
                    record.net_return
                    == (record.equity_end_usd - record.equity_start_usd)
                    / parameters.starting_equity_usd
                )
    # the trend driver re-targets daily; the benchmark lags one decision
    benchmark = series["venue_benchmark"]
    assert benchmark[0].note.startswith("lagged membership")


def test_carry_arms_and_errors(parameters: BaselineParameters) -> None:
    """The carry arm lookup needs exactly one matching spot leg and its state is matched."""
    inputs = _tiny_world(parameters, days=3, symbols=("BTCUSDT",), with_spot=True)
    arms = carry_module.carry_arms(inputs, perp_ids=("binance_usdm:BTCUSDT",))
    assert arms["binance_usdm:BTCUSDT"] == "binance_spot:BTCUSDT_SPOT"
    with pytest.raises(InputError):
        carry_module.carry_arms(
            _tiny_world(parameters, days=3, symbols=("AAAUSDT",)),
            perp_ids=("binance_usdm:AAAUSDT",),
        )
    opened = carry_module.carry_open(
        inputs,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=date(2026, 1, 2),
    )
    assert opened.spot_position == -opened.perp_position
    assert (
        opened.cash_left_usd
        == parameters.starting_equity_usd - opened.committed_capital_deployed_usd
    )
    with pytest.raises(InputError):
        carry_module.carry_open(
            inputs,
            instrument_id="binance_usdm:BTCUSDT",
            spot_instrument_id="binance_spot:BTCUSDT_SPOT",
            decision_day=date(2026, 1, 9),
        )


def test_benchmark_turnover_and_errors(parameters: BaselineParameters) -> None:
    """The benchmark needs an increasing day sequence and the preceding decision's universe."""
    inputs = _tiny_world(parameters, days=5, symbols=("AAAUSDT", "BBBUSDT"))
    days = inputs.decision_days()
    with pytest.raises(InputError):
        benchmark_module.venue_benchmark(inputs, (days[1], days[0]))
    with pytest.raises(InputError):
        benchmark_module.venue_benchmark(inputs, (date(2026, 3, 1),))
    benchmark = benchmark_module.venue_benchmark(inputs, days[2:])
    # the membership is unchanged, so the only turnover is the equal-weight rebalance after the
    # drift: small, but not zero
    assert 0 < benchmark.turnover[0].turnover < Fraction(1, 100)
    assert set(benchmark.turnover[0].pretrade_weights) == set(benchmark.turnover[0].target_weights)
    assert benchmark.cumulative_return == compounded_return(
        [day.benchmark_return for day in benchmark.days]
    )


# ------------------------------------------------------------------------------ the report
def test_report_metrics_helpers() -> None:
    """The drawdown, the Sharpe's uncertainty, the monthly panel and the worst week."""
    returns = [Fraction(1, 100), Fraction(-2, 100), Fraction(3, 100)]
    days = [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]
    equity = report_module._equity_curve(returns)
    drawdown, duration, start, end = report_module.max_drawdown_days(equity, days)
    assert drawdown > 0
    assert duration >= 0
    assert start is not None
    assert end is not None
    with pytest.raises(InputError):
        report_module.max_drawdown_days(equity, days[:1])
    mean, std, sharpe, stderr = report_module.sharpe_with_uncertainty(returns)
    assert mean > 0
    assert std > 0
    assert sharpe > 0
    assert stderr > 0
    panel = report_module.monthly_panel(days, returns)
    assert list(panel) == ["2026-01"]
    assert panel["2026-01"] == compounded_return(returns)
    with pytest.raises(InputError):
        report_module.monthly_panel(days, returns[:1])
    worst, _ = report_module.worst_week(days, returns)
    assert worst <= 0  # fewer than seven observations is not a week
    with pytest.raises(InputError):
        report_module.sharpe_with_uncertainty([])
    assert report_module.daily_mean_std([])[0] == 0
    assert report_module.first_autocorrelation(returns) != 0


def test_baseline_source_validators(parameters: BaselineParameters) -> None:
    """A source's daily series must line up and its denominator must be positive."""
    day = date(2026, 1, 1)
    good = report_module.BaselineSource(
        name="trend",
        label="x",
        denominator_usd=Fraction(100),
        denominator_label="1.0",
        precision_text=TargetPrecision.exact().text,
        days=(day,),
        net_returns=(Fraction(0),),
        no_cost_returns=(Fraction(0),),
        gross_pnl_usd=(Fraction(0),),
        funding_usd=(Fraction(0),),
        trading_costs_usd=(Fraction(0),),
        gross_exposure=(Fraction(0),),
        net_exposure=(Fraction(0),),
        turnover=(Fraction(0),),
        starting_equity_usd=Fraction(100),
        equity_usd=(Fraction(100),),
    )
    assert good.denominator_usd == 100
    with pytest.raises(InputError):
        report_module.BaselineSource(
            name="trend",
            label="x",
            denominator_usd=Fraction(100),
            denominator_label="1.0",
            precision_text="x",
            days=(day,),
            net_returns=(),
            no_cost_returns=(Fraction(0),),
            gross_pnl_usd=(Fraction(0),),
            funding_usd=(Fraction(0),),
            trading_costs_usd=(Fraction(0),),
            gross_exposure=(Fraction(0),),
            net_exposure=(Fraction(0),),
            turnover=(Fraction(0),),
            starting_equity_usd=Fraction(100),
            equity_usd=(Fraction(100),),
        )
    with pytest.raises(InputError):
        report_module.BaselineSource(
            name="trend",
            label="x",
            denominator_usd=Fraction(0),
            denominator_label="1.0",
            precision_text="x",
            days=(day,),
            net_returns=(Fraction(0),),
            no_cost_returns=(Fraction(0),),
            gross_pnl_usd=(Fraction(0),),
            funding_usd=(Fraction(0),),
            trading_costs_usd=(Fraction(0),),
            gross_exposure=(Fraction(0),),
            net_exposure=(Fraction(0),),
            turnover=(Fraction(0),),
            starting_equity_usd=Fraction(100),
            equity_usd=(Fraction(100),),
        )
    with pytest.raises(InputError):
        report_module.baseline_report(header={}, sources=(good, good))


def test_report_labels_and_exceptions() -> None:
    """The labels never carry the forbidden string; the exceptions use the narrow form."""
    benchmark_module.assert_labels(report_module.LABELS)
    for item in report_module.EXCEPTIONS:
        assert set(item) == {
            "id",
            "missing_evidence",
            "claim_prevented",
            "work_still_permitted",
            "fallback",
            "closure_condition",
        }
    assert "known data version" in report_module.ENDURING_RULE


# -------------------------------------------------------------------------------- the CLI
def test_read_eligibility_log(tmp_path: Path) -> None:
    """The membership log reader groups the eligible rows per decision and refuses the rest."""
    path = tmp_path / "membership_log.jsonl.gz"
    rows = [
        {
            "decision_time_utc": "2026-08-09T00:00:00.000Z",
            "instrument_id": "binance_usdm:AAAUSDT",
            "eligible": True,
        },
        {
            "decision_time_utc": "2026-08-09T00:00:00.000Z",
            "instrument_id": "binance_usdm:BBBUSDT",
            "eligible": False,
        },
    ]
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    table = read_eligibility_log(path)
    assert table == {date(2026, 8, 9): ("binance_usdm:AAAUSDT",)}
    with pytest.raises(InputError):
        read_eligibility_log(tmp_path / "nope.jsonl.gz")
    empty = tmp_path / "empty.jsonl.gz"
    with gzip.open(empty, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"decision_time_utc": "2026-08-09T00:00:00.000Z"}) + "\n")
    with pytest.raises(InputError):
        read_eligibility_log(empty)


def test_missing_data_rows_name_the_instrument_and_its_code() -> None:
    """[G p.7]: a missing-data row carries the instrument and its code, never a bare day.

    A decision-level annotation is not a missing value: only a record that itself flags a
    decision-level event (the xsmom suspension) publishes the empty-instrument row.
    """
    from aiquant.crypto.baselines_cli import _missing_data

    day = date(2026, 8, 9)
    instrument_row = ("binance_usdm:AAAUSDT", "no_trade")
    records = [
        daily_module.DailyBaselineRecord(
            day=day,
            equity_start_usd=Fraction(1),
            equity_end_usd=Fraction(1),
            net_return=Fraction(0),
            no_cost_return=Fraction(0),
            gross_pnl_usd=Fraction(0),
            funding_usd=Fraction(0),
            trading_costs_usd=Fraction(0),
            fee_usd=Fraction(0),
            half_spread_usd=Fraction(0),
            slippage_impact_usd=Fraction(0),
            gross_exposure=Fraction(0),
            net_exposure=Fraction(0),
            turnover=Fraction(0),
            skipped=(instrument_row,),
            note="binance_usdm:AAAUSDT: no PD20 fill bar",
        ),
        daily_module.DailyBaselineRecord(
            day=day + timedelta(days=1),
            equity_start_usd=Fraction(1),
            equity_end_usd=Fraction(1),
            net_return=Fraction(0),
            no_cost_return=Fraction(0),
            gross_pnl_usd=Fraction(0),
            funding_usd=Fraction(0),
            trading_costs_usd=Fraction(0),
            fee_usd=Fraction(0),
            half_spread_usd=Fraction(0),
            slippage_impact_usd=Fraction(0),
            gross_exposure=Fraction(0),
            net_exposure=Fraction(0),
            turnover=Fraction(0),
            missing_reason="no_trade",
            note="[G p.16] requires at least 4 instruments per leg ... UNAVAILABLE",
        ),
    ]
    rows = _missing_data(records)
    assert [(row.day, row.instrument_id, row.reason_code) for row in rows] == [
        (day, "binance_usdm:AAAUSDT", "no_trade"),
        (day + timedelta(days=1), "", "no_trade"),
    ]


def test_cli_real_run_requires_funding_and_mark_manifests(tmp_path: Path) -> None:
    """A real run without the funding/mark manifests refuses: funding is never a silent zero."""
    klines = tmp_path / "klines.json"
    klines.write_text(json.dumps({"entries": []}), encoding="utf-8")
    exchange = tmp_path / "exchangeInfo.json"
    exchange.write_text(json.dumps({"symbols": []}), encoding="utf-8")
    with pytest.raises(SystemExit, match="--funding-manifest, --mark-manifest"):
        cli_main(["--klines-manifest", str(klines), "--exchange-info", str(exchange)])
    funding = tmp_path / "funding.json"
    funding.write_text(json.dumps({"entries": []}), encoding="utf-8")
    with pytest.raises(SystemExit, match="--mark-manifest"):
        cli_main(
            [
                "--klines-manifest",
                str(klines),
                "--exchange-info",
                str(exchange),
                "--funding-manifest",
                str(funding),
            ]
        )


def test_freeze_pins_the_source_and_refuses_a_dirty_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[G p.16]: the freeze pins an exact source - a '-dirty' commit is refused for --freeze.

    The freeze's printed manifest carries the ``source_digest`` of the exact source tree besides
    the commit, and the real ``--freeze`` run refuses a ``-dirty`` tree instead of pinning a commit
    that does not identify the code.
    """
    from aiquant.crypto import baselines_cli as cli_module
    from aiquant.runs.errors import RunnerError
    from aiquant.runs.provenance import source_digest

    seen: dict[str, bool] = {}

    def spy(repo_root: Path, *, allow_dirty: bool = False) -> str:
        seen["allow_dirty"] = allow_dirty
        if not allow_dirty:
            raise RunnerError("the runner code is not committed (src/x.py)")
        return "c" * 40 + "-dirty"

    monkeypatch.setattr(cli_module, "code_commit", spy)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), pytest.raises(SystemExit):
        cli_main(
            [
                "--fixture",
                "pb5",
                "--fixture-dir",
                str(FIXTURE_DIR),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
                "--freeze",
                "--freeze-out",
                str(tmp_path / "unused-freeze.json"),
            ]
        )
    assert seen["allow_dirty"] is False
    # a run that is not a freeze still prints the source digest beside the '-dirty' commit
    run = cli_module.run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    manifest = cli_module.print_freeze(
        run, SPEC_PATH, frozen_at_utc="2026-10-11T00:00:00.000Z", allow_dirty=True
    )
    assert manifest["data_snapshots"]["source_digest"] == source_digest(
        REPO_ROOT / "src" / "aiquant"
    )
    assert set(manifest) >= set(
        report_module.freeze_manifest(
            spec_path=str(SPEC_PATH),
            spec_status="FROZEN_v2",
            spec_file_sha256="a" * 64,
            spec_canonical_json_sha256="b" * 64,
            code_commit="c" * 40,
            frozen_at_utc="t",
            baseline_hashes={},
            denominators={},
        ).required_keys
    )


def test_cli_universe_file_and_unknown_fixture(tmp_path: Path) -> None:
    """A malformed universe file, an unknown fixture and a partial real-data run all refuse."""
    universe = tmp_path / "universe.yaml"
    universe.write_text("2026-08-18: [binance_usdm:AAAUSDT]\n")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = cli_main(
            [
                "--fixture",
                "pb5",
                "--universe-file",
                str(universe),
                "--fixture-dir",
                str(FIXTURE_DIR),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )
    assert code == 0
    with pytest.raises(SystemExit):
        cli_main(["--fixture", "nope"])
    with pytest.raises(FileNotFoundError):
        cli_main(
            [
                "--fixture",
                "pb5",
                "--universe-file",
                str(tmp_path / "missing.yaml"),
                "--fixture-dir",
                str(FIXTURE_DIR),
            ]
        )
    with pytest.raises(SystemExit):
        cli_main(["--out-dir", str(tmp_path / "out")])


def test_cli_fixture_with_extra_universe(tmp_path: Path) -> None:
    """With the declared lagged memberships the benchmark joins the fixture report."""
    universe = tmp_path / "universe.yaml"
    document = yaml.safe_load((FIXTURE_DIR / "04_comparators.yaml").read_text(encoding="utf-8"))
    payload = {
        str(entry["membership_decision"])[:10]: list(entry["membership"])
        for entry in document["venue_benchmark"]["lagged_membership"]
    }
    universe.write_text(yaml.safe_dump(payload))
    with pytest.MonkeyPatch.context() as patch:
        stdout = io.StringIO()
        patch.setattr("sys.argv", ["baselines"])
        with redirect_stdout(stdout):
            code = cli_main(
                [
                    "--fixture",
                    "pb5",
                    "--universe-file",
                    str(universe),
                    "--fixture-dir",
                    str(FIXTURE_DIR),
                    "--out-dir",
                    str(tmp_path / "out"),
                    "--detail-dir",
                    str(tmp_path / "detail"),
                    "--freeze",
                    "--freeze-out",
                    str(tmp_path / "freeze.json"),
                ]
            )
    assert code == 0
    payload_out = json.loads((tmp_path / "out" / "baselines.json").read_text(encoding="utf-8"))
    assert "venue_benchmark" in payload_out["baselines"]
    manifest = json.loads((tmp_path / "freeze.json").read_text(encoding="utf-8"))
    assert set(manifest["baselines"]) == {"trend", "xsmom", "carry", "venue_benchmark"}


def test_report_module_sources_from_the_driver(parameters: BaselineParameters) -> None:
    """The driver's records map onto a report source with the [G p.16] scenario fields filled."""
    inputs = _tiny_world(
        parameters, days=100, symbols=("AAAUSDT", "BBBUSDT"), signed=("AAAUSDT", "BBBUSDT")
    )
    days = _warm_days(inputs)
    trend_records = daily_module.run_trend(inputs, days)
    trend_source = _source_from_records("trend", trend_records, inputs)
    # [G p.16]'s 1x/2x/3x and no-cost outputs ride in the delivered source, never empty
    assert set(trend_source.cost_scenarios) >= {"x1", "x2", "x3"}
    assert trend_source.cost_scenarios["x1"] == trend_source.net_returns
    assert trend_source.no_cost_returns == tuple(record.no_cost_return for record in trend_records)
    assert trend_source.cost_scenarios["x2"] != trend_source.cost_scenarios["x1"]
    # the account equity path reconciles with the source's own P&L flows (the packet reads it)
    assert trend_source.equity_usd == tuple(r.equity_end_usd for r in trend_records)
    assert trend_source.starting_equity_usd == parameters.starting_equity_usd
    xsmom_records = daily_module.run_xsmom(inputs, days)
    source_from_driver = _source_from_records("xsmom", xsmom_records, inputs)
    assert source_from_driver.name == "xsmom"
    assert len(source_from_driver.days) == len(days)
    assert set(source_from_driver.cost_components) == set(days)
    assert set(source_from_driver.cost_scenarios) >= {"x1", "x2", "x3"}
    packet = report_module.baseline_packet(source_from_driver)
    assert packet.n_days == len(days)
    assert packet.denominator_usd == parameters.starting_equity_usd
    assert packet.cumulative_equity_usd == source_from_driver.equity_usd[-1]


def _source_from_records(
    name: str, records: object, inputs: BaselineInputs
) -> report_module.BaselineSource:
    """The CLI's mapping, re-used here so the driver's records are covered end to end."""
    from aiquant.crypto.baselines_cli import _source_from_records as mapping

    return mapping(name, records, inputs)  # type: ignore[arg-type]


def test_carry_source_reports_both_capital_readings() -> None:
    """The carry source names the committed-capital denominator and the deployed figure."""
    inputs = _tiny_world(
        BaselineParameters.from_spec(_spec(), spec_path=SPEC_PATH),
        days=3,
        symbols=("BTCUSDT",),
        with_spot=True,
    )
    opened = carry_module.carry_open(
        inputs,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=date(2026, 1, 2),
    )
    close = carry_module.carry_close(inputs, opened, exit_day=date(2026, 1, 3))
    payments = carry_module.carry_payments(inputs, opened, until_utc=close.exit_instant_utc)
    flows = carry_module.carry_ledger_flows(opened, close, payments)
    source = report_module.carry_source(opened, close, flows, payments)
    assert source.denominator_usd == Fraction(115_000)
    assert "1.15E" in source.denominator_label
    assert source.days == (date(2026, 1, 2),)
    assert "deployed" in source.denominator_label


# ------------------------------------------------------------------------------- tiny worlds
def _spec() -> object:
    return load_crypto_spec(SPEC_PATH)


def _tiny_world(
    parameters: BaselineParameters,
    *,
    days: int,
    symbols: tuple[str, ...] = ("AAAUSDT", "BBBUSDT"),
    with_spot: bool = False,
    flat: tuple[str, ...] = (),
    signed: tuple[str, ...] = (),
    old_step: tuple[str, ...] = (),
    mark_source: str = "daily",
) -> BaselineInputs:
    """A minimal world: ``days`` daily bars per symbol, one instrument stepping daily.

    ``AAAUSDT`` rises by 1 % a day (a long trend signal); every other symbol is flat unless it is
    named in ``flat``/``signed``. The instruments carry the fixture world's terms (lot step 1/1000,
    minimum notional 10) and one hourly bar at every 01:00 instant so PD20 fills exist.
    """
    first = date(2026, 1, 1)
    daily: dict[str, list[DailyBar]] = {}
    hourly: dict[str, list[HourlyBar]] = {}
    funding: dict[str, list[FundingRow]] = {}
    terms: dict[str, InstrumentTerms] = {}
    ids: list[str] = []
    for symbol in (*symbols, *flat, *signed, *old_step):
        instrument_id = f"binance_usdm:{symbol}"
        if instrument_id in ids:
            continue
        ids.append(instrument_id)
        close = Fraction(100)
        bars: list[DailyBar] = []
        for offset in range(days):
            if symbol == "AAAUSDT" or symbol in signed:
                # a varying tape (1 % / 2 %): a positive signal with a non-zero return variance
                close = close * (Fraction(101, 100) if offset % 2 == 0 else Fraction(102, 100))
            elif symbol in old_step and offset == max(days - 60, 0):
                # a single step inside the 90-day signal window and OUTSIDE the 30-day vol window:
                # a non-zero sign with a zero volatility (the E-PB5-1 refusal)
                close = close * Fraction(101, 100)
            bars.append(
                DailyBar(
                    instrument_id=instrument_id,
                    day_utc=first + timedelta(days=offset),
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                    hours_present=24,
                    usable=True,
                )
            )
        daily[instrument_id] = bars
        hourly[instrument_id] = [
            HourlyBar(
                instrument_id=instrument_id,
                open_time_utc=datetime.combine(day.day_utc, time(1), tzinfo=UTC),
                close_time_utc=datetime.combine(day.day_utc, time(1, 59, 59), tzinfo=UTC),
                open_usd=day.close_usd,
                close_usd=day.close_usd,
                quote_volume_usd=Fraction(1_000_000),
            )
            for day in bars
        ]
        funding[instrument_id] = [
            FundingRow(
                instrument_id=instrument_id,
                calc_time_utc=datetime.combine(first + timedelta(days=offset), time(8), tzinfo=UTC),
                interval_hours=8,
                rate_decimal=Fraction(1, 10_000),
            )
            for offset in range(days)
        ]
        terms[instrument_id] = InstrumentTerms(
            instrument_id=instrument_id,
            symbol=symbol,
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            funding_interval_hours=8,
        )
    if with_spot:
        spot_id = "binance_spot:BTCUSDT_SPOT"
        ids.append(spot_id)
        daily[spot_id] = daily["binance_usdm:BTCUSDT"]
        hourly[spot_id] = [
            HourlyBar(
                instrument_id=spot_id,
                open_time_utc=bar.open_time_utc,
                close_time_utc=bar.close_time_utc,
                open_usd=bar.open_usd,
                close_usd=bar.close_usd,
                quote_volume_usd=bar.quote_volume_usd,
            )
            for bar in hourly["binance_usdm:BTCUSDT"]
        ]
        terms[spot_id] = InstrumentTerms(
            instrument_id=spot_id,
            symbol="BTCUSDT_SPOT",
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            is_spot=True,
        )
    eligibility = {first + timedelta(days=offset): tuple(ids) for offset in range(1, max(days, 2))}
    return BaselineInputs(
        daily_bars=MappingProxyType({name: tuple(values) for name, values in daily.items()}),
        hourly_bars=MappingProxyType({name: tuple(values) for name, values in hourly.items()}),
        mark_bars=MappingProxyType({}),
        funding=MappingProxyType({name: tuple(values) for name, values in funding.items()}),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source=mark_source,
    )
