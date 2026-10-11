"""Edge-path unit tests of the PB3 ledger: the branches a happy-path fixture never reaches.

Every failure mode of the design document's table is exercised here: the world's reason-coded
refusals, the spot series' first-instant valuation, an unsupported convention, a declared settlement
that is due but absent, a fill without an executable price reached directly, a sized order without a
declared rebalance, a lot-rule breach, a non-positive lot step, the fast engine's own guards, the
CLI's refusals and determinism checks, and the loader's malformed-input branches.
"""

from __future__ import annotations

import dataclasses
import io
import runpy
import shutil
import sys
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto import ledger_cli
from aiquant.crypto.ledger import engine as fast_engine
from aiquant.crypto.ledger import funding as funding_math
from aiquant.crypto.ledger import reference as slow
from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.errors import (
    InputError,
    MissingObservationError,
    ProgramError,
    UnsupportedConventionError,
)
from aiquant.crypto.ledger.fixture_world import (
    load_fixture_world,
    load_ledger_parameters,
    manifest_problems,
)
from aiquant.crypto.ledger.inputs import (
    Bar,
    FixedQuantityFill,
    FundingEvent,
    InstrumentTerms,
    LedgerConvention,
    LedgerParameters,
    MarkBar,
    MarketWorld,
    OrderKind,
    Program,
    Rebalance,
    SettlementMarkConvention,
    WithinTimestampOrdering,
    order_kind_for,
    parse_instant,
    require_convention,
)
from aiquant.crypto.ledger.parity import (
    ParitySample,
    ParityTolerance,
    evaluate_parity,
)
from aiquant.crypto.ledger.reference import Position, fill_arithmetic
from aiquant.storage.reasons import MissingReason

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PB3_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb3"
HOUR = timedelta(hours=1)
START = parse_instant("2026-08-01T00:00:00.000Z")


def hour(index: int) -> datetime:
    """The synthetic world's ``index``-th hourly instant."""
    return START + index * HOUR


def make_terms(symbol: str, *, interval: int | None = 8, lot_step: str = "0.1") -> InstrumentTerms:
    """One instrument of the synthetic world (``interval=None`` makes it a spot series)."""
    return InstrumentTerms(
        instrument_id=f"binance_usdm:{symbol}",
        symbol=symbol,
        venue="binance_usdm",
        base_asset=symbol[:-4],
        quote_asset="USDT",
        settlement_currency="USDT",
        multiplier=1,
        lot_step=Fraction(lot_step),
        tick_size=Fraction("0.01"),
        min_notional=Fraction("10"),
        funding_interval_hours=interval,
        is_spot=interval is None,
    )


def flat_world(
    *,
    hours: int = 744,
    volume: str = "1000000",
    funding_hours: tuple[int, ...] = (2, 18),
    with_spot: bool = False,
    spot_bars: bool = True,
) -> MarketWorld:
    """A one-perp (plus an optional spot) world whose prices are flat at 100."""
    instruments = {"binance_usdm:AAAUSDT": make_terms("AAAUSDT")}
    if with_spot:
        instruments["binance_spot:AAAUSDT_SPOT"] = make_terms(
            "AAAUSDT_SPOT", lot_step="0.01", interval=None
        )
    bars: dict[str, list[Bar]] = {}
    marks: dict[str, list[MarkBar]] = {}
    for instrument_id in instruments:
        if instrument_id.endswith("_SPOT") and not spot_bars:
            bars[instrument_id] = []
            continue
        bars[instrument_id] = [
            Bar(
                instrument_id=instrument_id,
                open_time_utc=hour(index),
                close_time_utc=hour(index) + HOUR - timedelta(milliseconds=1),
                open=Fraction(100),
                high=Fraction(100),
                low=Fraction(100),
                close=Fraction(100),
                volume=Fraction(volume),
                quote_volume=Fraction(100) * Fraction(volume),
            )
            for index in range(hours)
        ]
    marks["binance_usdm:AAAUSDT"] = [
        MarkBar(
            instrument_id="binance_usdm:AAAUSDT",
            open_time_utc=hour(index),
            close_time_utc=hour(index) + HOUR - timedelta(milliseconds=1),
            mark_open=Fraction(100),
            mark_close=Fraction(100),
        )
        for index in range(hours)
    ]
    funding = {
        "binance_usdm:AAAUSDT": [
            FundingEvent(
                instrument_id="binance_usdm:AAAUSDT",
                calc_time_utc=hour(index),
                funding_interval_hours=8,
                rate_decimal=Fraction("0.0001"),
            )
            for index in funding_hours
        ]
    }
    return MarketWorld(instruments=instruments, bars=bars, marks=marks, funding=funding)


def stepped_world(prices: tuple[str, ...]) -> MarketWorld:
    """A one-perp world whose AAAUSDT trade and mark series step at the hour boundaries."""
    instrument_id = "binance_usdm:AAAUSDT"
    bars = [
        Bar(
            instrument_id=instrument_id,
            open_time_utc=hour(index),
            close_time_utc=hour(index) + HOUR - timedelta(milliseconds=1),
            open=Fraction(price),
            high=Fraction(price),
            low=Fraction(price),
            close=Fraction(price),
            volume=Fraction(1_000_000),
            quote_volume=Fraction(price) * 1_000_000,
        )
        for index, price in enumerate(prices)
    ]
    marks = [
        MarkBar(
            instrument_id=instrument_id,
            open_time_utc=hour(index),
            close_time_utc=hour(index) + HOUR - timedelta(milliseconds=1),
            mark_open=Fraction(price),
            mark_close=Fraction(price),
        )
        for index, price in enumerate(prices)
    ]
    return MarketWorld(
        instruments={instrument_id: make_terms("AAAUSDT")},
        bars={instrument_id: bars},
        marks={instrument_id: marks},
        funding={},
    )


def program(**overrides: object) -> Program:
    """A minimal program over the synthetic world."""
    base: dict[str, object] = {
        "program_id": "edge",
        "start_time_utc": hour(0),
        "end_time_utc": hour(2),
        "starting_wallet": Fraction(10_000),
    }
    base.update(overrides)
    return Program(**base)  # type: ignore[arg-type]


def parameters() -> LedgerParameters:
    """The frozen crypto spec's ledger parameters."""
    return load_ledger_parameters(SPEC_PATH)


# ------------------------------------------------------------------- inputs and world edge paths
def test_instrument_and_median_edge_rejections() -> None:
    """An empty symbol and a zero-length participation window are refused."""
    with pytest.raises(InputError, match="non-empty"):
        InstrumentTerms(
            instrument_id="binance_usdm:AAAUSDT",
            symbol=" ",
            venue="binance_usdm",
            base_asset="A",
            quote_asset="USDT",
            settlement_currency="USDT",
            multiplier=1,
            lot_step=Fraction(1),
            tick_size=Fraction(1),
            min_notional=Fraction(1),
            funding_interval_hours=8,
        )
    world = flat_world(hours=4)
    with pytest.raises(InputError, match="positive number of hours"):
        world.median_hourly_quote_volume("binance_usdm:AAAUSDT", hour(4), 0)
    # an odd-count window returns the middle value (PD4)
    assert world.median_hourly_quote_volume("binance_usdm:AAAUSDT", hour(3), 3) == (
        Fraction(100) * 1_000_000
    )


def test_world_duplicate_settlement_and_mark_hole() -> None:
    """Two rows floored to one settlement hour, and a mark series with an interior hole."""
    world = flat_world(hours=4, funding_hours=(2,))
    row = world.funding_rows_of("binance_usdm:AAAUSDT")[0]
    twin = dataclasses.replace(row, calc_time_utc=row.calc_time_utc + timedelta(milliseconds=500))
    with pytest.raises(InputError, match="strictly increase"):
        MarketWorld(
            instruments=world.terms,
            bars={i: world.bars_of(i) for i in world.terms},
            marks={i: world.mark_bars_of(i) for i in world.terms},
            funding={"binance_usdm:AAAUSDT": [row, twin]},
        )
    bars = list(world.bars_of("binance_usdm:AAAUSDT"))
    del bars[1]
    holed = MarketWorld(
        instruments=world.terms,
        bars={"binance_usdm:AAAUSDT": bars},
        marks={i: world.mark_bars_of(i) for i in world.terms},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    assert holed.executable_read("binance_usdm:AAAUSDT", hour(1)).reason is (MissingReason.NO_TRADE)
    marks = list(world.mark_bars_of("binance_usdm:AAAUSDT"))
    del marks[1]
    mark_holed = MarketWorld(
        instruments=world.terms,
        bars={i: world.bars_of(i) for i in world.terms},
        marks={"binance_usdm:AAAUSDT": marks},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    with pytest.raises(MissingObservationError, match="no mark bar covers"):
        mark_holed.mark_in_force("binance_usdm:AAAUSDT", hour(1))


def test_funding_due_predicate_bounds() -> None:
    """The schedule predicate is data-driven and bounded by the instrument's own rows."""
    world = flat_world(hours=30, funding_hours=(2, 18))
    instrument_id = "binance_usdm:AAAUSDT"
    assert world.funding_due_at(instrument_id, hour(10)) is True
    assert world.funding_due_at(instrument_id, hour(9)) is False
    assert world.funding_due_at(instrument_id, hour(0)) is False  # before the first row
    assert world.funding_due_at(instrument_id, hour(29)) is False  # after the last row
    assert world.funding_due_at("binance_spot:AAAUSDT_SPOT", hour(2)) is False  # no rows at all


def test_derived_daily_bar_zero_volume_day() -> None:
    """A complete day that never trades is stale (``no_trade``) but keeps its close (PD23)."""
    world = flat_world(hours=25)
    instrument_id = "binance_usdm:AAAUSDT"
    bars = list(world.bars_of(instrument_id))
    for index in range(24):
        bars[index] = Bar(
            **{**bars[index].__dict__, "volume": Fraction(0), "quote_volume": Fraction(0)}
        )
    stale = MarketWorld(instruments=world.terms, bars={instrument_id: bars}, marks={}, funding={})
    daily = stale.derived_daily_bar(instrument_id, hour(0))
    assert daily.complete is True
    assert daily.usable is False
    assert daily.reason is MissingReason.NO_TRADE
    assert daily.close == Fraction(100)


def test_ledger_parameters_error_paths() -> None:
    """A missing path and a wrong type are refused with the dotted path in the message."""
    import yaml

    from aiquant.crypto.spec import parse_crypto_spec

    text = SPEC_PATH.read_text(encoding="utf-8")
    spec = parse_crypto_spec(text)
    assert LedgerParameters.from_spec(spec).spec_status == "FROZEN_v2"
    tree = yaml.safe_load(text)
    del tree["costs"]["total_bp_per_side"]
    with pytest.raises(InputError, match=r"costs\.total_bp_per_side"):
        LedgerParameters.from_spec(parse_crypto_spec(yaml.safe_dump(tree)))
    tree = yaml.safe_load(text)
    tree["capacity"]["participation_window_days"]["value"] = "thirty"
    with pytest.raises(InputError, match="participation_window_days"):
        LedgerParameters.from_spec(parse_crypto_spec(yaml.safe_dump(tree)))
    tree = yaml.safe_load(text)
    tree["costs"]["cost_scenario_multipliers"]["value"] = ["1x", "2x"]
    with pytest.raises(InputError, match="cost_scenario_multipliers"):
        LedgerParameters.from_spec(parse_crypto_spec(yaml.safe_dump(tree)))
    tree = yaml.safe_load(text)
    tree["risk"]["starting_equity_usd"]["value"] = ["one"]
    with pytest.raises(InputError, match="starting_equity_usd"):
        LedgerParameters.from_spec(parse_crypto_spec(yaml.safe_dump(tree)))
    tree = yaml.safe_load(text)
    tree["capacity"]["impact_scenario_coefficients_Y"]["value"] = [True]
    with pytest.raises(InputError, match="impact_scenario_coefficients_Y"):
        LedgerParameters.from_spec(parse_crypto_spec(yaml.safe_dump(tree)))


def test_order_kind_and_held_instruments() -> None:
    """The refusal kind follows the reason code; a row publishes its held instruments."""
    assert order_kind_for(MissingReason.NO_TRADE) is OrderKind.CAPACITY_ZERO
    assert order_kind_for(MissingReason.OUTAGE) is OrderKind.NO_EXECUTABLE_PRICE
    run = slow.run_program(
        world=flat_world(hours=4, funding_hours=()),
        program=program(
            fills=(
                FixedQuantityFill(
                    instrument_id="binance_usdm:AAAUSDT",
                    instant_utc=hour(1),
                    quantity=Fraction(1),
                ),
            ),
            end_time_utc=hour(2),
        ),
        parameters=parameters(),
    )
    assert run.events[0].held_instruments == ()
    assert run.events[1].held_instruments == ("binance_usdm:AAAUSDT",)


def test_unsupported_convention_group() -> None:
    """The convention checker refuses an unknown group and a non-string value."""
    with pytest.raises(UnsupportedConventionError):
        require_convention("venue_open_at_floored_hour", what="nope")
    with pytest.raises(UnsupportedConventionError):
        require_convention(42, what="convention")


# --------------------------------------------------------------------------- reference edge paths
def test_reference_spot_first_instant_and_missing_spot_bars() -> None:
    """A spot account is valued at the covering bar's open at its very first instant."""
    world = flat_world(hours=4, with_spot=True)
    spot_program = program(
        convention=LedgerConvention.SPOT,
        starting_wallet=Fraction(1000),
        fills=(
            FixedQuantityFill(
                instrument_id="binance_spot:AAAUSDT_SPOT",
                instant_utc=hour(1),
                quantity=Fraction(1),
            ),
        ),
    )
    run = slow.run_program(world=world, program=spot_program, parameters=parameters())
    assert run.events[0].kind == "spot_mark"
    assert run.events[0].instrument_id == "binance_spot:AAAUSDT_SPOT"
    assert run.events[0].marks["binance_spot:AAAUSDT_SPOT"] == Fraction(100)
    assert run.events[0].equity == Fraction(1000)
    without_bars = flat_world(hours=4, with_spot=True, spot_bars=False)
    with pytest.raises(MissingObservationError, match="no completed trade bar"):
        slow.run_program(world=without_bars, program=spot_program, parameters=parameters())
    with pytest.raises(ProgramError, match="no completed trade bar"):
        fast_engine.run_program_fast(
            world=without_bars, program=spot_program, parameters=parameters()
        )


def test_reference_declared_quantity_includes_a_rebalance() -> None:
    """A settlement at the same instant as a rebalance measures both declared quantities."""
    world = flat_world(hours=744, funding_hours=(721,))
    ordered = program(
        start_time_utc=hour(720),
        end_time_utc=hour(722),
        rebalances=(
            Rebalance(
                decision_time_utc=hour(720),
                fill_time_utc=hour(721),
                target_weights={"binance_usdm:AAAUSDT": Fraction(1, 2)},
            ),
        ),
        funding_instants=(hour(721),),
        within_timestamp_ordering=WithinTimestampOrdering.SETTLE_THEN_TRADE,
    )
    run = slow.run_program(world=world, program=ordered, parameters=parameters())
    funding = next(event for event in run.events if event.kind == "funding")
    measured = funding.extra["measured"]
    # the rebalance declares 50 units; the settlement ran first and saw the flat book
    assert measured["q_before_own_orders"] == Fraction(0)
    assert measured["q_after_all"] == Fraction(50)
    fill = next(event for event in run.events if event.kind == "fill")
    assert fill.extra["qty"] == Fraction(50)
    # the same program through the fast engine exercises its vectorised measurement path
    fast = fast_engine.run_program_fast(world=world, program=ordered, parameters=parameters())
    fast_funding = next(event for event in fast.events if event.kind == "funding")
    assert fast_funding.extra["measured"]["q_before_all"] == 0.0
    assert fast_funding.extra["measured"]["q_after_all"] == 50.0


def test_reference_direct_guards() -> None:
    """The reference's guards: a fill without a price, a sizing without a rebalance, a zero fill."""
    world = flat_world(hours=744, funding_hours=())
    ledger = slow.ReferenceLedger(
        slow.SimulationAccount.build(world=world, program=program(), parameters=parameters())
    )
    with pytest.raises(MissingObservationError, match="never priced at a stale mark"):
        ledger.apply_fill(
            instrument_id="binance_usdm:AAAUSDT",
            instant=hour(9_999),
            quantity=Fraction(1),
            cost_multiplier=1,
            rounding_applied=False,
        )
    sizing = slow.size_order(
        world=world,
        parameters=parameters(),
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(1, 2),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(100),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    ).as_order_sizing()
    with pytest.raises(ProgramError, match="without a declared rebalance"):
        ledger._fill_instant_for(sizing)
    with pytest.raises(ProgramError, match="zero quantity"):
        fill_arithmetic(
            position=None,
            fill_quantity=Fraction(0),
            fill_price=Fraction(100),
            fee=Fraction(0),
            convention=LedgerConvention.PERPETUAL,
        )
    with pytest.raises(ProgramError, match="lot step"):
        slow._floor_to_lot(Fraction(1), Fraction(0))


def test_reference_flip_and_spot_fill_arithmetic() -> None:
    """A fill larger than the opposite position flips the book and realizes the old one."""
    new_position, realized, wallet = fill_arithmetic(
        position=Position(quantity=Fraction(1), entry_price=Fraction(90)),
        fill_quantity=Fraction(-3),
        fill_price=Fraction(100),
        fee=Fraction(1),
        convention=LedgerConvention.PERPETUAL,
    )
    assert realized == Fraction(10)
    assert new_position == Position(quantity=Fraction(-2), entry_price=Fraction(100))
    assert wallet == Fraction(9)
    spot_position, spot_realized, spot_wallet = fill_arithmetic(
        position=None,
        fill_quantity=Fraction(2),
        fill_price=Fraction(100),
        fee=Fraction(1),
        convention=LedgerConvention.SPOT,
    )
    assert spot_position == Position(quantity=Fraction(2), entry_price=Fraction(100))
    assert spot_realized == 0
    assert spot_wallet == Fraction(-201)


def test_fill_cases_add_reduce_flip_through_both_engines() -> None:
    """The three cost-basis cases of [G p.17] (the pb4 class-(iii) venue convention), both engines.

    ADD (the fill's sign equals the held sign) re-averages the entry; REDUCE (opposite sign,
    ``|dq| < |q|``) keeps the entry and realizes the closed lots; a FLIP closes the whole old book
    at that rule and opens the excess at the trade price; a close to flat and a re-open from flat
    pin the boundary and the flat state's entry handling (never a stale price).
    """
    aaa = "binance_usdm:AAAUSDT"
    world = stepped_world(("100", "100", "200", "210", "110", "90", "80"))
    program_ = Program(
        program_id="add_reduce_flip",
        start_time_utc=hour(0),
        end_time_utc=hour(6),
        starting_wallet=Fraction(1000),
        fills=(
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(1), quantity=Fraction(2)),
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(2), quantity=Fraction(2)),
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(3), quantity=Fraction(-1)),
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(4), quantity=Fraction(-5)),
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(5), quantity=Fraction(2)),
            FixedQuantityFill(instrument_id=aaa, instant_utc=hour(6), quantity=Fraction(1)),
        ),
        final_mark_time_utc=hour(6),
    )
    reference = slow.run_program(world=world, program=program_, parameters=parameters())
    rows = reference.events
    assert [row.kind for row in rows] == [
        "mark",
        "fill",
        "fill",
        "fill",
        "fill",
        "fill",
        "fill",
        "mark",
    ]
    opening, add, reduce, flip, close, reopen = rows[1], rows[2], rows[3], rows[4], rows[5], rows[6]
    # OPEN +2 @ 100: entry 100; fee 2 x 100 x 1/1000 = 0.20
    assert opening.entries[aaa] == Fraction(100)
    assert opening.wallet == Fraction(4999, 5)
    # ADD +2 @ 200: entry (2x100 + 2x200)/4 = 150; nothing realizes
    assert add.entries[aaa] == Fraction(150)
    assert add.extra["realized_delta"] == 0
    assert add.equity == Fraction(5997, 5)  # wallet 999.40 + 4 x (200 - 150)
    # REDUCE -1 @ 210: the entry stays 150; the closed lot realizes (210 - 150) x 1 = 60
    assert reduce.entries[aaa] == Fraction(150)
    assert reduce.extra["realized_delta"] == Fraction(60)
    assert reduce.equity == Fraction(123919, 100)  # wallet 1059.19 + 3 x (210 - 150)
    # FLIP -5 @ 110: the old 3 close for (110 - 150) x 3 = -120; the excess opens at 110
    assert flip.entries[aaa] == Fraction(110)
    assert flip.extra["realized_delta"] == Fraction(-120)
    assert flip.positions[aaa] == Fraction(-2)
    assert flip.equity == Fraction(23466, 25)  # wallet 938.64, the new book is at the mark
    # CLOSE +2 @ 90: the short 2 realize (90 - 110) x (-1) x 2 = 40; the position is dropped
    assert close.positions == {}
    assert close.extra["realized_delta"] == Fraction(40)
    assert close.wallet == Fraction(48923, 50)  # 938.64 + 40 - 0.18
    # RE-OPEN +1 @ 80 from flat: a new book at the trade price, not the stale 110
    assert reopen.entries[aaa] == Fraction(80)
    assert reopen.extra["realized_delta"] == 0
    assert reopen.wallet == Fraction(48919, 50)
    assert reference.realized_pnl_cum == Fraction(-20)
    assert reference.fees_cum == Fraction(81, 50)
    assert reference.final_equity == Fraction(48919, 50)
    assert reference.final_positions == {aaa: Fraction(1)}
    assert reference.final_entries[aaa] == Fraction(80)
    assert all(row.residual == 0 for row in rows)
    # the fast engine's float64 twin lands on the same numbers (float64 noise only)
    fast = fast_engine.run_program_fast(world=world, program=program_, parameters=parameters())
    assert fast.max_abs_residual < 1e-9
    for expected, produced in zip(rows, fast.events, strict=True):
        assert produced.kind == expected.kind
        for field in ("wallet", "equity", "realized_pnl_cum", "fees_cum"):
            assert abs(getattr(produced, field) - float(getattr(expected, field))) < 1e-9
        for name, quantity in expected.positions.items():
            assert abs(produced.positions[name] - float(quantity)) < 1e-9
        for name, entry in expected.entries.items():
            assert abs(produced.entries[name] - float(entry)) < 1e-9
    # the production slow-vs-fast parity path passes on the reduction case
    tolerance = ParityTolerance.from_parameters(parameters())
    _reference, report, problems = ledger_cli.run_and_check(
        world=world, program=program_, parameters=parameters(), tolerance=tolerance
    )
    assert not problems
    assert report.passed
    assert report.largest_single_event_residual <= report.applied_total_tolerance


def test_reference_identity_tolerance_guard() -> None:
    """A non-positive identity tolerance is refused before any event."""
    zero_tolerance = dataclasses.replace(parameters(), small_fixture_cash_abs_usd=Fraction(0))
    with pytest.raises(Exception, match="identity tolerance"):
        slow.ReferenceLedger(
            slow.SimulationAccount.build(
                world=flat_world(hours=2), program=program(), parameters=zero_tolerance
            )
        )
    with pytest.raises(ProgramError, match="identity tolerance"):
        fast_engine.run_program_fast(
            world=flat_world(hours=2),
            program=program(),
            parameters=parameters(),
            tolerance_abs=0.0,
        )


def test_reference_declared_block_and_funding_gap() -> None:
    """A declared block is dated; a settlement that is due but absent is ``late_publication``."""
    world = flat_world(hours=30, funding_hours=(2, 18))
    blocked = program(
        fills=(
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(1),
                quantity=Fraction(1),
                blocked_reason=MissingReason.OUTAGE,
                note="a declared outage",
            ),
        ),
        end_time_utc=hour(2),
    )
    run = slow.run_program(world=world, program=blocked, parameters=parameters())
    event = next(event for event in run.events if event.kind == "order_blocked")
    assert event.extra["reason"] == MissingReason.OUTAGE.value
    assert run.rejections[0].kind is OrderKind.NO_EXECUTABLE_PRICE
    held = program(
        fills=(
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(1),
                quantity=Fraction(1),
            ),
        ),
        funding_instants=(hour(10),),
        end_time_utc=hour(19),
    )
    with pytest.raises(MissingObservationError) as error:
        slow.run_program(world=world, program=held, parameters=parameters())
    assert error.value.reason is MissingReason.LATE_PUBLICATION
    with pytest.raises(ProgramError, match="late_publication"):
        fast_engine.run_program_fast(world=world, program=held, parameters=parameters())


# ------------------------------------------------------------------------------ fast-engine edges
def test_fast_engine_edge_guards() -> None:
    """The fast engine's own guards: a mismatched fill vector and an unmeasured event."""
    ledger = fast_engine.FastLedger(
        world=flat_world(hours=2), program=program(), parameters=parameters()
    )
    with pytest.raises(ProgramError, match="fill vector"):
        ledger.apply_fill_vectorised(
            trading=("binance_usdm:AAAUSDT",),
            quantities=fast_engine.np.array([1.0, 2.0]),
            instant=hour(1),
            cost_multiplier=1,
            rounding_applied=False,
        )
    ledger.mark(instant=hour(0))
    result = ledger.run()
    assert dict(fast_engine.final_positions_of(result)) == {}
    assert result.events != ()


def test_fast_engine_alternative_settlement_mark() -> None:
    """The D86 branch, and the guard when no bar is completed before the settlement."""
    world = flat_world(hours=4, funding_hours=(2,))
    d86 = program(
        settlement_mark_convention=SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
        funding_instants=(hour(2),),
        fills=(
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(1),
                quantity=Fraction(1),
            ),
        ),
    )
    run = fast_engine.run_program_fast(world=world, program=d86, parameters=parameters())
    funding = next(event for event in run.events if event.kind == "funding")
    assert funding.extra["settlement_mark"] == 100.0
    late_marks = MarketWorld(
        instruments=world.terms,
        bars={i: world.bars_of(i) for i in world.terms},
        marks={"binance_usdm:AAAUSDT": world.mark_bars_of("binance_usdm:AAAUSDT")[2:]},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    early = dataclasses.replace(
        d86,
        start_time_utc=hour(2),
        end_time_utc=hour(3),
        fills=(),
        initial_positions={"binance_usdm:AAAUSDT": Fraction(1)},
        initial_entries={"binance_usdm:AAAUSDT": Fraction(100)},
    )
    with pytest.raises(ProgramError, match="no completed mark bar"):
        fast_engine.run_program_fast(world=late_marks, program=early, parameters=parameters())


def test_fast_engine_rebalance_refusals_and_spot_cap() -> None:
    """A blocked rebalance instrument is a reason-coded refusal; a spot leg has no volume cap."""
    world = flat_world(hours=744, funding_hours=())
    bars = list(world.bars_of("binance_usdm:AAAUSDT"))
    bars[721] = Bar(**{**bars[721].__dict__, "volume": Fraction(0), "quote_volume": Fraction(0)})
    blocked_world = MarketWorld(
        instruments=world.terms,
        bars={"binance_usdm:AAAUSDT": bars},
        marks={"binance_usdm:AAAUSDT": world.mark_bars_of("binance_usdm:AAAUSDT")},
        funding={},
    )
    rebalance = program(
        start_time_utc=hour(720),
        end_time_utc=hour(722),
        rebalances=(
            Rebalance(
                decision_time_utc=hour(720),
                fill_time_utc=hour(721),
                target_weights={"binance_usdm:AAAUSDT": Fraction(1, 2)},
            ),
        ),
    )
    run = fast_engine.run_program_fast(
        world=blocked_world, program=rebalance, parameters=parameters()
    )
    assert [event.kind for event in run.events] == ["mark", "order_blocked"]
    assert run.rejections[0].kind is OrderKind.CAPACITY_ZERO
    spot_world = flat_world(hours=744, with_spot=True, funding_hours=())
    spot_rebalance = Program(
        program_id="spot_rebalance",
        start_time_utc=hour(720),
        end_time_utc=hour(722),
        starting_wallet=Fraction(1000),
        convention=LedgerConvention.SPOT,
        rebalances=(
            Rebalance(
                decision_time_utc=hour(720),
                fill_time_utc=hour(721),
                target_weights={"binance_spot:AAAUSDT_SPOT": Fraction(1, 2)},
            ),
        ),
    )
    spot_run = fast_engine.run_program_fast(
        world=spot_world, program=spot_rebalance, parameters=parameters()
    )
    reference_run = slow.run_program(
        world=spot_world, program=spot_rebalance, parameters=parameters()
    )
    assert [event.kind for event in spot_run.events] == [
        event.kind for event in reference_run.events
    ]
    assert spot_run.final_positions == {"binance_spot:AAAUSDT_SPOT": 5.0}
    assert reference_run.final_positions == {"binance_spot:AAAUSDT_SPOT": Fraction(5)}


def test_fast_engine_mark_ordering_branch() -> None:
    """With TRADE_THEN_SETTLE the declared mark precedes the settlement in both engines."""
    world = flat_world(hours=4, funding_hours=(2,))
    ordered = program(
        funding_instants=(hour(2),),
        mark_times=(hour(2),),
        fills=(
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(1),
                quantity=Fraction(1),
            ),
        ),
        within_timestamp_ordering=WithinTimestampOrdering.TRADE_THEN_SETTLE,
    )
    fast = fast_engine.run_program_fast(world=world, program=ordered, parameters=parameters())
    reference = slow.run_program(world=world, program=ordered, parameters=parameters())
    assert [event.kind for event in fast.events] == [event.kind for event in reference.events]
    assert [event.kind for event in fast.events] == ["mark", "fill", "mark", "funding"]


# ------------------------------------------------------------------------------------- CLI edges
def test_cli_rejects_an_unknown_program() -> None:
    """An unknown program id is a reported problem (exit 1), never a traceback."""
    out, err = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "stdout", out)
        patch.setattr(sys, "stderr", err)
        status = ledger_cli.main(
            [
                "--fixture",
                "pb3",
                "--fixture-dir",
                str(PB3_FIXTURE_DIR),
                "--spec",
                str(SPEC_PATH),
                "--program",
                "does_not_exist",
            ]
        )
    assert status == 1
    assert "PROBLEM" in err.getvalue()


def test_cli_detects_nondeterminism(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second reference run with a different sequence is reported as a defect."""
    fixture_world = load_fixture_world(PB3_FIXTURE_DIR)
    params = parameters()
    calls = {"count": 0}
    original = slow.run_program

    def flaky(**kwargs: object) -> slow.LedgerRun:
        result = original(**kwargs)  # type: ignore[arg-type]
        calls["count"] += 1
        if calls["count"] == 2:
            return dataclasses.replace(result, events=result.events[:-1])
        return result

    monkeypatch.setattr(ledger_cli.slow, "run_program", flaky)
    _reference, _report, problems = ledger_cli.run_and_check(
        world=fixture_world.world,
        program=fixture_world.program("s1_long"),
        parameters=params,
        tolerance=ParityTolerance.from_parameters(params),
    )
    monkeypatch.undo()
    assert any("different sequences" in problem for problem in problems)


def test_cli_module_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    """``python -m aiquant.crypto.ledger_cli`` runs the module's ``__main__`` block."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "aiquant.crypto.ledger_cli",
            "--fixture",
            "pb3",
            "--fixture-dir",
            str(PB3_FIXTURE_DIR),
            "--spec",
            str(SPEC_PATH),
            "--program",
            "s1_long",
        ],
    )
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("aiquant.crypto.ledger_cli", run_name="__main__")
    assert exit_info.value.code == 0
    assert out.getvalue().startswith("s1_long  ")


# -------------------------------------------------------------------------- loader edge paths
def _mutate_fixture(tmp_path: Path, tag: str, name: str, mutate: object) -> Path:
    """Copy the pb3 fixture into a unique directory and rewrite one file."""
    target = tmp_path / tag
    shutil.copytree(PB3_FIXTURE_DIR, target)
    path = target / name
    path.write_text(mutate(path.read_text(encoding="utf-8")), encoding="utf-8")  # type: ignore[operator]
    return target


def _mutate_yaml(tmp_path: Path, tag: str, name: str, mutate: object) -> Path:
    """The same, for a YAML document whose tree is edited and re-dumped."""
    import yaml as _yaml

    target = tmp_path / tag
    shutil.copytree(PB3_FIXTURE_DIR, target)
    path = target / name
    tree = _yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(tree)  # type: ignore[operator]
    path.write_text(_yaml.safe_dump(tree), encoding="utf-8")
    return target


def test_loader_malformed_inputs(tmp_path: Path) -> None:
    """The loader's malformed-input branches are all reason-coded ``InputError``s."""
    not_a_mapping = _mutate_fixture(
        tmp_path, "mapping", "00_inputs.yaml", lambda text: "- a list\n"
    )
    with pytest.raises(InputError, match="must be mappings"):
        load_fixture_world(not_a_mapping)
    no_programs = _mutate_yaml(
        tmp_path, "programs", "00_inputs.yaml", lambda tree: tree.update(scenario_programs=[])
    )
    with pytest.raises((InputError, ProgramError)):
        load_fixture_world(no_programs)
    bad_decimal = _mutate_fixture(
        tmp_path, "decimal", "funding.csv", lambda text: text.replace("0.0001", "x", 1)
    )
    with pytest.raises(InputError, match="not a decimal number"):
        load_fixture_world(bad_decimal)

    def break_timestamp(text: str) -> str:
        lines = text.splitlines()
        fields = lines[1].split(",")
        fields[1] = "not-a-timestamp"
        lines[1] = ",".join(fields)
        return "\n".join(lines) + "\n"

    bad_ms = _mutate_fixture(tmp_path, "ms", "funding.csv", break_timestamp)
    with pytest.raises(InputError, match="epoch milliseconds"):
        load_fixture_world(bad_ms)
    unknown_symbol = _mutate_fixture(
        tmp_path, "symbol", "bars.csv", lambda text: text.replace("AAAUSDT", "ZZZUSDT", 1)
    )
    with pytest.raises(InputError, match="without instrument terms"):
        load_fixture_world(unknown_symbol)
    missing_file = _mutate_fixture(tmp_path, "missing", "instruments.yaml", lambda text: text)
    (missing_file / "bars.csv").unlink()
    with pytest.raises(FileNotFoundError):
        load_fixture_world(missing_file)
    assert manifest_problems(missing_file)


def test_loader_program_branches(tmp_path: Path) -> None:
    """A program without a start instant or without an instrument is refused by the loader."""

    def drop_start(tree: dict) -> None:
        del tree["scenario_programs"]["s1_long"]["decision_time"]

    no_start = _mutate_yaml(tmp_path, "start", "00_inputs.yaml", drop_start)
    with pytest.raises((InputError, ProgramError)):
        load_fixture_world(no_start)

    def drop_instrument(tree: dict) -> None:
        del tree["scenario_programs"]["s1_long"]["instrument"]

    no_instrument = _mutate_yaml(tmp_path, "instrument", "00_inputs.yaml", drop_instrument)
    with pytest.raises((InputError, ProgramError)):
        load_fixture_world(no_instrument)

    def bad_opening(tree: dict) -> None:
        program = tree["scenario_programs"]["o1_same_hour_funding_and_fill"]
        del program["instrument"]

    no_opening_instrument = _mutate_yaml(tmp_path, "opening", "00_inputs.yaml", bad_opening)
    with pytest.raises((InputError, ProgramError)):
        load_fixture_world(no_opening_instrument)


def test_parity_edges() -> None:
    """A missing lot-step term bounds nothing; an empty comparison has no largest index."""
    sample = ParitySample(
        index=0,
        time_utc=hour(0),
        kind="mark",
        instrument_id="binance_usdm:AAAUSDT",
        fields={"equity": Fraction(1)},
        rounding_applied=False,
        lot_step_notional_2x=Fraction(0),
    )
    report = evaluate_parity(
        [sample],
        [dataclasses.replace(sample)],
        tolerance=ParityTolerance(
            small_fixture_cash_abs_usd=Fraction(1, 100), total_cap_bp=Fraction(1)
        ),
        small_fixture=True,
    )
    assert report.largest_single_event_index is None
    assert report.materiality_cap == Fraction(1, 10_000)


def test_risk_edges() -> None:
    """The risk layer's remaining guards: covariance membership, stresses, the lot floor."""
    with pytest.raises(InputError, match="not in the covariance matrix"):
        risk_policy.portfolio_daily_variance({"CCC": Fraction(1)}, ("AAA",), ((Fraction(1),),))
    scalar = risk_policy.vol_target_scalar(
        daily_variance=Fraction(1, 1000), target_annualized=Fraction(1, 10)
    )
    assert len(scalar.decimal) > 5
    with pytest.raises(InputError, match="unsupported stress scenario"):
        risk_policy.apply_stress(
            scenario_input=risk_policy.StressScenarioInput(
                scenario="not_a_scenario",  # type: ignore[arg-type]
                parameters={"anything": Fraction(1)},
            ),
            positions={},
            marks={},
            wallet=Fraction(1),
        )
    with pytest.raises(InputError, match="overnight move needs the instrument's mark"):
        risk_policy.apply_stress(
            scenario_input=risk_policy.StressScenarioInput(
                scenario=risk_policy.StressScenario.OVERNIGHT_MOVE_30_PCT,
                parameters={"move_fraction": Fraction(1, 10)},
            ),
            positions={"AAA": Fraction(1)},
            marks={},
            wallet=Fraction(1),
        )
    with pytest.raises(InputError, match="dislocation needs the instrument's mark"):
        risk_policy.apply_stress(
            scenario_input=risk_policy.StressScenarioInput(
                scenario=risk_policy.StressScenario.MARK_TRADE_DISLOCATION,
                parameters={"trade_price": Fraction(1), "mark_price": Fraction(1)},
            ),
            positions={"AAA": Fraction(1)},
            marks={},
            wallet=Fraction(1),
        )
    flat_move = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.OVERNIGHT_MOVE_30_PCT,
            parameters={"move_fraction": Fraction(1, 10)},
        ),
        positions={"AAA": Fraction(0)},
        marks={"AAA": Fraction(100)},
        wallet=Fraction(1),
    )
    assert flat_move.pnl == 0
    flat_spike = risk_policy.apply_stress(
        scenario_input=risk_policy.StressScenarioInput(
            scenario=risk_policy.StressScenario.NEGATIVE_FUNDING_SPIKE,
            parameters={"funding_rate": Fraction(-1, 100), "mark_price": Fraction(100)},
        ),
        positions={"AAA": Fraction(0)},
        marks={"AAA": Fraction(100)},
        wallet=Fraction(1),
    )
    assert flat_spike.pnl == 0
    with pytest.raises(InputError, match="lot step"):
        risk_policy.carry_capital(
            starting_equity=Fraction(100),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(0),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )
    assert risk_policy.MarginModel().label == risk_policy.LIQUIDATION_REALISM_LABEL


def test_funding_edge_guards() -> None:
    """The D86 alternative without a completed bar and an unknown convention are refused."""
    world = flat_world(hours=4, funding_hours=(2,))
    with pytest.raises(MissingObservationError, match="no mark bar is completed"):
        funding_math.settlement_mark(
            world,
            "binance_usdm:AAAUSDT",
            hour(0),
            SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
        )
    with pytest.raises(MissingObservationError, match="unsupported settlement-mark convention"):
        funding_math.settlement_mark(
            world,
            "binance_usdm:AAAUSDT",
            hour(2),
            "invented",  # type: ignore[arg-type]
        )
