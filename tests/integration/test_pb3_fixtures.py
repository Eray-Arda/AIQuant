"""PB3 perpetual ledger against the hand fixtures (independent oracle ``tests/fixtures/hand/pb3``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   runs (the fixtures are owned by the independent fixture author, [G p.34], D46).
2. Files 01-07, value by value, through the **production API** (``aiquant.crypto.ledger.reference``,
   ``.fixture_world``, ``.parity``, ``.risk``, ``.costs``): every event's holdings, average entries,
   wallet/cash, equity, unrealized and realized P&L, fees, funding, traded notional, price P&L and
   the [G p.17] identity; the sizing pipeline of a rebalance; the fee on the filled notional only;
   the 1x/2x/3x cost scenarios; the untradeable window; the class-(i) and class-(ii)
   published largest single-event residual, the applied tolerance and the [G p.19] difference
   millisecond boundary pair; the prefix-versus-full probe (no look-ahead, [G p.27]); the PD13 v2
   parity-ledger tolerance numbers.
3. The slow-vs-fast parity test over **every** declared program, with the published largest
   single-event residual, the applied tolerance and the [G p.19] difference decomposition.
4. Reproducibility: the ledger CLI prints the same per-program hashes and ``OVERALL`` twice.

The implementation never reads an ``expected`` value; only this test does. Everything is compared as
exact :class:`~fractions.Fraction`; nothing is loosened, and a mismatch lists every field that
differs.

Recorded reading note: ``05_carry.yaml`` ``matched_quantity`` (1189/1000) is PB3's SCHEMA R-5
reading — each carry leg sized from ``0.5E/((1+c).P)`` with the 10 bp cost reserve,
``floor_to_lot(50,000/1.001/42,000)`` — which **D119** froze after D99's E-2 shorthand was found to
have dropped the ``(1+c)`` factor (``specs/pb3_design.md``'s R-PB3-3 records the same reading). The
``s5_carry`` event programs carry the quantity as data and are executed as declared. The one
outstanding divergence is the pb5 fixture's still-no-reserve ``matched_qty`` (151/125, being
re-derived to 1207/1000); its single marker lives in
``tests/unit/crypto/test_pb3_policy.py::test_carry_sizing_is_the_r5_cost_reserve``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto import ledger_cli
from aiquant.crypto.ledger import engine as fast_engine
from aiquant.crypto.ledger import reference as slow
from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.costs import CostModel
from aiquant.crypto.ledger.errors import ParityBlockedError
from aiquant.crypto.ledger.fixture_world import (
    FixtureWorld,
    load_fixture_world,
    load_ledger_parameters,
    manifest_problems,
)
from aiquant.crypto.ledger.inputs import (
    Bar,
    FundingEvent,
    LedgerRun,
    MarkBar,
    MarketWorld,
    Program,
    SettlementMarkConvention,
    WithinTimestampOrdering,
    floor_to_hour,
    parse_instant,
)
from aiquant.crypto.ledger.parity import (
    ParityTolerance,
    check_parity,
    evaluate_parity,
    lot_step_notional_2x,
)
from aiquant.crypto.ledger_cli import _program_instruments
from aiquant.storage.reasons import MissingReason

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb3"
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"

#: The compared event fields: the fixture's key -> the production event's attribute.
EVENT_FIELDS = (
    ("collateral_wallet", "wallet"),
    ("collateral_cash", "wallet"),
    ("equity", "equity"),
    ("unrealized_pnl", "unrealized_pnl"),
    ("realized_pnl_cum", "realized_pnl_cum"),
    ("fees_cum", "fees_cum"),
    ("funding_charged_cum", "funding_charged_cum"),
    ("traded_notional_cum", "traded_notional_cum"),
    ("price_pnl_since_prev", "price_pnl_since_prev"),
)
IDENTITY_FIELDS = (
    ("d_equity", "d_equity"),
    ("d_unrealized", "d_unrealized"),
    ("d_realized", "d_realized"),
    ("fees_since_prev", "fees_since_prev"),
    ("funding_since_prev", "funding_since_prev"),
    ("residual", "residual"),
)
#: The funding-event extras driven through the production API (every published value).
FUNDING_EXTRAS = (
    "rate",
    "q_at_settlement",
    "settlement_mark",
    "funding_charged",
    "funding_interval_hours",
    "raw_calc_time_ms",
    "ms_offset",
    "mark_hour",
)


# ----------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    """``sha256sum -c MANIFEST.sha256`` plus "no unlisted file", before anything else runs."""
    problems = manifest_problems(FIXTURE_DIR)
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


@pytest.fixture(scope="module")
def fixture_world() -> FixtureWorld:
    """The world, its declared programs and the frozen spec's parameters."""
    return load_fixture_world(FIXTURE_DIR)


@pytest.fixture(scope="module")
def parameters() -> Any:
    return load_ledger_parameters(SPEC_PATH)


@pytest.fixture(scope="module")
def by_id(fixture_world: FixtureWorld) -> dict[str, str]:
    """``instrument_id -> symbol`` (the fixture tables are keyed by symbol)."""
    return {instrument_id: term.symbol for instrument_id, term in fixture_world.world.terms.items()}


def document(name: str) -> dict[str, Any]:
    """One fixture YAML file."""
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def number(value: Any) -> Fraction:
    """The exact fraction of a fixture number node (a plain string is read as a decimal)."""
    if isinstance(value, Mapping):
        return Fraction(str(value["fraction"]))
    return Fraction(str(value))


def stamp(instant: Any) -> str:
    """The fixture's millisecond text form of an instant."""
    return instant.strftime("%Y-%m-%dT%H:%M:%S.") + f"{instant.microsecond // 1000:03d}Z"


def check_events(
    expected: Sequence[Mapping[str, Any]],
    events: Sequence[Any],
    *,
    by_id: Mapping[str, str],
    label: str,
) -> list[str]:
    """Compare every published value of every expected event; return the problems."""
    problems: list[str] = []
    if len(expected) != len(events):
        problems.append(f"{label}: {len(expected)} expected events, {len(events)} produced")
    for index, row in enumerate(expected):
        if index >= len(events):
            break
        event = events[index]
        head = f"{label}[{index}]"
        if row["kind"] != event.kind:
            problems.append(f"{head}: kind {row['kind']} != {event.kind}")
        if str(row["time"]) != stamp(event.time_utc):
            problems.append(f"{head}: time {row['time']} != {stamp(event.time_utc)}")
        if row.get("hour") is not None and int(row["hour"]) != event.hour:
            problems.append(f"{head}: hour {row['hour']} != {event.hour}")
        expected_instrument = row.get("instrument")
        if expected_instrument is not None:
            mapped = None if event.instrument_id is None else by_id[event.instrument_id]
            if mapped != expected_instrument:
                problems.append(f"{head}: instrument {expected_instrument} != {mapped}")
        for key, attribute in EVENT_FIELDS:
            if key not in row:
                continue
            got = getattr(event, attribute)
            want = number(row[key])
            if got != want:
                problems.append(f"{head} {attribute}: got {got} want {want}")
        identity = row.get("identity") or {}
        if identity:
            for key, attribute in IDENTITY_FIELDS:
                if key not in identity:
                    continue
                got = getattr(event, attribute)
                want = number(identity[key])
                if got != want:
                    problems.append(f"{head} identity.{attribute}: got {got} want {want}")
        for key, attribute in (("positions", "positions"), ("entries", "entries")):
            if key not in row:
                continue
            wanted = {name: number(value) for name, value in (row[key] or {}).items()}
            produced = {
                by_id[instrument_id]: quantity
                for instrument_id, quantity in getattr(event, attribute).items()
                if quantity is not None
            }
            if produced != wanted:
                problems.append(f"{head} {key}: got {produced} want {wanted}")
        marks = row.get("marks")
        if marks is not None:
            wanted_marks = {name: Fraction(str(value)) for name, value in marks.items()}
            produced_marks = {
                by_id[instrument_id]: Fraction(quantity)
                for instrument_id, quantity in event.marks.items()
                if by_id.get(instrument_id) in wanted_marks
            }
            if produced_marks != wanted_marks:
                problems.append(f"{head} marks: got {produced_marks} want {wanted_marks}")
        if "mark" in row:  # a spot row publishes the single spot mark
            wanted_mark = Fraction(str(row["mark"]))
            produced_mark = Fraction(event.marks[event.instrument_id])
            if produced_mark != wanted_mark:
                problems.append(f"{head} mark: got {produced_mark} want {wanted_mark}")
        if "qty" in row and row["kind"] in {"spot_fill", "spot_mark"}:
            wanted_qty = number(row["qty"])
            produced_qty = event.positions.get(event.instrument_id, Fraction(0))
            if produced_qty != wanted_qty:
                problems.append(f"{head} qty: got {produced_qty} want {wanted_qty}")
        problems.extend(_check_extras(row, event, head))
    return problems


def _check_extras(row: Mapping[str, Any], event: Any, head: str) -> list[str]:
    """Compare the kind-specific ``extra`` values the fixture publishes."""
    problems: list[str] = []
    extra = row.get("extra") or {}
    if event.kind == "funding":
        for key in FUNDING_EXTRAS:
            if key not in extra:
                continue
            want_raw = extra[key]
            want = number(want_raw) if isinstance(want_raw, Mapping) else want_raw
            got = event.extra[key]
            if isinstance(want, Fraction):
                if Fraction(str(got)) != want:
                    problems.append(f"{head} extra[{key}]: got {got} want {want}")
            elif str(got) != str(want):
                problems.append(f"{head} extra[{key}]: got {got} want {want}")
        for key in ("funding_charged_alternative",):
            if key not in extra:
                continue
            want = number(extra[key])
            got = event.extra[key]
            if got != want:
                problems.append(f"{head} extra[{key}]: got {got} want {want}")
    elif event.kind == "fill":
        if "qty" in extra and Fraction(str(event.extra["qty"])) != number(extra["qty"]):
            problems.append(f"{head} extra[qty]: got {event.extra['qty']} want {extra['qty']}")
        if "fee" in extra and event.extra["fee"] != number(extra["fee"]):
            problems.append(f"{head} extra[fee]: got {event.extra['fee']} want {extra['fee']}")
        if "fill_price" in extra:
            got = Fraction(event.extra["fill_price"])
            if got != Fraction(str(extra["fill_price"])):
                problems.append(f"{head} extra[fill_price]: got {got} want {extra['fill_price']}")
        if "filled_notional" in extra and event.extra["filled_notional"] != number(
            extra["filled_notional"]
        ):
            problems.append(f"{head} extra[filled_notional] differs")
    elif event.kind == "order_blocked" and "reason" in extra:
        if str(event.extra["reason"]) != str(extra["reason"]):
            problems.append(
                f"{head} extra[reason]: got {event.extra['reason']} want {extra['reason']}"
            )
    return problems


def run(fixture_world: FixtureWorld, parameters: Any, program_id: str, **changes: Any) -> LedgerRun:
    """Run one declared program through the slow reference (optionally with changed fields)."""
    program: Program = fixture_world.program(program_id)
    if changes:
        program = dataclasses.replace(program, **changes)
    return slow.run_program(world=fixture_world.world, program=program, parameters=parameters)


# ------------------------------------------------------------------------------ 01 fixed quantity
def test_fixed_quantity_long_every_event(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``01 s1_long``: price P&L, the fill fee and the identity at every event ([G p.17])."""
    doc = document("01_fixed_quantity.yaml")
    section = doc["sections"]["s1_long"]
    result = run(fixture_world, parameters, "s1_long")
    problems = check_events(section["events"], result.events, by_id=by_id, label="s1_long")
    assert not problems, "\n".join(problems)
    # the fill of the first event: the PD20 fill-bar open, not the signal price
    fill = result.events[1]
    assert fill.extra["fill_price"] == number(section["baseline_fill"]["fill_price"])
    assert fill.extra["filled_notional"] == number(section["baseline_fill"]["notional"])
    assert fill.extra["fee"] == number(section["baseline_fill"]["fee"])
    assert fill.equity == number(section["baseline_equity_after_fill"])
    # the forbidden zero-latency alternative, computed only to show what PD20 prevents
    assert number(section["zero_latency_alternative"]["notional"]) - number(
        section["baseline_fill"]["notional"]
    ) == number(section["zero_latency_alternative"]["notional_difference_vs_baseline"])
    # FIXTURE DEFECT (reported, not fixed here): ``zero_latency_alternative.equity_after`` declares
    # 99779 with the derivation "equity = 100000 - 21 = 99779", which is 200 below the arithmetic
    # 100000 - 21 = 99979. The block is the forbidden counterfactual display only; no ledger value
    # depends on it. The test pins the published value and flags the inconsistency, so a fixture
    # re-derivation (owner: quant-fixture-author) fails this assertion loudly.
    alternative = section["zero_latency_alternative"]
    assert number(alternative["equity_after"]) == Fraction(99779)
    assert number(alternative["equity_after"]) != Fraction(100000) - number(alternative["fee"]), (
        "the fixture's zero-latency counterfactual is arithmetically inconsistent; "
        "if this assertion fails, the fixture was corrected and this pin must be updated"
    )


def test_fixed_quantity_short_every_event(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``01 s2_short``: the short's equity gains when the mark falls and funding reverses."""
    doc = document("01_fixed_quantity.yaml")
    section = doc["sections"]["s2_short"]
    result = run(fixture_world, parameters, "s2_short")
    problems = check_events(section["events"], result.events, by_id=by_id, label="s2_short")
    assert not problems, "\n".join(problems)
    assert result.final_positions["binance_usdm:BBBUSDT"] == number(section["qty"])


# --------------------------------------------------------------------------------- 02 funding signs
def test_funding_signs_eight_hour(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``02 interval_8h``: an always-short book receives on positive rates, pays on negative."""
    doc = document("02_funding_signs.yaml")
    section = doc["interval_8h"]
    result = run(fixture_world, parameters, "s3_short")
    problems = check_events(section["events"], result.events, by_id=by_id, label="s3_short")
    assert not problems, "\n".join(problems)
    assert result.final_positions["binance_usdm:AAAUSDT"] == number(section["qty"])
    dispositions = {
        event.extra["rate"]: event.extra["funding_charged"]
        for event in result.events
        if event.kind == "funding"
    }
    for rate, charged in dispositions.items():
        if rate > 0:
            assert charged < 0, "a short must receive on a positive rate ([G p.17])"
        elif rate < 0:
            assert charged > 0, "a short must pay on a negative rate ([G p.17])"
    assert any(rate > 0 for rate in dispositions)
    assert any(rate < 0 for rate in dispositions)


def test_funding_signs_four_hour(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``02 interval_4h``: several settlements a day, each with its actual rate ([G p.18])."""
    doc = document("02_funding_signs.yaml")
    section = doc["interval_4h"]
    result = run(fixture_world, parameters, "s3b_short_4h")
    problems = check_events(section["events"], result.events, by_id=by_id, label="s3b_short_4h")
    assert not problems, "\n".join(problems)
    hours = [event.time_utc.hour for event in result.events if event.kind == "funding"]
    assert hours == [4, 8, 12, 16, 20, 0, 4, 8]
    assert all(
        event.extra["funding_interval_hours"] == 4
        for event in result.events
        if event.kind == "funding"
    )


def test_controller_reference_rows(fixture_world: FixtureWorld) -> None:
    """The controller's verified real settlements ([G p.33]): ``-q.M.f`` exactly."""
    doc = document("02_funding_signs.yaml")
    row = doc["controller_reference_row"]
    rate = Fraction(str(row["funding_rate"]))
    venue = row["venue_reading"]
    mark = Fraction(str(venue["settlement_mark"]))
    quantity = number(row["q"])
    assert quantity == 1
    # q = +1 (a long) pays ``q.M.f`` at the venue settlement mark ([G p.17])
    paid_by_long = quantity * mark * rate
    assert paid_by_long == number(venue["paid_by_the_long"])
    assert paid_by_long == Fraction(158292068510, 10**10)
    # the short's cash flow is the same magnitude with the opposite sign
    assert -paid_by_long == number(venue["cash_flow"])
    assert str(venue["reference_sentence"]).startswith("short q = -1 receives")
    # the superseded D86 reading is published as a labelled alternative on the same settlement
    alternative = row["alternative_close_of_previous_bar_reading"]
    alternative_mark = Fraction(str(alternative["settlement_mark"]))
    assert quantity * alternative_mark * rate == Fraction("15.82774790")
    # the other two verified real settlements
    for other in row["other_verified_real_settlements"]:
        other_mark = Fraction(str(other["venue_settlement_mark"]))
        other_rate = Fraction(str(other["funding_rate"]))
        # the short receives ``M.f`` (the cash flow of q = -1, [G p.17])
        assert other_mark * other_rate == number(other["short_q_minus_1_receives"])
    # a fundingTime 1 ms off the hour is floored before the settlement and mark lookup (R-10)
    artifact = row["one_millisecond_artifact"]
    raw = int(artifact["example_raw_calc_time_ms"])
    floored = int(number(artifact["example_floored"]["fraction"]))
    assert floored == raw // 3_600_000 * 3_600_000
    assert floor_to_hour(parse_instant("2024-01-05T00:00:00.001Z")) == parse_instant(
        "2024-01-05T00:00:00.000Z"
    )


def test_settlement_mark_convention(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """D98's venue settlement mark and the labelled D86 alternative on every funding event."""
    doc = document("02_funding_signs.yaml")
    section = doc["settlement_mark_convention"]
    world = fixture_world.world
    instrument_id = "binance_usdm:AAAUSDT"
    settlement = parse_instant(str(section["settlement_time"]))
    assert world.mark_open_at(instrument_id, settlement) == number(section["venue_settlement_mark"])
    result = run(fixture_world, parameters, "s3_short")
    for event in result.events:
        if event.kind != "funding":
            continue
        assert event.extra["settlement_mark"] is not None
        assert "settlement_mark_alternative_prev_bar_close" in event.extra
        alternative = event.extra["funding_charged_alternative"]
        assert alternative is not None
    # the world's 1 ms artefact is floored before the settlement and the mark lookup (R-10)
    untradeable = run(fixture_world, parameters, "s4_untradeable")
    funding_events = [event for event in untradeable.events if event.kind == "funding"]
    assert len(funding_events) == 1
    assert stamp(funding_events[0].time_utc) == "2026-08-09T08:00:00.001Z"
    assert funding_events[0].extra["ms_offset"] == 1
    assert funding_events[0].extra["mark_hour"] == int(
        document("03_rebalance_rounding.yaml")["untradeable_window_case"]["events"][4]["extra"][
            "mark_hour"
        ]
    )


# --------------------------------------------------------------------------- 03 rebalance and costs
def test_rebalance_sizing_pipeline(fixture_world: FixtureWorld, parameters: Any) -> None:
    """``03 sizing``: desired notional, the participation cap, lot rounding, the minimum test."""
    doc = document("03_rebalance_rounding.yaml")
    world = fixture_world.world
    decision = parse_instant(str(doc["decision_instant"]))
    equity = number(doc["equity_at_fill_instant"])
    problems: list[str] = []
    for symbol, row in doc["sizing"].items():
        instrument_id = next(i for i, term in world.terms.items() if term.symbol == symbol)
        sizing = slow.size_order(
            world=world,
            parameters=parameters,
            instrument_id=instrument_id,
            target_weight=number(row["target_weight"]),
            equity_at_fill_instant=equity,
            reference_price=Fraction(str(row["reference_price"])),
            current_quantity=Fraction(0),
            decision_instant_utc=decision,
        )
        expectations: tuple[tuple[str, Any, Any], ...] = (
            ("desired_notional", sizing.desired_notional, number(row["desired_notional"])),
            ("dq_raw", sizing.dq_raw, number(row["dq_raw"])),
            ("cap_notional", sizing.cap_notional, number(row["cap_notional"])),
            ("capped", sizing.capped, bool(row["capped"])),
            ("dq_after_cap", sizing.dq_after_cap, number(row["dq_after_cap"])),
            (
                "participation_median_quote_volume",
                sizing.participation_median_quote_volume,
                number(row["participation_median_hourly_quote_volume"]),
            ),
            ("lot_step", sizing.lot_step, Fraction(str(row["lot_step"]))),
            (
                "dq_after_lot_rounding",
                sizing.dq_after_lot_rounding,
                number(row["dq_after_lot_rounding"]),
            ),
            (
                "rounding_remainder_notional",
                sizing.rounding_remainder_notional,
                number(row["rounding_remainder_notional"]),
            ),
            ("min_notional", sizing.min_notional, Fraction(str(row["min_notional"]))),
            ("filled_notional", sizing.filled_notional, number(row["filled_notional"])),
            ("dropped", sizing.dropped, bool(row["dropped"])),
        )
        for name, got, want in expectations:
            if got != want:
                problems.append(f"sizing {symbol}.{name}: got {got} want {want}")
        if sizing.dropped_because != row["dropped_because"]:
            problems.append(
                f"sizing {symbol}.dropped_because: got {sizing.dropped_because!r} "
                f"want {row['dropped_because']!r}"
            )
    assert not problems, "\n".join(problems)


def test_rebalance_events_and_fees(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``03``: every event of the rebalance day, the fee on the filled notional only, the drops."""
    doc = document("03_rebalance_rounding.yaml")
    result = run(fixture_world, parameters, "s4_rebalance")
    problems = check_events(doc["events"], result.events, by_id=by_id, label="s4_rebalance")
    assert not problems, "\n".join(problems)
    fees = doc["fees_on_filled_notional_only"]
    ccc = "binance_usdm:CCCUSDT"
    cost_model = CostModel.from_parameters(parameters)
    filled = number(fees["ccc_filled_notional"])
    assert cost_model.fill_cost(instrument_id=ccc, fill_notional=filled).total == number(
        fees["ccc_fee_charged"]
    )
    assert cost_model.fill_cost(
        instrument_id=ccc, fill_notional=number(fees["ccc_intended_notional"])
    ).total == number(fees["ccc_intended_fee_if_fully_filled"])
    assert number(fees["ccc_intended_fee_if_fully_filled"]) - number(
        fees["ccc_fee_charged"]
    ) == number(fees["ccc_fee_not_charged"])
    # the dropped order is a reason-coded rejection, never a fill and never a substituted weight
    dropped = [item for item in result.rejections if item.instrument_id.endswith("BBBUSDT")]
    assert len(dropped) == 1
    assert dropped[0].kind.value == "min_notional_after_rounding"
    assert dropped[0].reason is None
    assert "binance_usdm:BBBUSDT" not in result.final_positions
    # the cancelled remainder leaves the realized holdings; the next rebalance starts from them
    for symbol, row in doc["illustrative_next_rebalance_from_realized_holdings"].items():
        instrument_id = next(
            i for i, term in fixture_world.world.terms.items() if term.symbol == symbol
        )
        assert result.final_positions.get(instrument_id, Fraction(0)) == number(row["q_now"]) or (
            row["q_now"] is None
        )


def test_rebalance_cost_scenarios(fixture_world: FixtureWorld, parameters: Any) -> None:
    """``03 cost_scenarios``: 1x/2x/3x of the declared 10 bp scenario on the filled notional."""
    doc = document("03_rebalance_rounding.yaml")
    cost_model = CostModel.from_parameters(parameters)
    assert cost_model.rate_per_side(1) * 10_000 == Fraction(10)
    for key, multiplier in (("2x", 2), ("3x", 3)):
        row = doc["cost_scenarios"][key]
        assert cost_model.rate_per_side(multiplier) * 10_000 == Fraction(
            str(row["cost_bp_per_side"])
        )
        total = Fraction(0)
        for symbol, want in row["fees_by_fill"].items():
            instrument_id = next(
                i for i, term in fixture_world.world.terms.items() if term.symbol == symbol
            )
            filled = number(doc["sizing"][symbol]["filled_notional"])
            charge = cost_model.fill_cost(
                instrument_id=instrument_id, fill_notional=filled, multiplier=multiplier
            )
            assert charge.total == number(want)
            total += charge.total
        assert total == number(row["fee_total"])


def test_untradeable_window(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``03 untradeable``: a zero-volume hour refuses the order and the exposure stays."""
    doc = document("03_rebalance_rounding.yaml")
    section = doc["untradeable_window_case"]
    result = run(fixture_world, parameters, "s4_untradeable")
    problems = check_events(section["events"], result.events, by_id=by_id, label="untradeable")
    assert not problems, "\n".join(problems)
    blocked = [event for event in result.events if event.kind == "order_blocked"]
    assert len(blocked) == 1
    assert blocked[0].extra["reason"] == MissingReason.NO_TRADE.value
    assert result.rejections[-1].reason is MissingReason.NO_TRADE
    assert result.rejections[-1].kind.value == "capacity_zero"
    # the stale valuation is never forward-filled into an executable price: no fill, no fee
    assert result.events[3].positions == result.events[2].positions
    zeros = [bar for bar in fixture_world.world.bars_of("binance_usdm:DDDUSDT") if bar.volume == 0]
    assert len(zeros) == len(section["zero_volume_hours"]["DDDUSDT"])


# ------------------------------------------------------------------------------------- 04 orderings
def test_orderings_class_i_both(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``04 class_i``: a settlement and an execution in one hour, both orderings and the spread."""
    doc = document("04_orderings.yaml")
    class_i = doc["class_i"]
    results = {}
    for key, ordering in (
        ("A_settle_then_trade", WithinTimestampOrdering.SETTLE_THEN_TRADE),
        ("B_trade_then_settle", WithinTimestampOrdering.TRADE_THEN_SETTLE),
    ):
        result = run(
            fixture_world,
            parameters,
            "o1_same_hour_funding_and_fill",
            within_timestamp_ordering=ordering,
        )
        results[key] = result
        expected = class_i["orderings"][key]
        problems = check_events(
            expected["events"], result.events, by_id=by_id, label=f"class_i/{key}"
        )
        assert not problems, "\n".join(problems)
        assert result.total_funding_charged == number(expected["funding_charged"])
        assert result.final_equity == number(expected["final_equity"])
    sensitivity = (
        results["A_settle_then_trade"].final_equity - results["B_trade_then_settle"].final_equity
    )
    assert sensitivity == number(class_i["sensitivity_equity_difference"])
    assert sensitivity > 0, "settling first must not be worse for a receiver of funding here"
    # the measurement each engine publishes on the settlement event sees both quantities
    for key, result in results.items():
        funding_event = next(event for event in result.events if event.kind == "funding")
        measured = funding_event.extra["measured"]
        # before every declared action q = 0.5 and after it q = 1.0; what the ledger's own
        # settlement SAW differs: 0.5 when it settles first, 1.0 when the fill came first
        assert measured["q_before_all"] == number(class_i["q_before"])
        assert measured["q_after_all"] == number(class_i["q_after"])
        own = number(class_i["q_before"] if key == "A_settle_then_trade" else class_i["q_after"])
        assert measured["q_before_own_orders"] == own
        assert funding_event.extra["funding_charged"] == own * Fraction(42000) * Fraction("0.0001")


def test_orderings_class_i_no_costless_pre_funding_open(
    fixture_world: FixtureWorld, parameters: Any
) -> None:
    """[G p.17]: a position opened at the settlement instant cannot escape the settlement."""
    doc = document("04_orderings.yaml")
    case = doc["class_i"]["opening_at_the_settlement_instant"]
    equities = {}
    for key, ordering in (
        ("A_settle_then_trade", WithinTimestampOrdering.SETTLE_THEN_TRADE),
        ("B_trade_then_settle", WithinTimestampOrdering.TRADE_THEN_SETTLE),
    ):
        result = run(
            fixture_world,
            parameters,
            "o1_same_hour_funding_and_fill",
            initial_positions={},
            initial_entries={},
            starting_wallet=Fraction(100000),
            within_timestamp_ordering=ordering,
        )
        expected = case["cases"][key]
        assert result.final_equity == number(expected["events"][-1]["equity"])
        equities[key] = result.final_equity
        funding_event = next(event for event in result.events if event.kind == "funding")
        assert funding_event.extra["measured"]["q_before_all"] == Fraction(0) or (
            funding_event.extra["measured"]["q_before_all"] == Fraction(1, 2)
        )
    assert equities["A_settle_then_trade"] - equities["B_trade_then_settle"] == number(
        case["sensitivity_equity_difference"]
    )


def test_orderings_class_ii_settlement_mark(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``04 class_ii``: the venue mark at the instant against the D86 previous-bar close."""
    doc = document("04_orderings.yaml")
    class_ii = doc["class_ii"]
    cases = (
        (
            "A_venue_mark_at_the_instant",
            SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR,
            WithinTimestampOrdering.TRADE_THEN_SETTLE,
        ),
        (
            "B_previous_bar_close",
            SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE,
            WithinTimestampOrdering.SETTLE_THEN_TRADE,
        ),
    )
    equities = {}
    for key, convention, ordering in cases:
        expected = class_ii["orderings"][key]["events"]
        opening = parse_instant(str(expected[0]["time"]))
        result = run(
            fixture_world,
            parameters,
            "o2_same_hour_funding_and_mark",
            start_time_utc=opening,
            mark_times=(opening, parse_instant(str(class_ii["timestamp"]))),
            settlement_mark_convention=convention,
            within_timestamp_ordering=ordering,
        )
        problems = check_events(expected, result.events, by_id=by_id, label=f"class_ii/{key}")
        assert not problems, "\n".join(problems)
        equities[key] = result.final_equity
    assert equities["A_venue_mark_at_the_instant"] - equities["B_previous_bar_close"] == number(
        class_ii["sensitivity_equity_difference"]
    )
    # the fixture's two published settlement marks (venue 1,810 / previous close 1,800)
    assert number(class_ii["mark_in_force_venue"]) - number(
        class_ii["previous_bar_close_alternative"]
    ) == Fraction(10)


# ----------------------------------------------------------------------------------------- 05 carry
def test_carry_day_all_variants(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``05``: the matched two-leg day, its failed hedges, no netting and the committed capital."""
    doc = document("05_carry.yaml")
    capital = doc["committed_capital"]
    assert number(capital["total"]) == Fraction(115, 100) * 100000
    variants = doc["variants"]
    for variant_id, suffix in (
        ("A_both_legs", "A"),
        ("B_perp_close_blocked", "B"),
        ("C_perp_entry_blocked", "C"),
    ):
        variant = variants[variant_id]
        perp = run(fixture_world, parameters, f"s5_carry_perp_{suffix}")
        spot = run(fixture_world, parameters, f"s5_carry_spot_{suffix}")
        problems = check_events(
            variant["perp_events"], perp.events, by_id=by_id, label=f"carry_{suffix}/perp"
        )
        problems += check_events(
            variant["spot_events"], spot.events, by_id=by_id, label=f"carry_{suffix}/spot"
        )
        assert not problems, "\n".join(problems)
        assert spot.final_equity == number(variant["final_spot_equity"])
        assert perp.final_equity == number(variant["final_perp_equity"])
        assert spot.final_equity + perp.final_equity == number(variant["total_equity"])
        assert perp.final_positions.get("binance_usdm:AAAUSDT", Fraction(0)) == number(
            variant["residual_perp_position"]
        )
        # one denominator, stated once ([G p.9]): the return is on the committed capital
        assert capital["denominator"].startswith("every return below uses 1.15E")
        quarter = (spot.final_equity + perp.final_equity) / number(capital["total"]) - 1
        assert quarter == number(variant["return_on_committed_capital"])


def test_carry_matched_quantity_and_capital(fixture_world: FixtureWorld) -> None:
    """The D99 matched lot-rounded quantity on both legs and the committed-capital arithmetic."""
    doc = document("05_carry.yaml")
    matched = doc["matched_quantity"]
    capital = risk_policy.carry_capital(
        starting_equity=Fraction(100000),
        spot_reference_price=Fraction(str(matched["spot_price_at_entry"])),
        perp_reference_price=Fraction(str(matched["perp_price_at_entry"])),
        spot_lot_step=fixture_world.world.terms["binance_spot:AAAUSDT_SPOT"].lot_step,
        perp_lot_step=fixture_world.world.terms["binance_usdm:AAAUSDT"].lot_step,
        cost_rate=Fraction(1, 1000),
    )
    # D119/R-5 (the primary reading, now implemented): each leg is sized from 0.5E with the 10 bp
    # cost reserve and matched at the smaller lot-rounded quantity; the fixture's own inputs
    # (E = 100,000, both prices 42,000, lot step 0.001) give floor_to_lot(50,000/1.001/42,000) =
    # 1189/1000. The pb5 fixture's still-no-reserve 151/125 is the single outstanding divergence,
    # marked in tests/unit/crypto/test_pb3_policy.py::test_carry_sizing_is_the_r5_cost_reserve.
    assert number(matched["qty_if_held_to_0_5E"]["spot"]) == Fraction(1189, 1000)
    assert number(matched["qty_if_held_to_0_5E"]["perp"]) == Fraction(1189, 1000)
    assert number(matched["matched"]) == Fraction(1189, 1000)
    assert Fraction(50_000) / (1 + Fraction(1, 1000)) / 42_000 // Fraction(1, 1000) == 1189
    assert capital.matched_quantity == number(matched["matched"])
    assert capital.budget_total == Fraction(115, 100) * 100000
    assert capital.deployed_spot_notional == Fraction(1189, 1000) * 42000
    assert capital.deployed_perp_notional == Fraction(1189, 1000) * 42000
    assert capital.collateral_multiple == Fraction(13, 10)
    assert capital.budget_denominator == number(doc["committed_capital"]["total"])


def test_carry_adverse_move_stress(fixture_world: FixtureWorld) -> None:
    """[G p.19]/PD16 v2: a 30 % adverse move leaves the short leg's own collateral intact."""
    doc = document("05_carry.yaml")
    stress = doc["adverse_move_stress"]
    matched = number(doc["matched_quantity"]["matched"])
    entry = Fraction(str(doc["matched_quantity"]["perp_price_at_entry"]))
    adverse = Fraction(str(stress["adverse_price"]))
    outcome = risk_policy.adverse_move(
        matched_quantity=matched,
        entry_price=entry,
        move_fraction=adverse / entry - 1,
        collateral=Fraction(str(doc["committed_capital"]["derivative_collateral"]["decimal"])),
    )
    assert outcome.price_move == number(stress["price_move"])
    assert outcome.short_leg_pnl == number(stress["short_leg_loss"])
    assert outcome.collateral_after == number(stress["collateral_after"])
    assert outcome.survives is True
    assert outcome.margin_surplus_after > 0
    assert "NONE" in str(stress["transfers_from_spot_account"])


def test_carry_spot_convention(fixture_world: FixtureWorld, parameters: Any) -> None:
    """The spot leg's convention: cash pays the notional and the equity is cash plus q.mark."""
    result = run(fixture_world, parameters, "s5_carry_spot_A")
    entry = result.events[1]
    assert entry.kind == "spot_fill"
    notional = abs(entry.extra["qty"]) * entry.extra["fill_price"]
    assert entry.wallet == Fraction(50000) - notional - entry.extra["fee"]
    mark = Fraction(entry.marks[entry.instrument_id])
    assert entry.equity == entry.wallet + entry.extra["qty"] * mark


# ------------------------------------------------------------------------------ 06 boundary/prefix
def test_boundary_pair_one_millisecond(fixture_world: FixtureWorld, parameters: Any) -> None:
    """``06``: the last millisecond of a bar is available at the next instant, +1 ms is not."""
    doc = document("06_boundary_prefix.yaml")
    world = fixture_world.world
    instrument_id = "binance_usdm:AAAUSDT"
    decision = parse_instant(str(doc["decision_instant"]))
    for case_key, shift in (
        ("case_a_base_world", 0),
        ("case_b_one_millisecond_shift", 1),
    ):
        case = doc[case_key]
        variant = _shifted_world(world, shift)
        bars = [bar for bar in variant.bars_of(instrument_id) if bar.close_time_utc < decision]
        last = bars[-1]
        assert variant.hour_of(last.open_time_utc) == int(case["last_available_bar_hour"])
        assert stamp(last.close_time_utc) == case["last_available_bar_close_time"]
        day_start = parse_instant(f"{case['derived_daily_date']}T00:00:00.000Z")
        daily = variant.derived_daily_bar(instrument_id, day_start)
        assert daily.complete is bool(case["derived_daily_complete_24_of_24"])
        assert daily.close == Fraction(str(case["derived_daily_close"]))
        assert daily.hours_present == int(case["derived_daily_available_hours"])
        # the settlement mark is robust to the shift under D98 and not under the D86 reading
        assert variant.mark_open_at(instrument_id, decision) == Fraction(
            str(case["settlement_mark"])
        )
        previous = variant.last_completed_mark_bar(instrument_id, decision)
        assert previous is not None
        assert previous.mark_close == Fraction(
            str(case["settlement_mark_alternative_prev_bar_close"])
        )
        assert len(variant.funding_events_before(instrument_id, decision)) == int(
            case["funding_rows_before"]
        )


def test_prefix_probe_identical_reads(fixture_world: FixtureWorld, parameters: Any) -> None:
    """[G p.27]: the full, truncated and extreme-perturbed inputs give identical reads."""
    doc = document("06_boundary_prefix.yaml")
    probe = doc["prefix_probe"]
    instant = parse_instant(str(probe["instant"]))
    world = fixture_world.world
    variants = {
        "full": world,
        "truncated": _truncated_world(world, instant),
        "perturbed": _perturbed_world(world, instant),
    }
    reads = {name: _prefix_read(variant, instant) for name, variant in variants.items()}
    assert reads["full"] == reads["truncated"] == reads["perturbed"]
    expected = probe["values"]
    assert reads["full"]["last_available_bar_hour"] == int(expected["last_available_bar_hour"])
    assert (
        reads["full"]["last_available_bar_close_time"]
        == (expected["last_available_bar_close_time"])
    )
    assert reads["full"]["derived_daily_date"] == expected["derived_daily_date"]
    assert reads["full"]["derived_daily_complete"] is bool(
        expected["derived_daily_complete_24_of_24"]
    )
    assert reads["full"]["derived_daily_hours"] == int(expected["derived_daily_available_hours"])
    assert reads["full"]["derived_daily_close"] == Fraction(str(expected["derived_daily_close"]))
    assert reads["full"]["derived_daily_close_time"] == expected["derived_daily_close_time"]
    assert reads["full"]["settlement_mark"] == Fraction(str(expected["settlement_mark"]))
    assert reads["full"]["settlement_mark_alternative"] == Fraction(
        str(expected["settlement_mark_alternative_prev_bar_close"])
    )
    assert reads["full"]["funding_rows_before"] == int(expected["funding_rows_before"])
    assert reads["full"]["median_quote_volume"] == number(expected["median_hourly_quote_volume"])


def _shifted_world(world: MarketWorld, milliseconds: int) -> MarketWorld:
    """The world with one bar's close_time shifted by ``milliseconds`` (the +1 ms boundary pair)."""
    if milliseconds == 0:
        return world
    target = parse_instant("2026-08-29T23:00:00.000Z")
    delta = timedelta(milliseconds=milliseconds)
    bars: dict[str, list[Bar]] = {}
    for instrument_id, term in world.terms.items():
        rows = []
        for bar in world.bars_of(instrument_id):
            if term.symbol == "AAAUSDT" and bar.open_time_utc == target:
                rows.append(dataclasses.replace(bar, close_time_utc=bar.close_time_utc + delta))
            else:
                rows.append(bar)
        bars[instrument_id] = rows
    # the same shift on the mark bar of that hour: the pair must move the whole hour boundary
    marks = {
        instrument_id: [
            dataclasses.replace(mark, close_time_utc=mark.close_time_utc + delta)
            if term.symbol == "AAAUSDT" and mark.open_time_utc == target
            else mark
            for mark in world.mark_bars_of(instrument_id)
        ]
        for instrument_id, term in world.terms.items()
    }
    return _world_like(world, bars=bars, marks=marks, funding=None)


def _truncated_world(world: MarketWorld, instant: Any) -> MarketWorld:
    """The prefix world: every observation *after* ``instant`` is absent.

    The bar that OPENS at the instant stays, because the venue reads its open at that instant ([G
    p.17] "the bar's open is known at the settlement instant"); the completed-bar reads
    (``close_time < instant``) still exclude it. A funding row due at the instant also stays — it is
    due there (the fixture's own probe, ``verify_oracle.patched(truncate_h=...)``).
    """
    bars = {
        instrument_id: [bar for bar in world.bars_of(instrument_id) if bar.open_time_utc <= instant]
        for instrument_id in world.terms
    }
    marks = {
        instrument_id: [
            mark for mark in world.mark_bars_of(instrument_id) if mark.open_time_utc <= instant
        ]
        for instrument_id in world.terms
    }
    funding = {
        instrument_id: [
            row for row in world.funding_rows_of(instrument_id) if row.calc_time_utc <= instant
        ]
        for instrument_id in world.terms
    }
    return _world_like(world, bars=bars, marks=marks, funding=funding)


def _perturbed_world(world: MarketWorld, instant: Any) -> MarketWorld:
    """The world with every observation strictly *after* ``instant`` replaced by extreme values.

    The bar opening at the instant is data AT it and is not perturbed (the fixture oracle's
    ``patched(extreme_after_h=...)``).
    """

    def extreme_bar(bar: Bar) -> Bar:
        if bar.open_time_utc <= instant:
            return bar
        return dataclasses.replace(
            bar,
            open=bar.open * 100,
            high=bar.high * 100,
            low=bar.low * 100,
            close=bar.close * 100,
            volume=bar.volume * 1000,
            quote_volume=bar.quote_volume * 1000,
        )

    def extreme_mark(mark: MarkBar) -> MarkBar:
        if mark.open_time_utc <= instant:
            return mark
        return dataclasses.replace(
            mark, mark_open=mark.mark_open * 100, mark_close=mark.mark_close * 100
        )

    def extreme_funding(row: FundingEvent) -> FundingEvent:
        if row.calc_time_utc <= instant:
            return row
        return dataclasses.replace(row, rate_decimal=row.rate_decimal * 1000)

    bars = {
        instrument_id: [extreme_bar(bar) for bar in world.bars_of(instrument_id)]
        for instrument_id in world.terms
    }
    marks = {
        instrument_id: [extreme_mark(mark) for mark in world.mark_bars_of(instrument_id)]
        for instrument_id in world.terms
    }
    funding = {
        instrument_id: [extreme_funding(row) for row in world.funding_rows_of(instrument_id)]
        for instrument_id in world.terms
    }
    return _world_like(world, bars=bars, marks=marks, funding=funding)


def _world_like(
    world: MarketWorld,
    *,
    bars: Mapping[str, Sequence[Bar]] | None,
    marks: Mapping[str, Sequence[MarkBar]] | None,
    funding: Mapping[str, Sequence[FundingEvent]] | None,
) -> MarketWorld:
    """A world of the same instruments with replaced observation series."""
    return MarketWorld(
        instruments=world.terms,
        bars=bars if bars is not None else {i: world.bars_of(i) for i in world.terms},
        marks=marks if marks is not None else {i: world.mark_bars_of(i) for i in world.terms},
        funding=funding
        if funding is not None
        else {i: world.funding_rows_of(i) for i in world.terms},
        epoch_start_utc=world.epoch_start_utc,
    )


def _prefix_read(world: MarketWorld, instant: Any) -> dict[str, Any]:
    """The read of the prefix probe, formed from completed observations only."""
    instrument_id = "binance_usdm:AAAUSDT"
    completed = [bar for bar in world.bars_of(instrument_id) if bar.close_time_utc < instant]
    last = completed[-1]
    day_start = instant - timedelta(days=1)
    daily = world.derived_daily_bar(instrument_id, day_start)
    previous = world.last_completed_mark_bar(instrument_id, instant)
    return {
        "last_available_bar_hour": world.hour_of(last.open_time_utc),
        "last_available_bar_close_time": stamp(last.close_time_utc),
        "derived_daily_date": day_start.strftime("%Y-%m-%d"),
        "derived_daily_complete": daily.complete,
        "derived_daily_hours": daily.hours_present,
        "derived_daily_close": daily.close,
        "derived_daily_close_time": (
            None if daily.close_time_utc is None else stamp(daily.close_time_utc)
        ),
        "settlement_mark": world.mark_open_at(instrument_id, instant),
        "settlement_mark_alternative": None if previous is None else previous.mark_close,
        "funding_rows_before": len(world.funding_events_before(instrument_id, instant)),
        "median_quote_volume": world.median_hourly_quote_volume(instrument_id, instant, 720),
    }


# ------------------------------------------------------------------------------- 07 parity ledger
def test_parity_ledger_events_and_tolerance(
    fixture_world: FixtureWorld, parameters: Any, by_id: dict[str, str]
) -> None:
    """``07``: the parity-shaped ledger and the PD13 v2 tolerance arithmetic it publishes."""
    doc = document("07_parity_ledger.yaml")
    result = run(fixture_world, parameters, "p7_parity")
    problems = check_events(doc["events"], result.events, by_id=by_id, label="p7_parity")
    assert not problems, "\n".join(problems)
    sizing = doc["sizing"]
    filled = number(sizing["filled_notional"])
    assert filled == Fraction(7692307, 1000) * Fraction(str(sizing["reference_price"]))
    tolerance = ParityTolerance.from_parameters(parameters)
    assert tolerance.small_fixture_cash_abs_usd == Fraction(1, 100)
    assert tolerance.total_cap_bp == Fraction(1)
    world = fixture_world.world
    lot_steps = {i: term.lot_step for i, term in world.terms.items()}
    total_bounds = Fraction(0)
    for event, row in zip(result.events, doc["pd13_v2_tolerance"]["per_event"], strict=True):
        two_lot = lot_step_notional_2x(
            instrument_id=event.instrument_id,
            held=event.positions,
            marks=event.marks,
            lot_steps=lot_steps,
            ledger_instruments=("binance_usdm:EEEUSDT",),
        )
        assert two_lot == number(row["lot_step_notional_2x"])
        bound = max(tolerance.small_fixture_cash_abs_usd, two_lot)
        assert bound == number(row["bound"])
        total_bounds += bound
    published = doc["pd13_v2_tolerance"]
    assert total_bounds == number(published["total_of_per_event_bounds"])
    mean_equity = sum((event.equity for event in result.events), Fraction(0)) / len(result.events)
    assert mean_equity == number(published["mean_account_equity"])
    cap = tolerance.materiality_cap(mean_equity)
    assert cap == number(published["materiality_cap"])
    assert min(total_bounds, cap) == number(published["applied_total_tolerance"])
    # the per-instrument regime table: both branches of max($0.01, 2 x lot-step notional)
    for symbol, row in doc["tolerance_regime_by_instrument"].items():
        price = Fraction(str(row["price_at_decision"]))
        two_lot = lot_step_notional_2x(
            instrument_id=None,
            held={},
            marks={symbol: price},
            lot_steps={term.symbol: term.lot_step for term in world.terms.values()},
            ledger_instruments=(symbol,),
        )
        assert two_lot == number(row["two_lot_step_notional"])
        assert max(tolerance.small_fixture_cash_abs_usd, two_lot) == number(row["per_event_bound"])


def test_parity_ledger_tolerance_failures_raise() -> None:
    """PD13 v2: an unexplained residual blocks; a declared-rounding residual within bound passes."""
    from aiquant.crypto.ledger.parity import parity_sample

    tolerance = ParityTolerance(
        small_fixture_cash_abs_usd=Fraction(1, 100), total_cap_bp=Fraction(1)
    )
    common: dict[str, Any] = {
        "time_utc": parse_instant("2026-08-30T00:00:00.000Z"),
        "kind": "mark",
        "instrument_id": None,
        "lot_steps": {"binance_usdm:EEEUSDT": Fraction(1, 1000)},
        "marks": {"binance_usdm:EEEUSDT": Fraction(13, 5)},
        "ledger_instruments": ("binance_usdm:EEEUSDT",),
        "held": {},
        "rounding_applied": False,
    }
    reference = parity_sample(
        index=0, fields={"equity": Fraction(100000), "wallet": Fraction(100000)}, **common
    )
    drifting = parity_sample(
        index=0,
        fields={"equity": Fraction(100000) + Fraction(1, 10), "wallet": Fraction(100000)},
        **common,
    )
    report = evaluate_parity([reference], [drifting], tolerance=tolerance, small_fixture=True)
    assert report.events[0].bound == Fraction(1, 100)
    assert report.largest_single_event_residual == Fraction(1, 10)
    assert report.passed is False
    with pytest.raises(ParityBlockedError, match="unexplained residual blocks promotion"):
        check_parity(report)
    # the same event flagged as a declared rounding event still blocks here: the TOTAL residual
    # exceeds the applied total tolerance of a one-event ledger (PD13 v2's total rule)
    rounding = dataclasses.replace(drifting, rounding_applied=True)
    report_rounding = evaluate_parity(
        [reference], [rounding], tolerance=tolerance, small_fixture=True
    )
    assert report_rounding.passed is False
    assert report_rounding.events[0].detail.startswith("above bound, declared rounding")
    assert any("applied total tolerance" in message for message in report_rounding.blocking)
    # on a long ledger a declared-rounding residual above its bound sits inside the total tolerance
    ledger = [
        parity_sample(
            index=index,
            fields={"equity": Fraction(100000), "wallet": Fraction(100000)},
            **common,
        )
        for index in range(1000)
    ]
    one_rounding = [
        (
            dataclasses.replace(
                sample,
                fields={"equity": Fraction(100000) + Fraction(1, 50), "wallet": Fraction(100000)},
                rounding_applied=True,
            )
            if sample.index == 0
            else sample
        )
        for sample in ledger
    ]
    report_declared = evaluate_parity(
        ledger, one_rounding, tolerance=tolerance, small_fixture=False
    )
    assert report_declared.events[0].residual == Fraction(1, 50)
    assert report_declared.events[0].bound == Fraction(1, 100)
    assert report_declared.applied_total_tolerance == Fraction(10)
    assert report_declared.passed is True
    # the identical spread WITHOUT the rounding flag is unexplained and blocks
    one_unexplained = [
        dataclasses.replace(sample, rounding_applied=False) for sample in one_rounding
    ]
    blocked_event = evaluate_parity(
        ledger, one_unexplained, tolerance=tolerance, small_fixture=False
    )
    assert blocked_event.passed is False
    with pytest.raises(ParityBlockedError, match="unexplained residual blocks promotion"):
        check_parity(blocked_event)
    # the PD13 v2 regime uses 2 x lot-step notional when it exceeds the $0.01 floor
    larger = parity_sample(
        index=0,
        fields={"equity": Fraction(100000), "wallet": Fraction(100000)},
        **{
            **common,
            "lot_steps": {"binance_usdm:AAAUSDT": Fraction(1, 1000)},
            "marks": {"binance_usdm:AAAUSDT": Fraction(42000)},
            "ledger_instruments": ("binance_usdm:AAAUSDT",),
        },
    )
    assert larger.lot_step_notional_2x == Fraction(84)
    assert tolerance.per_event_bound(lot_step_notional_2x=Fraction(84), small_fixture=False) == 84
    assert tolerance.per_event_bound(lot_step_notional_2x=Fraction(0), small_fixture=False) == (
        Fraction(1, 100)
    )
    # the materiality cap binds on a long ledger: 1,000 x $0.01 bounds against 1 bp of 10,000
    many = [
        parity_sample(
            index=index,
            fields={"equity": Fraction(10000), "wallet": Fraction(10000)},
            **common,
        )
        for index in range(1000)
    ]
    cap = tolerance.materiality_cap(Fraction(10000))
    assert cap == Fraction(1)
    report_many = evaluate_parity(many, many, tolerance=tolerance, small_fixture=False)
    assert report_many.sum_of_per_event_bounds == Fraction(10)
    assert report_many.applied_total_tolerance == cap
    assert check_parity(report_many).passed is True
    # the same totals with a $0.50 residual over the applied tolerance block regardless
    shifted = [
        dataclasses.replace(
            sample, fields={"equity": Fraction(10000) + Fraction(1, 2), "wallet": Fraction(10000)}
        )
        if sample.index == 0
        else sample
        for sample in many
    ]
    blocked = evaluate_parity(many, shifted, tolerance=tolerance, small_fixture=False)
    assert blocked.passed is False
    with pytest.raises(ParityBlockedError, match="unexplained residual blocks promotion"):
        check_parity(blocked)
    # a residual that is small per event but large in total trips the total tolerance alone
    spread = [
        dataclasses.replace(
            sample,
            fields={
                "equity": Fraction(10000) + Fraction(1, 100),
                "wallet": Fraction(10000),
            },
            rounding_applied=True,
        )
        for sample in many
    ]
    total_blocked = evaluate_parity(many, spread, tolerance=tolerance, small_fixture=False)
    assert total_blocked.total_residual == Fraction(10)
    assert total_blocked.applied_total_tolerance == Fraction(1)
    assert total_blocked.passed is False
    with pytest.raises(ParityBlockedError, match="applied total tolerance"):
        check_parity(total_blocked)


# ------------------------------------------------------------------- slow vs fast parity (all runs)
def test_slow_vs_fast_parity_every_program(fixture_world: FixtureWorld, parameters: Any) -> None:
    """[G p.19]: every declared program reconciles apart from declared rounding."""
    tolerance = ParityTolerance.from_parameters(parameters)
    largest_overall = Fraction(0)
    for program_id in sorted(fixture_world.programs):
        _reference, report, problems = ledger_cli.run_and_check(
            world=fixture_world.world,
            program=fixture_world.program(program_id),
            parameters=parameters,
            tolerance=tolerance,
        )
        assert not problems, f"{program_id}: {problems}"
        assert report.passed
        assert report.largest_single_event_residual <= report.applied_total_tolerance
        assert abs(report.decomposition.unexplained) <= report.applied_total_tolerance
        largest_overall = max(largest_overall, report.largest_single_event_residual)
    assert largest_overall <= Fraction(1, 100)


def test_slow_vs_fast_parity_publishes_largest_residual(
    fixture_world: FixtureWorld, parameters: Any
) -> None:
    """The PD13 v2 record publishes the largest single-event residual and the applied tolerance."""
    tolerance = ParityTolerance.from_parameters(parameters)
    program_id = "p7_parity"
    reference, report, problems = ledger_cli.run_and_check(
        world=fixture_world.world,
        program=fixture_world.program(program_id),
        parameters=parameters,
        tolerance=tolerance,
    )
    assert not problems
    assert report.regime == "small_fixture"
    assert report.largest_single_event_index is not None
    assert report.applied_total_tolerance == min(
        report.sum_of_per_event_bounds, report.materiality_cap
    )
    assert report.applied_total_tolerance == number(
        document("07_parity_ledger.yaml")["pd13_v2_tolerance"]["applied_total_tolerance"]
    )
    assert report.events[0].bound == Fraction(1, 100)
    # the fastest engine's own identity residual stays far inside the frozen $0.01
    fast = fast_engine.run_program_fast(
        world=fixture_world.world,
        program=fixture_world.program(program_id),
        parameters=parameters,
    )
    assert fast.max_abs_residual < 1e-9
    assert len(fast.events) == len(reference.events)
    # the difference decomposition names every [G p.19] component
    assert set(report.decomposition.as_mapping()) == {
        "timing",
        "fills",
        "rounding",
        "costs",
        "margin_events",
        "unexplained",
        "total",
    }


def test_engines_agree_on_fill_lists(fixture_world: FixtureWorld, parameters: Any) -> None:
    """The two implementations size the rebalance independently and fill the same quantities."""
    for program_id in ("s4_rebalance", "p7_parity"):
        program = fixture_world.program(program_id)
        reference = slow.run_program(
            world=fixture_world.world, program=program, parameters=parameters
        )
        fast = fast_engine.run_program_fast(
            world=fixture_world.world, program=program, parameters=parameters
        )
        reference_fills = [
            (event.instrument_id, Fraction(event.extra["qty"]))
            for event in reference.events
            if event.kind == "fill"
        ]
        fast_fills = [
            (event.instrument_id, Fraction(event.extra["qty"]))
            for event in fast.events
            if event.kind == "fill"
        ]
        assert [name for name, _ in reference_fills] == [name for name, _ in fast_fills], program_id
        lot_steps = {i: term.lot_step for i, term in fixture_world.world.terms.items()}
        for (instrument_id, expected), (_, produced) in zip(
            reference_fills, fast_fills, strict=True
        ):
            # the two independent sizing pipelines must land on the same lot: the float engine's
            # quantity differs from the exact one by float64 noise, never by a lot step (PD9)
            assert abs(produced - expected) < lot_steps[instrument_id], (
                f"{program_id}: {instrument_id} fast quantity {produced} is more than one lot "
                f"({lot_steps[instrument_id]}) from the reference's {expected}"
            )


# ---------------------------------------------------------------------------------- reproducibility
def test_reference_run_is_deterministic(fixture_world: FixtureWorld, parameters: Any) -> None:
    """Two runs of the same inputs give identical canonical output (no clock, no randomness)."""
    program = fixture_world.program("s4_rebalance")
    first = run(fixture_world, parameters, "s4_rebalance")
    second = slow.run_program(world=fixture_world.world, program=program, parameters=parameters)
    assert first.events == second.events
    assert first.final_equity == second.final_equity
    assert first.rejections == second.rejections


def test_ledger_cli_hash_is_stable() -> None:
    """``python -m aiquant.crypto.ledger_cli --fixture pb3`` twice: identical hashes and OVERALL."""
    first = _cli_output()
    second = _cli_output()
    assert first == second
    lines = [line for line in first.splitlines() if "  " in line and not line.startswith("    ")]
    assert lines[-1].startswith("OVERALL  ")
    digests = [line.split()[1] for line in lines[:-1]]
    assert all(len(digest) == 64 for digest in digests)
    assert all(set(digest) <= set("0123456789abcdef") for digest in digests)
    assert len(digests) == 15
    # the carry's spot leg is the same sequence in all three variants, so its hash repeats: an
    # identical sequence must give an identical hash, and different sequences must differ
    labels = [line.split()[0] for line in lines[:-1]]
    for left, right in (("s5_carry_spot_A", "s5_carry_spot_B"), ("s1_long", "s2_short")):
        first = digests[labels.index(left)]
        second = digests[labels.index(right)]
        assert first == second if left.startswith("s5_carry_spot") else first != second


def _cli_output() -> str:
    """Run the ledger CLI in-process and return its stdout (stderr is discarded)."""
    buffer = io.StringIO()
    with redirect_stdout(buffer), redirect_stderr(io.StringIO()):
        status = ledger_cli.main(
            ["--fixture", "pb3", "--fixture-dir", str(FIXTURE_DIR), "--spec", str(SPEC_PATH)]
        )
    assert status == 0
    return buffer.getvalue()


def test_manifest_hash_matches_files() -> None:
    """The manifest guard is exercised by construction, and the digest file is itself listed."""
    entries = {
        line.split(maxsplit=1)[1].strip(): line.split(maxsplit=1)[0]
        for line in MANIFEST.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    for name, digest in entries.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest
    assert "verify_oracle.py" in entries
    assert "SCHEMA.md" in entries


def test_program_instruments_helper() -> None:
    """The parity bound's ledger-instrument set comes from the program's own declarations."""
    program = load_fixture_world(FIXTURE_DIR).program("s5_carry_perp_A")
    assert _program_instruments(program) == {"binance_usdm:AAAUSDT"}
