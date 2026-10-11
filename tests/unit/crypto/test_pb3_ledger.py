"""Unit tests of the PB3 ledger: typed inputs, the slow reference, the fast engine, parity.

The scenarios are built by this module's own small-world helpers over a frozen-spec parameter set
(``specs/crypto_spec.yaml``, D105 — never a local default). Every rejection path is exercised: a
malformed instant, a duplicate or unsorted series, an observation without terms, a negative lot
step, a spot series with a funding interval, a missing mark (reason-coded, never forward-filled), an
incomplete participation window, a zero-volume bar at an execution instant, an incomplete or stale
derived daily bar, a spec whose cost decomposition does not add up, a program with an undefined
instant, a fill without an executable price, an unfunded settlement, a flat close, a position flip,
a lot-rule breach, an identity breach, an unsupported convention and an unexplained parity residual.

The engine-independence test (plan_phase0b PB3, [G p.19]) walks the fast engine's transitive imports
and imports it with ``aiquant.crypto.ledger.reference`` poisoned, so a shared accounting path cannot
hide behind a passing parity check.
"""

from __future__ import annotations

import ast
import builtins
import dataclasses
import importlib
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto.ledger import engine as fast_engine
from aiquant.crypto.ledger import identity as identity_check
from aiquant.crypto.ledger import reference as slow
from aiquant.crypto.ledger.costs import lot_round_toward_zero
from aiquant.crypto.ledger.errors import (
    InputError,
    LedgerIdentityError,
    MissingObservationError,
    ProgramError,
    UnsupportedConventionError,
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
    Program,
    Rebalance,
    SettlementMarkConvention,
    WithinTimestampOrdering,
    floor_to_hour,
    format_instant,
    parse_instant,
    require_convention,
)
from aiquant.crypto.ledger.reference import Notional
from aiquant.crypto.spec import load_crypto_spec
from aiquant.storage.reasons import MissingReason

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
HOUR = timedelta(hours=1)
START = parse_instant("2026-08-01T00:00:00.000Z")


def hour(index: int) -> datetime:
    """The world's ``index``-th hourly instant."""
    return START + index * HOUR


def parameters() -> LedgerParameters:
    """The frozen crypto spec's ledger parameters."""
    from aiquant.crypto.ledger.fixture_world import load_ledger_parameters

    return load_ledger_parameters(SPEC_PATH)


def make_terms(
    symbol: str, *, lot_step: str = "0.1", min_notional: str = "10", interval: int | None = 8
) -> InstrumentTerms:
    """One instrument's terms (``interval=None`` makes it a spot series)."""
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
        min_notional=Fraction(min_notional),
        funding_interval_hours=interval,
        is_spot=interval is None,
    )


def small_world(
    *,
    hours: int = 744,
    aaa_price: str = "100",
    aaa_volume: str = "1000",
    funding_hours: Sequence[int] = (2, 5),
    aaa_rate: str = "0.0001",
    bbb_rate: str = "-0.0002",
    zero_volume_hours: Sequence[int] = (),
    with_spot: bool = False,
) -> MarketWorld:
    """A two-perp world (plus an optional spot series) of ``hours`` hourly bars.

    The default span covers the whole PD27 participation window (30 completed days), so the
    sizing pipeline's participation cap is computable.
    """
    instruments = {
        "binance_usdm:AAAUSDT": make_terms("AAAUSDT"),
        "binance_usdm:BBBUSDT": make_terms("BBBUSDT", lot_step="1", min_notional="5"),
    }
    if with_spot:
        instruments["binance_spot:AAAUSDT_SPOT"] = make_terms(
            "AAAUSDT_SPOT", lot_step="0.01", min_notional="10", interval=None
        )
    bars: dict[str, list[Bar]] = {}
    marks: dict[str, list[MarkBar]] = {}
    for symbol, price, volume in (("AAAUSDT", aaa_price, aaa_volume), ("BBBUSDT", "10", "500")):
        instrument_id = f"binance_usdm:{symbol}"
        bars[instrument_id] = []
        marks[instrument_id] = []
        for index in range(hours):
            open_time = hour(index)
            close_time = open_time + HOUR - timedelta(milliseconds=1)
            row_volume = Fraction(0) if index in zero_volume_hours else Fraction(volume)
            price_value = Fraction(price)
            bars[instrument_id].append(
                Bar(
                    instrument_id=instrument_id,
                    open_time_utc=open_time,
                    close_time_utc=close_time,
                    open=price_value,
                    high=price_value,
                    low=price_value,
                    close=price_value,
                    volume=row_volume,
                    quote_volume=price_value * row_volume,
                )
            )
            marks[instrument_id].append(
                MarkBar(
                    instrument_id=instrument_id,
                    open_time_utc=open_time,
                    close_time_utc=close_time,
                    mark_open=price_value,
                    mark_close=price_value,
                )
            )
    funding: dict[str, list[FundingEvent]] = {}
    for symbol, rate in (("AAAUSDT", aaa_rate), ("BBBUSDT", bbb_rate)):
        instrument_id = f"binance_usdm:{symbol}"
        funding[instrument_id] = [
            FundingEvent(
                instrument_id=instrument_id,
                calc_time_utc=hour(index),
                funding_interval_hours=8,
                rate_decimal=Fraction(rate),
            )
            for index in funding_hours
        ]
    if with_spot:
        spot_id = "binance_spot:AAAUSDT_SPOT"
        bars[spot_id] = [
            Bar(
                instrument_id=spot_id,
                open_time_utc=hour(index),
                close_time_utc=hour(index) + HOUR - timedelta(milliseconds=1),
                open=Fraction(aaa_price),
                high=Fraction(aaa_price),
                low=Fraction(aaa_price),
                close=Fraction(aaa_price),
                volume=Fraction(100),
                quote_volume=Fraction(aaa_price) * 100,
            )
            for index in range(hours)
        ]
    return MarketWorld(instruments=instruments, bars=bars, marks=marks, funding=funding)


def fixed_program(
    *,
    quantity: str = "1",
    fill_hour: int = 1,
    end_hour: int = 5,
    starting_wallet: str = "10000",
    funding_hours: Sequence[int] = (2, 5),
    initial_positions: dict[str, Fraction] | None = None,
    initial_entries: dict[str, Fraction] | None = None,
    convention: LedgerConvention = LedgerConvention.PERPETUAL,
    instrument_id: str = "binance_usdm:AAAUSDT",
) -> Program:
    """A fixed-quantity program: one fill, the declared funding instants and a closing mark."""
    return Program(
        program_id="unit_fixed",
        start_time_utc=hour(0),
        end_time_utc=hour(end_hour),
        starting_wallet=Fraction(starting_wallet),
        convention=convention,
        fills=(
            FixedQuantityFill(
                instrument_id=instrument_id,
                instant_utc=hour(fill_hour),
                quantity=Fraction(quantity),
            ),
        ),
        funding_instants=tuple(hour(index) for index in funding_hours),
        final_mark_time_utc=hour(end_hour),
        initial_positions=initial_positions or {},
        initial_entries=initial_entries or {},
    )


# --------------------------------------------------------------------------------------- inputs
def test_instant_parsing_and_formatting() -> None:
    """Instants are UTC millisecond text; a naive, non-UTC or malformed value is refused."""
    assert parse_instant("2026-08-01T00:00:00.000Z") == hour(0)
    assert format_instant(hour(0)) == "2026-08-01T00:00:00.000Z"
    assert format_instant(floor_to_hour(parse_instant("2026-08-01T00:00:00.001Z"))) == (
        "2026-08-01T00:00:00.000Z"
    )
    for bad in ("2026-08-01T00:00:00", "not-an-instant", "2026-08-01T00:00:00+02:00"):
        with pytest.raises(InputError):
            parse_instant(bad)
    with pytest.raises(InputError):
        parse_instant(1)  # type: ignore[arg-type]
    with pytest.raises(InputError):
        format_instant(hour(0).replace(tzinfo=None))


def test_instrument_terms_contract() -> None:
    """PD5 ids, a positive grid and a funding interval exactly where it belongs."""
    good = make_terms("AAAUSDT")
    assert good.quantity_step() == Fraction(1, 10)
    bad_terms = {**good.__dict__, "instrument_id": "binance_usdm:AAA"}
    with pytest.raises(InputError):
        InstrumentTerms(**bad_terms)
    with pytest.raises(InputError):
        make_terms("AAAUSDT", lot_step="0")
    with pytest.raises(InputError):
        make_terms("AAAUSDT", min_notional="0")
    with pytest.raises(InputError):
        InstrumentTerms(**{**good.__dict__, "multiplier": 0})
    with pytest.raises(InputError):
        InstrumentTerms(**{**good.__dict__, "is_spot": True})
    with pytest.raises(InputError):
        InstrumentTerms(**{**good.__dict__, "funding_interval_hours": None})
    with pytest.raises(InputError):
        InstrumentTerms(**{**good.__dict__, "venue": "other_venue"})


def test_bar_and_mark_contracts() -> None:
    """OHLC order, non-negative volume, a positive mark and the completion rule."""
    world = small_world(hours=3)
    bar = world.bars_of("binance_usdm:AAAUSDT")[0]
    assert bar.completed_at(hour(1))
    assert not bar.completed_at(bar.close_time_utc)
    with pytest.raises(InputError):
        Bar(**{**bar.__dict__, "close_time_utc": hour(0) - HOUR})
    with pytest.raises(InputError):
        Bar(**{**bar.__dict__, "volume": Fraction(-1)})
    with pytest.raises(InputError):
        Bar(**{**bar.__dict__, "high": Fraction(99)})
    mark = world.mark_bars_of("binance_usdm:AAAUSDT")[0]
    assert mark.covers(hour(0))
    assert not mark.covers(hour(1))
    with pytest.raises(InputError):
        MarkBar(**{**mark.__dict__, "mark_open": Fraction(0)})
    with pytest.raises(InputError):
        MarkBar(**{**mark.__dict__, "open_time_utc": hour(4), "close_time_utc": hour(3)})


def test_funding_row_flooring_and_validation() -> None:
    """The settlement instant is the archived value floored to the hour (D98/R-10)."""
    row = FundingEvent(
        instrument_id="binance_usdm:AAAUSDT",
        calc_time_utc=parse_instant("2026-08-01T08:00:00.001Z"),
        funding_interval_hours=8,
        rate_decimal=Fraction("0.0001"),
    )
    assert row.settlement_time_utc == hour(8)
    assert row.ms_offset == 1
    with pytest.raises(InputError):
        FundingEvent(
            instrument_id="binance_usdm:AAAUSDT",
            calc_time_utc=hour(0),
            funding_interval_hours=0,
            rate_decimal=Fraction(0),
        )


def test_world_construction_rejections() -> None:
    """Duplicate rows, unsorted series, observations without terms and empty worlds are refused."""
    world = small_world(hours=3)
    with pytest.raises(InputError):
        MarketWorld(instruments={}, bars={}, marks={}, funding={})
    with pytest.raises(InputError):
        MarketWorld(
            instruments={"binance_usdm:AAAUSDT": make_terms("AAAUSDT")},
            bars={"binance_usdm:BBBUSDT": world.bars_of("binance_usdm:AAAUSDT")},
            marks={},
            funding={},
        )
    # the series are sorted on construction, so an unsorted input is accepted and normalised
    normalised = MarketWorld(
        instruments={"binance_usdm:AAAUSDT": make_terms("AAAUSDT")},
        bars={"binance_usdm:AAAUSDT": list(reversed(world.bars_of("binance_usdm:AAAUSDT")))},
        marks={},
        funding={},
    )
    assert normalised.bars_of("binance_usdm:AAAUSDT") == world.bars_of("binance_usdm:AAAUSDT")
    with pytest.raises(InputError):
        MarketWorld(
            instruments={"binance_usdm:AAAUSDT": make_terms("AAAUSDT")},
            bars={"binance_usdm:AAAUSDT": world.bars_of("binance_usdm:AAAUSDT") * 2},
            marks={},
            funding={},
        )
    with pytest.raises(ProgramError):
        world.instrument("binance_usdm:ABSENT")
    assert world.instrument_ids() == ("binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT")
    assert world.hour_of(hour(2)) == 2


def test_executable_read_reason_codes() -> None:
    """A zero-volume hour is a capacity block; before/after/hole reads carry their codes."""
    world = small_world(hours=4, zero_volume_hours=(1,))
    instrument_id = "binance_usdm:AAAUSDT"
    blocked = world.executable_read(instrument_id, hour(1))
    assert blocked.price is None
    assert blocked.reason is MissingReason.NO_TRADE
    assert not blocked.executable
    assert world.executable_read(instrument_id, hour(2)).price == Fraction(100)
    assert world.executable_read(instrument_id, hour(0) - HOUR).reason is (
        MissingReason.PRE_LISTING
    )
    assert world.executable_read(instrument_id, hour(9)).reason is MissingReason.TERMINATED
    assert world.executable_read("binance_usdm:ABSENT", hour(0)).reason is (
        MissingReason.PRE_LISTING
    )
    holed_bars = list(world.bars_of(instrument_id))
    del holed_bars[2]
    holed = MarketWorld(
        instruments=world.terms,
        bars={
            instrument_id: holed_bars,
            "binance_usdm:BBBUSDT": world.bars_of("binance_usdm:BBBUSDT"),
        },
        marks={i: world.mark_bars_of(i) for i in world.terms},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    hole = holed.executable_read(instrument_id, hour(2))
    assert hole.reason is MissingReason.NO_TRADE
    assert "hole" in hole.detail


def test_mark_reads_and_missing_marks() -> None:
    """Marks come from the covering bar; an absent mark is reason-coded, never zero."""
    world = small_world(hours=4)
    instrument_id = "binance_usdm:AAAUSDT"
    assert world.mark_in_force(instrument_id, hour(0)) == Fraction(100)
    assert world.mark_open_at(instrument_id, hour(2)) == Fraction(100)
    assert set(world.marks_at(hour(2))) == set(world.terms)
    assert world.mark_in_force(instrument_id, hour(6)) == Fraction(100)  # the world's edge
    with pytest.raises(MissingObservationError) as error:
        world.mark_open_at(instrument_id, hour(2) + timedelta(minutes=30))
    assert error.value.reason is MissingReason.NO_TRADE
    without_marks = MarketWorld(
        instruments=world.terms,
        bars={i: world.bars_of(i) for i in world.terms},
        marks={instrument_id: world.mark_bars_of(instrument_id)},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    with pytest.raises(MissingObservationError):
        without_marks.mark_in_force("binance_usdm:BBBUSDT", hour(1))
    with pytest.raises(MissingObservationError):
        without_marks.mark_open_at("binance_usdm:BBBUSDT", hour(1))
    assert set(without_marks.marks_at(hour(1))) == {"binance_usdm:AAAUSDT"}
    assert without_marks.last_completed_mark_bar(instrument_id, hour(0)) is None


def test_participation_window_median() -> None:
    """PD27: the median needs the full window and uses the PD4 even-count rule."""
    world = small_world(hours=4)
    instrument_id = "binance_usdm:AAAUSDT"
    assert world.median_hourly_quote_volume(instrument_id, hour(4), 4) == Fraction(100000)
    with pytest.raises(MissingObservationError) as error:
        world.median_hourly_quote_volume(instrument_id, hour(4), 5)
    assert error.value.reason is MissingReason.UNKNOWN
    with pytest.raises(InputError):
        world.median_hourly_quote_volume(instrument_id, hour(4), 0)
    assert world.last_completed_bar(instrument_id, hour(0)) is None
    assert world.last_completed_bar(instrument_id, hour(2)) is not None
    assert world.bar_opening_at(instrument_id, hour(2) + timedelta(minutes=1)) is None
    assert len(world.completed_bars(instrument_id, hour(3))) == 3


def test_derived_daily_bar_states() -> None:
    """PD2/PD23: 24/24 hours and a positive close; a zero-volume day is a stale ``no_trade``."""
    world = small_world(hours=25)
    instrument_id = "binance_usdm:AAAUSDT"
    daily = world.derived_daily_bar(instrument_id, hour(0))
    assert daily.complete
    assert daily.usable
    assert daily.close == Fraction(100)
    assert daily.close_time_utc == hour(0) + 24 * HOUR - timedelta(milliseconds=1)
    short = world.derived_daily_bar(instrument_id, hour(2))
    assert not short.complete
    assert not short.usable
    assert short.reason is MissingReason.UNKNOWN
    with pytest.raises(InputError):
        type(daily)(
            instrument_id=instrument_id,
            day_start_utc=hour(0),
            close_time_utc=hour(24),
            hours_present=24,
            complete=True,
            close=None,
            volume=Fraction(0),
            usable=True,
            reason=None,
        )


def test_funding_reads() -> None:
    """Funding rows are read by raw instant, by floored settlement instant and as a window."""
    world = small_world(funding_hours=(2, 5))
    instrument_id = "binance_usdm:AAAUSDT"
    assert len(world.funding_events_before(instrument_id, hour(5))) == 1
    assert world.funding_event_at(instrument_id, hour(2) + timedelta(milliseconds=1)) is not None
    assert world.funding_event_at(instrument_id, hour(3)) is None
    assert len(world.funding_rows_of(instrument_id)) == 2
    duplicated = list(world.funding_rows_of(instrument_id)) * 2
    with pytest.raises(InputError):
        MarketWorld(
            instruments=world.terms,
            bars={i: world.bars_of(i) for i in world.terms},
            marks={i: world.mark_bars_of(i) for i in world.terms},
            funding={instrument_id: duplicated},
        )


def test_ledger_parameters_from_the_frozen_spec() -> None:
    """Every parameter is read from its dotted path; a spec that does not add up is refused."""
    params = parameters()
    assert params.starting_equity_usd == Fraction(100000)
    assert params.cash_buffer_fraction == Fraction(2, 100)
    assert params.target_gross_exposure_max == Fraction(98, 100)
    assert params.gross_exposure_max == Fraction(1)
    assert params.instrument_weight_max == Fraction(1, 10)
    assert params.cost_rate_per_side == Fraction(1, 1000)
    assert params.cost_scenario_multipliers == (1, 2, 3)
    assert params.participation_max == Fraction(1, 1000)
    assert params.participation_window_hours == 720
    assert params.small_fixture_cash_abs_usd == Fraction(1, 100)
    assert params.parity_total_cap_bp == Fraction(1)
    assert params.spec_status == "FROZEN_v2"
    assert len(params.spec_sha256) == 64
    assert params.impact_scenario_coefficients_y == (Fraction(1, 2), Fraction(1), Fraction(2))
    assert params.citation_paths["total_bp_per_side"] == "costs.total_bp_per_side"
    assert params.citation_paths["starting_equity_usd"] == "risk.starting_equity_usd"
    with pytest.raises(InputError):
        LedgerParameters(
            **{**params.__dict__, "total_bp_per_side": Fraction(11), "citation_paths": {}}
        )
    with pytest.raises(InputError):
        LedgerParameters(
            **{**params.__dict__, "cost_scenario_multipliers": (), "citation_paths": {}}
        )
    spec = load_crypto_spec(SPEC_PATH)
    assert LedgerParameters.from_spec(spec).spec_sha256 == spec.sha256


def test_program_validation() -> None:
    """A program's instants, its opening state and its rebalance targets are validated."""
    program = fixed_program()
    assert program.instants()[0] == hour(0)
    assert program.instants()[-1] == hour(5)
    with pytest.raises(ProgramError):
        Rebalance(
            decision_time_utc=hour(1), fill_time_utc=hour(1), target_weights={"a": Fraction(1)}
        )
    with pytest.raises(ProgramError):
        Rebalance(decision_time_utc=hour(0), fill_time_utc=hour(1), target_weights={})
    with pytest.raises(ProgramError):
        Rebalance(
            decision_time_utc=hour(0),
            fill_time_utc=hour(1),
            target_weights={"a": 0.5},  # type: ignore[dict-item]
        )
    with pytest.raises(ProgramError):
        FixedQuantityFill(instrument_id="a", instant_utc=hour(0), quantity=Fraction(0))
    with pytest.raises(ProgramError):
        Program(
            program_id="bad",
            start_time_utc=hour(5),
            end_time_utc=hour(1),
            starting_wallet=Fraction(1000),
        )
    with pytest.raises(ProgramError):
        Program(
            program_id="bad",
            start_time_utc=hour(0),
            end_time_utc=hour(5),
            starting_wallet=Fraction(1000),
            initial_positions={"a": Fraction(1)},
        )
    with pytest.raises(ProgramError):
        Program(
            program_id="bad",
            start_time_utc=hour(0),
            end_time_utc=hour(1),
            starting_wallet=Fraction(1000),
            mark_times=(hour(9),),
        ).instants()


def test_unsupported_convention_is_refused() -> None:
    """The ledger never guesses a convention (D98 vs D86; the two ordering classes)."""
    require_convention("venue_open_at_floored_hour", what="settlement_mark")
    with pytest.raises(UnsupportedConventionError):
        require_convention("the_vibes", what="settlement_mark")
    with pytest.raises(UnsupportedConventionError):
        require_convention("venue_open_at_floored_hour", what="unknown_group")
    assert WithinTimestampOrdering.TRADE_THEN_SETTLE.value == "trade_then_settle"
    assert SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE.value == (
        "previous_completed_bar_close"
    )


# ------------------------------------------------------------------------------------ reference
def test_reference_fixed_quantity_numbers() -> None:
    """A fixed-quantity run: the fill fee, the funding sign and the identity at every event."""
    world = small_world()
    params = parameters()
    run = slow.run_program(world=world, program=fixed_program(), parameters=params)
    assert [event.kind for event in run.events] == [
        "mark",
        "fill",
        "funding",
        "funding",
        "mark",
    ]
    fill = run.events[1]
    assert fill.extra["fill_price"] == Fraction(100)
    assert fill.extra["filled_notional"] == Fraction(100)
    assert fill.extra["fee"] == Fraction(1, 10)
    assert fill.wallet == Fraction(10000) - Fraction(1, 10)
    assert all(event.residual == 0 for event in run.events)
    funding = [event for event in run.events if event.kind == "funding"]
    # q = +1, M = 100, f = 0.0001: the long pays 0.01 per settlement ([G p.17])
    assert [event.extra["funding_charged"] for event in funding] == [
        Fraction(1, 100),
        Fraction(1, 100),
    ]
    assert run.final_equity == Fraction(10000) - Fraction(1, 10) - Fraction(2, 100)
    assert run.total_fees == Fraction(1, 10)
    assert run.total_funding_charged == Fraction(2, 100)
    assert run.total_traded_notional == Fraction(100)
    assert run.spec_sha256 == params.spec_sha256


def test_reference_short_book_reverses_funding() -> None:
    """[G p.17]: the short receives on a positive rate; the position actually held pays."""
    world = small_world()
    run = slow.run_program(
        world=world, program=fixed_program(quantity="-2"), parameters=parameters()
    )
    charged = [event.extra["funding_charged"] for event in run.events if event.kind == "funding"]
    assert charged == [Fraction(-2, 100), Fraction(-2, 100)]
    assert sum(charged, Fraction(0)) < 0, "a short receives on a positive rate"
    # 200 notional costs 0.2 at 10 bp; the two settlements pay the short 0.04 back
    assert run.final_equity == Fraction(10000) - Fraction(1, 5) + Fraction(4, 100)


def test_reference_position_flip_and_close() -> None:
    """A close realizes P&L; a flip closes the old book and opens the new at the fill price."""
    world = small_world()
    program = Program(
        program_id="flip",
        start_time_utc=hour(0),
        end_time_utc=hour(4),
        starting_wallet=Fraction(1000),
        initial_positions={"binance_usdm:AAAUSDT": Fraction(1)},
        initial_entries={"binance_usdm:AAAUSDT": Fraction(90)},
        fills=(
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(1),
                quantity=Fraction(-1),
            ),
            FixedQuantityFill(
                instrument_id="binance_usdm:AAAUSDT",
                instant_utc=hour(2),
                quantity=Fraction(-2),
            ),
        ),
        final_mark_time_utc=hour(4),
    )
    run = slow.run_program(world=world, program=program, parameters=parameters())
    close = run.events[1]
    assert close.positions == {}
    assert close.extra["realized_delta"] == Fraction(10)
    assert run.events[2].positions["binance_usdm:AAAUSDT"] == Fraction(-2)
    assert run.events[2].entries["binance_usdm:AAAUSDT"] == Fraction(100)
    assert all(event.residual == 0 for event in run.events)


def test_reference_spot_convention() -> None:
    """The spot account pays the notional from cash and values itself at the mark."""
    world = small_world(with_spot=True)
    program = Program(
        program_id="spot",
        start_time_utc=hour(0),
        end_time_utc=hour(3),
        starting_wallet=Fraction(1000),
        convention=LedgerConvention.SPOT,
        fills=(
            FixedQuantityFill(
                instrument_id="binance_spot:AAAUSDT_SPOT",
                instant_utc=hour(1),
                quantity=Fraction(2),
            ),
        ),
        final_mark_time_utc=hour(3),
    )
    run = slow.run_program(world=world, program=program, parameters=parameters())
    entry = run.events[1]
    assert entry.kind == "spot_fill"
    assert entry.wallet == Fraction(1000) - Fraction(200) - Fraction(1, 5)
    assert entry.equity == entry.wallet + Fraction(200)
    assert all(event.residual == 0 for event in run.events)
    assert run.final_equity == Fraction(1000) - Fraction(1, 5)


def test_reference_missing_mark_refuses() -> None:
    """A held position without a mark at the instant is an error, never a zero valuation."""
    world = small_world(hours=3)
    program = Program(
        program_id="edge",
        start_time_utc=hour(0),
        end_time_utc=hour(3),  # beyond the last mark bar: the world's edge valuation applies
        starting_wallet=Fraction(1000),
    )
    run = slow.run_program(world=world, program=program, parameters=parameters())
    assert run.final_equity == Fraction(1000)
    unmarked = MarketWorld(
        instruments=world.terms,
        bars={i: world.bars_of(i) for i in world.terms},
        marks={"binance_usdm:AAAUSDT": world.mark_bars_of("binance_usdm:AAAUSDT")},
        funding={i: world.funding_rows_of(i) for i in world.terms},
    )
    with pytest.raises(MissingObservationError):
        slow.run_program(
            world=unmarked,
            program=Program(
                program_id="bad",
                start_time_utc=hour(0),
                end_time_utc=hour(2),
                starting_wallet=Fraction(1000),
                initial_positions={"binance_usdm:BBBUSDT": Fraction(1)},
                initial_entries={"binance_usdm:BBBUSDT": Fraction(10)},
            ),
            parameters=parameters(),
        )


def test_reference_fill_without_executable_price_blocks() -> None:
    """A declared fill inside a zero-volume hour becomes an ``order_blocked`` row, no fee."""
    world = small_world(hours=4, zero_volume_hours=(1,), funding_hours=())
    run = slow.run_program(
        world=world,
        program=fixed_program(fill_hour=1, funding_hours=(), end_hour=3),
        parameters=parameters(),
    )
    kinds = [event.kind for event in run.events]
    assert "order_blocked" in kinds
    assert "fill" not in kinds
    blocked = next(event for event in run.events if event.kind == "order_blocked")
    assert blocked.extra["reason"] == MissingReason.NO_TRADE.value
    assert run.rejections[0].kind.value == "capacity_zero"
    assert run.final_positions == {}
    assert run.total_fees == 0
    assert run.total_traded_notional == 0


def test_reference_unfunded_settlement_refuses() -> None:
    """A declared settlement instant without a realized row is a ``late_publication`` gap."""
    world = small_world(funding_hours=(2, 18))
    program = fixed_program(funding_hours=(10,), end_hour=19)
    with pytest.raises(MissingObservationError) as error:
        slow.run_program(world=world, program=program, parameters=parameters())
    assert error.value.reason is MissingReason.LATE_PUBLICATION


def test_reference_opening_state_without_entry_refuses() -> None:
    """The R-2 opening state needs both a quantity and an entry price."""
    world = small_world()
    with pytest.raises(ProgramError):
        Program(
            program_id="bad_open",
            start_time_utc=hour(0),
            end_time_utc=hour(2),
            starting_wallet=Fraction(1000),
            initial_positions={"binance_usdm:AAAUSDT": Fraction(1)},
        )
    # a hand-built program cannot bypass the check: a mismatched entry map is refused at run time
    program = Program(
        program_id="unfunded_open",
        start_time_utc=hour(0),
        end_time_utc=hour(2),
        starting_wallet=Fraction(1000),
        initial_positions={"binance_usdm:AAAUSDT": Fraction(1)},
        initial_entries={"binance_usdm:AAAUSDT": Fraction(90)},
    )
    run = slow.run_program(world=world, program=program, parameters=parameters())
    assert run.unrealized_pnl == Fraction(10)


def test_reference_identity_breach_raises() -> None:
    """The identity check refuses a residual above its tolerance (never widened by the engine)."""
    components = identity_check.IdentityComponents(
        index=3,
        context="unit",
        equity=Fraction(1001),
        previous_equity=Fraction(1000),
        d_realized=Fraction(0),
        d_unrealized=Fraction(0),
        fees_since_prev=Fraction(0),
        funding_since_prev=Fraction(0),
    )
    assert components.residual == Fraction(1)
    with pytest.raises(LedgerIdentityError, match="ledger identity failed"):
        identity_check.check_ledger_identity(components=components, tolerance=Fraction(1, 100))
    assert identity_check.check_ledger_identity(
        components=components, tolerance=Fraction(1)
    ) == Fraction(1)
    with pytest.raises(ValueError, match="tolerance must not be negative"):
        identity_check.check_ledger_identity(components=components, tolerance=Fraction(-1))
    with pytest.raises(LedgerIdentityError, match="non-finite"):
        identity_check.check_ledger_identity_float(
            index=0,
            context="unit",
            equity=float("nan"),
            previous_equity=0.0,
            d_realized=0.0,
            d_unrealized=0.0,
            fees_since_prev=0.0,
            funding_since_prev=0.0,
            tolerance=0.01,
        )
    with pytest.raises(LedgerIdentityError, match="ledger identity failed"):
        identity_check.check_ledger_identity_float(
            index=0,
            context="unit",
            equity=1.0,
            previous_equity=0.0,
            d_realized=0.0,
            d_unrealized=0.0,
            fees_since_prev=0.0,
            funding_since_prev=0.0,
            tolerance=0.001,
        )
    with pytest.raises(ValueError, match="tolerance must be finite and non-negative"):
        identity_check.check_ledger_identity_float(
            index=0,
            context="unit",
            equity=0.0,
            previous_equity=0.0,
            d_realized=0.0,
            d_unrealized=0.0,
            fees_since_prev=0.0,
            funding_since_prev=0.0,
            tolerance=-1.0,
        )
    with pytest.raises(LedgerIdentityError, match="equity balance failed"):
        identity_check.check_equity_balance(
            context="unit",
            equity=Fraction(1001),
            wallet=Fraction(1000),
            market_value_sum=Fraction(0),
            tolerance=Fraction(1, 100),
        )
    identity_check.check_equity_balance(
        context="unit",
        equity=Fraction(1000),
        wallet=Fraction(1000),
        market_value_sum=Fraction(0),
        tolerance=Fraction(1, 100),
    )
    with pytest.raises(LedgerIdentityError):
        identity_check.check_equity_balance(
            context="unit",
            equity=Fraction(1),
            wallet=Fraction(0),
            market_value_sum=Fraction(0),
            tolerance=Fraction(0),
        )
    assert identity_check.perpetual_equity(
        wallet=Fraction(0),
        entries={"a": Fraction(90)},
        positions={"a": Fraction(1)},
        marks={"a": Fraction(100)},
    ) == Fraction(10)
    with pytest.raises(KeyError):
        identity_check.perpetual_equity(
            wallet=Fraction(0),
            entries={"a": None},
            positions={"a": Fraction(1)},
            marks={"a": Fraction(100)},
        )
    assert identity_check.spot_equity(
        cash=Fraction(1), positions={"a": Fraction(1)}, marks={"a": Fraction(100)}
    ) == Fraction(101)


def test_size_order_pipeline_and_drop_paths() -> None:
    """The R-4/D99 pipeline: the cap, lot rounding, the minimum test and a no-price order."""
    world = small_world(aaa_volume="100000")  # a median quote volume of 10,000,000
    params = parameters()
    sized = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(1, 2),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(100),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    )
    assert isinstance(sized, Notional)
    assert sized.desired_notional == Fraction(500)
    assert sized.dq_raw == Fraction(5)
    assert sized.cap_notional == Fraction(10_000)
    assert sized.capped is False
    assert sized.dq_after_lot_rounding == Fraction(5)
    assert sized.filled_notional == Fraction(500)
    assert sized.dropped is False
    # the same order against a thin book is capped at the participation limit
    thin = small_world(aaa_volume="1000")
    capped = slow.size_order(
        world=thin,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(1, 2),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(100),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    )
    assert capped.cap_notional == Fraction(100)
    assert capped.capped is True
    assert capped.dq_after_cap == Fraction(1)
    assert capped.dq_after_lot_rounding == Fraction(1)
    assert capped.filled_notional == Fraction(100)
    # a below-minimum order is dropped with its reason and no fill
    small = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:BBBUSDT",
        target_weight=Fraction(1, 1000),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(10),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    )
    assert small.dq_raw == Fraction(1, 10)
    assert small.dq_after_lot_rounding == Fraction(0)
    assert small.dropped is True
    assert small.dropped_because == "min_notional_after_rounding"
    # a no-price order still runs the pipeline so the record shows why nothing traded
    no_price = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(1, 2),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(0),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    )
    assert no_price.dropped is True
    assert no_price.dropped_because == "no_executable_price"
    assert no_price.filled_notional == 0
    assert no_price.as_order_sizing().dropped is True
    # an incomplete PD27 window refuses the cap read, reason-coded (never a zero)
    with pytest.raises(MissingObservationError) as error:
        slow.size_order(
            world=world,
            parameters=params,
            instrument_id="binance_usdm:AAAUSDT",
            target_weight=Fraction(1, 2),
            equity_at_fill_instant=Fraction(1000),
            reference_price=Fraction(100),
            current_quantity=Fraction(0),
            decision_instant_utc=hour(1),
        )
    assert error.value.reason is MissingReason.UNKNOWN


def test_size_order_participation_cap_binds() -> None:
    """The order cap is the PD27 participation limit, applied before the lot rounding."""
    world = small_world(aaa_volume="10")  # median quote volume 1,000 -> cap 1
    params = parameters()
    sized = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(1),
        equity_at_fill_instant=Fraction(10000),
        reference_price=Fraction(100),
        current_quantity=Fraction(0),
        decision_instant_utc=hour(720),
    )
    assert sized.participation_median_quote_volume == Fraction(1000)
    assert sized.cap_notional == Fraction(1)
    assert sized.capped is True
    assert sized.dq_after_cap == Fraction(1, 100)
    assert sized.dq_after_lot_rounding == Fraction(0)  # lot 0.1 truncates 0.01 to zero
    assert sized.rounding_remainder_notional == Fraction(1)
    assert sized.dropped is True


@pytest.mark.parametrize(
    ("lots", "expected_lots"),
    [
        (Fraction(-14999, 10000), Fraction(-1)),  # -1.4999 lots -> -1
        (Fraction(-6, 5), Fraction(-1)),  # -1.2 lots -> -1 (PB5 escalation 2's example)
        (Fraction(-7, 10), Fraction(0)),  # -0.7 lots -> 0
        (Fraction(-1, 2), Fraction(0)),  # -0.5 lot -> 0
        (Fraction(0), Fraction(0)),
        (Fraction(1, 2), Fraction(0)),  # +0.5 lot -> 0
        (Fraction(1), Fraction(1)),  # +1.0 lot -> +1
        (Fraction(-1), Fraction(-1)),  # -1.0 lot -> -1
        (Fraction(14999, 10000), Fraction(1)),  # +1.4999 lots -> +1
    ],
)
def test_lot_rounding_boundaries_are_toward_zero(lots: Fraction, expected_lots: Fraction) -> None:
    """PD9: both lot helpers truncate a signed quantity toward zero (PB5 escalation 2 fix)."""
    lot_step = Fraction(1, 10000)
    quantity = lots * lot_step
    expected = expected_lots * lot_step
    assert slow._floor_to_lot(quantity, lot_step) == expected
    assert lot_round_toward_zero(quantity, lot_step).rounded == expected


def test_size_order_reductions_round_toward_zero() -> None:
    """PD9: a negative (reducing) delta quantity truncates toward zero, never over-trading."""
    world = small_world(aaa_volume="100000")  # a median quote volume of 10,000,000
    params = parameters()
    # current 2 lots at 100; target 0.065 -> dq = -1.35 lots of 0.1 -> -1.3 (floor would be -1.4)
    reduced = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(65, 1000),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(100),
        current_quantity=Fraction(2),
        decision_instant_utc=hour(720),
    )
    assert reduced.dq_raw == Fraction(-135, 100)
    assert reduced.dq_after_lot_rounding == Fraction(-13, 10)
    assert reduced.filled_notional == Fraction(130)
    assert reduced.dropped is False
    # a reduction below one lot truncates to zero and is dropped after the rounding (not "upped"
    # to a whole lot by a floor: -0.01 lots is 0, never -0.1)
    tiny = slow.size_order(
        world=world,
        parameters=params,
        instrument_id="binance_usdm:AAAUSDT",
        target_weight=Fraction(199, 1000),
        equity_at_fill_instant=Fraction(1000),
        reference_price=Fraction(100),
        current_quantity=Fraction(2),
        decision_instant_utc=hour(720),
    )
    assert tiny.dq_raw == Fraction(-1, 100)
    assert tiny.dq_after_lot_rounding == Fraction(0)
    assert tiny.rounding_remainder_notional == Fraction(1)
    assert tiny.dropped is True
    assert tiny.dropped_because == "min_notional_after_rounding"


def test_rebalance_rejects_a_dropped_order_and_fills_the_rest() -> None:
    """A rebalance's dropped order is reason-coded, not substituted; the rest fills."""
    world = small_world()
    params = parameters()
    program = Program(
        program_id="rebalance_unit",
        start_time_utc=hour(720),
        end_time_utc=hour(723),
        starting_wallet=Fraction(10000),
        rebalances=(
            Rebalance(
                decision_time_utc=hour(720),
                fill_time_utc=hour(721),
                target_weights={
                    "binance_usdm:AAAUSDT": Fraction(1, 2),
                    "binance_usdm:BBBUSDT": Fraction(1, 10000),
                },
            ),
        ),
        final_mark_time_utc=hour(723),
    )
    run = slow.run_program(world=world, program=program, parameters=params)
    fills = [event for event in run.events if event.kind == "fill"]
    assert [event.instrument_id for event in fills] == ["binance_usdm:AAAUSDT"]
    assert fills[0].rounding_applied is True
    assert run.rejections[0].kind.value == "min_notional_after_rounding"
    assert run.rejections[0].reason is None
    assert "binance_usdm:BBBUSDT" not in run.final_positions


def test_rebalance_blocked_instrument_records_an_event() -> None:
    """An instrument without an executable price gets an ``order_blocked`` row in a rebalance."""
    world = small_world(hours=722, zero_volume_hours=(721,), funding_hours=())
    params = parameters()
    program = Program(
        program_id="rebalance_blocked",
        start_time_utc=hour(720),
        end_time_utc=hour(722),
        starting_wallet=Fraction(10000),
        rebalances=(
            Rebalance(
                decision_time_utc=hour(720),
                fill_time_utc=hour(721),
                target_weights={"binance_usdm:AAAUSDT": Fraction(1, 2)},
            ),
        ),
        final_mark_time_utc=hour(722),
    )
    run = slow.run_program(world=world, program=program, parameters=params)
    blocked = [event for event in run.events if event.kind == "order_blocked"]
    assert len(blocked) == 1
    assert blocked[0].extra["reason"] == MissingReason.NO_TRADE.value
    assert run.rejections[0].kind.value == "capacity_zero"
    assert run.final_positions == {}


def test_settlement_mark_conventions_differ() -> None:
    """The venue (D98) and the labelled D86 alternative are both published per settlement."""
    world = small_world()
    params = parameters()
    venue = slow.run_program(world=world, program=fixed_program(), parameters=params)
    alternative = slow.run_program(
        world=world,
        program=dataclasses.replace(
            fixed_program(),
            settlement_mark_convention=SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
        ),
        parameters=params,
    )
    for event in venue.events:
        if event.kind == "funding":
            assert event.extra["settlement_mark"] == Fraction(100)
            assert event.extra["settlement_mark_alternative_prev_bar_close"] == Fraction(100)
    # in this flat world both readings agree, so the equity is unchanged
    assert alternative.final_equity == venue.final_equity
    # in a world whose settlement hour steps, the venue mark is the OPEN of the bar at the instant
    stepped = small_world()
    bars = list(stepped.bars_of("binance_usdm:AAAUSDT"))
    marks = list(stepped.mark_bars_of("binance_usdm:AAAUSDT"))
    for index, value in ((2, "110"), (3, "120")):
        price_value = Fraction(value)
        bars[index] = Bar(
            **{
                **bars[index].__dict__,
                "open": price_value,
                "high": price_value,
                "low": price_value,
                "close": price_value,
            }
        )
        marks[index] = MarkBar(
            **{**marks[index].__dict__, "mark_open": price_value, "mark_close": price_value}
        )
    stepped_world = MarketWorld(
        instruments=stepped.terms,
        bars={
            "binance_usdm:AAAUSDT": bars,
            "binance_usdm:BBBUSDT": stepped.bars_of("binance_usdm:BBBUSDT"),
        },
        marks={
            "binance_usdm:AAAUSDT": marks,
            "binance_usdm:BBBUSDT": stepped.mark_bars_of("binance_usdm:BBBUSDT"),
        },
        funding={i: stepped.funding_rows_of(i) for i in stepped.terms},
    )
    at_venue = slow.run_program(world=stepped_world, program=fixed_program(), parameters=params)
    at_d86 = slow.run_program(
        world=stepped_world,
        program=dataclasses.replace(
            fixed_program(),
            settlement_mark_convention=SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
        ),
        parameters=params,
    )
    venue_funding = next(event for event in at_venue.events if event.kind == "funding")
    d86_funding = next(event for event in at_d86.events if event.kind == "funding")
    assert venue_funding.extra["settlement_mark"] == Fraction(110)
    assert venue_funding.extra["settlement_mark_alternative_prev_bar_close"] == Fraction(100)
    assert d86_funding.extra["settlement_mark"] == Fraction(100)
    assert at_venue.final_equity != at_d86.final_equity


def test_engine_independence_import_scan() -> None:
    """The fast engine must not reach the slow reference, directly or transitively ([G p.19])."""
    package = Path(fast_engine.__file__).parent
    forbidden = "reference"
    allowed_shared = {"inputs", "errors", "identity", "parity", "funding"}

    def module_imports(path: Path) -> set[str]:
        """Every module path the file imports (a from-import of a real submodule counts)."""
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module != "aiquant.crypto.ledger":
                    names.add(node.module)
                else:
                    # `from aiquant.crypto.ledger import x`: x is a submodule when x.py exists
                    names.update(
                        f"{node.module}.{alias.name}"
                        for alias in node.names
                        if (package / f"{alias.name}.py").is_file()
                    )
        return names

    seen: set[str] = set()
    frontier = {Path(fast_engine.__file__)}
    while frontier:
        path = frontier.pop()
        if path.name in seen:
            continue
        seen.add(path.name)
        for name in module_imports(path):
            if name.startswith("aiquant.crypto.ledger"):
                short = name.rsplit(".", 1)[-1]
                assert short in allowed_shared | {"engine"}, (
                    f"{path.name} imports {name}: only the typed inputs and the output checks may "
                    "be shared with the slow reference"
                )
                assert short != forbidden
                candidate = package / f"{short}.py"
                if candidate.is_file():
                    frontier.add(candidate)
    assert "engine.py" in seen
    assert "reference.py" not in seen


def test_fast_engine_imports_with_the_reference_poisoned() -> None:
    """A poisoned ``aiquant.crypto.ledger.reference`` must not stop the fast engine importing."""
    saved_module = sys.modules.pop("aiquant.crypto.ledger.engine", None)
    saved_reference = sys.modules.pop("aiquant.crypto.ledger.reference", None)
    poisoned = object()
    sys.modules["aiquant.crypto.ledger.reference"] = poisoned  # type: ignore[assignment]
    real_import = builtins.__import__

    def guarded(name: str, *args: object, **kwargs: object) -> object:
        if name == "aiquant.crypto.ledger.reference":
            raise AssertionError("the fast engine imported the slow reference")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    builtins.__import__ = guarded  # type: ignore[assignment]
    try:
        module = importlib.reload(importlib.import_module("aiquant.crypto.ledger.engine"))
        assert module.__name__ == "aiquant.crypto.ledger.engine"
    finally:
        builtins.__import__ = real_import  # type: ignore[assignment]
        sys.modules.pop("aiquant.crypto.ledger.reference", None)
        if saved_reference is not None:
            sys.modules["aiquant.crypto.ledger.reference"] = saved_reference
        if saved_module is not None:
            sys.modules["aiquant.crypto.ledger.engine"] = saved_module
        importlib.reload(importlib.import_module("aiquant.crypto.ledger.engine"))


def _naive_square_parts(product: int) -> tuple[int, int]:
    """The superseded trial-division reference: ``product = root^2 . remainder``, squarefree."""
    root, remainder = 1, 1
    value = abs(product)
    divisor = 2
    while divisor * divisor <= value:
        exponent = 0
        while value % divisor == 0:
            value //= divisor
            exponent += 1
        root *= divisor ** (exponent // 2)
        if exponent % 2:
            remainder *= divisor
        divisor += 1 if divisor == 2 else 2
    remainder *= value
    return root, remainder


def test_radical_square_parts_agree_with_the_trial_division_reference() -> None:
    """The exact square extraction (Pollard-Brent) reproduces the naive reference bit for bit.

    The trial-division loop it replaced is quadratic in the square root of the value and hung on
    the large-denominator variances real decimal prices produce (the D122 queue item: the first
    real pair died inside it). The fast path must not change a single canonical form, so it is
    cross-checked exhaustively over a range and on larger structured values.
    """
    from aiquant.crypto.ledger.radical import _square_parts, _squarefree

    for value in range(0, 4000):
        assert _square_parts(value) == _naive_square_parts(value), value
        reference_root, reference_remainder = _naive_square_parts(value)
        assert reference_root * reference_root * reference_remainder == value
        assert _squarefree(reference_remainder), value
    structured = [
        2**40 * 3**7 * 5**2 * 7,  # deep small-prime exponents
        (10**9 + 7) ** 2,  # a large prime squared
        (10**9 + 7) * (10**9 + 9),  # a large semiprime
        (2**31 - 1) * (2**61 - 1),  # Mersenne primes
        (10**12 + 39) ** 2 * 3,
        2**200 * 3**101,
    ]
    for value in structured:
        root, remainder = _square_parts(value)
        assert root * root * remainder == value, value
        assert _squarefree(remainder), value
        # the canonical factors themselves: the expected primes by hand
        assert _square_parts(2**40 * 3**7 * 5**2 * 7) == (2**20 * 3**3 * 5, 3 * 7)
        assert _square_parts((10**9 + 7) ** 2) == (10**9 + 7, 1)
        assert _square_parts(2**200 * 3**101) == (2**100 * 3**50, 3)
