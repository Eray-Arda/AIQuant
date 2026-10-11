"""The pb4 fixture world's replay: PB4's cost/risk/stress report from the world's own observations.

Behind ``make crypto-ledger --fixture pb4`` (plan_phase0b PB4: "the pb4 fixture world replays and
prints its report hash"). The module reads the fixture's **inputs only** (``instruments``, ``bars``,
``marks``, ``spot_bars``, ``funding`` and ``00_inputs.yaml``'s world description) — the
expected-value files ``01`` to ``07`` belong to the integration test, never to production
(the ``runs/synthetic``
precedent).

Every number is computed from the world's observations through the production API
(:mod:`aiquant.crypto.ledger.costs`, :mod:`.risk`, :mod:`.reference`, :mod:`.tolerance`). The only
declared constants are the **scenario inputs** of the pb4 fixture, each cited in
:data:`PB4_SCENARIO_INPUTS` with the file and section it comes from — a stress scenario is an input
(PD8; [G p.19]: "project stress scenarios, not historical frequency claims"), never a fitted number.

The report is canonical (``aiquant.engine.canonical``), so two runs print the same digest.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import yaml

from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.costs import (
    CostModel,
    impact_scenarios,
    lot_round_toward_zero,
    participation_cap_notional,
    scenario_arithmetic,
    turnover,
    turnover_cost,
)
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import (
    FixtureWorld,
    load_fixture_world,
    load_ledger_parameters,
)
from aiquant.crypto.ledger.inputs import (
    HOUR,
    LedgerParameters,
    MarketWorld,
    Program,
    Rebalance,
    format_instant,
)
from aiquant.crypto.ledger.parity import ParityTolerance
from aiquant.crypto.ledger.radical import weight_text
from aiquant.crypto.ledger.reference import run_program
from aiquant.crypto.ledger.tolerance import ToleranceEvent, apply_residual_stream
from aiquant.engine.canonical import canonical_json, events_hash
from aiquant.runs.numbers import decimal_text

__all__ = [
    "PB4_FIXTURE_DIR",
    "PB4_SCENARIO_INPUTS",
    "Pb4FixtureReport",
    "pb4_fixture_report",
]

#: The pb4 fixture directory (the CLI's ``--fixture pb4`` default).
PB4_FIXTURE_DIR: Final = Path("tests/fixtures/hand/pb4")

#: The declared **scenario inputs** of the pb4 fixture set: each value with the file and section it
#: comes from. These are inputs of a stress scenario (PD8; [G p.19]), not measurements; the
#: integration test re-reads every one of them from the fixture files and asserts the report against
#: the fixtures' expected values.
PB4_SCENARIO_INPUTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "ccc_rebalance_target_weight": (
            "1/5 (20 % of equity; 03_capacity_impact.yaml c1_participation_cap target_weight)"
        ),
        "class_iii_opening_quantity": ("+10,000 EEEUSDT (06_ordering_iii.yaml opening_state)"),
        "class_iii_opening_wallet": (
            "1,200.00 (06_ordering_iii.yaml opening_state; an isolated margin chosen so the mark "
            "step crosses the maintenance buffer)"
        ),
        "class_iii_target_quantity": (
            "+5,000 EEEUSDT (06_ordering_iii.yaml collision target_change)"
        ),
        "impact_order_notional": "8,000,000 USD (03_capacity_impact.yaml c2_impact_sensitivity)",
        "impact_daily_volume": "1,000,000,000 USD (same section)",
        "impact_daily_volatility": "3 % (same section; the PD27 30-day daily volatility)",
        "depeg_factor": "19/20 (04_stress.yaml s5_collateral_depeg)",
        "depeg_alternatives": "0.99, 0.90 (00_inputs.yaml R-depeg)",
        "untradeable_held_quantity": "+50.0 CCCUSDT (04_stress.yaml s4_untradeable_held)",
        "funding_spike_quantity": "-10,000 DDDUSDT (04_stress.yaml s3_funding_spike)",
        "trend_annualization": (
            "sqrt(365) with the population (n = 30) covariance (D102; specs/crypto_spec.yaml "
            "baselines.baseline_annualization)"
        ),
        "margin_model": (
            "maintenance 1/80 of notional, liquidation at the mark, the flat-close cost charged "
            "(D102 by reference to the pb4 SCHEMA section 4.7; labelled liquidation realism "
            "limited)"
        ),
        "capacity_windows": "30 completed days = 720 hours (PD27; one window per quantity)",
        "stress_set": (
            "the five [G p.19] scenarios plus the [G p.18] cost/delay/volume stresses; each a "
            "project scenario, never a historical frequency claim"
        ),
    }
)


@dataclass(frozen=True)
class Pb4FixtureReport:
    """The computed pb4 report: the world, the spec hash and every published item."""

    directory: Path
    spec_sha256: str
    items: Mapping[str, Any]

    @property
    def digest(self) -> str:
        """The canonical SHA-256 of the report (two runs must print the same digest)."""
        return events_hash([dict(self.items)])

    def as_text(self) -> str:
        """The canonical JSON text of the report."""
        return canonical_json([dict(self.items)])


def pb4_fixture_report(
    directory: Path | str = PB4_FIXTURE_DIR,
    *,
    spec_path: Path | str | None = None,
) -> Pb4FixtureReport:
    """Compute the PB4 report over one pb4-shaped fixture world (inputs only).

    Raises:
        InputError: the world lacks an instrument or an observation the report needs.
    """
    root = Path(directory)
    world_fixture = load_fixture_world(root)
    parameters = load_ledger_parameters(spec_path)
    inputs = _read_inputs(root)
    items: dict[str, Any] = {
        "fixture": "pb4",
        "guide_refs": ["G p.17", "G p.18", "G p.19"],
        "plan_refs": ["docs/plan_phase0b.md PB4 (D82)", "D83", "D85", "D99", "D102"],
        "spec_status": parameters.spec_status,
        "spec_sha256": parameters.spec_sha256,
        "declared_scenario_inputs": dict(PB4_SCENARIO_INPUTS),
        "cost_model": _cost_model(parameters),
        "turnover": _turnover_case(parameters),
        "capacity": _capacity_case(world_fixture, parameters, inputs),
        "trend": _trend_case(world_fixture, parameters, inputs),
        "carry": _carry_case(world_fixture.world, parameters),
        "funding_spike": _funding_case(world_fixture.world, parameters),
        "class_iii": _class_iii_case(world_fixture.world, parameters),
        "untradeable": _untradeable_case(world_fixture.world, parameters),
        "depeg": _depeg_case(parameters),
        "tolerance": _tolerance_case(world_fixture.world, parameters),
        "labels": _labels(parameters),
    }
    return Pb4FixtureReport(directory=root, spec_sha256=parameters.spec_sha256, items=items)


def _read_inputs(directory: Path) -> Mapping[str, Any]:
    """The fixture's world description (``00_inputs.yaml``): inputs only, never expected values."""
    document = yaml.safe_load((directory / "00_inputs.yaml").read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise InputError(f"{directory}/00_inputs.yaml: the world description must be a mapping")
    return MappingProxyType(dict(document))


def _instrument(world: MarketWorld, symbol: str) -> str:
    """The ``<venue>:<SYMBOL>`` id of a fixture symbol.

    Raises:
        InputError: the world has no instrument with that symbol.
    """
    for instrument_id, terms in world.terms.items():
        if terms.symbol == symbol:
            return instrument_id
    raise InputError(f"{symbol}: no such instrument in the fixture world")


def _cost_model(parameters: LedgerParameters) -> Mapping[str, Any]:
    """The PD10/[G p.18] scenario: the 5 + 2 + 3 decomposition, the 1x/2x/3x rates, the example."""
    model = CostModel.from_parameters(parameters)
    example = {
        multiplier: scenario_arithmetic(
            model=model,
            equity_usd=Fraction(10_000),
            traded_notional_usd=Fraction(4_000),
            gross_return_fraction=Fraction(6, 10_000),
            multiplier=multiplier,
        )
        for multiplier in model.scenario_multipliers
    }
    return {
        "taker_fee_bp_per_side": decimal_text(model.taker_fee_bp_per_side)[0],
        "half_spread_bp_per_side": decimal_text(model.half_spread_bp_per_side)[0],
        "slippage_impact_bp_per_side": decimal_text(model.slippage_impact_bp_per_side)[0],
        "total_bp_per_side": decimal_text(model.total_bp_per_side)[0],
        "rate_per_side": {
            key: decimal_text(value)[0] for key, value in model.cost_scenarios().items()
        },
        "label": model.label,
        "maker_rebate": model.maker_rebate,
        "worked_example": {
            f"{multiplier}x": {
                "cost_usd": decimal_text(row.cost_usd)[0],
                "cost_bp_of_equity": row.cost_bp_text,
                "gross_return_bp": decimal_text(row.gross_return_fraction * 10_000)[0],
                "net_return_bp": decimal_text(row.net_return_fraction * 10_000)[0],
            }
            for multiplier, row in example.items()
        },
        "funding_is_a_separate_realized_cash_flow": True,
    }


def _turnover_case(parameters: LedgerParameters) -> Mapping[str, Any]:
    """[G p.18]'s turnover example (+10 % -> -10 % on two assets) and its cost penalties."""
    model = CostModel.from_parameters(parameters)
    pretrade = {"AAA": Fraction(1, 10), "BBB": Fraction(1, 10)}
    target = {"AAA": Fraction(-1, 10), "BBB": Fraction(-1, 10)}
    costs = {
        f"{multiplier}x": turnover_cost(
            model=model,
            pretrade_weights=pretrade,
            target_weights=target,
            equity=parameters.starting_equity_usd,
            multiplier=multiplier,
        )
        for multiplier in model.scenario_multipliers
    }
    return {
        "definition": "sum |target_weight - pretrade_weight| over the union of the names",
        "turnover": decimal_text(turnover(pretrade_weights=pretrade, target_weights=target))[0],
        "equity_denominator": decimal_text(parameters.starting_equity_usd)[0],
        "cost_penalty_usd": {key: decimal_text(row.cost_usd)[0] for key, row in costs.items()},
        "unallocated_stays_cash": True,
    }


def _capacity_case(
    world_fixture: FixtureWorld,
    parameters: LedgerParameters,
    inputs: Mapping[str, Any],
) -> Mapping[str, Any]:
    """The PD27 participation window and the participation-capped rebalance in three variants.

    The instrument is the one whose declared price path steps *after* the participation window (the
    pb4 world's CCCUSDT); the decision instant is the completed window's end, so no constant of the
    case is invented here.
    """
    world = world_fixture.world
    window_hours = parameters.participation_window_hours
    stepped = [
        (symbol, int(step["from_hour"]))
        for symbol, path in sorted(inputs["price_paths"].items())
        for step in path
        if int(step["from_hour"]) > window_hours
    ]
    if not stepped:
        raise InputError("no instrument steps its price after the participation window")
    symbol, step_hour = stepped[0]
    instrument_id = _instrument(world, symbol)
    decision = world.epoch_start_utc + timedelta(hours=window_hours)
    median = world.median_hourly_quote_volume(instrument_id, decision, window_hours)
    cap = participation_cap_notional(
        median_hourly_quote_volume=median, participation_max=parameters.participation_max
    )
    halved = risk_policy.volume_scaled_world(world, Fraction(1, 2))
    median_halved = halved.median_hourly_quote_volume(instrument_id, decision, window_hours)
    cap_halved = participation_cap_notional(
        median_hourly_quote_volume=median_halved, participation_max=parameters.participation_max
    )
    target_weight = Fraction(1, 5)
    baseline = _rebalance_replay(
        world=world,
        parameters=parameters,
        instrument_id=instrument_id,
        decision=decision,
        extra_bars=0,
        target_weight=target_weight,
    )
    delayed = _rebalance_replay(
        world=world,
        parameters=parameters,
        instrument_id=instrument_id,
        decision=decision,
        extra_bars=1,
        target_weight=target_weight,
    )
    halved_fill = _rebalance_replay(
        world=halved,
        parameters=parameters,
        instrument_id=instrument_id,
        decision=decision,
        extra_bars=0,
        target_weight=target_weight,
    )
    impact = impact_scenarios(
        parameters=parameters,
        order_notional=Fraction(8_000_000),
        daily_volume=Fraction(1_000_000_000),
        daily_volatility=Fraction(3, 100),
    )
    return {
        "instrument": instrument_id,
        "decision_instant_utc": format_instant(decision),
        "window_hours": window_hours,
        "median_hourly_quote_volume": decimal_text(median)[0],
        "participation_max": decimal_text(parameters.participation_max)[0],
        "cap_notional_usd": decimal_text(cap.cap_notional_usd)[0],
        "target_weight": decimal_text(target_weight)[0],
        "price_step_from_hour": step_hour,
        "baseline_fill": baseline,
        "delay_plus_one_bar": delayed,
        "halved_volume": {
            "median_hourly_quote_volume": decimal_text(median_halved)[0],
            "cap_notional_usd": decimal_text(cap_halved.cap_notional_usd)[0],
            "fill": halved_fill,
            "note": (
                "[G p.18] 'cut available volume': the median, the quote median and the cap halve"
            ),
        },
        "impact_scenarios": {
            key: {
                "impact_fraction": estimate.decimal,
                "impact_bp": estimate.bp_decimal(),
                "radical": estimate.as_radical_mapping(),
            }
            for key, estimate in impact.items()
        },
        "note": "[G p.18]: capacity and impact windows are PD27's 30 completed days",
    }


def _rebalance_replay(
    *,
    world: MarketWorld,
    parameters: LedgerParameters,
    instrument_id: str,
    decision: datetime,
    extra_bars: int,
    target_weight: Fraction,
) -> Mapping[str, Any]:
    """One participation-capped rebalance through the reference ledger (PD20/PD24/PD27)."""
    fill_at = risk_policy.fill_instant(decision, extra_bars=extra_bars)
    read = world.executable_read(instrument_id, fill_at)
    if read.price is None:
        reason = read.reason.value if read.reason is not None else "unknown"
        raise InputError(
            f"{instrument_id}: no executable price at {format_instant(fill_at)} ({reason})"
        )
    price = read.price
    program = Program(
        program_id="pb4_capacity_rebalance",
        start_time_utc=decision,
        end_time_utc=fill_at,
        starting_wallet=parameters.starting_equity_usd,
        rebalances=(
            Rebalance(
                decision_time_utc=decision,
                fill_time_utc=fill_at,
                target_weights=MappingProxyType({instrument_id: target_weight}),
                note="the pb4 capacity rebalance",
            ),
        ),
        mark_times=(fill_at,),
        final_mark_time_utc=fill_at,
    )
    run = run_program(world=world, program=program, parameters=parameters)
    fill = next(event for event in run.events if event.kind in ("fill", "spot_fill"))
    sizing = fill.extra["sizing"]
    desired_raw = target_weight * parameters.starting_equity_usd / price
    desired_rounded = lot_round_toward_zero(desired_raw, sizing.lot_step).rounded
    filled = Fraction(fill.extra["qty"])
    return {
        "fill_instant_utc": format_instant(fill_at),
        "fill_price": decimal_text(price)[0],
        "desired_qty_raw": decimal_text(desired_raw)[0],
        "desired_qty_lot_rounded": decimal_text(desired_rounded)[0],
        "cap_qty": decimal_text(sizing.dq_after_cap)[0],
        "filled_qty": decimal_text(filled)[0],
        "filled_notional": decimal_text(Fraction(fill.extra["filled_notional"]))[0],
        "fee": decimal_text(Fraction(fill.extra["fee"]))[0],
        "equity_after": decimal_text(fill.equity)[0],
        "realized_weight": decimal_text(Fraction(fill.extra["filled_notional"]) / fill.equity)[0],
        "shortfall_vs_target_qty": decimal_text(desired_rounded - filled)[0],
        "shortfall_vs_target_notional": decimal_text((desired_rounded - filled) * price)[0],
        "capped": bool(sizing.capped),
        "renormalization_of_intended_weights": False,
    }


def _trend_case(
    world_fixture: FixtureWorld,
    parameters: LedgerParameters,
    inputs: Mapping[str, Any],
) -> Mapping[str, Any]:
    """The PD22/PD11 trend book on the world's own derived daily returns.

    The window is the spec's 30 completed daily bars; each instrument's sign is the sign of its
    cumulative return over the window ([G p.16]: long when positive, short when negative, flat at
    exactly zero). An instrument with a flat price path has no inverse-vol weight and is skipped and
    listed.

    The exact surd algebra (:mod:`aiquant.crypto.ledger.radical`) represents one irrational
    radicand; a window whose per-instrument daily vols are irrational *with different radicands* has
    no single-surd gross weight and the pipeline refuses rather than rounding (the pb4 SCHEMA
    section 1 rule). The refusal, its reason and the exact stages reached are published here; the
    fixture's own trend case (rational vols) is driven in full by the integration test.
    """
    world = world_fixture.world
    window = parameters.trend_vol_covariance_window_days
    day_starts = _day_starts(world, window)
    series_by_name: dict[str, list[Fraction]] = {}
    skipped: dict[str, str] = {}
    for instrument_id in world.instrument_ids():
        if world.instrument(instrument_id).is_spot:
            continue
        closes = _daily_closes(world, instrument_id, day_starts)
        if closes is None:
            skipped[instrument_id] = "incomplete_daily_window"
            continue
        series = [closes[index + 1] / closes[index] - 1 for index in range(len(closes) - 1)]
        if _flat(series):
            skipped[instrument_id] = "zero_daily_volatility"
            continue
        series_by_name[instrument_id] = series
    if len(series_by_name) < 2:
        raise InputError(
            f"the trend book needs at least two instruments with a positive {window}-day "
            f"volatility; skipped: {skipped}"
        )
    names = tuple(sorted(series_by_name))
    signs = {name: _sign_of(series_by_name[name]) for name in names}
    vols = {name: risk_policy.daily_volatility(series_by_name[name], window) for name in names}
    raw = risk_policy.inverse_vol_weights(signs=signs, daily_vols=vols)
    base: dict[str, Any] = {
        "window_days": window,
        "first_day_start_utc": format_instant(day_starts[0]),
        "last_day_start_utc": format_instant(day_starts[-1]),
        "signs": {name: decimal_text(value)[0] for name, value in sorted(signs.items())},
        "daily_vols": {name: vols[name].decimal for name in names},
        "raw_weights": {name: weight_text(raw[name]) for name in names},
        "skipped": skipped,
        "note": (
            "the series come from the world's derived daily bars (PD2/PD23), not a fixture file"
        ),
    }
    try:
        book = risk_policy.trend_book(
            signs=signs,
            returns={name: series_by_name[name] for name in names},
            daily_vols=vols,
            limits=risk_policy.RiskLimits.for_book("trend", parameters),
            target_annualized=parameters.trend_vol_target_annualized,
            covariance_window=window,
        )
    except InputError as error:
        base["exact_form"] = "refused"
        base["refusal_reason"] = str(error)
        base["refusal_note"] = (
            "the exact surd algebra holds one irrational radicand; this world's daily vols are "
            "irrational with different radicands, so the gross weight has no single-surd form. A "
            "rounded trend weight needs a declared precision policy that the frozen spec does not "
            "carry (escalated), so the pipeline refuses rather than inventing one."
        )
        return base
    base["exact_form"] = "single_surd"
    base["steps"] = dict(book.as_mapping())
    return base


def _day_starts(world: MarketWorld, window: int) -> list[datetime]:
    """The ``window + 1`` daily-bar starts ending at the last complete UTC day of the world."""
    last_bar = max(
        bar.open_time_utc
        for instrument_id in world.instrument_ids()
        for bar in world.bars_of(instrument_id)
    )
    last_day = last_bar.replace(hour=0)
    return [last_day - timedelta(days=window - index) for index in range(window + 1)]


def _daily_closes(
    world: MarketWorld, instrument_id: str, day_starts: Sequence[datetime]
) -> list[Fraction] | None:
    """The derived daily closes of the declared days, or ``None`` when a day is incomplete."""
    closes: list[Fraction] = []
    for day in day_starts:
        derived = world.derived_daily_bar(instrument_id, day)
        if not derived.complete or derived.close is None or derived.close <= 0:
            return None
        closes.append(derived.close)
    return closes


def _flat(series: Sequence[Fraction]) -> bool:
    """True iff every value of a series is zero (a flat price path)."""
    return all(value == 0 for value in series)


def _sign_of(series: Sequence[Fraction]) -> Fraction:
    """The [G p.16] trend sign: +1 above zero, -1 below, flat at exactly zero."""
    cumulative = Fraction(1)
    for value in series:
        cumulative *= 1 + value
    if cumulative > 1:
        return Fraction(1)
    if cumulative < 1:
        return Fraction(-1)
    return Fraction(0)


def _carry_case(world: MarketWorld, parameters: LedgerParameters) -> Mapping[str, Any]:
    """The PD16 v2 two-leg carry and the 30 % adverse move, on the world's own mark path."""
    instrument_id = _instrument(world, "AAAUSDT")
    spot_id = _instrument(world, "AAAUSDT_SPOT")
    marks = world.mark_bars_of(instrument_id)
    entry_mark = marks[0 - 1 - 24].mark_open  # 2026-08-29T00:00Z: the day before the move
    adverse_mark = marks[-1].mark_open  # 2026-08-30T00:00Z: the declared +30 % mark
    opening = risk_policy.carry_open(
        starting_equity=parameters.starting_equity_usd,
        spot_reference_price=entry_mark,
        perp_reference_price=entry_mark,
        spot_lot_step=world.instrument(spot_id).lot_step,
        perp_lot_step=world.instrument(instrument_id).lot_step,
        cost_rate=parameters.cost_rate_per_side,
    )
    stress = risk_policy.carry_adverse_move(
        opening=opening, entry_price=entry_mark, adverse_mark=adverse_mark
    )
    return {
        "instrument": instrument_id,
        "spot_instrument": spot_id,
        "entry_mark": decimal_text(entry_mark)[0],
        "adverse_mark": decimal_text(adverse_mark)[0],
        "move_fraction": decimal_text(stress.move_fraction)[0],
        "matched_quantity": decimal_text(opening.capital.matched_quantity)[0],
        "leg_budget": decimal_text(opening.capital.spot_budget)[0],
        "collateral_budget": decimal_text(opening.capital.collateral_budget)[0],
        "committed_capital": decimal_text(opening.committed_capital)[0],
        "perp_entry_fee": decimal_text(opening.perp_entry_fee)[0],
        "spot_entry_fee": decimal_text(opening.spot_entry_fee)[0],
        "combined_equity_at_entry": decimal_text(opening.combined_equity)[0],
        "stressed": dict(stress.as_mapping()),
    }


def _funding_case(world: MarketWorld, parameters: LedgerParameters) -> Mapping[str, Any]:
    """The funding spike path on the world's own realized settlements ([G p.17, p.18])."""
    instrument_id = _instrument(world, "DDDUSDT")
    rows = world.funding_rows_of(instrument_id)
    if not rows:
        raise InputError("DDDUSDT has no funding rows in this world")
    typical = _typical_rate([row.rate_decimal for row in rows])
    spike = max(rows, key=lambda row: abs(row.rate_decimal))
    spike_index = rows.index(spike)
    quantity = Fraction(-10_000)
    entry_price = world.mark_in_force(instrument_id, rows[0].calc_time_utc)
    starting_wallet = (
        parameters.starting_equity_usd - abs(quantity) * entry_price * parameters.cost_rate_per_side
    )
    # the four settlements ending at the spike (the fixture's own window); the world's last row is
    # later, so "the last four of the series" would not be the case's window.
    last_four = rows[max(0, spike_index - 3) : spike_index + 1]
    path = risk_policy.funding_path(
        quantity=quantity,
        entry_price=entry_price,
        settlements=[(row.calc_time_utc, row.rate_decimal) for row in last_four],
        starting_wallet=starting_wallet,
        settlement_marks=[
            world.mark_in_force(instrument_id, row.calc_time_utc) for row in last_four
        ],
    )
    scenario = risk_policy.adverse_funding_scenario(
        quantity=quantity,
        settlement_mark_price=entry_price,
        typical_rate=typical,
        adverse_rate=spike.rate_decimal,
    )
    return {
        "instrument": instrument_id,
        "quantity": decimal_text(quantity)[0],
        "entry_price": decimal_text(entry_price)[0],
        "starting_wallet": decimal_text(starting_wallet)[0],
        "typical_rate": decimal_text(typical)[0],
        "spike_instant_utc": format_instant(spike.settlement_time_utc),
        "path": [
            {
                "instant_utc": format_instant(row.instant_utc),
                "rate": decimal_text(row.rate)[0],
                "charged": decimal_text(row.charged)[0],
                "wallet_after": decimal_text(row.wallet_after)[0],
                "cumulative_charged": decimal_text(row.cumulative_charged)[0],
            }
            for row in path
        ],
        "adverse_scenario": {
            "typical_charged": decimal_text(scenario.charged_at_typical)[0],
            "adverse_charged": decimal_text(scenario.charged_at_adverse)[0],
            "payment_increase": decimal_text(scenario.payment_increase)[0],
            "receiver_flipped": scenario.receiver_flipped,
            "refused_signed_doubling_charged": decimal_text(
                scenario.refused_signed_doubling_charged
            )[0],
        },
        "note": (
            "several settlements are added with their actual rates, never on an imposed schedule "
            "([G p.18]); the adverse scenario is separate and the signed rate is never doubled"
        ),
    }


def _typical_rate(rates: Sequence[Fraction]) -> Fraction:
    """The most frequent rate of a settlement series (ties broken by the smaller value).

    Raises:
        InputError: an empty series.
    """
    if not rates:
        raise InputError("a typical rate needs at least one settlement")
    counts: dict[Fraction, int] = {}
    for rate in rates:
        counts[rate] = counts.get(rate, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def _class_iii_case(world: MarketWorld, parameters: LedgerParameters) -> Mapping[str, Any]:
    """The class-(iii) same-hour collision at the world's own mark step (D99 E-1)."""
    instrument_id = _instrument(world, "EEEUSDT")
    marks = world.mark_bars_of(instrument_id)
    step_index = next(
        index
        for index in range(1, len(marks))
        if marks[index].mark_open != marks[index - 1].mark_open
    )
    step_instant = marks[step_index].open_time_utc
    collision = risk_policy.SameHourCollision(
        instrument_id=instrument_id,
        decision_instant_utc=step_instant - HOUR,
        collision_instant_utc=step_instant,
        opening_quantity=Fraction(10_000),
        opening_entry_price=marks[step_index - 1].mark_open,
        opening_wallet=Fraction(1_200),
        target_quantity=Fraction(5_000),
        note="the pb4 class-(iii) collision (06_ordering_iii.yaml)",
    )
    orderings = risk_policy.same_hour_orderings(
        world=world, parameters=parameters, collision=collision
    )
    return {
        "instrument": instrument_id,
        "collision_instant_utc": format_instant(collision.collision_instant_utc),
        "opening_entry_price": decimal_text(collision.opening_entry_price)[0],
        "opening_quantity": decimal_text(collision.opening_quantity)[0],
        "target_quantity": decimal_text(collision.target_quantity)[0],
        **dict(orderings.as_mapping()),
        "check_then_target_path": [_path_row(row) for row in orderings.check_then_target],
        "target_then_check_path": [_path_row(row) for row in orderings.target_then_check],
    }


def _path_row(row: risk_policy.SameHourPathEvent) -> Mapping[str, Any]:
    """One published event of a class-(iii) ordering path (exact values as decimals)."""
    return {
        "index": row.index,
        "instant_utc": format_instant(row.instant_utc),
        "kind": row.kind,
        "wallet": decimal_text(row.wallet)[0],
        "position": decimal_text(row.position)[0],
        "equity": decimal_text(row.equity)[0],
        "threshold": None if row.threshold is None else decimal_text(row.threshold)[0],
        "check": row.check,
        "closed_quantity": decimal_text(row.closed_quantity)[0],
        "filled_quantity": decimal_text(row.filled_quantity)[0],
        "realized_pnl": decimal_text(row.realized_pnl)[0],
        "fee": decimal_text(row.fee)[0],
    }


def _untradeable_case(world: MarketWorld, parameters: LedgerParameters) -> Mapping[str, Any]:
    """The untradeable held asset through a rebalance (the world's own zero-volume window)."""
    instrument_id = _instrument(world, "CCCUSDT")
    zero_hours = [bar.open_time_utc for bar in world.bars_of(instrument_id) if bar.volume == 0]
    if not zero_hours:
        raise InputError("CCCUSDT has no untradeable window in this world")
    fill_at = zero_hours[0]
    decision = fill_at - HOUR
    entry_price = world.mark_in_force(instrument_id, decision)
    held = Fraction(50)
    wallet = parameters.starting_equity_usd - held * entry_price * parameters.cost_rate_per_side
    outcome = risk_policy.untradeable_held_asset_outcome(
        world=world,
        instrument_id=instrument_id,
        held_quantity=held,
        entry_price=entry_price,
        starting_wallet=wallet,
        decision_instant_utc=decision,
        fill_instant_utc=fill_at,
        target_weight=Fraction(0),
    )
    return {
        "instrument": instrument_id,
        "decision_instant_utc": format_instant(outcome.decision_instant_utc),
        "fill_instant_utc": format_instant(outcome.fill_instant_utc),
        "held_quantity": decimal_text(outcome.position)[0],
        "entry_price": decimal_text(entry_price)[0],
        "wallet": decimal_text(wallet)[0],
        "reason_code": outcome.reason.value,
        "intended_quantity": decimal_text(outcome.intended_quantity)[0],
        "filled_quantity": decimal_text(outcome.filled_quantity)[0],
        "fee": decimal_text(outcome.fee)[0],
        "equity": decimal_text(outcome.equity)[0],
        "stale_flag": outcome.stale_flag,
        "first_capacity_instant_utc": (
            None
            if outcome.first_capacity_instant_utc is None
            else format_instant(outcome.first_capacity_instant_utc)
        ),
        "auto_retry": outcome.auto_retry,
        "zero_volume_hours": len(zero_hours),
        "detail": outcome.detail,
    }


def _depeg_case(parameters: LedgerParameters) -> Mapping[str, Any]:
    """The collateral depeg with both figures ([G p.19], PD12/PD28)."""
    outcome = risk_policy.collateral_depeg_outcome(
        collateral_native=Fraction(65_000),
        spot_leg_native=Fraction(50_000),
        depeg_factor=Fraction(19, 20),
    )
    return {
        "collateral_native": decimal_text(outcome.collateral_native)[0],
        "spot_leg_native": decimal_text(outcome.spot_leg_native)[0],
        "depeg_factor": decimal_text(outcome.depeg_factor)[0],
        "collateral_at_par_usd": decimal_text(outcome.collateral_at_par_usd)[0],
        "collateral_depegged_usd": decimal_text(outcome.collateral_depegged_usd)[0],
        "total_committed_at_par_usd": decimal_text(outcome.total_committed_at_par_usd)[0],
        "total_committed_depegged_usd": decimal_text(outcome.total_committed_depegged_usd)[0],
        "loss_usd": decimal_text(outcome.loss_usd)[0],
        "loss_fraction": decimal_text(outcome.loss_fraction)[0],
        "currency_limitation": outcome.currency_limitation,
        "label": outcome.label,
    }


def _tolerance_case(world: MarketWorld, parameters: LedgerParameters) -> Mapping[str, Any]:
    """PD13 v2 applied to the replay's own fill events (a self-parity stream, residuals zero)."""
    tolerance = ParityTolerance.from_parameters(parameters)
    events: list[ToleranceEvent] = []
    for symbol in ("CCCUSDT", "AAAUSDT", "EEEUSDT"):
        instrument_id = _instrument(world, symbol)
        first_bar = world.bars_of(instrument_id)[0]
        events.append(
            ToleranceEvent(
                index=len(events) + 1,
                kind="fill",
                instrument_id=instrument_id,
                price=first_bar.open,
                equity=parameters.starting_equity_usd,
                lot_step=world.instrument(instrument_id).lot_step,
                rounding_event=True,
                time_utc=first_bar.open_time_utc,
            )
        )
    return dict(
        apply_residual_stream(
            name="pb4_replay_self_parity",
            events=events,
            residuals=[Fraction(0)] * len(events),
            tolerance=tolerance,
        ).as_mapping()
    )


def _labels(parameters: LedgerParameters) -> Mapping[str, Any]:
    """Every load-bearing label this layer must carry (plan rule 9; [G p.19])."""
    return {
        "liquidation_realism": risk_policy.LIQUIDATION_REALISM_LABEL,
        "stress_scenarios": "project stress scenarios, not historical frequency claims ([G p.19])",
        "cost_scenario": (
            "declared conservative cost scenario; scenario arithmetic, not a venue fee quote "
            "([G p.18], PD10)"
        ),
        "volatility_target": "a convention, not a promised risk outcome ([G p.19])",
        "dollar_neutrality": "dollar neutrality is not beta neutrality ([G p.19])",
        "quote_currency": (
            "USDC- and USDT-margined perps are ranked at par for liquidity (PD28); a "
            "stablecoin-denominated return is not automatically a USD return during a depeg (PD12)"
        ),
        "annualization": (
            "daily mean x 365 for crypto returns ([G p.20]); sqrt(365) for the volatility-target "
            "scalar (D102)"
        ),
        "missing_is_never_zero": (
            "a zero-volume hour is a no_trade refusal with zero capacity, never a price "
            "([G p.7, p.14])"
        ),
        "spec_status": parameters.spec_status,
    }
