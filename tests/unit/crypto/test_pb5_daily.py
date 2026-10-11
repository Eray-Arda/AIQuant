"""PB5 unit tests for the decision-day driver, the fixture loader's refusals and the CLI readers."""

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
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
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


def _without_fill_bar(
    inputs: BaselineInputs, instrument_id: str, instant: datetime
) -> BaselineInputs:
    """A copy of the world whose one PD20 fill bar is absent (a recorded no_trade, never a fill)."""
    hourly = {
        name: tuple(bar for bar in bars if bar.open_time_utc != instant)
        if name == instrument_id
        else bars
        for name, bars in inputs.hourly_bars.items()
    }
    return replace(inputs, hourly_bars=MappingProxyType(hourly))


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


def test_trend_warmup_is_recorded_and_a_mid_run_unbuildable_book_refuses(
    parameters: BaselineParameters,
) -> None:
    """The sample's build-up is a RECORDED warm-up skip; an unbuildable book mid-run refuses.

    Design section 4.1.2: an instrument whose 90-return window is not complete is SKIPPED for that
    decision (PD22, never made ineligible and never a zero), so before the first buildable decision
    there is no book, nothing is traded and every gap is recorded (the xsmom min-4 suspension's
    precedent, design section 4.2.4) - refusing there would kill the whole real run on its first
    decision (the membership log starts 2020-03-31 while the klines start 2020-01). Once a book
    HAS been built, design section 6's refusal stands: an unbuildable decision never silently
    carries the previous book forward.
    """
    # a 20-day world is entirely warm-up (91 closes are needed): the run completes, records the
    # PD22 skips per instrument and the decision-level warm-up flag, and trades nothing
    inputs = tiny_world(parameters, days=20, signed=("AAAUSDT", "BBBUSDT"))
    days = sorted(inputs.eligibility)
    records = daily_module.run_trend(inputs, days)
    assert len(records) == len(days)
    for record in records:
        assert record.missing_reason == "unknown"
        assert "warm-up" in record.note
        # the instruments' windows lack the pre-sample close: the PD22 reason is pre_listing
        assert record.skipped == (
            ("binance_usdm:AAAUSDT", "pre_listing"),
            ("binance_usdm:BBBUSDT", "pre_listing"),
        )
        assert record.trading_costs_usd == 0
        assert record.turnover == 0
        assert record.equity_end_usd == record.equity_start_usd
    # the warm-up span is followed by real decisions: the first buildable day trades
    long_world = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    warm = warm_days(long_world)
    mixed = daily_module.run_trend(long_world, sorted(long_world.eligibility))
    assert [record.day for record in mixed] == sorted(long_world.eligibility)
    warmup_records = [record for record in mixed if "warm-up" in record.note]
    assert warmup_records
    assert max(record.day for record in warmup_records) < warm[0]
    assert any(record.turnover > 0 for record in mixed)
    # mid-run: with a book already established, a decision whose book cannot be built refuses
    trimmed = replace(
        long_world,
        eligibility=MappingProxyType(
            {
                **dict(long_world.eligibility),
                warm[1]: ("binance_usdm:AAAUSDT",),  # one instrument cannot form the covariance
            }
        ),
    )
    assert warm_days(trimmed)  # the world itself still has buildable days
    with pytest.raises(InputError, match="fewer than two instruments"):
        daily_module.run_trend(trimmed, warm[:2])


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
    # the per-instrument contributions sum to the day's own gross P&L on the denominator
    for record in records:
        assert sum(record.contributions.values(), Fraction(0)) == (
            record.gross_pnl_usd / parameters.starting_equity_usd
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


def test_xsmom_suspension_holds_the_drifted_book_with_no_trade(
    parameters: BaselineParameters,
) -> None:
    """Design section 4.2.4: a suspended decision trades nothing and keeps the DRIFTED book.

    The superseded arithmetic set the suspended targets back to the previous **undrifted** weights,
    so the fixture's XD3 booked turnover 1/200 and a cost 0.4867 on the day's price drift - a trade
    the design forbids (the book held into the decision stands; [G p.17]/PD24 never substitute an
    intended target). The fixture's own XD3 note states the correct reading ("no new target is
    produced for XD3; existing holdings and their marks are reported separately").
    """
    spec = load_crypto_spec(SPEC_PATH)
    inputs = load_pb5_fixture(
        FIXTURE_DIR, spec=spec, spec_path=SPEC_PATH, precision=TargetPrecision.exact()
    )
    days = (date(2026, 8, 20), date(2026, 8, 21))  # XD2 -> XD3 (XD3 is the suspension)
    decisions = [xsmom_module.xsmom_decision(inputs, day) for day in days]
    assert decisions[1].legs.available is False
    account = xsmom_module.xsmom_account(inputs, decisions)
    suspended = account.days[1]
    assert suspended.suspended is True
    # nothing is traded: the drifted book stands and no turnover is charged
    assert suspended.turnover == 0
    assert suspended.trading_costs_usd == 0
    assert dict(suspended.target_weights) == dict(suspended.pretrade_weights)
    # and the standing book is the DRIFTED one, not the previous day's undrifted weights
    assert "binance_usdm:BTCUSDT" in suspended.pretrade_weights
    assert suspended.pretrade_weights["binance_usdm:BTCUSDT"] != Fraction(-1, 8)
    # the driver's record carries the same reading, and the no-cost scenario agrees
    records = daily_module.run_xsmom(inputs, days)
    assert records[1].turnover == 0
    assert records[1].trading_costs_usd == 0
    assert records[1].cost_scenarios["x1"] == records[1].net_return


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


def test_carry_refusals_are_per_instrument_records_and_the_run_continues(
    parameters: BaselineParameters,
) -> None:
    """A carry order without a median or a fill bar is a named record, never a run-level refusal."""
    inputs = tiny_world(parameters, days=20, symbols=("BTCUSDT",), with_spot=True)
    days = sorted(inputs.eligibility)
    arms = {"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"}
    # an unsourced PD27 median refuses the order (reason unknown, design section 6) per instrument
    refused = daily_module.run_carry(
        inputs, days, arms=arms, participation_medians=MappingProxyType({})
    )
    assert refused[0].skipped == (("binance_usdm:BTCUSDT", "unknown"),)
    assert refused[0].trading_costs_usd == 0
    # a leg without a PD20 fill bar is an unfilled no_trade; the arm stays flat and later decisions
    # still open (the run never refuses as a whole)
    holed = _without_fill_bar(
        inputs, "binance_spot:BTCUSDT_SPOT", datetime.combine(days[0], time(1), tzinfo=UTC)
    )
    continued = daily_module.run_carry(holed, days, arms=arms)
    assert continued[0].skipped == (("binance_usdm:BTCUSDT", "no_trade"),)
    assert "not opened" in continued[0].note
    assert any("opened" in record.note for record in continued[1:])


def test_run_benchmark_skips_undeclared_lags(parameters: BaselineParameters) -> None:
    """A comparison day whose preceding decision is not declared is skipped, never guessed."""
    inputs = tiny_world(parameters, days=5)
    days = sorted(inputs.eligibility)
    records = daily_module.run_benchmark(inputs, days)
    assert len(records) == len(days) - 1
    trimmed = tiny_world(parameters, days=3)
    assert daily_module.run_benchmark(trimmed, (FIRST_DAY,)) == ()


# ------------------------------------------- costs = rate x turnover x equity (delta review)
def _rate(parameters: BaselineParameters) -> Fraction:
    from aiquant.crypto.ledger.costs import CostModel

    return CostModel.from_parameters(parameters.ledger).rate_per_side(1)


def test_costs_charge_the_traded_delta_and_reconcile_with_turnover(
    parameters: BaselineParameters,
) -> None:
    """[G p.18]: every cost is the rate on the ACTUAL traded notional, on every baseline.

    The superseded arithmetic charged 10 bp of the full re-target notional on every daily
    rebalance (a 2-name steady book overstated its cost ~30-100x); here the charge is
    ``rate x turnover x turnover_equity`` by construction, and on a steady book it stays far below
    the book's own gross notional.
    """
    rate = _rate(parameters)
    inputs = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    days = warm_days(inputs)
    trend = daily_module.run_trend(inputs, days)
    rebalancing = [record for record in trend if record.turnover > 0]
    assert rebalancing
    for record in trend:
        assert record.trading_costs_usd == (record.turnover * record.turnover_equity_usd * rate), (
            record.day
        )
        assert record.fee_usd + record.half_spread_usd + record.slippage_impact_usd == (
            record.trading_costs_usd
        ), record.day
    # a steady book trades its drift, not the whole target: the charge is strictly below the cost
    # the full new-target notional would incur at the same rate
    steady = rebalancing[-1]
    assert steady.gross_exposure > 0
    assert steady.trading_costs_usd < (steady.gross_exposure * steady.turnover_equity_usd * rate)
    # xsmom: the same identity on its D102 pre-trade-equity basis
    xsmom_records = daily_module.run_xsmom(
        tiny_world(
            parameters,
            days=100,
            signed=("AAAUSDT", "BBBUSDT"),
            symbols=tuple(f"X{index:02d}USDT" for index in range(23)),
        ),
        days,
    )
    assert any(record.turnover > 0 for record in xsmom_records)
    for record in xsmom_records:
        assert record.trading_costs_usd == record.turnover * record.turnover_equity_usd * rate
    # carry: the traded pair notionals on the committed-capital denominator
    plan = tuple(
        Fraction(1, 10_000) if offset < 12 else Fraction(-1, 10_000) for offset in range(20)
    )
    carry_inputs = tiny_world(
        parameters, days=20, symbols=("BTCUSDT",), with_spot=True, funding_plan=plan
    )
    carry = daily_module.run_carry(
        carry_inputs,
        sorted(carry_inputs.eligibility),
        arms={"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"},
    )
    assert any(record.turnover > 0 for record in carry)
    for record in carry:
        assert record.trading_costs_usd == record.turnover * record.turnover_equity_usd * rate
    # the venue benchmark is a return-space comparator ([G p.15]): it charges nothing, and its
    # turnover is the membership/drift turnover the module computed, never a hard-coded zero (a
    # book whose members drift apart - here one moving name against the flat names - must re-trade)
    bench_inputs = tiny_world(
        parameters,
        days=10,
        signed=("AAAUSDT", "BBBUSDT"),
        symbols=tuple(f"X{index:02d}USDT" for index in range(23)),
    )
    benchmark = daily_module.run_benchmark(bench_inputs, sorted(bench_inputs.eligibility))
    assert all(record.trading_costs_usd == 0 for record in benchmark)
    assert any(record.turnover > 0 for record in benchmark)
    assert benchmark[0].turnover == 0  # the first comparison instant has no rebalance row


def test_trend_skips_and_drops_are_per_instrument_records(
    parameters: BaselineParameters,
) -> None:
    """A no-bar order, a min-notional drop and a standing position are named records ([G p.7]).

    The superseded driver iterated only ``execution.fills``, so an instrument with no fill bar
    never entered the skip tuple and the report wrote an empty-instrument ``unknown`` row instead.
    """
    inputs = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    days = warm_days(inputs)
    # drop the 01:00 fill bar of AAAUSDT on the last day: its order is unfilled (no_trade) and its
    # pre-trade position stands (PD24) - the run continues
    dropped = _without_fill_bar(
        inputs, "binance_usdm:AAAUSDT", datetime.combine(days[-1], time(1), tzinfo=UTC)
    )
    records = daily_module.run_trend(dropped, days)
    last = records[-1]
    assert ("binance_usdm:AAAUSDT", "no_trade") in last.skipped
    assert "no PD20 fill bar" in last.note
    # nothing was traded for it: its pretrade weight is unchanged and still held
    assert (
        last.pretrade_weights["binance_usdm:AAAUSDT"]
        == last.signed_exposure["binance_usdm:AAAUSDT"]
    )
    # a min-notional floor above every order drops them all: each is recorded, nothing is charged
    expensive = replace(
        inputs,
        terms=MappingProxyType(
            {
                name: replace(row, min_notional_usd=Fraction(10**12))
                for name, row in inputs.terms.items()
            }
        ),
    )
    dropped_records = daily_module.run_trend(expensive, days)
    for record in dropped_records:
        assert ("binance_usdm:AAAUSDT", "min_notional_after_rounding") in record.skipped
        assert record.trading_costs_usd == 0
        assert record.turnover == 0


def test_trend_carried_position_without_a_fill_bar_does_not_refuse(
    parameters: BaselineParameters,
) -> None:
    """Design section 6: a carried position with no day-D fill bar is a no_trade, not a refusal.

    The superseded ``carry_into_fill`` raised and refused the whole run; the position now stands,
    is marked between its two real closes and the gap is recorded.
    """
    inputs = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT"))
    days = warm_days(inputs)
    holed = _without_fill_bar(
        inputs, "binance_usdm:AAAUSDT", datetime.combine(days[1], time(1), tzinfo=UTC)
    )
    records = daily_module.run_trend(holed, days[:3])
    carried = records[1]
    assert ("binance_usdm:AAAUSDT", "no_trade") in carried.skipped
    assert "binance_usdm:AAAUSDT" in carried.pretrade_weights
    # the standing position's P&L over the day is booked: the contributions sum to the day's gross
    assert sum(carried.contributions.values(), Fraction(0)) == (
        carried.gross_pnl_usd / parameters.starting_equity_usd
    )
    # it is still held on the next day (the position was never dropped, never re-invented)
    assert "binance_usdm:AAAUSDT" in records[2].pretrade_weights


def _zero_target_world(parameters: BaselineParameters) -> BaselineInputs:
    """A world whose third instrument's computed trend target is exactly zero on day 211.

    BBBUSDT's tape is the alternating +1 % / -1/101 sawtooth (a nonzero, comparable volatility)
    shifted by +0.5 % once at day 120: at the decision day 211 both ends of its 90-return window
    sit on the same (shifted) level, so the computed cumulative return is exactly zero while the
    30-day volatility stays positive - a **computed** zero target, not an E-PB5-1 flat one.
    """
    days = 220
    daily: dict[str, tuple[DailyBar, ...]] = {}
    hourly: dict[str, tuple[HourlyBar, ...]] = {}
    funding: dict[str, tuple[FundingRow, ...]] = {}
    terms: dict[str, InstrumentTerms] = {}
    for symbol in ("AAAUSDT", "BBBUSDT", "CCCUSDT"):
        close = Fraction(100)
        bars: list[DailyBar] = []
        hours: list[HourlyBar] = []
        for offset in range(days):
            if symbol == "BBBUSDT":
                level = Fraction(101) if offset % 2 else Fraction(100)
                close = level * (Fraction(1005, 1000) if offset >= 120 else 1)
            else:
                close = close * (Fraction(101, 100) if offset % 2 == 0 else Fraction(102, 100))
            instrument_id = f"binance_usdm:{symbol}"
            bars.append(
                DailyBar(
                    instrument_id,
                    FIRST_DAY + timedelta(days=offset),
                    close,
                    Fraction(1_000_000),
                    24,
                    True,
                )
            )
            hours.append(
                HourlyBar(
                    instrument_id,
                    datetime.combine(FIRST_DAY + timedelta(days=offset), time(1), tzinfo=UTC),
                    datetime.combine(
                        FIRST_DAY + timedelta(days=offset), time(1, 59, 59), tzinfo=UTC
                    ),
                    open_usd=close,
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                )
            )
            funding.setdefault(instrument_id, ())
        for instrument_id in (f"binance_usdm:{symbol}",):
            daily[instrument_id] = tuple(bars)
            hourly[instrument_id] = tuple(hours)
            funding[instrument_id] = tuple(
                FundingRow(
                    instrument_id,
                    datetime.combine(FIRST_DAY + timedelta(days=offset), time(8), tzinfo=UTC),
                    8,
                    Fraction(1, 10_000),
                )
                for offset in range(days)
            )
            terms[instrument_id] = InstrumentTerms(
                instrument_id, symbol, Fraction(1, 1000), Fraction(10), funding_interval_hours=8
            )
    eligibility = {
        FIRST_DAY + timedelta(days=offset): (
            "binance_usdm:AAAUSDT",
            "binance_usdm:BBBUSDT",
            "binance_usdm:CCCUSDT",
        )
        for offset in range(1, days)
    }
    return BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source="daily",
    )


def test_trend_computed_zero_target_exits(parameters: BaselineParameters) -> None:
    """A COMPUTED zero target is FLAT: the held position is exited at the PD20 open (controller).

    Distinct from the skip-holds class: an uncomputed/skipped instrument (an E-PB5-1 zero-vol
    flat, a PD22 gap, an instrument absent from the book) HOLDS. Here BBBUSDT's computed 90-day
    cumulative return is exactly zero while its volatility is positive, so its target is zero:
    the whole pre-trade position is traded out, charged on the traded delta and recorded in
    ``exits`` - and the position is not carried into the next day.
    """
    inputs = _zero_target_world(parameters)
    days = (FIRST_DAY + timedelta(days=d) for d in (209, 210, 211, 212))
    records = daily_module.run_trend(inputs, tuple(days))
    rate = Fraction(1, 1000)
    assert ("binance_usdm:BBBUSDT", "no_trade") not in records[1].skipped
    # day 210: BBBUSDT is HELD (its computed target is non-zero) ...
    assert "binance_usdm:BBBUSDT" in records[1].pretrade_weights
    assert records[1].exits == ()
    # ... day 211: its computed target is zero, so the position is exited
    exited = records[2]
    assert exited.exits == ("binance_usdm:BBBUSDT",)
    assert "the computed target is zero; the position is exited" in exited.note
    assert "binance_usdm:BBBUSDT" in exited.pretrade_weights  # held into the trade ...
    assert "binance_usdm:BBBUSDT" not in exited.signed_exposure  # ... and flat after it
    assert exited.trading_costs_usd > 0  # the exit is charged on the traded delta
    assert exited.trading_costs_usd == (exited.turnover * exited.turnover_equity_usd * rate)
    # an exit is not a missing value: it never appears in the missing-data records
    assert all(
        code != "no_trade" or name != "binance_usdm:BBBUSDT" for name, code in exited.skipped
    )
    # and it is not carried into the next day (the position is flat, never re-invented)
    assert "binance_usdm:BBBUSDT" not in records[3].pretrade_weights
    assert records[3].exits == ()
    # every record still closes the [G p.17] identity
    for record in records:
        assert record.equity_end_usd == (
            record.equity_start_usd
            + record.gross_pnl_usd
            - record.funding_usd
            - record.trading_costs_usd
        )


def test_trend_uncomputed_absence_holds_the_position(parameters: BaselineParameters) -> None:
    """An instrument absent from the day's book HOLDS: absence of a signal is never an exit.

    BBBUSDT leaves the PB2 eligible set while the trend holds it (the universe is an input, R-1):
    no order exists for it, so nothing is traded, the position stands with a ``no_trade`` record
    and it is NOT an exit. (The E-PB5-1 zero-vol flat and the PD22 gap are the same class by
    construction: ``book.flat`` zeros are excluded from the computed-zero exits, and a held
    instrument with a missing daily close refuses at the mark by design - a stale mark is never
    carried - so neither can reach the driver as an exit.)
    """
    inputs = tiny_world(parameters, days=100, signed=("AAAUSDT", "BBBUSDT", "CCCUSDT"))
    days = warm_days(inputs)
    target = days[1]
    eligibility = dict(inputs.eligibility)
    eligibility[target] = tuple(
        name for name in eligibility[target] if name != "binance_usdm:BBBUSDT"
    )
    trimmed = replace(inputs, eligibility=MappingProxyType(eligibility))
    records = daily_module.run_trend(trimmed, days[:3])
    record = records[1]
    assert record.exits == ()
    assert ("binance_usdm:BBBUSDT", "no_trade") in record.skipped
    assert "binance_usdm:BBBUSDT" in record.pretrade_weights
    assert (
        record.pretrade_weights["binance_usdm:BBBUSDT"]
        == record.signed_exposure["binance_usdm:BBBUSDT"]
    )
    assert "binance_usdm:BBBUSDT" in records[2].pretrade_weights  # still held the next day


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


# ------------------------------------------------------------------ the settlement boundary (12)
def _boundary_world(parameters: BaselineParameters) -> BaselineInputs:
    """A world whose settlements sit exactly at the PD20 fill instant (01:00) and at 08:00.

    Two instruments with the tiny world's alternating tape; each carries one settlement at exactly
    01:00 (the fill instant) and one at 08:00 on every day.
    """
    from aiquant.crypto.baselines.panels import FundingRow, HourlyBar, InstrumentTerms

    ids = ("binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT")
    daily: dict[str, list[DailyBar]] = {}
    hourly: dict[str, list[HourlyBar]] = {}
    funding: dict[str, list[FundingRow]] = {}
    terms: dict[str, InstrumentTerms] = {}
    days = 100
    for symbol_index, instrument_id in enumerate(ids):
        close = Fraction(100)
        bars: list[DailyBar] = []
        hours: list[HourlyBar] = []
        rows: list[FundingRow] = []
        for offset in range(days):
            close = close * (Fraction(101, 100) if offset % 2 == 0 else Fraction(102, 100))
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
            for hour in (1, 8):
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
                rows.append(
                    FundingRow(
                        instrument_id=instrument_id,
                        calc_time_utc=datetime.combine(day, time(hour), tzinfo=UTC),
                        interval_hours=8,
                        rate_decimal=Fraction(1, 10_000),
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
        del symbol_index
    eligibility = {FIRST_DAY + timedelta(days=offset): ids for offset in range(1, days)}
    return BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source="daily",
    )


def test_settlement_at_the_fill_instant_settles_before_the_fill(
    parameters: BaselineParameters,
) -> None:
    """A settlement exactly at the 01:00 fill settles on the position held BEFORE it ([G p.17]).

    On the entry day the position does not exist before the fill, so the 01:00 settlement is not
    charged there; on the following day the same settlement is charged to the book carried into the
    fill (the driver's ``carry_into_fill``) at that day's settlement mark. Every settlement is
    charged exactly once, on the position actually held.
    """
    inputs = _boundary_world(parameters)
    days = warm_days(inputs)
    book = trend_module.trend_book(inputs, days[0])
    execution = trend_module.trend_execution(inputs, book)
    entry = trend_module.trend_account(inputs, execution, days=1).days[0]
    quantities = {
        fill.instrument_id: fill.lot_rounded_quantity
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    assert quantities, "the boundary world's book carries positions"
    # the entry day books the 08:00 settlement only: the 01:00 one precedes the position
    day0 = days[0]
    expected_0800 = sum(
        (
            quantity * inputs.daily_bar(instrument_id, day0).close_usd * Fraction(1, 10_000)
            for instrument_id, quantity in quantities.items()
        ),
        Fraction(0),
    )
    assert entry.funding_usd == expected_0800
    # the next day's carry-in charges the same book's 01:00 settlement at day 1's mark
    day1 = days[1]
    expected_0100 = sum(
        (
            quantity * inputs.daily_bar(instrument_id, day1).close_usd * Fraction(1, 10_000)
            for instrument_id, quantity in quantities.items()
        ),
        Fraction(0),
    )
    carried = trend_module.carry_into_fill(inputs, execution, day1)
    assert carried.funding_usd == expected_0100
    assert carried.fill_instant_utc.hour == 1
    # and the day-1 post-fill account charges only its 08:00 settlement
    next_execution = trend_module.trend_execution(inputs, trend_module.trend_book(inputs, day1))
    next_entry = trend_module.trend_account(inputs, next_execution, days=1).days[0]
    assert next_entry.funding_usd == sum(
        (
            fill.lot_rounded_quantity
            * inputs.daily_bar(fill.instrument_id, day1).close_usd
            * Fraction(1, 10_000)
            for fill in next_execution.fills
            if fill.lot_rounded_quantity != 0
        ),
        Fraction(0),
    )


def test_carry_payment_at_the_closing_fill_belongs_to_the_pair(
    parameters: BaselineParameters,
) -> None:
    """A settlement exactly at the closing fill settles on the pair still held ([G p.17])."""
    from aiquant.crypto.baselines.panels import FundingRow, HourlyBar, InstrumentTerms

    decision_day = FIRST_DAY + timedelta(days=10)
    instrument_id = "binance_usdm:BTCUSDT"
    spot_id = "binance_spot:BTCUSDT_SPOT"
    close = Fraction(100)
    bars: list[HourlyBar] = []
    rows: list[FundingRow] = []
    for offset in range(15):
        day = FIRST_DAY + timedelta(days=offset)
        close = close * (Fraction(101, 100) if offset % 2 == 0 else Fraction(102, 100))
        for hour in (1, 8):
            bars.append(
                HourlyBar(
                    instrument_id=instrument_id,
                    open_time_utc=datetime.combine(day, time(hour), tzinfo=UTC),
                    close_time_utc=datetime.combine(day, time(hour, 59, 59), tzinfo=UTC),
                    open_usd=close,
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                )
            )
            rows.append(
                FundingRow(
                    instrument_id=instrument_id,
                    calc_time_utc=datetime.combine(day, time(hour), tzinfo=UTC),
                    interval_hours=8,
                    rate_decimal=Fraction(1, 10_000),
                )
            )
    daily = {
        instrument_id: tuple(
            DailyBar(
                instrument_id=instrument_id,
                day_utc=FIRST_DAY + timedelta(days=offset),
                close_usd=close,
                quote_volume_usd=Fraction(1_000_000),
                hours_present=24,
                usable=True,
            )
            for offset in range(15)
        ),
        spot_id: tuple(
            DailyBar(
                instrument_id=spot_id,
                day_utc=FIRST_DAY + timedelta(days=offset),
                close_usd=Fraction(100),
                quote_volume_usd=Fraction(1_000_000),
                hours_present=24,
                usable=True,
            )
            for offset in range(15)
        ),
    }
    hourly = {
        instrument_id: tuple(bars),
        spot_id: tuple(
            HourlyBar(
                instrument_id=spot_id,
                open_time_utc=bar.open_time_utc,
                close_time_utc=bar.close_time_utc,
                open_usd=bar.open_usd,
                close_usd=bar.close_usd,
                quote_volume_usd=bar.quote_volume_usd,
            )
            for bar in bars
        ),
    }
    terms = {
        instrument_id: InstrumentTerms(
            instrument_id=instrument_id,
            symbol="BTCUSDT",
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            funding_interval_hours=8,
        ),
        spot_id: InstrumentTerms(
            instrument_id=spot_id,
            symbol="BTCUSDT_SPOT",
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(10),
            is_spot=True,
        ),
    }
    inputs = BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        funding=MappingProxyType({instrument_id: tuple(rows)}),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(
            {FIRST_DAY + timedelta(days=offset): (instrument_id,) for offset in range(1, 15)}
        ),
        parameters=parameters,
        mark_source="daily",
    )
    opened = carry_module.carry_open(
        inputs,
        instrument_id=instrument_id,
        spot_instrument_id=spot_id,
        decision_day=decision_day,
    )
    closed = carry_module.carry_close(inputs, opened, exit_day=decision_day + timedelta(days=1))
    payments = carry_module.carry_payments(inputs, opened, until_utc=closed.exit_instant_utc)
    instants = [payment.instant_utc for payment in payments]
    # the entry day's 01:00 settlement (the opening fill) is never charged to the pair ...
    assert opened.fill_instant_utc not in instants
    # ... while the closing day's 01:00 settlement IS (it settles before the closing fill)
    assert closed.exit_instant_utc in instants
    # and no settlement at 08:00 of the closing day is charged
    assert closed.exit_instant_utc.replace(hour=8) not in instants
    assert len(instants) == len(set(instants))
