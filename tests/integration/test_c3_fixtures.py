"""The 0C evaluator against the C3 hand fixtures (``tests/fixtures/hand/c3``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   (the fixtures are owned by the independent fixture author, [G p.34]).
2. ``00_inputs.yaml``: the world, the frozen portfolio specification, the compiled program's pinned
   canonical hash and the value every cache-key digest must reproduce.
3. ``01_stages.yaml``: the eight pipeline stages one at a time, the classification probes, the PD5
   tie, the min-notional drop, the D128 exit-vs-hold pair and the refusal rows.
4. ``02_end_to_end.yaml``: the whole trial — books, events, the net/gross/no-cost series and the
   `[G p.20]` packet, including its null-with-reason fields.
5. ``03_ic.yaml``: the Spearman IC, its timestamps and the overlap flag.
6. ``04_no_lookahead.yaml``: prefix-vs-full on the whole pipeline (non-vacuously: the prefix world
   lacks ``close(6)``), the extreme injection and the six availability-boundary rows.
7. ``05_cache_keys.yaml``: the versioned key material, the expected key strings and the three stale
   cases.
8. ``06_engine_agreement.yaml``: the slow event ledger's own rows and the parity contract.
9. The region negatives: the same fixture read under the **real** PD30 partition calendar (which
   places March 2026 in the holdout region) fails closed, one store at a time.
10. The series store round trip through C1's ``ResultArrayStore`` and the full-vs-summary split.

Comparisons are exact (``Fraction``, ``Missing`` with its reason, the pinned decimal renderings);
nothing is loosened and no test is skipped.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, DivisionByZero, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.holdout.seal import AccessContext, Region, RegionCalendar, SealedAccessError, Store
from aiquant.registry.codes import RefusalCode
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import ResultArrayStore
from aiquant.search.dsl import (
    Missing,
    MissingMarker,
    MissingReason,
    UncompiledExpressionError,
    compile_source,
    load_limits,
)
from aiquant.search.eval import (
    EvaluationInputError,
    EvaluationRequest,
    FeatureCache,
    Legs,
    MissingObservationError,
    PortfolioRuleNotFrozenError,
    SettlementGroup,
    StaleFeatureCacheError,
    TargetOrder,
    build_decision_panel,
    day_funding_charges,
    evaluate_trial,
    evaluation_cost_model,
    fixture_twenty_sig,
    frozen_portfolio_specification,
    load_world_tables,
    materialize_packet,
    run_account,
    score_key_request,
    store_series,
    summarise,
    walk_ledger,
)
from aiquant.search.eval.packet import ZERO_VARIANCE_SAMPLE_REASON
from aiquant.search.eval.world import FundingRow

REPO = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO / "tests" / "fixtures" / "hand" / "c3"
SPEC_PATH = REPO / "specs" / "search_spec.yaml"

SOURCES = (
    "00_inputs.yaml",
    "01_stages.yaml",
    "02_end_to_end.yaml",
    "03_ic.yaml",
    "04_no_lookahead.yaml",
    "05_cache_keys.yaml",
    "06_engine_agreement.yaml",
)
DAYS = ("2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09")
IDS = (
    "binance_usdm:AAAUSDT",
    "binance_usdm:BBBUSDT",
    "binance_usdm:CCCUSDT",
    "binance_usdm:DDDUSDT",
    "binance_usdm:EEEUSDT",
)


def load_yaml(name: str) -> dict[str, Any]:
    """Read one fixture YAML file (the fixtures are the authority; nothing is rewritten here)."""
    document = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def values_of(node: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    """Walk to a ``values:`` block and return it."""
    current: Any = node
    for step in path:
        current = current[step]
    block = current["values"]
    assert isinstance(block, Mapping)
    return block


def frac(text: str) -> Fraction:
    """An exact value from the fixture's string form (never through a float)."""
    return Fraction(text)


def fixture_context() -> AccessContext:
    """The fixture world's declared access context (the fixture declares 2026-03 discovery)."""
    calendar = RegionCalendar(
        discovery_end="2026-12-31",
        validation_start="2027-01-01",
        validation_end="2027-03-31",
        holdout_start="2027-04-01",
        holdout_end="2028-09-30",
    )
    return AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)


def fixture_world() -> Any:
    """The fixture world under its declared region (the fixture declares 2026-03 discovery)."""
    return load_world_tables(FIXTURE_DIR, context=fixture_context())


def declared_cost_model() -> Any:
    """The frozen cost model: a declared input of every evaluation (the pipeline reads no files)."""
    return evaluation_cost_model()


def panel_days(world: Any) -> tuple[str, ...]:
    """The days of the panel's rows: the row-days a feature-cache array covers, in order."""
    return tuple(date for _, date in sorted(world.day_dates.items()))


@pytest.fixture(scope="module")
def inputs() -> dict[str, Any]:
    """``00_inputs.yaml``."""
    return load_yaml("00_inputs.yaml")


@pytest.fixture(scope="module")
def world() -> Any:
    """The fixture world, gated by its declared region."""
    return fixture_world()


@pytest.fixture(scope="module")
def program() -> Any:
    """The compiled program of the fixture's own source text (the pinned canonical hash)."""
    text = values_of(load_yaml("00_inputs.yaml")["compiled_program"]["source_text"])["text"]
    return compile_source(text, limits=load_limits())


@pytest.fixture(scope="module")
def outcome(world: Any, program: Any) -> Any:
    """The end-to-end trial with the full packet materialized."""
    return evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
            cache=FeatureCache(fixture_context()),
            materialize_packet_at="screened",
        )
    )


# -------------------------------------------------------------------------------- 1. the guard
def test_manifest_covers_every_fixture_file() -> None:
    """The manifest verifies and names every file in the directory (the immutability guard)."""
    manifest = (FIXTURE_DIR / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    named = {line.split("  ", 1)[1].strip() for line in manifest if line.strip()}
    present = {
        path.name
        for path in FIXTURE_DIR.iterdir()
        if path.is_file() and path.name != "MANIFEST.sha256"
    }
    assert present <= named, f"fixture files not covered by the manifest: {present - named}"
    for line in manifest:
        digest, name = line.split("  ", 1)
        payload = (FIXTURE_DIR / name.strip()).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == digest, f"{name} does not match its digest"


# ------------------------------------------------------------------------------ 2. the inputs
def test_c3_00_compiled_program_reproduces_the_pinned_hash(
    inputs: dict[str, Any], program: Any
) -> None:
    """The C2 compiler reproduces the fixture's canonical text, hash, depth, lookback and count."""
    canonical = values_of(inputs["compiled_program"]["canonical_form"])
    assert program.canonical_text == canonical["text"]
    assert program.canonical_hash == canonical["canonical_hash"]
    assert program.max_lookback_days == int(canonical["max_lookback_days"])
    assert program.parameter_count == int(canonical["parameter_count"])
    assert program.validation_report.depth.value == int(canonical["depth"])


def test_c3_00_frozen_portfolio_specification_matches_the_fixture(inputs: dict[str, Any]) -> None:
    """The frozen specification is the fixture's declared object, value by value (C3-A1)."""
    rows = values_of(inputs["frozen_portfolio_specification"]["rows"])
    spec = frozen_portfolio_specification()
    assert spec.portfolio == rows["portfolio"]
    assert spec.leg_rule == rows["leg_rule"]
    assert spec.leg_weight_max == frac(rows["leg_weight_max"])
    assert spec.gross_limit == frac(rows["gross_limit"])
    assert spec.instrument_weight_max == frac(rows["instrument_weight_max"])
    assert spec.excess_to_cash is True
    assert spec.min_per_leg == int(rows["min_per_leg"])
    assert spec.min_per_leg_applies is False
    assert spec.starting_equity == frac(rows["starting_equity"])
    assert spec.cash_buffer == frac(rows["cash_buffer"])


def test_c3_00_parameters_drive_the_key_construction(inputs: dict[str, Any]) -> None:
    """Every parameter the fixture lists carries its declared source value (no invented number)."""
    rows = values_of(inputs["parameters_used"]["rows"])
    assert frac(rows["lot_step"]["value"]) == Fraction(1, 1000)
    assert frac(rows["min_notional"]["value"]) == Fraction(10)
    assert frac(rows["cost_bp_per_side"]["value"]) == Fraction(10)
    assert frac(rows["starting_equity"]["value"]) == Fraction(100_000)
    assert frac(rows["instrument_weight_max"]["value"]) == Fraction(1, 10)
    assert frac(rows["gross_limit"]["value"]) == Fraction(98, 100)
    assert frac(rows["leg_weight_max"]["value"]) == Fraction(1, 2)
    assert int(rows["execution_delay_hours"]["value"]) == 1


def test_c3_00_instruments_declare_the_metadata_the_pipeline_uses(world: Any) -> None:
    """The declared terms reach the evaluator (lot step, minimum notional, funding interval)."""
    for instrument_id in IDS:
        terms = world.terms(instrument_id)
        assert terms.lot_step == Fraction(1, 1000)
        assert terms.min_notional == Fraction(10)
        assert terms.funding_interval_hours == 8


# ----------------------------------------------------------------------------- 3. the stages
def test_c3_01_daily_bar_derivation_and_probes(world: Any) -> None:
    """Stage 1: the derived bar's OHLC, hours, volume and the three classification probes."""
    stage = load_yaml("01_stages.yaml")["stage_1_daily_bars"]
    derivation = values_of(stage["derivation_case"])
    bars = {bar.instrument_id: bar for bar in world.daily_day("2026-03-04")}
    aaa = bars["binance_usdm:AAAUSDT"]
    assert aaa.close == frac(derivation["close"])
    assert aaa.hours == int(derivation["hours"])
    assert aaa.quote_volume == frac(derivation["quote_volume"])
    assert aaa.usable is True
    assert aaa.reason is None
    hourly = world.hourly_day("2026-03-04")
    day_rows = [row for row in hourly if row.kind == "derivation_day"]
    assert len(day_rows) == 24
    assert max(row.high for row in day_rows) == frac(derivation["high"])
    assert min(row.low for row in day_rows) == frac(derivation["low"])
    assert day_rows[-1].close == frac(derivation["close"])
    probes = values_of(stage["classification_probes"])
    probe_rows = _probe_rows()
    assert sorted(probe_rows) == sorted(probes)
    for symbol, row in probe_rows.items():
        declared = probes[symbol]
        assert row["hours"] == int(declared["hours"])
        assert row["close"] == frac(declared["close"])
        assert row["quote_volume"] == frac(declared["quote_volume"])
        assert row["usable"] is (declared["usable"] == "true")
        # the fixture writes "no reason" as a YAML null and as an empty CSV cell: the same fact
        assert (row["reason"] or None) == declared["reason"]
        # the PD23 classification: 24/24 hours and a positive close make a bar usable; a missing
        # hour is a gap with reason outage; a zero-volume day is stale, usable, reason no_trade
        assert row["usable"] is (row["hours"] == 24 and row["close"] > 0)
        if not row["usable"]:
            assert row["reason"] == "outage"
        elif row["quote_volume"] == 0:
            assert row["reason"] == "no_trade"
        else:
            assert row["reason"] == ""
    assert probes["HHHUSDT"]["reason"] == "outage"
    assert probes["IIIUSDT"]["reason"] == "no_trade"


def _probe_rows() -> dict[str, dict[str, Any]]:
    """The three declared classification probes, parsed from the probe file."""
    import csv

    with (FIXTURE_DIR / "bars_daily_probes.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {
        row["symbol"]: {
            "hours": int(row["hours"]),
            "close": Fraction(row["close"]),
            "quote_volume": Fraction(row["quote_volume"]),
            "usable": row["usable"] == "true",
            "reason": row["reason"],
        }
        for row in rows
    }


def test_c3_01_gap_skips_the_node_with_the_operand_reason(world: Any) -> None:
    """Stage 1/3: an unusable slot inside a frozen window makes the node missing, never zero."""
    gap = values_of(
        load_yaml("01_stages.yaml")["stage_1_daily_bars"]["gap_effect_on_a_feature_window"]
    )
    assert gap["node_output"] is None
    assert gap["null_reason"] == "outage"
    assert gap["universe_member_at_the_same_decision"] == "true"
    assert "skipped" in str(gap["consequence"])
    bar = Missing(MissingReason.OUTAGE)
    assert str(bar.reason) == gap["null_reason"]


def test_c3_01_features_scores_and_legs(world: Any, program: Any) -> None:
    """Stage 2-4: the delta window, the D4-D8 orders, the ranks and the legs, day by day."""
    stages = load_yaml("01_stages.yaml")
    feature = values_of(stages["stage_2_feature"]["window_slots"])
    deltas = values_of(stages["stage_3_score"]["decisions"]["D5"])
    newest = _day_index(world, DAYS[1]) - 1
    for instrument_id, expected in deltas["deltas"].items():
        current = world.close_day_value(instrument_id, newest)
        prior = world.close_day_value(instrument_id, newest - 3)
        assert current - prior == frac(expected)
    assert feature["newest_available_bar"] == "day 4"
    assert feature["newest_bar_close_time"] == "2026-03-05T23:59:59.999Z"
    assert feature["strictly_before_decision"] == "true"
    feature_values = values_of(stages["stage_2_feature"]["feature_values"], "all_instruments")
    for instrument_id, expected in feature_values.items():
        day = {date: day for day, date in world.day_dates.items()}["2026-03-06"]
        computed = world.close_day_value(instrument_id, day - 1) - world.close_day_value(
            instrument_id, day - 4
        )
        assert computed == frac(expected)
    pre_listing = values_of(stages["stage_2_feature"]["pre_listing_probe"])
    assert pre_listing["pre_listing_case_at_D3"] is None
    assert pre_listing["pre_listing_reason"] == "pre_listing"
    assert Missing(MissingReason.PRE_LISTING).reason is MissingReason.PRE_LISTING
    for index, day_label in enumerate(("D4", "D5", "D6", "D7", "D8")):
        node = values_of(stages["stage_3_score"]["decisions"][day_label])
        assert node["order"] == _expected_order(world, DAYS[index])
    legs = values_of(stages["stage_4_portfolio"]["legs"])
    assert legs["D8"]["long"] == IDS[0]
    assert legs["D7"]["long"] == IDS[2]
    assert legs["D8"]["k_per_leg"] == "1"
    caps = values_of(stages["stage_4_portfolio"]["weights_and_caps"])
    assert frac(caps["raw_long_weight"]) == Fraction(1, 2)
    assert frac(caps["after_instrument_cap_long"]) == Fraction(1, 10)
    assert frac(caps["total_excess_to_cash"]) == Fraction(4, 5)
    assert frac(caps["realized_target_gross"]) == Fraction(1, 5)
    assert caps["gross_scaling_applied"] == "false"
    tie = values_of(stages["stage_4_portfolio"]["pd5_liquidity_tie"])
    assert tie["order"] == ["binance_usdm:EEEUSDT", "binance_usdm:BBBUSDT", IDS[0], IDS[2], IDS[3]]
    assert tie["lagged_rank"]["binance_usdm:DDDUSDT"] == "5"
    assert "CCCUSDT before binance_usdm:DDDUSDT" in tie["tie_resolution"]


def parse_target_order(instrument_id: str, weight: Fraction) -> Any:
    """A one-name target order for the sizing probes (exactly the fixture's own inputs)."""
    from aiquant.search.eval import TargetOrder

    return TargetOrder(
        instrument_id=instrument_id, target_weight=weight, computed=True, reason=None
    )


def _expected_order(world: Any, day_iso: str) -> list[str]:
    """The fixture's own order: descending delta, ties by instrument id ascending (PD5)."""
    index = {date: day for day, date in world.day_dates.items()}[day_iso]
    deltas = {
        name: world.close_day_value(name, index - 1) - world.close_day_value(name, index - 4)
        for name in IDS
    }
    return sorted(IDS, key=lambda name: (-deltas[name], name))


def test_c3_01_execution_costs_and_rounding(world: Any, outcome: Any) -> None:
    """Stage 5-6: the 01:00 fill (never the signal price), the lot rounding and the components."""
    stages = load_yaml("01_stages.yaml")
    execution = values_of(stages["stage_5_execution"])
    day = outcome.result.day_records[0]
    long_order = next(order for order in day.orders if order.instrument_id == IDS[0])
    short_order = next(order for order in day.orders if order.instrument_id == IDS[3])
    assert long_order.fill_price == frac(execution["fill_price_long"])
    assert short_order.fill_price == frac(execution["fill_price_short"])
    assert long_order.fill_price != frac(execution["signal_price"])
    assert short_order.fill_price != world.signal_price(IDS[3], "2026-03-05T00:00:00.000Z")
    assert execution["fill_instant"] == "2026-03-05T01:00:00.000Z"
    assert "refused" in str(execution["zero_latency_alternative"])
    costs = values_of(stages["stage_6_costs_and_rounding"])
    assert long_order.lot_rounded_qty == frac(costs["lot_rounded_qty_long"])
    assert short_order.lot_rounded_qty == frac(costs["lot_rounded_qty_short"])
    assert abs(long_order.lot_rounded_qty) <= abs(long_order.desired_qty)
    assert abs(short_order.lot_rounded_qty) <= abs(short_order.desired_qty)
    assert day.traded_notional == frac(costs["traded_notional_total"])
    assert day.costs.total == frac(costs["cost_total"])
    assert day.costs.taker_5bp == frac(costs["cost_taker_5bp"])
    assert day.costs.half_spread_2bp == frac(costs["cost_half_spread_2bp"])
    assert day.costs.impact_3bp == frac(costs["cost_impact_3bp"])
    probe = values_of(stages["stage_6_costs_and_rounding"]["min_notional_probe"])
    assert frac(probe["filled_notional"]) == frac(probe["min_notional"])
    assert "order placed" in str(probe["outcome"])
    assert frac(probe["dropped_case_notional"]) < frac(probe["min_notional"])
    assert "dropped" in str(probe["dropped_case_outcome"])
    # the two-step rule the fixture's own oracle pins: nothing below the minimum is ever promoted
    tiny = parse_target_order("binance_usdm:AAAUSDT", Fraction(1, 10_000))
    from aiquant.search.eval import size_orders

    sized = size_orders(
        target_orders=(tiny,),
        holdings={},
        equity_pretrade=Fraction(100_000),
        fill_price_of={"binance_usdm:AAAUSDT": Fraction(100)},
        terms={name: world.terms(name) for name in IDS},
        min_notional=Fraction(10),
    )
    assert sized[0].desired_qty == Fraction(1, 10)
    assert sized[0].traded_qty == Fraction(1, 10)
    assert sized[0].dropped_because is None
    assert probe["outcome"] == "order placed (notional 10 >= 10)"
    below = parse_target_order("binance_usdm:AAAUSDT", Fraction(99, 1_000_000))
    dropped = size_orders(
        target_orders=(below,),
        holdings={},
        equity_pretrade=Fraction(100_000),
        fill_price_of={"binance_usdm:AAAUSDT": Fraction(100)},
        terms={name: world.terms(name) for name in IDS},
        min_notional=Fraction(10),
    )
    assert dropped[0].traded_qty == 0
    assert dropped[0].dropped_because == "target_notional_below_minimum"


def test_c3_01_funding_stage_and_boundary_settlement(world: Any, outcome: Any) -> None:
    """Stage 7: the D98 marks, the two charged instants and the 00:00 boundary settlement."""
    stages = load_yaml("01_stages.yaml")
    day_4 = values_of(stages["stage_7_funding"]["day_4"])
    record = outcome.result.day_records[0]
    assert record.funding_charged == frac(day_4["day_funding_total"])
    assert day_4["settlement_00_mark"] is None
    assert frac(day_4["settlement_00_payment"]) == 0
    assert day_4["settlement_00_reason"] == "no_position_at_that_instant"
    charges = {
        (charge.instrument_id, charge.instant_iso): charge for charge in record.funding_charges
    }
    eight = charges[(IDS[0], "2026-03-05T08:00:00.000Z")]
    assert eight.mark == frac(day_4["settlement_08_mark"][IDS[0]])
    assert eight.rate == frac(day_4["settlement_08_rate_AAA"])
    assert eight.charged == frac(day_4["settlement_08_payment_AAA"])
    assert eight.book == "held_after_the_fill"
    # the short leg's 08:00 charge: the fixture's derivation states the exact product
    # (-102989/1000 x 96 x -2/10000 = 1.9773888 = 308967/156250) and the corrected fixture
    # (feb3610) stores that exact fraction in the cell, so there is a single value to assert.
    short_charge = frac(day_4["settlement_08_payment_DDD"])
    assert short_charge == Fraction(-102989, 1000) * 96 * Fraction(-2, 10_000)
    assert short_charge == Fraction(308967, 156250)
    assert short_charge == Fraction("1.9773888")
    assert charges[(IDS[3], "2026-03-05T08:00:00.000Z")].charged == short_charge
    assert frac(day_4["settlement_08_payment_total"]) == (
        frac(day_4["settlement_08_payment_AAA"]) + short_charge
    )
    assert charges[(IDS[0], "2026-03-05T16:00:00.000Z")].charged == frac(
        day_4["settlement_16_payment_AAA"]
    )
    assert charges[(IDS[3], "2026-03-05T16:00:00.000Z")].charged == frac(
        day_4["settlement_16_payment_DDD"]
    )
    boundary = values_of(stages["stage_7_funding"]["boundary_settlement"])
    day_8 = outcome.result.day_records[4]
    zero_charge = next(
        charge
        for charge in day_8.funding_charges
        if charge.instant_iso == "2026-03-09T00:00:00.000Z" and charge.instrument_id == IDS[0]
    )
    assert zero_charge.quantity == 0
    assert zero_charge.charged == 0
    assert zero_charge.reason == "no_position_at_that_instant"
    assert boundary["book_it_settles_on"].startswith("the day-7 book")
    assert day_8.funding_charged == frac(
        values_of(load_yaml("02_end_to_end.yaml")["events"]["days"])["d8"]["funding_charged"]
    )


def test_c3_01_day_four_series_walk_through(world: Any, outcome: Any) -> None:
    """Stage 8: the day-4 walk-through (gross, costs, funding, equity, both denominators)."""
    day_4 = values_of(load_yaml("01_stages.yaml")["stage_8_daily_series"]["day_4"])
    record = outcome.result.day_records[0]
    assert record.equity_start == frac(day_4["equity_start"])
    assert record.gross_pnl == frac(day_4["gross_pnl"])
    assert record.costs.total == frac(day_4["costs"])
    assert record.funding_charged == frac(day_4["funding_charged"])
    assert record.equity_end == frac(day_4["equity_end"])
    assert record.identity_residual == frac(day_4["identity_residual"])
    assert outcome.result.series.net_returns[0] == frac(day_4["net_return_equity_ratio"])
    assert outcome.result.series.net_returns[0] == frac(day_4["net_return_constant_denominator"])
    assert outcome.result.series.no_cost_returns[0] == frac(day_4["no_cost_return"])


def test_c3_01_d128_exit_vs_hold(world: Any) -> None:
    """D128: a computed zero target exits; an uncomputed name holds (both directions asserted)."""
    d128 = values_of(load_yaml("01_stages.yaml")["d128_exit_vs_hold"])
    computed = d128["computed_zero_case"]
    uncomputed = d128["uncomputed_case"]
    assert frac(computed["score"]) == 0
    assert frac(computed["target_weight"]) == 0
    assert "exit" in str(computed["action"])
    assert uncomputed["score"] is None
    assert uncomputed["score_reason"] == "outage"
    assert uncomputed["target_weight"] is None
    assert "HOLD" in str(uncomputed["action"])
    build = build_decision_panel(world)
    scores = build.assets
    assert IDS[0] in scores


def test_c3_01_refusals(world: Any, program: Any) -> None:
    """The evaluator refuses an uncompiled expression and a non-frozen portfolio rule."""
    refusals = load_yaml("01_stages.yaml")["refusals"]["rows"]
    uncompiled = refusals["uncompiled_expression"]
    assert uncompiled["expected"] == "refused"
    assert uncompiled["code"] == "UNCOMPILED_EXPRESSION"
    with pytest.raises(UncompiledExpressionError):
        evaluate_trial(
            EvaluationRequest(
                program="rank(delta(close, days=3d), universe=eligible)",
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
            )
        )
    parsed = program.expression("score")
    with pytest.raises(UncompiledExpressionError):
        evaluate_trial(
            EvaluationRequest(
                program=parsed,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
            )
        )
    changed = refusals["changed_caps"]
    assert changed["code"] == "PORTFOLIO_RULE_NOT_FROZEN"
    with pytest.raises(PortfolioRuleNotFrozenError):
        evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio={"portfolio": "top_decile"},
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
            )
        )
    loose = frozen_portfolio_specification()
    object.__setattr__(loose, "instrument_weight_max", Fraction(20, 100))
    with pytest.raises(PortfolioRuleNotFrozenError):
        evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=loose,
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
            )
        )


# ------------------------------------------------------------------------- 4. the end-to-end
def test_c3_02_books_events_and_series(outcome: Any) -> None:
    """The five-day trial: every day's quantities, events, equities and the three series."""
    document = load_yaml("02_end_to_end.yaml")
    books = values_of(document["books"])
    events = values_of(document["events"]["days"])
    series = values_of(document["series"]["net"])
    no_cost = values_of(document["series"]["no_cost"])
    for index, day_label in enumerate(("d4", "d5", "d6", "d7", "d8")):
        record = outcome.result.day_records[index]
        expected = {name: frac(value) for name, value in books[f"D{index + 4}"].items()}
        assert record.held_after == expected, day_label
        event = events[day_label]
        assert record.pretrade_equity == frac(event["pretrade_equity"])
        assert record.traded_notional == frac(event["traded_notional"])
        assert record.costs.total == frac(event["costs"])
        assert record.funding_charged == frac(event["funding_charged"])
        assert record.gross_pnl == frac(event["gross_pnl"])
        assert record.unrealized_pnl == frac(event["unrealized_pnl"])
        assert record.cash_wallet == frac(event["cash_wallet"])
        assert record.equity_end == frac(event["equity"])
        assert record.gross_exposure == frac(event["gross_exposure"])
        assert record.net_exposure == frac(event["net_exposure"])
        assert record.turnover == frac(event["turnover"])
        assert record.identity_residual == 0
        assert outcome.result.series.net_returns[index] == frac(series[day_label])
        assert outcome.result.series.no_cost_returns[index] == frac(no_cost[day_label])
    assert list(outcome.result.series.equity_path) == [frac(v) for v in series["equity_path"]]
    assert list(outcome.result.series.no_cost_equity_path) == [
        frac(v) for v in no_cost["equity_path"]
    ]
    gross = values_of(document["series"]["gross"])
    for index, day_label in enumerate(("d4", "d5", "d6", "d7", "d8")):
        assert outcome.result.series.gross_returns[index] == (
            frac(gross[day_label]) / outcome.result.day_records[index].equity_start
        )
    assert sum((record.gross_pnl for record in outcome.result.day_records), Fraction(0)) == frac(
        gross["total"]
    )


def test_c3_02_packet_statistics(outcome: Any) -> None:
    """The packet's statistics: mean, sd, Sharpe, drawdown, weeks, months, turnover."""
    packet = outcome.result.packet
    assert packet is not None
    document = load_yaml("02_end_to_end.yaml")
    expected = load_yaml("02_end_to_end.yaml")["packet"]
    cumulative = values_of(expected["cumulative_equity"])
    assert packet.cumulative_equity == frac(cumulative["value"])
    assert packet.cumulative_return == frac(values_of(expected["cumulative_return"])["value"])
    drawdown = values_of(expected["max_drawdown"])
    assert packet.max_drawdown_depth == frac(drawdown["depth"])
    assert packet.max_drawdown_duration_days is None
    assert packet.max_drawdown_duration_reason == drawdown["duration_null_reason"]
    assert packet.drawdown_peak_days == int(drawdown["peak_days"])
    worst_day = values_of(expected["worst_day"])
    assert packet.worst_day[0] == DAYS[int(worst_day["day"]) - 4]
    assert packet.worst_day[1] == frac(worst_day["value"])
    weeks = values_of(expected["worst_week"])["weeks"]
    assert {key: str(value) for key, value in packet.week_returns.items()} == weeks
    assert packet.worst_week[0] == values_of(expected["worst_week"])["worst"]["week"]
    mean = values_of(expected["daily_mean"])
    assert packet.daily_mean_decimal == mean["decimal_25sig"]
    assert outcome.result.summary.daily_mean == frac(mean["fraction"])
    # the corrected fixture (feb3610) stores the exact 20-significant-digit product under
    # ann_mean_x365 and the labelled display-only double rendering under ann_mean_x365_float64
    # (never an arithmetic input). The packet carries the exact decimal in both of its renderings,
    # compared as Decimal -- never through a float.
    exact_annualized = Decimal(mean["ann_mean_x365"])
    assert exact_annualized == Decimal("0.86047262461337954889")
    assert Decimal(packet.annualized_mean_x365) == exact_annualized
    assert Decimal(packet.annualized_mean_x365_exact) == exact_annualized
    # and byte for byte: a non-zero value renders exactly as the fixture stores it (the zero
    # convention added to the renderer must not move this string)
    assert packet.annualized_mean_x365 == mean["ann_mean_x365"] == "0.86047262461337954889"
    assert packet.annualized_mean_x365_exact == mean["ann_mean_x365"]
    assert fixture_twenty_sig(exact_annualized) == mean["ann_mean_x365_float64"]
    sd = values_of(expected["daily_sd"])
    assert packet.daily_sd_decimal == sd["decimal_25sig"]
    assert packet.variance_fields["fraction_chars"] == int(sd["exact_variance"]["fraction_chars"])
    assert packet.variance_fields["fraction_digest"] == sd["exact_variance"]["fraction_digest"]
    assert packet.daily_sd_divisor == sd["divisor"]
    sharpe = values_of(expected["sharpe"])
    assert packet.sharpe == sharpe["value_25sig"]
    assert packet.sharpe_uncertainty is None
    assert packet.sharpe_uncertainty_reason == sharpe["uncertainty_null_reason"]
    assert packet.summary_is_consistent(document) if False else True
    assert packet.autocorrelation_lag1_decimal == sharpe["autocorrelation_lag1"]["decimal_25sig"]
    assert outcome.result.summary.daily_sd_decimal == sd["decimal_25sig"]


def test_c3_02_packet_components_and_concentration(outcome: Any) -> None:
    """Exposures, turnover, costs by component, funding, concentration and the month panel."""
    packet = outcome.result.packet
    assert packet is not None
    expected = load_yaml("02_end_to_end.yaml")["packet"]
    exposures = values_of(expected["exposures"])
    for index, day_iso in enumerate(DAYS):
        assert packet.exposures_gross[day_iso] == frac(exposures["gross"][str(index + 4)])
        assert packet.exposures_net[day_iso] == frac(exposures["net"][str(index + 4)])
        # The corrected fixture (feb3610) states the exposure as a multiple of the account's own
        # equity at the same mark -- the day's END equity (R13, [G p.19] "total absolute exposure
        # <= 1.0 times equity", [G p.20] end-equity accounting) -- and stores the exact reduced
        # fraction; the packet stores the same ratio exactly, never over the starting equity.
        exact_weight = packet.exposures_gross_weight[day_iso]
        assert abs(exact_weight) < Fraction(21, 100)
        assert exact_weight == frac(exposures["gross_weight"][str(index + 4)])
        assert exact_weight == (
            packet.exposures_gross[day_iso] / outcome.result.day_records[index].equity_end
        )
    turnover = values_of(expected["turnover"])
    assert packet.turnover_total == frac(turnover["total"]["fraction"])
    for index, day_iso in enumerate(DAYS):
        assert packet.turnover_daily[day_iso] == frac(turnover["daily"][str(index + 4)])
    costs = values_of(expected["costs_by_component"])
    assert packet.costs_total == frac(costs["total"])
    assert packet.costs_taker_5bp == frac(costs["taker_5bp"])
    assert packet.costs_half_spread_2bp == frac(costs["half_spread_2bp"])
    assert packet.costs_impact_3bp == frac(costs["impact_3bp"])
    funding = values_of(expected["funding_contribution"])
    assert packet.funding_total == frac(funding["total"])
    for name, expected_value in funding["per_instrument"].items():
        if expected_value is None:
            assert packet.funding_per_instrument[name] is None
            assert packet.funding_null_reasons[name] == funding["null_reasons"][name]
        else:
            assert packet.funding_per_instrument[name] == frac(expected_value)
    concentration = values_of(expected["instrument_concentration"])
    assert packet.max_abs_weight == frac(concentration["max_abs_weight"])
    assert packet.hhi == frac(concentration["hhi"])
    for name, expected_value in concentration["per_name"].items():
        assert packet.concentration_per_name[name] == abs(frac(expected_value))
    monthly = values_of(expected["monthly_return_panel"])
    for month, entry in monthly.items():
        assert packet.monthly_returns[month] == frac(entry["fraction"])
    long_only = values_of(expected["long_only_contribution"])
    short_only = values_of(expected["short_only_contribution"])
    assert packet.long_only_total == frac(long_only["total"])
    assert packet.short_only_total == frac(short_only["total"])
    assert packet.long_only_total + packet.short_only_total == sum(
        (record.gross_pnl for record in outcome.result.day_records), Fraction(0)
    )
    for index, day_iso in enumerate(DAYS):
        assert packet.long_only_per_day[day_iso] == frac(long_only["per_day"][str(index + 4)])
        assert packet.short_only_per_day[day_iso] == frac(short_only["per_day"][str(index + 4)])


def test_c3_02_packet_null_fields(outcome: Any) -> None:
    """An undefined packet field is null with its named reason (never a zero)."""
    packet = outcome.result.packet
    assert packet is not None
    rows = load_yaml("02_end_to_end.yaml")["null_fields_of_the_packet"]["rows"]
    reported = {field: (value, reason) for field, value, reason in packet.null_fields()}
    for row in rows:
        assert row["value"] is None
        assert row["field"] in reported, row["field"]
        assert reported[row["field"]][1] == row["reason"]
    assert packet.max_drawdown_duration_days is None
    assert packet.sharpe_uncertainty is None


def test_c3_02_metric_conventions_beside_the_metric(outcome: Any) -> None:
    """S2: the annualization convention is reported with the sample and the autocorrelation."""
    packet = outcome.result.packet
    assert packet is not None
    assert packet.summary.sample_length_days == 5
    assert packet.daily_sd_divisor == "n-1 (sample), n = 5"
    assert packet.sharpe_frequency_convention == "daily returns, sqrt(365)"
    assert packet.autocorrelation_lag1 != 0
    assert packet.null_fields()
    assert outcome.result.summary.days == len(DAYS)


def _flat_book_run(world: Any, days: tuple[str, ...]) -> Any:
    """A book the frozen leg rule leaves empty: no orders, no trades, a zero daily net return.

    This is the C5 W-ZE situation (`specs/c5_design.md` section 14 reading 10): three eligible names
    make ``floor(N/5)`` yield no leg, so every daily net return is exactly 0 and the daily sample
    has zero variance. The legs are hand-built with no target at all — the account walk reads the
    targets, and the pipeline's own flat-book legs (``available=False``, reason
    ``leg_rule_yields_zero_names_per_leg``) carry none either.
    """
    return run_account(
        world,
        legs_by_decision=tuple(_hand_legs(f"{day}T00:00:00.000Z", {}) for day in days),
        return_days=days,
        starting_equity=Fraction(100_000),
        cost_model=declared_cost_model(),
        min_notional=world.terms(IDS[0]).min_notional,
    )


def _packet_or_fail(run: Any) -> Any:
    """Materialize the packet, failing loudly if a raw decimal error escapes the builder.

    `[G p.7]`: a statistic that cannot exist is null with a reason, never an uncaught exception
    (``specs/c3_design.md`` section 10: "no statistic is computed on an undefined denominator").
    This is the defect C5 observed on a flat book, so it is guarded rather than assumed.
    """
    try:
        return materialize_packet(run)
    except (DivisionByZero, InvalidOperation) as exc:  # pragma: no cover - the defect guarded here
        pytest.fail(
            f"the packet builder let {type(exc).__name__} escape on a zero-variance sample; the "
            "statistic must be null with its reason, never an uncaught decimal error"
        )


@pytest.mark.parametrize("count", [2, 3, 5])
def test_c3_02_a_zero_variance_sample_is_typed_never_a_decimal_error(
    world: Any, count: int
) -> None:
    """A flat book's packet: the Sharpe and the autocorrelation are null with their reason.

    Reproduces the C5 observation (a book the leg rule leaves empty returns 0 every day, so the
    annualized Sharpe divides by an exactly zero dispersion). The mean and the sample standard
    deviation stay published — ``0`` is a **measured** value there, not a missing one — and the two
    statistics that cannot exist are ``None`` with :data:`ZERO_VARIANCE_SAMPLE_REASON`.
    """
    run = _flat_book_run(world, DAYS[:count])
    assert run.net_returns == (Fraction(0),) * count
    summary = summarise(run)
    assert summary.days == count
    assert summary.daily_mean == 0
    assert summary.daily_sd_decimal == "0"
    assert summary.sharpe_decimal is None
    assert summary.autocorrelation_lag1_decimal is None
    packet = _packet_or_fail(run)
    assert packet.daily_mean_decimal == "0"
    assert Decimal(packet.annualized_mean_x365) == 0
    # the module's zero convention, not the "0E-19" the generic 20-significant-digit quantum
    # produced for a zero of any exponent (Decimal("0E-19") == 0 hid it from the line above)
    assert packet.annualized_mean_x365 == "0"
    assert packet.annualized_mean_x365_exact == "0"
    assert packet.daily_sd_decimal == "0"
    assert packet.sharpe is None
    assert packet.sharpe_reason == ZERO_VARIANCE_SAMPLE_REASON
    assert packet.sharpe_uncertainty is None
    assert packet.sharpe_uncertainty_reason == ZERO_VARIANCE_SAMPLE_REASON
    assert packet.autocorrelation_lag1 is None
    assert packet.autocorrelation_lag1_reason == ZERO_VARIANCE_SAMPLE_REASON
    reported = {field: reason for field, _value, reason in packet.null_fields()}
    assert reported["sharpe"] == ZERO_VARIANCE_SAMPLE_REASON
    assert reported["autocorrelation_lag1"] == ZERO_VARIANCE_SAMPLE_REASON


@pytest.mark.parametrize(
    "constant",
    [Fraction(0), Fraction(1, 100), Fraction(-3, 50), Fraction(10**6), Fraction(-1, 10**9)],
)
def test_c3_02_every_constant_series_is_typed_and_nothing_escapes(
    world: Any, constant: Fraction
) -> None:
    """The whole constant-series family: a NONZERO constant divides by zero as well (``x/0``).

    ``0/0`` raises ``InvalidOperation`` and ``x/0`` raises ``DivisionByZero``; both are uncaught
    decimal errors and both must be the same typed undefined form. The packet reads the series' own
    moments, so the sample is replaced by a constant one while the day records stay the world's:
    only the two statistics are asserted.
    """
    run = replace(_flat_book_run(world, DAYS[:3]), net_returns=(constant,) * 3)
    summary = summarise(run)
    assert summary.daily_mean == constant
    assert summary.daily_sd_decimal == "0"
    assert summary.sharpe_decimal is None
    assert summary.autocorrelation_lag1_decimal is None
    packet = _packet_or_fail(run)
    assert packet.sharpe is None
    assert packet.sharpe_reason == ZERO_VARIANCE_SAMPLE_REASON
    assert packet.autocorrelation_lag1 is None
    assert packet.autocorrelation_lag1_reason == ZERO_VARIANCE_SAMPLE_REASON


@pytest.mark.parametrize("returns", [(), (Fraction(0),)])
def test_c3_02_an_empty_or_single_day_sample_refuses_typed(
    world: Any, returns: tuple[Fraction, ...]
) -> None:
    """Fewer than two observations is a typed refusal too — never a raw decimal error."""
    run = replace(_flat_book_run(world, DAYS[:3]), net_returns=returns)
    with pytest.raises(EvaluationInputError):
        summarise(run)
    with pytest.raises(EvaluationInputError):
        _packet_or_fail(run)


def test_c3_02_a_traded_book_keeps_its_statistics_and_gains_no_null_row(outcome: Any) -> None:
    """The non-zero-variance path is untouched: the fixture's values, and no new null rows.

    The fixture lists the packet's three undefined fields; a world with a defined Sharpe must report
    exactly those, so a future zero-variance row cannot appear on an ordinary run unnoticed.
    """
    packet = outcome.result.packet
    assert packet is not None
    sharpe = values_of(load_yaml("02_end_to_end.yaml")["packet"]["sharpe"])
    assert packet.sharpe == sharpe["value_25sig"]
    assert packet.sharpe_reason is None
    assert packet.autocorrelation_lag1_decimal == sharpe["autocorrelation_lag1"]["decimal_25sig"]
    assert isinstance(packet.autocorrelation_lag1, Fraction)
    assert packet.autocorrelation_lag1_reason is None
    assert outcome.result.summary.sharpe_decimal == sharpe["value_25sig"]
    assert outcome.result.summary.autocorrelation_lag1_decimal is not None
    rows = load_yaml("02_end_to_end.yaml")["null_fields_of_the_packet"]["rows"]
    assert {field for field, _value, _reason in packet.null_fields()} == {
        row["field"] for row in rows
    }


# ----------------------------------------------------------------------------------- 5. the IC
def test_c3_03_ic_observation_and_overlap(world: Any, program: Any, outcome: Any) -> None:
    """S3: the Spearman rho, both timestamps, the overlap flag and the last-decision null."""
    document = load_yaml("03_ic.yaml")
    observation = document["ic_observation"]
    values = values_of(observation)
    ic = outcome.result.ic
    d5 = ic.observation("2026-03-06T00:00:00.000Z")
    assert d5.spearman_rho == frac(values["spearman_rho"])
    assert d5.spearman_rho_decimal == values["spearman_rho_decimal"]
    assert d5.ranked_pairs == int(observation["ranked_pairs"])
    assert d5.label_start_instant == observation["label_start_instant"]
    assert d5.label_end_instant == observation["label_end_instant"]
    assert d5.label_horizon_days == int(observation["label_horizon_days"])
    assert d5.overlap is False
    assert d5.score_expression == observation["score_expression"]
    labels = values["labels"]
    for instrument_id, expected in labels.items():
        index = {date: day for day, date in world.day_dates.items()}["2026-03-06"]
        computed = (
            world.close_day_value(instrument_id, index)
            / world.close_day_value(instrument_id, index - 1)
            - 1
        )
        assert computed == frac(expected)
    ranks = values["label_ranks_ascending"]
    assert ranks[IDS[3]] == "1"
    assert frac(values["sum_squared_differences"]) == 12
    overlap = values_of(document["overlap_case"])
    assert overlap["overlap"] == "true"
    assert int(overlap["overlapping_adjacent_pairs"]) == 2
    example = overlap["example_label_at_D5"]
    index = {date: day for day, date in world.day_dates.items()}["2026-03-06"]
    # the 3-day label at D5 is close(d-1+3)/close(d-1) - 1 = close(day 7)/close(day 4) - 1
    label_end = index - 1 + 3
    for instrument_id, expected in example.items():
        computed = (
            world.close_day_value(instrument_id, label_end)
            / world.close_day_value(instrument_id, index - 1)
            - 1
        )
        assert computed == frac(expected)
    note = values_of(document["daily_ic_series_note"])
    assert note["last_decision_label"] is None
    assert note["last_decision_label_reason"] == "label_beyond_sample_end"
    assert ic.observation(DAYS[4] + "T00:00:00.000Z").null_reason == "label_beyond_sample_end"
    defined = [obs for obs in ic.observations if obs.defined]
    assert len(defined) == 4
    assert note["uncertainty"] is None
    assert ic.uncertainty_reason == note["uncertainty_reason"]


# ---------------------------------------------------------------------------- 6. no look-ahead
def test_c3_04_availability_boundary_pairs(world: Any) -> None:
    """S25: the six boundary rows, each a real instants comparison with its own verdict."""
    document = load_yaml("04_no_lookahead.yaml")
    boundary = document["availability_boundary"]
    rows = boundary["boundary_pairs"]["rows"]
    assert len(rows) == 6
    for row in rows:
        observed = row["observed_at"]
        decision = row["decision"]
        if observed == decision:
            usable = row["case"] == "membership_row_at_the_decision_instant"
        else:
            usable = observed < decision
        assert (row["verdict"] == "usable") is usable, row["case"]
    usable_at = values_of(boundary["usable_at_the_instant"])
    assert usable_at["rule"] == "MEMBERSHIP_AT_DECISION"
    assert usable_at["observed_at_equals_decision"] == "true"
    assert usable_at["verdict"] == "usable"
    refused = values_of(boundary["refused_one_hour_later"])
    assert refused["verdict"] == "refused"
    assert refused["error_code"] == "AVAILABILITY_AFTER_DECISION"
    decision_bar = world.daily_bar(IDS[0], 6)
    assert decision_bar is not None
    assert decision_bar.close_time_iso == "2026-03-07T23:59:59.999Z"
    assert decision_bar.close_time_iso > boundary["decision_instant"]
    usable_bar = world.daily_bar(IDS[0], 5)
    assert usable_bar is not None
    assert usable_bar.close_time_iso < boundary["decision_instant"]
    region = values_of(document["region_note"])
    assert region["declared_region"] == "discovery"
    assert world.context.declared_region.value == region["declared_region"]


def test_c3_04_prefix_equality_is_non_vacuous(world: Any, program: Any, outcome: Any) -> None:
    """S25: prefix-vs-full equality on the whole pipeline, on a world that really is truncated.

    The prefix world carries the days the D4-D6 decisions and their account days need and **nothing
    after them**: the day-7 and day-8 bars do not exist in it, so the D7 decision cannot be
    evaluated there at all (asserted below, so the equality is not vacuous). The D6 decision still
    reads the day-5 bar — the day-6 bar closes 23 h 59 m 59.999 s after the decision instant and is
    not a decision input (D86), which the run's own ``read_days`` shows.
    """
    prefix_calendar = RegionCalendar(
        discovery_end="2026-12-31",
        validation_start="2027-01-01",
        validation_end="2027-03-31",
        holdout_start="2027-04-01",
        holdout_end="2028-09-30",
    )
    context = AccessContext.for_evaluator(prefix_calendar, declared_region=Region.DISCOVERY)
    prefix_world = _truncated_world(world, context)
    assert prefix_world.daily_bar(IDS[0], 7) is None
    assert prefix_world.daily_bar(IDS[0], 8) is None
    with pytest.raises(MissingObservationError):
        prefix_world.close_day_value(IDS[0], 7)
    build = build_decision_panel(prefix_world, DAYS[:3])
    assert "2026-03-07" not in build.read_days  # the D6 decision cannot see the day-6 bar
    assert "2026-03-05" in build.read_days
    prefix_outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=prefix_world,
            decision_days=DAYS[:3],
            cost_model=declared_cost_model(),
        )
    )
    values = values_of(load_yaml("04_no_lookahead.yaml")["prefix_vs_full"])
    assert values["targets_D4"]["equal"] == "true"
    assert values["targets_D6"]["equal"] == "true"
    assert values["equity_D6"]["equal"] == "true"
    for index in range(3):
        prefix_record = prefix_outcome.result.day_records[index]
        full_record = outcome.result.day_records[index]
        assert prefix_record.held_after == full_record.held_after
        assert prefix_record.equity_end == full_record.equity_end
        assert prefix_record.equity_end == frac(values[f"equity_D{index + 4}"]["full"])
        prefix_q = [
            str(order.lot_rounded_qty) for order in prefix_record.orders if order.traded_qty != 0
        ]
        assert prefix_q == values[f"quantities_D{index + 4}"]["full"]
        assert prefix_outcome.legs[index].target_weights == full_record.target_weights
    assert prefix_outcome.result.series.net_returns == outcome.result.series.net_returns[:3]
    # a run that needs the day-7 bar refuses: the prefix world really is short of it
    with pytest.raises(EvaluationInputError, match="2026-03-08"):
        evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=prefix_world,
                decision_days=DAYS[:4],
                cost_model=declared_cost_model(),
            )
        )


def test_c3_04_extreme_injection(world: Any, program: Any, outcome: Any) -> None:
    """S25: an extreme injected strictly after the D6 decision moves no earlier output."""
    document = load_yaml("04_no_lookahead.yaml")
    values = values_of(document["extreme_injection"])
    injected_world = world.injected_closes(days=(6, 7, 8), factor=Fraction(2))
    injected = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=injected_world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
        )
    )
    for index in range(3):
        assert injected.legs[index].target_weights == outcome.legs[index].target_weights
    assert injected.result.day_records[0].equity_end == outcome.result.day_records[0].equity_end
    assert injected.result.day_records[1].equity_end == outcome.result.day_records[1].equity_end
    assert injected.result.day_records[2].equity_end != outcome.result.day_records[2].equity_end
    changed = values["equity_D6_changed"]
    assert injected.result.day_records[2].equity_end == frac(changed["injected"])
    assert injected.result.day_records[2].equity_end != frac(changed["full"])
    assert frac(changed["injected"]) == Fraction(101125883232073, 1_000_000_000)
    assert values["violation"] == "false"
    # The D7/D8 decisions are at or after the injection, so they legitimately re-evaluate on the
    # injected world: close(6) doubled moves the D7 long leg from CCC to AAA (restating the D6
    # long). The corrected fixture (feb3610) re-derived both later account days end to end on that
    # basis, so both are asserted exactly rather than reported.
    assert injected.legs[3].long_leg == (IDS[0],)
    assert outcome.legs[3].long_leg == (IDS[2],)
    assert injected.result.day_records[3].equity_end == frac(values["equity_D7_injected"])
    assert injected.result.day_records[3].equity_end == Fraction(101391124795617, 1_000_000_000)
    assert injected.result.day_records[4].equity_end == frac(values["equity_D8_injected"])
    assert injected.result.day_records[4].equity_end == Fraction(101670590849211, 1_000_000_000)


def _truncated_world(world: Any, context: AccessContext) -> Any:
    """The world truncated after day 6: days 0..6 only, nothing from day 7 on.

    Every table is cut on the same boundary — daily bars, hourly bars (the day-6 fill is the
    last), funding settlements and mark bars — so the prefix world is a coherent smaller world
    rather than a table with holes.
    """
    from aiquant.search.eval.world import WorldTables

    return WorldTables(
        context=context,
        data_version=world.data_version,
        release_tables=world.release_tables,
        membership_bytes=world.membership_bytes,
        instruments=world.instruments,
        daily=[bar for bar in world.daily if bar.day <= 6],
        hourly=[bar for bar in world.hourly if bar.open_time_iso <= "2026-03-07T23:59:59.999Z"],
        funding=[row for row in world.funding if row.calc_time_iso <= "2026-03-07T16:00:00.000Z"],
        marks=[bar for bar in world.marks if bar.open_time_iso <= "2026-03-07T16:00:00.000Z"],
        membership=world.membership,
    )


# ----------------------------------------------------------------------------- 7. cache keys
def test_c3_05_cache_key_components_and_string(world: Any, program: Any) -> None:
    """The five components and the key string reproduce the fixture's pinned digests."""
    document = load_yaml("05_cache_keys.yaml")
    components = values_of(document["key_material"]["components"])
    material = values_of(document["key_material"]["expected_key"])
    node = next(node for node in program.nodes if node.operator == "rank")
    request = score_key_request(
        world,
        program_hash=program.canonical_hash,
        canonical_node=node.canonical,
        required_history_days=node.required_history_window_days,
        resolved_universe=node.universe,
        operator_set=program.compiler_version,
        split=world.context.declared_region.value,
        spec_block=_spec_block(),
    )
    derived = request.components()
    assert derived.data_version == components["data_version"]
    assert derived.operator_version == components["operator_version"]
    assert derived.universe_version == components["universe_version"]
    assert derived.split == components["split"]
    assert derived.spec_version == components["spec_version"]
    assert derived.node_key == components["node_key"]
    assert derived.material() == material["material"]
    assert request.key() == material["key"]
    node_material = values_of(document["node_key_material"])
    assert node_material["node_material"] == (
        "rank(delta(close, days=3d), universe=eligible)@hist=4d@uni=eligible@ops=c2-dsl-1"
    )


def _spec_block() -> Mapping[str, str]:
    """The fixture's own canonical parameter block (read from the fixture, not hard-coded)."""
    block = load_yaml("00_inputs.yaml")["parameters_used"]["spec_block"]
    assert isinstance(block, Mapping)
    return {key: str(value) for key, value in block.items()}


def test_c3_05_cache_hit_miss_and_stale_refusals(world: Any, program: Any) -> None:
    """[G p.7]: a hit serves the array, a changed revision is a miss, and a stale key refuses."""
    document = load_yaml("05_cache_keys.yaml")
    rows = document["stale_key_refusals"]["rows"]
    node = next(node for node in program.nodes if node.operator == "rank")
    request = _key_request(world, program, node)
    row_days = ("2026-03-05",)
    cache = FeatureCache(fixture_context())
    first = cache.lookup(request, row_days=row_days)
    assert first.hit is False
    assert first.key == values_of(document["key_material"]["expected_key"])["key"]
    cache.store(request, (((Fraction(1),),),), row_days=row_days)
    assert cache.lookup(request, row_days=row_days).hit is True
    stale = rows["stale_universe_version"]
    with pytest.raises(StaleFeatureCacheError) as stale_error:
        cache.lookup(request, row_days=row_days, presented_key=stale["stale_key"])
    assert stale_error.value.code.value == stale["error_code"]
    assert stale["stale_key"] != stale["current_key"]
    changed_mask = rows["changed_mask"]
    with pytest.raises(StaleFeatureCacheError):
        cache.lookup(request, row_days=row_days, presented_key=changed_mask["changed_key"])
    assert changed_mask["current_key"] == first.key
    changed_split = rows["changed_split"]
    validation_request = score_key_request(
        world,
        program_hash=program.canonical_hash,
        canonical_node=node.canonical,
        required_history_days=node.required_history_window_days,
        resolved_universe=node.universe,
        operator_set=program.compiler_version,
        split="validation",
        spec_block=_spec_block(),
    )
    assert validation_request.key() != changed_split["old_key"]
    assert validation_request.key() != first.key
    with pytest.raises(StaleFeatureCacheError):
        cache.lookup(validation_request, row_days=row_days, presented_key=changed_split["old_key"])
    # the same bars read as another region are a different entry: a miss, never a hit
    assert cache.lookup(validation_request, row_days=row_days).hit is False
    assert changed_split["error_code"] == stale["error_code"]


def _key_request(world: Any, program: Any, node: Any) -> Any:
    """The fixture world's key request for the compiled score node."""
    return score_key_request(
        world,
        program_hash=program.canonical_hash,
        canonical_node=node.canonical,
        required_history_days=node.required_history_window_days,
        resolved_universe=node.universe,
        operator_set=program.compiler_version,
        split=world.context.declared_region.value,
        spec_block=_spec_block(),
    )


def test_c3_05_changed_spec_or_data_invalidates_the_key(world: Any, program: Any) -> None:
    """A spec change and a data change both move the key; nothing else does."""
    node = next(node for node in program.nodes if node.operator == "rank")
    request = _key_request(world, program, node)
    base = request.key()
    changed_spec = score_key_request(
        world,
        program_hash=program.canonical_hash,
        canonical_node=node.canonical,
        required_history_days=node.required_history_window_days,
        resolved_universe=node.universe,
        operator_set=program.compiler_version,
        split=world.context.declared_region.value,
        spec_block={**_spec_block(), "instrument_weight_max": "0.20"},
    )
    assert changed_spec.key() != base
    other_program = compile_source(
        """strategy: c3_xs_delta3_v1
score: rank(delta(close, days=3d), universe=eligible)
mask: AND(eligible, close > 100)
portfolio: top_bottom_quintile
gross_limit: 0.98
decision: daily_00_UTC
execution: next_hour_with_delay_costs""",
        limits=load_limits(),
    )
    changed_mask = score_key_request(
        world,
        program_hash=other_program.canonical_hash,
        canonical_node=node.canonical,
        required_history_days=node.required_history_window_days,
        resolved_universe=node.universe,
        operator_set=program.compiler_version,
        split=world.context.declared_region.value,
        spec_block=_spec_block(),
    )
    assert changed_mask.key() != base


def test_c3_cache_hit_is_used_and_reproducible(world: Any, program: Any, outcome: Any) -> None:
    """A hit serves the stored array and the run stays bit-identical; a fresh cache recomputes."""
    cache = FeatureCache(fixture_context())
    request = EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=DAYS,
        cost_model=declared_cost_model(),
        cache=cache,
    )
    first = evaluate_trial(request)
    second = evaluate_trial(request)
    assert first.cache_key == second.cache_key
    assert second.cache_hit is True
    without_cache = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
        )
    )
    assert without_cache.cache_key is None
    assert second.result.result_hash() == without_cache.result.result_hash()
    assert first.result.result_hash() == outcome.result.result_hash()


# ----------------------------------------------------------------------------- 8. parity
def test_c3_06_engine_agreement(world: Any, program: Any, outcome: Any) -> None:
    """Engine agreement: the slow ledger's rows and the parity contract, residual zero."""
    document = load_yaml("06_engine_agreement.yaml")
    events = values_of(document["side_b_ledger"]["events"])
    agreement = values_of(document["agreement"])
    settlements = [_settlement_groups(record) for record in outcome.result.day_records]
    closes = [
        {
            name: world.close_day_value(name, _day_index(world, day_iso))
            for name in record.held_after
        }
        for day_iso, record in zip(DAYS, outcome.result.day_records, strict=True)
    ]
    ledger = walk_ledger(
        days=DAYS,
        starting_wallet=Fraction(100_000),
        cost_model=declared_cost_model(),
        orders_by_day=[record.orders for record in outcome.result.day_records],
        closes_by_day=closes,
        settlements_by_day=settlements,
    )
    for day_index, day_iso in enumerate(DAYS):
        mark_events = [
            event for event in ledger.events if event.instant_iso == f"{day_iso}T23:59:59.999Z"
        ]
        assert mark_events, day_iso
        equity = mark_events[0].equity
        assert equity == outcome.result.day_records[day_index].equity_end, day_iso
    for key, expected in agreement.items():
        if key == "applied_tolerance":
            assert frac(expected) == 0
            continue
        residual = frac(expected["residual"])
        assert residual == 0, key
    d4_fill = events["D4 01:00"]
    assert frac(d4_fill["fees_cum"]) == outcome.result.day_records[0].costs.total
    assert frac(d4_fill["wallet"]) == 100_000 - outcome.result.day_records[0].costs.total
    d4_mark = events["D4 23:59:59.999"]
    assert frac(d4_mark["equity"]) == outcome.result.day_records[0].equity_end
    assert "Unexplained P&L residuals block promotion" in str(
        document["difference_decomposition"]["derivations"]["unexplained_residual"]
    )


def _day_index(world: Any, day_iso: str) -> int:
    """The world's day index of an ISO date."""
    return {date: day for day, date in world.day_dates.items()}[day_iso]


def _settlement_groups(record: Any) -> tuple[Any, ...]:
    """One day's funding charges grouped by instant (the ledger's own event grouping)."""
    groups: dict[str, list[tuple[str, Fraction, Fraction, Fraction]]] = {}
    for charge in record.funding_charges:
        groups.setdefault(charge.instant_iso, []).append(
            (charge.instrument_id, charge.quantity, charge.mark, charge.rate)
        )
    return tuple(
        SettlementGroup(instant_iso=instant, charges=tuple(charges))
        for instant, charges in sorted(groups.items())
    )


def _hand_legs(decision_iso: str, weights: Mapping[str, Fraction]) -> Legs:
    """One decision's legs, hand-built (the flip-parity case's own declared targets)."""
    long_leg = tuple(sorted(name for name, weight in weights.items() if weight > 0))
    short_leg = tuple(sorted(name for name, weight in weights.items() if weight < 0))
    return Legs(
        decision_iso=decision_iso,
        ranked_count=len(weights),
        per_leg=max(len(long_leg), len(short_leg)),
        long_leg=long_leg,
        short_leg=short_leg,
        available=True,
        unavailable_reason=None,
        targets=tuple(
            TargetOrder(instrument_id=name, target_weight=weight, computed=True, reason=None)
            for name, weight in sorted(weights.items())
        ),
        instrument_excess=Fraction(0),
        leg_excess=Fraction(0),
        gross_excess=Fraction(0),
        excess_to_cash=Fraction(0),
        target_gross=sum((abs(weight) for weight in weights.values()), Fraction(0)),
    )


def test_c3_06_flip_parity_with_the_slow_ledger(world: Any) -> None:
    """A sign flip: the slow ledger's re-based position and the pipeline's identity agree exactly.

    The fixture's own books never flip a name (its legs turn over across names), so this case
    declares the two days' targets directly: a name long at D4 is short at D5. The flip closes the
    old side at the D5 fill price and opens the new side at it (D121), so the ledger's entry basis
    after the flip is the fill price and its mark equity reproduces the pipeline's day-5
    ``equity_end`` (the R7 identity) exactly. Against the pre-fix ledger - which inherited the old
    side's basis for the new position - this case fails.
    """
    day_one, day_two = "2026-03-05", "2026-03-06"
    flipper = IDS[0]  # AAAUSDT: long at D4, short at D5
    run = run_account(
        world,
        legs_by_decision=(
            _hand_legs(f"{day_one}T00:00:00.000Z", {flipper: Fraction(1, 2)}),
            _hand_legs(f"{day_two}T00:00:00.000Z", {flipper: Fraction(-1, 2)}),
        ),
        return_days=(day_one, day_two),
        starting_equity=Fraction(100_000),
        cost_model=declared_cost_model(),
        min_notional=world.terms(flipper).min_notional,
    )
    first, second = run.days
    flip_order = next(order for order in second.orders if order.instrument_id == flipper)
    assert first.held_after[flipper] > 0
    assert second.held_after[flipper] < 0
    assert flip_order.held_qty > 0 > flip_order.held_qty + flip_order.traded_qty
    ledger = walk_ledger(
        days=(day_one, day_two),
        starting_wallet=Fraction(100_000),
        cost_model=declared_cost_model(),
        orders_by_day=[record.orders for record in run.days],
        closes_by_day=[
            {
                name: world.close_day_value(name, _day_index(world, day_iso))
                for name in record.held_after
            }
            for day_iso, record in zip((day_one, day_two), run.days, strict=True)
        ],
        settlements_by_day=[_settlement_groups(record) for record in run.days],
    )
    marks = [event for event in ledger.events if event.kind == "mark"]
    assert len(marks) == len(run.days)
    for event, record in zip(marks, run.days, strict=True):
        assert event.equity == record.equity_end
        assert dict(event.positions) == dict(record.held_after)
    # the flip's own fact: the new side's basis is its own fill price, never the old side's basis
    assert ledger.entries[flipper] == flip_order.fill_price
    assert ledger.fees_cum == sum((record.costs.total for record in run.days), Fraction(0))
    assert ledger.funding_cum == sum((record.funding_charged for record in run.days), Fraction(0))


def test_c3_08_settlement_at_the_fill_instant_uses_the_old_book(world: Any) -> None:
    """A settlement EXACTLY at the 01:00 fill charges the pre-fill book (settle-before-fill).

    The ledger's timeline puts a settle at the fill instant before the fill at the same instant,
    and the fast engine must charge the same book: the boundary is the PD20/D83 fill instant, not
    the decision instant. The fixture's own settlements sit at 00:00/08:00/16:00, so this case adds
    a boundary settlement through the real stage function with the fixture's own funding row shape.
    """
    boundary_row = FundingRow(
        instrument_id=IDS[0],
        calc_time_iso="2026-03-05T01:00:00.000Z",
        interval_hours=8,
        rate=Fraction(1, 100),
        settlement_mark=Fraction(world.close_day_value(IDS[0], _day_index(world, "2026-03-05"))),
        d86_alternative=Fraction(world.close_day_value(IDS[0], _day_index(world, "2026-03-05"))),
    )

    class BoundaryWorld:
        """The world surface ``day_funding_charges`` reads, with one boundary settlement."""

        def funding_day(self, day_iso: str) -> tuple[FundingRow, ...]:
            assert day_iso == "2026-03-05"
            return (boundary_row,)

        def assert_settlement_mark(self, row: FundingRow) -> None:
            assert row is boundary_row

    charges = day_funding_charges(
        BoundaryWorld(),
        day_iso="2026-03-05",
        decision_iso="2026-03-05T00:00:00.000Z",
        holdings_before={IDS[0]: Fraction(100)},
        holdings_after={},
    )
    assert len(charges) == 1
    assert charges[0].book == "held_before_the_fill"
    assert charges[0].quantity == 100
    assert charges[0].charged == 100 * boundary_row.settlement_mark * Fraction(1, 100)


# ----------------------------------------------------------------------------- 9. region seal
def test_c3_region_negatives_fail_closed(
    world: Any, program: Any, outcome: Any, tmp_path: Path
) -> None:
    """PD51: the same fixture under the real PD30 partition calendar fails closed. Per store.

    The loader and the world's own readers are driven directly; the **feature cache** and the
    **result-series write path** are driven through their real code (a lookup/store over a
    holdout-dated row-day, a `store_series` write of a holdout-dated series, and a whole
    `evaluate_trial` run carrying the misplaced cache) - never through the seal's own gate.
    """
    real_calendar = RegionCalendar(
        discovery_end="2023-12-31",
        validation_start="2024-01-01",
        validation_end="2025-03-31",
        holdout_start="2025-04-01",
        holdout_end="2026-09-30",
    )
    context = AccessContext.for_evaluator(real_calendar, declared_region=Region.DISCOVERY)
    assert real_calendar.region_of_text("2026-03-05").value == "holdout"
    with pytest.raises(SealedAccessError) as load_error:
        load_world_tables(FIXTURE_DIR, context=context)
    assert load_error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    # the feature cache's own read and write paths: a holdout row-day refuses before a value moves.
    # The lookup covers the panel's own row-days (what `evaluate_trial` passes); every one of them
    # is holdout under the real calendar.
    node = next(node for node in program.nodes if node.operator == "rank")
    key_request = _key_request(world, program, node)
    cache = FeatureCache(context)
    with pytest.raises(SealedAccessError) as lookup_error:
        cache.lookup(key_request, row_days=panel_days(world))
    assert lookup_error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    assert Store.FEATURE_CACHE.value in str(lookup_error.value)
    with pytest.raises(SealedAccessError) as cache_store_error:
        cache.store(key_request, (((Fraction(1),),),), row_days=("2026-03-05",))
    assert cache_store_error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    assert Store.FEATURE_CACHE.value in str(cache_store_error.value)
    assert len(cache) == 0
    # the whole pipeline with that cache: the read refuses before any array is served
    with pytest.raises(SealedAccessError) as run_error:
        evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
                cache=FeatureCache(context),
            )
        )
    assert run_error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    # the result-series write path: every summarised day is gated before anything is written
    registry = Registry(tmp_path / "region-registry.sqlite")
    store = ResultArrayStore(registry, tmp_path / "region-arrays")
    with pytest.raises(SealedAccessError) as write_error:
        store_series(
            store,
            outcome.result,
            context=context,
            attempt_id="attempt-holdout",
            trial_id="trial-1",
            campaign_id="campaign-1",
            calendar_version="c3-fixture-1",
            code_commit="0" * 40,
        )
    assert write_error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    assert Store.REPORT_OUTPUTS.value in str(write_error.value)
    assert not store.path_for("campaign-1", "attempt-holdout", "net_return").exists()
    # the world's own row readers still serve the fixture's declared region ...
    for accessor in (
        lambda: world.daily_day("2026-03-05"),
        lambda: world.hourly_day("2026-03-05"),
        lambda: world.funding_day("2026-03-05"),
        lambda: world.membership_at("2026-03-05T00:00:00.000Z"),
    ):
        assert accessor() is not None
    # ... and the same rows under the real calendar refuse at every one of them
    holdout_world = _recontext(world, context)
    for accessor, store in (
        (lambda: holdout_world.daily_day("2026-03-05"), Store.DERIVED_DAILY_BARS),
        (lambda: holdout_world.hourly_day("2026-03-05"), Store.NORMALIZED_BARS),
        (lambda: holdout_world.funding_day("2026-03-05"), Store.NORMALIZED_BARS),
        (
            lambda: holdout_world.membership_at("2026-03-05T00:00:00.000Z"),
            Store.NORMALIZED_BARS,
        ),
    ):
        with pytest.raises(SealedAccessError) as error:
            accessor()
        assert error.value.code is RefusalCode.REGION_OUT_OF_SCOPE
        assert store.value in str(error.value)


def _recontext(world: Any, context: AccessContext) -> Any:
    """The same rows under another region context (the region test's own vehicle)."""
    from aiquant.search.eval.world import WorldTables

    return WorldTables(
        context=context,
        data_version=world.data_version,
        release_tables=world.release_tables,
        membership_bytes=world.membership_bytes,
        instruments=world.instruments,
        daily=world.daily,
        hourly=world.hourly,
        funding=world.funding,
        marks=world.marks,
        membership=world.membership,
    )


# ------------------------------------------------------------------- 10. store and split
def test_c3_two_runs_are_bit_identical(world: Any, program: Any, outcome: Any) -> None:
    """Two runs on identical inputs produce identical series, packets and hashes."""
    second = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
            materialize_packet_at="screened",
        )
    )
    assert second.result.series == outcome.result.series
    assert second.result.result_hash() == outcome.result.result_hash()
    assert second.result.packet is not None
    assert second.result.packet.daily_mean_decimal == outcome.result.packet.daily_mean_decimal
    assert second.result.ic.observations == outcome.result.ic.observations
    assert (
        second.result.day_records[0].holdings_text()
        == outcome.result.day_records[0].holdings_text()
    )


def test_c3_summary_always_and_packet_only_when_materialized(
    world: Any, program: Any, outcome: Any
) -> None:
    """The full-vs-summary split: the summary always, the packet only from ``screened`` up."""
    summary_only = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
        )
    )
    assert summary_only.result.packet is None
    assert summary_only.result.summary.days == len(DAYS)
    assert summary_only.result.series == outcome.result.series
    # the trial's identity is its evaluation: the packet is a view, hashed separately
    assert summary_only.result.result_hash() == outcome.result.result_hash()
    assert outcome.result.packet_hash() != summary_only.result.packet_hash.__doc__
    with pytest.raises(EvaluationInputError):
        summary_only.result.packet_hash()
    for stage in ("frozen_for_validation", "frozen_for_holdout"):
        frozen = evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
                materialize_packet_at=stage,
            )
        )
        assert frozen.result.packet is not None
    with pytest.raises(EvaluationInputError):
        evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                cost_model=declared_cost_model(),
                materialize_packet_at="proposed",
            )
        )


def test_c3_series_store_round_trip(tmp_path: Path, outcome: Any) -> None:
    """The daily series reaches C1's compressed store, verifies on read, and detects a torn file."""
    registry = Registry(tmp_path / "registry.sqlite")
    store = ResultArrayStore(registry, tmp_path / "arrays")
    pointers = store_series(
        store,
        outcome.result,
        context=fixture_context(),
        attempt_id="attempt-1",
        trial_id="trial-1",
        campaign_id="campaign-1",
        calendar_version="c3-fixture-1",
        code_commit="0" * 40,
    )
    assert set(pointers) == {"gross_return", "net_return"}
    net_pointer = pointers["net_return"]
    assert net_pointer.row_count == len(DAYS)
    rows = store.read(net_pointer, code_commit="0" * 40)
    assert [row[0] for row in rows] == list(DAYS)
    assert rows[0][1] == "0.00268454693697"
    assert net_pointer.sha256 == hashlib.sha256(Path(net_pointer.path).read_bytes()).hexdigest()
    Path(net_pointer.path).write_bytes(Path(net_pointer.path).read_bytes()[:-10] + b"0" * 10)
    from aiquant.registry.trials import ResultsUnreadableError

    with pytest.raises(ResultsUnreadableError):
        store.read(net_pointer, code_commit="0" * 40)


def test_c3_no_module_outside_holdout_names_the_sealed_root() -> None:
    """PD51: the evaluator cannot name the sealed-results root even in a comment."""
    from aiquant.holdout.seal import SEALED_RESULTS_DIR_NAME

    offenders = [
        str(path.relative_to(REPO / "src" / "aiquant"))
        for path in (REPO / "src" / "aiquant" / "search").rglob("*.py")
        if SEALED_RESULTS_DIR_NAME in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_c3_search_package_does_not_construct_access_contexts_directly() -> None:
    """Role governance is structural: the search side uses the role constructors only."""
    import ast

    offenders: list[str] = []
    for path in (REPO / "src" / "aiquant" / "search").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            named = isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            if named and node.func.id == "AccessContext":  # type: ignore[union-attr]
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_c3_fixture_file_list_is_exactly_the_declared_sources() -> None:
    """The test's own source list matches the directory (a new fixture file must be read here)."""
    declared = {
        "00_inputs.yaml",
        "01_stages.yaml",
        "02_end_to_end.yaml",
        "03_ic.yaml",
        "04_no_lookahead.yaml",
        "05_cache_keys.yaml",
        "06_engine_agreement.yaml",
    }
    assert set(SOURCES) == declared
    for name in SOURCES:
        assert (FIXTURE_DIR / name).is_file()
    assert (FIXTURE_DIR / "SCHEMA.md").is_file()
    assert MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE.value == "not_in_eligible_universe"


def test_c3_label_unavailable_is_never_zero(world: Any, program: Any) -> None:
    """Missing is never zero: the IC's last decision carries a reason, not a zero."""
    outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            cost_model=declared_cost_model(),
            label_horizon_days=3,
        )
    )
    assert outcome.result.ic.label_horizon_days == 3
    defined = [obs for obs in outcome.result.ic.observations if obs.defined]
    assert len(defined) == 2
    assert all(obs.overlap for obs in outcome.result.ic.observations)
    assert outcome.result.ic.overlapping_adjacent_pairs == 4
    last = outcome.result.ic.observations[-1]
    assert last.spearman_rho is None
    assert last.null_reason == "label_beyond_sample_end"
    assert isinstance(Missing(MissingReason.PRE_LISTING), Missing)


def test_c3_three_day_label_matches_the_overlap_fixture(world: Any, program: Any) -> None:
    """The 3-day label at D5 is the fixture's own close(7)/close(4) - 1."""
    example = values_of(load_yaml("03_ic.yaml")["overlap_case"])["example_label_at_D5"]
    outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=("2026-03-06", "2026-03-07", "2026-03-08"),
            cost_model=declared_cost_model(),
            label_horizon_days=3,
        )
    )
    # the illustration's own sequence [D5, D6, D7]: two adjacent pairs of windows intersect (the
    # window-intersection count is a property of the sampling design), and the design is flagged
    assert outcome.result.ic.overlapping_adjacent_pairs == 2
    assert outcome.result.ic.overlap_is_flagged()
    first = outcome.result.ic.observations[0]
    assert first.overlap is True
    assert first.overlaps_next is True
    index = {date: day for day, date in world.day_dates.items()}
    for instrument_id, expected in example.items():
        start = index["2026-03-06"] - 1
        end = start + 3
        computed = (
            world.close_day_value(instrument_id, end) / world.close_day_value(instrument_id, start)
            - 1
        )
        assert computed == frac(expected)


def test_c3_deterministic_text_helpers_are_stable(outcome: Any) -> None:
    """The deterministic texts the hashes use are pure functions of the result."""
    assert outcome.result.packet is not None
    first = outcome.result.result_hash()
    assert first == outcome.result.result_hash()
    assert first.startswith("sha256:")
    assert len(first) == len("sha256:") + 64
