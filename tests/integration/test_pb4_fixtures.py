"""PB4 cost model, risk layer and stress set against the hand fixtures (``.../hand/pb4``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   runs (the fixtures are owned by the independent fixture author, [G p.34], D46).
2. Files 00 to 07, value by value, through the **production API** (`aiquant.crypto.ledger.costs`,
   `.risk`, `.reference`, `.parity`, `.tolerance`, `.pb4_report`): the turnover arithmetic and its
   1x/2x/3x penalties; the risk pipeline (gross scaling, the instrument and leg caps in isolation,
   the trend book's inverse-vol -> covariance scalar -> caps-after-scaling chain with its radical
   form); the PD27 participation cap and the capped fill; the impact sensitivity; the five
   [G p.19] stress scenarios; the +1-bar delay and halved-volume stresses; the class-(iii) orderings
   with the 24.00 forced-close cost; and the PD13 v2 tolerance streams.
3. Reproducibility: the pb4 fixture world replays with one stable digest.

The implementation never reads an ``expected`` value; only this test does. Everything is compared as
an exact :class:`~fractions.Fraction` (or as the fixture's radical form), never as a float.

Recorded fixture findings (the fixtures are manifest-locked and are **not** edited here; each is
pinned by an assertion below so a re-derivation cannot change it silently):

* ``04_stress.yaml`` s3 publishes a funding wallet path whose sign contradicts [G p.17]'s "the
  position's cash flow is -q x M x f" and the fixture's own narrative ("the short pays 60.00 at the
  spike = 10x the 6.00 receipt"). Its ``charged`` values and its cumulative are correct; only
  ``wallet_after``/``equity`` add the charge instead of subtracting it. The production path applies
  [G p.17] (D98's settlement mark), and the test pins both readings.
* ``03_capacity_impact.yaml`` c1 publishes ``realized_weight`` on the equity *after* the fee,
  which is what the production fill's own equity is, so the two agree.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto.ledger import engine as fast_engine
from aiquant.crypto.ledger import reference as slow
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
    manifest_problems,
)
from aiquant.crypto.ledger.inputs import (
    HOUR,
    FixedQuantityFill,
    LedgerParameters,
    MarketWorld,
    Program,
    parse_instant,
)
from aiquant.crypto.ledger.parity import ParityTolerance
from aiquant.crypto.ledger.pb4_report import pb4_fixture_report
from aiquant.crypto.ledger.radical import Radical
from aiquant.crypto.ledger.tolerance import ToleranceEvent, apply_residual_stream
from aiquant.crypto.ledger_cli import main as cli_main
from aiquant.crypto.ledger_cli import run_and_check

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb4"
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"

#: The fixture's declared opening state / scenario inputs (06_ordering_iii.yaml, 04_stress.yaml).
CLASS_III_OPENING_QUANTITY = Fraction(10_000)
CLASS_III_OPENING_ENTRY = Fraction(5, 2)
CLASS_III_OPENING_WALLET = Fraction(1_200)
CLASS_III_TARGET_QUANTITY = Fraction(5_000)
DEPEG_FACTOR = Fraction(19, 20)


# ----------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    """``sha256sum -c MANIFEST.sha256`` plus "no unlisted file", before anything else runs."""
    problems = manifest_problems(FIXTURE_DIR)
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


@pytest.fixture(scope="module")
def fixture_world() -> FixtureWorld:
    """The pb4 world (its CSVs and instruments; no expected value)."""
    return load_fixture_world(FIXTURE_DIR)


@pytest.fixture(scope="module")
def world(fixture_world: FixtureWorld) -> MarketWorld:
    return fixture_world.world


@pytest.fixture(scope="module")
def parameters() -> LedgerParameters:
    return load_ledger_parameters(SPEC_PATH)


@pytest.fixture(scope="module")
def ids(world: MarketWorld) -> Mapping[str, str]:
    """``symbol -> instrument_id`` of the fixture world."""
    return {terms.symbol: instrument_id for instrument_id, terms in world.terms.items()}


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


def radical_of(value: Any) -> Radical:
    """The fixture's radical node as an exact :class:`Radical` (coefficient x sqrt(radicand))."""
    return Radical(
        Fraction(str(value["radical"]["coefficient"])), Fraction(str(value["radical"]["radicand"]))
    )


def check_number(node: Mapping[str, Any], value: Fraction, *, where: str) -> None:
    """One fixture number node against a computed exact value (fraction and decimal form)."""
    assert number(node) == value, f"{where}: {number(node)} != {value}"
    if node.get("decimal_is_exact"):
        from aiquant.runs.numbers import decimal_text

        text, exact = decimal_text(value)
        assert exact, f"{where}: the fixture calls {value} an exact decimal"
        assert str(node["decimal"]) == text, f"{where}: decimal {node['decimal']} != {text}"


def check_radical(node: Mapping[str, Any], value: Radical, *, where: str) -> None:
    """One fixture radical node against a computed surd (all three published parts)."""
    assert Fraction(str(node["radical"]["coefficient"])) == value.coefficient, (
        f"{where}: coefficient"
    )
    assert Fraction(str(node["radical"]["radicand"])) == value.radicand, f"{where}: radicand"
    assert str(node["decimal"]) == value.decimal, f"{where}: decimal"


# ------------------------------------------------------------------------------------------- world
def test_world_anchors(world: MarketWorld, fixture_world: FixtureWorld) -> None:
    """The declared calendar, the zero-volume window and the funding override are the world's."""
    inputs = fixture_world.anchors()
    assert inputs["calendar"]["first_instant"] == "2026-07-31T00:00:00.000Z"
    assert inputs["calendar"]["last_instant"] == "2026-08-30T23:59:59.999Z"
    ccc = next(i for i in world.instrument_ids() if world.instrument(i).symbol == "CCCUSDT")
    assert world.bars_of(ccc)[0].open_time_utc == parse_instant("2026-07-31T00:00:00.000Z")
    zero = [bar.open_time_utc for bar in world.bars_of(ccc) if bar.volume == 0]
    assert len(zero) == 6
    assert zero[0] == parse_instant("2026-08-28T01:00:00.000Z")
    assert zero[-1] == parse_instant("2026-08-28T06:00:00.000Z")
    ddd = next(i for i in world.instrument_ids() if world.instrument(i).symbol == "DDDUSDT")
    rows = world.funding_rows_of(ddd)
    spike = [row for row in rows if row.rate_decimal == Fraction(-3, 1000)]
    assert len(spike) == 1
    assert spike[0].calc_time_utc == parse_instant("2026-08-30T00:00:00.000Z")


# ---------------------------------------------------------------------------------------- 00 costs
def test_cost_scenario_and_worked_example(parameters: LedgerParameters) -> None:
    """[G p.18]'s 5 + 2 + 3 = 10 bp scenario and the worked example, verbatim."""
    doc = document("00_inputs.yaml")
    model = CostModel.from_parameters(parameters)
    assert model.taker_fee_bp_per_side == Fraction(5)
    assert model.half_spread_bp_per_side == Fraction(2)
    assert model.slippage_impact_bp_per_side == Fraction(3)
    assert model.total_bp_per_side == Fraction(10)
    assert model.rate_per_side(1) == Fraction(1, 1000)
    assert dict(model.cost_scenarios()) == {
        "1x": Fraction(1, 1000),
        "2x": Fraction(2, 1000),
        "3x": Fraction(3, 1000),
    }
    assert doc["input_parameters"][0]["id"] == "R-cost"
    # [G p.18]: $10,000 trading $4,000 at 10 bp costs $4 = 4 bp of equity; a gross 6 bp return
    # becomes 2 bp before funding and -2 bp at 2x.
    at_one = scenario_arithmetic(
        model=model,
        equity_usd=Fraction(10_000),
        traded_notional_usd=Fraction(4_000),
        gross_return_fraction=Fraction(6, 10_000),
    )
    assert at_one.cost_usd == Fraction(4)
    assert at_one.cost_bp_of_equity == Fraction(4)
    assert at_one.net_return_fraction * 10_000 == Fraction(2)
    at_two = scenario_arithmetic(
        model=model,
        equity_usd=Fraction(10_000),
        traded_notional_usd=Fraction(4_000),
        gross_return_fraction=Fraction(6, 10_000),
        multiplier=2,
    )
    assert at_two.cost_usd == Fraction(8)
    assert at_two.net_return_fraction * 10_000 == Fraction(-2)
    assert at_one.fee_usd == Fraction(2)
    assert at_one.half_spread_usd == Fraction(4, 5)
    assert at_one.slippage_impact_usd == Fraction(6, 5)
    assert "not a venue fee quote" in at_one.label
    # [G p.18]: a $2,000 long at +0.01 % is debited $0.20 and the short receives $0.20.
    from aiquant.crypto.ledger import funding as funding_math

    assert funding_math.funding_charged(
        quantity=Fraction(2_000, 100), settlement_mark_price=Fraction(100), rate=Fraction(1, 10_000)
    ) == Fraction(2, 10)
    assert funding_math.funding_charged(
        quantity=Fraction(-2_000, 100),
        settlement_mark_price=Fraction(100),
        rate=Fraction(1, 10_000),
    ) == Fraction(-2, 10)


# ----------------------------------------------------------------------------------- 01 turnover
def test_turnover_cases(parameters: LedgerParameters) -> None:
    """(A) Every turnover case, its per-asset deltas and its 1x/2x/3x cost penalties."""
    doc = document("01_turnover.yaml")
    model = CostModel.from_parameters(parameters)
    equity = number(doc["equity"])
    assert equity == parameters.starting_equity_usd
    assert number(doc["cost_rate"]) == model.total_bp_per_side / 10_000
    for key, section in doc["sections"].items():
        pretrade = {name: number(value) for name, value in section["pretrade"].items()}
        target = {name: number(value) for name, value in section["target"].items()}
        names = sorted(set(pretrade) | set(target))
        for name in names:
            delta = abs(target.get(name, Fraction(0)) - pretrade.get(name, Fraction(0)))
            check_number(
                section["per_asset_abs_delta"][name], delta, where=f"01 {key} delta {name}"
            )
        traded = turnover(pretrade_weights=pretrade, target_weights=target)
        check_number(section["turnover"], traded, where=f"01 {key} turnover")
        pretrade_gross = sum(abs(value) for value in pretrade.values())
        target_gross = sum(abs(value) for value in target.values())
        check_number(section["pretrade_gross"], pretrade_gross, where=f"01 {key} pretrade gross")
        check_number(section["target_gross"], target_gross, where=f"01 {key} target gross")
        for multiplier in model.scenario_multipliers:
            row = turnover_cost(
                model=model,
                pretrade_weights=pretrade,
                target_weights=target,
                equity=equity,
                multiplier=multiplier,
            )
            check_number(
                section["cost_penalty_usd"][f"{multiplier}x"],
                row.cost_usd,
                where=f"01 {key} cost {multiplier}x",
            )
            assert row.turnover == traded
            assert row.cost_usd == traded * equity * model.rate_per_side(multiplier)
    assert number(doc["sections"]["s1"]["turnover"]) == Fraction(2, 5)
    assert number(doc["sections"]["s4"]["turnover"]) == 0
    assert doc["sections"]["s4"]["cost_penalty_usd"]["3x"]["fraction"] in ("0", 0)


# ------------------------------------------------------------------------------ 02 risk limits
def test_risk_book_cases(parameters: LedgerParameters) -> None:
    """(B) b0-b3: gross scaling, the instrument cap and the leg cap, each in isolation."""
    doc = document("02_risk_limits.yaml")
    sections = doc["sections"]
    limits = risk_policy.RiskLimits.for_book("xsmom", parameters)

    def weights(section: Mapping[str, Any], key: str) -> dict[str, Fraction]:
        return {name: number(row) for name, row in section[key].items()}

    b0 = sections["b0_starting_book"]
    starting = risk_policy.book_of(weights(b0, "weights"))
    assert (starting.gross, starting.net, starting.unallocated) == (
        number(b0["gross"]),
        number(b0["net"]),
        number(b0["unallocated_weight"]),
    )
    assert number(b0["gross"]) <= parameters.gross_exposure_max
    assert number(b0["gross"]) > parameters.target_gross_exposure_max

    b1 = sections["b1_gross_breach"]
    candidate = weights(b1["candidate"], "weights")
    scaled = risk_policy.scale_to_gross(candidate, parameters.target_gross_exposure_max)
    scale = number(b1["scale_factor"])
    assert scale == parameters.target_gross_exposure_max / number(b1["candidate"]["gross"])
    check_number(b1["scale_factor"], scale, where="02 b1 scale")
    for name, want in b1["scaled"]["weights"].items():
        check_number(want, scaled.weights[name], where=f"02 b1 scaled {name}")
        assert scaled.weights[name] == candidate[name] * scale
    check_number(b1["scaled"]["gross"], scaled.gross, where="02 b1 scaled gross")
    check_number(b1["scaled"]["net"], scaled.net, where="02 b1 net")
    check_number(b1["scaled"]["unallocated_weight"], scaled.unallocated, where="02 b1 unallocated")

    b2 = sections["b2_instrument_cap"]
    capped = risk_policy.apply_caps(weights(b2["candidate"], "weights"), limits)
    for name, want in b2["capped"]["weights"].items():
        check_number(want, capped.after_instrument_cap.weights[name], where=f"02 b2 capped {name}")
    check_number(b2["capped"]["gross"], capped.after_instrument_cap.gross, where="02 b2 gross")
    check_number(b2["capped"]["net"], capped.after_instrument_cap.net, where="02 b2 net")
    check_number(
        b2["capped"]["unallocated_weight"],
        capped.after_instrument_cap.unallocated,
        where="02 b2 unallocated",
    )
    check_number(b2["excess_to_cash"], capped.instrument_excess, where="02 b2 excess")
    assert capped.instrument_excess == Fraction(12, 100) - parameters.instrument_weight_max
    assert capped.final.weights["AAA"] == parameters.instrument_weight_max
    assert capped.final.gross == number(b2["capped"]["gross"])

    # b3 isolates the leg rule: the instrument cap is neutralised on purpose (the section's own
    # note), and the final gross scale is the PD21 target.
    b3 = sections["b3_leg_cap"]
    leg_limits = _isolated_limits(limits, parameters)
    leg = risk_policy.apply_caps(weights(b3["candidate"], "weights"), leg_limits)
    for name, want in b3["after_leg_cap"]["weights"].items():
        check_number(want, leg.after_leg_cap.weights[name], where=f"02 b3 after leg {name}")
    check_number(b3["after_leg_cap"]["gross"], leg.after_leg_cap.gross, where="02 b3 leg gross")
    check_number(b3["after_leg_cap"]["net"], leg.after_leg_cap.net, where="02 b3 leg net")
    check_number(
        b3["leg_scale"], _as_fraction_weight(leg.scale_factors["leg"]), where="02 b3 scale"
    )
    final = risk_policy.apply_caps(
        weights(b3["candidate"], "weights"), _isolated_limits(limits, parameters, leg_gross=False)
    )
    for name, want in b3["final"]["weights"].items():
        check_number(want, final.final.weights[name], where=f"02 b3 final {name}")
    check_number(b3["final"]["gross"], final.final.gross, where="02 b3 final gross")
    check_number(b3["final"]["net"], final.final.net, where="02 b3 final net")
    check_number(
        b3["final"]["unallocated_weight"], final.final.unallocated, where="02 b3 final unallocated"
    )
    # D102's order and the fixture's own reading agree on this candidate's *final* book, and the
    # published alternative documents the divergence in the intermediates (SCHEMA section 4.3).
    alternative = risk_policy.apply_caps(
        weights(b3["candidate"], "weights"),
        leg_limits,
        order=risk_policy.CAPS_ORDER_PB4_ALTERNATIVE,
    )
    assert alternative.final.as_mapping() == leg.final.as_mapping()
    assert risk_policy.CAPS_ORDER == ("instrument", "leg", "gross")
    assert risk_policy.CAPS_ORDER_PB4_ALTERNATIVE == ("leg", "instrument", "gross")


def _isolated_limits(
    limits: risk_policy.RiskLimits, parameters: LedgerParameters, *, leg_gross: bool = True
) -> risk_policy.RiskLimits:
    """The b3 section's isolating limits: no instrument cap, the PD21 gross target after the leg."""
    import dataclasses

    return dataclasses.replace(
        limits,
        instrument_weight_max=Fraction(1),
        gross_target=(parameters.target_gross_exposure_max if not leg_gross else Fraction(1)),
    )


def _as_fraction_weight(value: risk_policy.Weight) -> Fraction:
    """A rational weight as an exact fraction (the isolating cases are rational)."""
    if isinstance(value, Fraction):
        return value
    rational = value.rational_value
    assert rational is not None, f"{value!r} is not rational"
    return rational


def test_trend_book_covariance_case(parameters: LedgerParameters) -> None:
    """(B) b4: inverse-vol -> covariance scalar -> caps after scaling, in radical form."""
    b4 = document("02_risk_limits.yaml")["sections"]["b4_trend_book_covariance"]
    returns = {
        "AAA": [number({"fraction": value}) for value in b4["inputs"]["returns_AAA"]["values"]],
        "BBB": [number({"fraction": value}) for value in b4["inputs"]["returns_BBB"]["values"]],
    }
    for name in ("AAA", "BBB"):
        node = b4["inputs"][f"returns_{name}"]
        check_number(node["mean"], sum(returns[name], Fraction(0)) / 30, where=f"02 b4 mean {name}")
        check_number(
            node["variance"], _population_variance(returns[name]), where=f"02 b4 var {name}"
        )
        check_number(
            node["vol"], _sqrt_exact(_population_variance(returns[name])), where="02 b4 vol"
        )
    covariance = b4["covariance_2x2"]
    names, matrix = risk_policy.population_covariance(returns, window=30)
    assert names == ("AAA", "BBB")
    check_number(covariance["var_AAA"], matrix[0][0], where="02 b4 var_AAA")
    check_number(covariance["var_BBB"], matrix[1][1], where="02 b4 var_BBB")
    check_number(covariance["cov_AAA_BBB"], matrix[0][1], where="02 b4 cov")
    check_number(
        covariance["correlation"],
        _as_fraction_weight(matrix[0][1]) / (Fraction(1, 50) * Fraction(1, 100)),
        where="02 b4 rho",
    )

    limits = risk_policy.RiskLimits.for_book("trend", parameters)
    signs = {"AAA": number(b4["inputs"]["sign_AAA"]), "BBB": number(b4["inputs"]["sign_BBB"])}
    raw = risk_policy.inverse_vol_weights(
        signs=signs, daily_vols={"AAA": Fraction(1, 50), "BBB": Fraction(1, 100)}
    )
    for name in ("AAA", "BBB"):
        check_number(b4["raw_weights"][name], raw[name], where=f"02 b4 raw {name}")
    book = risk_policy.trend_book(
        signs=signs,
        returns=returns,
        limits=limits,
        target_annualized=parameters.trend_vol_target_annualized,
        covariance_window=parameters.trend_vol_covariance_window_days,
    )
    assert parameters.trend_vol_target_annualized == Fraction(1, 10)
    assert parameters.trend_vol_covariance_window_days == 30
    for name in ("AAA", "BBB"):
        check_number(
            b4["normalized"]["weights"][name], book.normalized.weights[name], where="02 b4 norm"
        )
    check_number(b4["normalized"]["gross_before"], book.raw_gross, where="02 b4 raw gross")
    quadratic = b4["quadratic_form"]
    for term, node in quadratic["terms"].items():
        assert node["fraction"], term
    check_number(
        quadratic["wT_Sigma_w"], _as_fraction_weight(book.daily_variance), where="02 b4 w'Sw"
    )
    check_radical(
        b4["scalar"]["sigma_daily"],
        Radical.of_square(_as_fraction_weight(book.daily_variance)),
        where="02 b4 sigma_daily",
    )
    check_radical(
        b4["scalar"]["sigma_annualized"],
        Radical.of_square(_as_fraction_weight(book.daily_variance) * 365),
        where="02 b4 sigma_ann",
    )
    assert str(b4["scalar"]["k"]["decimal"]) == book.scalar.decimal
    assert (
        book.scalar.radical.as_mapping()["coefficient"]
        == b4["scalar"]["k"]["radical"]["coefficient"]
    )
    assert book.scalar.radical.as_mapping()["radicand"] == b4["scalar"]["k"]["radical"]["radicand"]
    for name in ("AAA", "BBB"):
        check_radical(
            b4["scaled_weights"][name], book.scaled.weights[name], where=f"02 b4 scaled {name}"
        )
    assert b4["caps"]["cap_binds_AAA"] is True
    assert b4["caps"]["cap_binds_BBB"] is True
    assert book.cap_binds is True
    for name, node in b4["caps"]["capped_weights"].items():
        check_number(node, book.caps.final.weights[name], where=f"02 b4 capped {name}")
    realized = b4["realized"]
    for name, node in realized["final_weights"].items():
        check_number(node, book.caps.final.weights[name], where=f"02 b4 final {name}")
    check_number(realized["gross"], book.realized_gross, where="02 b4 realized gross")
    check_number(realized["net"], book.realized_net, where="02 b4 realized net")
    check_number(realized["unallocated"], book.unallocated, where="02 b4 unallocated")
    check_radical(
        realized["realized_annualized_vol"],
        book.realized_annualized_volatility,
        where="02 b4 realized vol",
    )
    # the D102 order and the fixture's alternative agree on b4 (only the instrument cap binds)
    alternative = risk_policy.apply_caps(
        book.normalized.weights,
        limits,
        vol_scalar=book.scalar.radical,
        order=risk_policy.CAPS_ORDER_PB4_ALTERNATIVE,
    )
    assert alternative.final.as_mapping() == book.caps.final.as_mapping()


def _population_variance(series: Sequence[Fraction]) -> Fraction:
    mean = sum(series, Fraction(0)) / len(series)
    return sum(((value - mean) ** 2 for value in series), Fraction(0)) / len(series)


def _sqrt_exact(square: Fraction) -> Fraction:
    radical = Radical.of_square(square)
    rational = radical.rational_value
    assert rational is not None
    return rational


# --------------------------------------------------------------------------- 03 capacity / impact
def test_capacity_case(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """(C) c1: the PD27 window, the quote median, the cap, the capped fill and the shortfall."""
    c1 = document("03_capacity_impact.yaml")["sections"]["c1_participation_cap"]
    ccc = ids["CCCUSDT"]
    decision = parse_instant(str(c1["decision_instant"]))
    assert decision == parse_instant("2026-08-30T00:00:00.000Z")
    assert c1["window_hours"] == str(parameters.participation_window_hours)
    window = world.completed_bars(ccc, decision)[-parameters.participation_window_hours :]
    multiset: dict[Fraction, int] = {}
    for bar in window:
        multiset[bar.volume] = multiset.get(bar.volume, 0) + 1
    for row in c1["window_multiset"]:
        assert multiset[Fraction(str(row["volume"]))] == int(row["hours"])
    completed = world.completed_bars(ccc, decision)[-parameters.participation_window_hours :]
    volumes = sorted(bar.volume for bar in completed)
    base_median = (volumes[len(volumes) // 2 - 1] + volumes[len(volumes) // 2]) / 2
    check_number(c1["median_volume"], base_median, where="03 c1 median volume")
    quote_median = world.median_hourly_quote_volume(
        ccc, decision, parameters.participation_window_hours
    )
    check_number(c1["median_quote_volume"], quote_median, where="03 c1 quote median")
    assert quote_median == base_median * world.mark_in_force(ccc, decision)
    cap = participation_cap_notional(
        median_hourly_quote_volume=quote_median,
        participation_max=parameters.participation_max,
    )
    check_number(c1["cap_fraction"], parameters.participation_max, where="03 c1 cap fraction")
    check_number(c1["cap_notional"], cap.cap_notional_usd, where="03 c1 cap")

    # the exact pipeline from the same inputs (the fixture's own derivation)
    price = world.executable_read(ccc, decision + HOUR).price
    assert price == Fraction(120)
    desired_raw = number({"fraction": "1/5"}) * parameters.starting_equity_usd / price
    check_number(c1["desired_qty_before_rounding"], desired_raw, where="03 c1 raw q")
    rounding = lot_round_toward_zero(desired_raw, world.instrument(ccc).lot_step)
    check_number(c1["desired_qty"], rounding.rounded, where="03 c1 desired q")
    cap_qty = cap.cap_notional_usd / price
    check_number(c1["cap_qty"], cap_qty, where="03 c1 cap q")
    filled = lot_round_toward_zero(min(rounding.rounded, cap_qty), world.instrument(ccc).lot_step)
    check_number(c1["filled_qty"], filled.rounded, where="03 c1 filled q")
    check_number(c1["filled_notional"], filled.rounded * price, where="03 c1 notional")
    fee = filled.rounded * price * parameters.cost_rate_per_side
    check_number(c1["fee"], fee, where="03 c1 fee")
    check_number(
        c1["shortfall_vs_target_qty"],
        rounding.rounded - filled.rounded,
        where="03 c1 shortfall qty",
    )
    check_number(
        c1["shortfall_vs_target_notional"],
        (rounding.rounded - filled.rounded) * price,
        where="03 c1 shortfall notional",
    )
    check_number(
        c1["shortfall_vs_intended_notional"],
        number({"fraction": "1/5"}) * parameters.starting_equity_usd - filled.rounded * price,
        where="03 c1 shortfall intended",
    )
    assert c1["no_renormalization"] is True
    # ... and the report's own run of the same rebalance publishes the same decimals
    run = pb4_fixture_report(FIXTURE_DIR).items["capacity"]["baseline_fill"]
    assert run["desired_qty_lot_rounded"] == str(c1["desired_qty"]["decimal"])
    assert run["filled_qty"] == str(c1["filled_qty"]["decimal"])
    assert run["filled_notional"] == str(c1["filled_notional"]["decimal"])
    assert run["fee"] == str(c1["fee"]["decimal"])
    assert run["realized_weight"] == str(c1["realized_weight"]["decimal"])
    assert round(Fraction(run["realized_weight"]) - 0, 15) == round(Fraction(12_000, 99_988), 15)


def test_impact_sensitivity(parameters: LedgerParameters) -> None:
    """(C) c2: the [G p.18] impact sensitivity for Y in {0.5, 1, 2} with its exact radicands."""
    c2 = document("03_capacity_impact.yaml")["sections"]["c2_impact_sensitivity"]
    order = number(c2["order_notional"])
    volume = number(c2["daily_volume"])
    daily_vol = number(c2["daily_vol"])
    check_number(c2["ratio"], order / volume, where="03 c2 ratio")
    check_radical(c2["sqrt_ratio"], Radical.of_square(order / volume), where="03 c2 sqrt ratio")
    estimates = impact_scenarios(
        parameters=parameters,
        order_notional=order,
        daily_volume=volume,
        daily_volatility=daily_vol,
    )
    assert set(estimates) == {"0.5", "1", "2"}
    assert [estimate.coefficient_y for estimate in estimates.values()] == [
        Fraction(1, 2),
        Fraction(1),
        Fraction(2),
    ]
    assert set(c2["impacts"]) == {"1/2", "1", "2"}
    for key, node in c2["impacts"].items():
        coefficient = Fraction(key)
        estimate = next(value for value in estimates.values() if value.coefficient_y == coefficient)
        assert estimate.coefficient_y == coefficient
        check_radical(
            node["impact_fraction"],
            Radical.of_square(estimate.exact_square),
            where=f"03 c2 Y={key}",
        )
        check_radical(
            node["impact_bp"],
            Radical.of_square(estimate.exact_square_bp),
            where=f"03 c2 bp Y={key}",
        )
        assert estimate.decimal == str(node["impact_fraction"]["decimal"])
        assert estimate.bp_decimal() == str(node["impact_bp"]["decimal"])


# ----------------------------------------------------------------------------------- 04 stress
def test_carry_short_30pct_stress(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """(D1) the carry short under the 30 % move: collateral survives, no spot transfer."""
    s1 = document("04_stress.yaml")["sections"]["s1_carry_short_30pct"]
    aaa = ids["AAAUSDT"]
    entry = world.mark_in_force(aaa, parse_instant("2026-08-29T00:00:00.000Z"))
    adverse = world.mark_in_force(aaa, parse_instant("2026-08-30T00:00:00.000Z"))
    check_number(s1["inputs"]["equity_base"], parameters.starting_equity_usd, where="04 s1 equity")
    check_number(
        s1["inputs"]["leg_notional"], parameters.starting_equity_usd / 2, where="04 s1 leg"
    )
    check_number(s1["inputs"]["cost_rate"], parameters.cost_rate_per_side, where="04 s1 cost")
    assert entry == Fraction(30_000)
    assert adverse == Fraction(39_000)
    opening = risk_policy.carry_open(
        starting_equity=parameters.starting_equity_usd,
        spot_reference_price=entry,
        perp_reference_price=entry,
        spot_lot_step=world.instrument(aaa).lot_step,
        perp_lot_step=world.instrument(aaa).lot_step,
        cost_rate=parameters.cost_rate_per_side,
    )
    # D119/R-5 (the frozen reading): each leg sized from 0.5E with the 10 bp cost reserve, matched
    # at the smaller lot-rounded quantity -> floor_to_lot(50,000/1.001/30,000) = 333/200. The pb5
    # fixture's still-no-reserve 151/125 is the single outstanding divergence, marked in
    # tests/unit/crypto/test_pb3_policy.py::test_carry_sizing_is_the_r5_cost_reserve.
    assert number(s1["inputs"]["matched_qty"]) == Fraction(333, 200)
    check_number(s1["inputs"]["matched_qty"], opening.capital.matched_quantity, where="04 s1 q")
    check_number(s1["inputs"]["entry_fee_each_leg"], opening.perp_entry_fee, where="04 s1 fee")
    check_number(s1["inputs"]["collateral"], opening.capital.collateral_budget, where="04 s1 coll")
    check_number(s1["inputs"]["spot_account"], opening.capital.spot_budget, where="04 s1 spot")
    check_number(
        s1["inputs"]["maintenance_fraction"],
        risk_policy.MarginModel().maintenance_fraction,
        where="04 s1 mm",
    )
    entry_event, mark_event = s1["events"]
    check_number(entry_event["perp_position"], -opening.capital.matched_quantity, where="04 s1 pos")
    check_number(entry_event["perp_collateral_wallet"], opening.perp_wallet, where="04 s1 wallet")
    check_number(entry_event["perp_unrealized"], Fraction(0), where="04 s1 unreal")
    check_number(entry_event["perp_equity"], opening.perp_equity, where="04 s1 perp eq")
    check_number(entry_event["spot_position"], opening.spot_position, where="04 s1 spot pos")
    check_number(entry_event["spot_cash"], opening.spot_cash, where="04 s1 spot cash")
    check_number(entry_event["spot_equity"], opening.spot_equity, where="04 s1 spot eq")
    check_number(entry_event["combined_equity"], opening.combined_equity, where="04 s1 combined")
    check_number(entry_event["fees_cum"], opening.fees_cum, where="04 s1 fees")
    stress = risk_policy.carry_adverse_move(
        opening=opening, entry_price=entry, adverse_mark=adverse
    )
    check_number(mark_event["perp_unrealized"], stress.perp_unrealized, where="04 s1 unreal 2")
    check_number(mark_event["perp_equity"], stress.perp_equity, where="04 s1 perp eq 2")
    check_number(mark_event["loss_inside_equity"], stress.loss_inside_equity, where="04 s1 loss")
    check_number(
        mark_event["survival_check"]["threshold"], stress.maintenance_threshold, where="04 s1 thr"
    )
    check_number(
        mark_event["survival_check"]["margin_surplus"], stress.margin_surplus, where="04 s1 surplus"
    )
    check_number(
        mark_event["survival_check"]["initial_ratio_requirement"],
        stress.initial_ratio_requirement,
        where="04 s1 1.3x",
    )
    check_number(mark_event["spot_equity"], stress.spot_equity, where="04 s1 spot eq 2")
    check_number(
        mark_event["transfer_from_spot"], stress.transfer_from_spot, where="04 s1 transfer"
    )
    check_number(mark_event["combined_equity"], stress.combined_equity, where="04 s1 combined 2")
    check_number(mark_event["fees_cum"], opening.fees_cum, where="04 s1 fees 2")
    assert stress.transfer_from_spot == 0
    assert stress.survives is True
    assert stress.margin_surplus > 0
    assert stress.initial_ratio_top_up == Fraction("34450.45")
    assert stress.combined_equity == Fraction(115_000) - opening.fees_cum
    assert stress.label == "liquidation realism limited"


def test_mark_trade_dislocation(world: MarketWorld, ids: Mapping[str, str]) -> None:
    """(D2) the dislocation day: both marking readings and the sensitivity."""
    s2 = document("04_stress.yaml")["sections"]["s2_dislocation"]
    aaa = ids["AAAUSDT"]
    instant = parse_instant("2026-08-08T00:00:00.000Z")
    trade = world.bar_opening_at(aaa, instant)
    assert trade is not None
    assert trade.open == Fraction(29_000)
    assert world.mark_in_force(aaa, instant) == Fraction(32_000)
    position = number(s2["inputs"]["position"])
    entry_price = Fraction(30_000)
    wallet = Fraction(100_000) - position * entry_price * Fraction(1, 1000)
    check_number(s2["inputs"]["entry_fee"], Fraction(100_000) - wallet, where="04 s2 fee")
    check_number(s2["inputs"]["wallet"], wallet, where="04 s2 wallet")
    outcome = risk_policy.mark_trade_dislocation(
        position=position,
        entry_price=entry_price,
        trade_price=trade.open,
        mark_price=Fraction(32_000),
        wallet=wallet,
    )
    event = s2["events"][0]
    check_number(event["equity_marked"], outcome.equity_marked, where="04 s2 eq mark")
    check_number(
        event["equity_at_trade_close"], outcome.equity_at_trade_close, where="04 s2 eq trade"
    )
    check_number(event["marking_sensitivity"], outcome.marking_sensitivity, where="04 s2 sens")
    check_number(
        event["instrument_weight_marked"], outcome.instrument_weight_marked, where="04 s2 w mark"
    )
    check_number(
        event["instrument_weight_trade"], outcome.instrument_weight_trade, where="04 s2 w trade"
    )


def test_funding_spike_path(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """(D3) the funding spike: the charges and the recorded wallet-path erratum."""
    s3 = document("04_stress.yaml")["sections"]["s3_funding_spike"]
    ddd = ids["DDDUSDT"]
    quantity = number(s3["inputs"]["short_qty"])
    entry_price = Fraction(2)
    check_number(s3["inputs"]["entry_fee"], abs(quantity) * entry_price / 1000, where="04 s3 fee")
    wallet0 = number(s3["inputs"]["wallet0"])
    rows = world.funding_rows_of(ddd)
    spike_index = next(
        index for index, row in enumerate(rows) if row.rate_decimal == Fraction(-3, 1000)
    )
    settlements = [
        (row.calc_time_utc, row.rate_decimal) for row in rows[spike_index - 3 : spike_index + 1]
    ]
    marks = [world.mark_in_force(ddd, instant) for instant, _ in settlements]
    assert all(mark == Fraction(2) for mark in marks)
    path = risk_policy.funding_path(
        quantity=quantity,
        entry_price=entry_price,
        settlements=settlements,
        starting_wallet=wallet0,
        settlement_marks=marks,
    )
    for event, row in zip(s3["events"], path, strict=True):
        check_number(event["charged"], row.charged, where=f"04 s3 charged {row.index}")
        check_number(event["cumulative_charged"], row.cumulative_charged, where="04 s3 cum")
        # FIXTURE ERRATUM (pinned, never applied): the fixture's wallet path is
        # ``wallet = wallet + charged``, while [G p.17] fixes the cash flow at ``-q.M.f`` (i.e.
        # ``wallet - charged``) - which is also what the fixture's own narrative states ("the short
        # pays 60.00 at the spike = 10x the 6.00 receipt"). Its ``charged`` values, its cumulative
        # and its spike are all correct; only ``wallet_after``/``equity`` carry the flipped sign.
        # The production path applies [G p.17] and the fixture stays manifest-locked (D108(a)
        # precedent); closure = a re-derivation by the fixture author.
        assert number(event["wallet_after"]) == wallet0 + row.cumulative_charged, (
            f"04 s3 event {row.index}: the fixture is expected to publish wallet + charged "
            f"({wallet0 + row.cumulative_charged}); a re-derivation would change this assertion"
        )
        assert number(event["equity"]) == number(event["wallet_after"])
        assert row.wallet_after == wallet0 - row.cumulative_charged
    # [G p.17] with the fixture's own rates: a positive rate pays the SHORT, so the wallet rises
    # until the spike, and the spike then debits it.
    assert path[0].wallet_after > wallet0
    assert path[0].cumulative_charged == Fraction(-6)
    assert path[-1].wallet_after < path[-2].wallet_after
    assert path[-1].charged == Fraction(60)
    assert path[-1].cumulative_charged == Fraction(42)
    assert s3["counterfactual_refused"]["label"] == "REFUSED reading (asserted against)"
    scenario = risk_policy.adverse_funding_scenario(
        quantity=quantity,
        settlement_mark_price=entry_price,
        typical_rate=number(s3["inputs"]["typical_rate"]),
        adverse_rate=number(s3["inputs"]["spike_rate"]),
    )
    assert scenario.charged_at_typical == Fraction(-6)
    assert scenario.charged_at_adverse == Fraction(60)
    assert scenario.payment_increase == Fraction(66)
    assert scenario.receiver_flipped is True
    # the refused doubling: 2 x (-6) = -12 is still a receipt, a LARGER P&L for a receiver
    assert scenario.refused_signed_doubling_charged == Fraction(-12)
    assert scenario.refuses_doubling is True


def test_untradeable_held_asset(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """(D4) the refused order, the carried position, the re-entry and the later fill."""
    s4 = document("04_stress.yaml")["sections"]["s4_untradeable_held"]
    ccc = ids["CCCUSDT"]
    decision = parse_instant(str(s4["inputs"]["decision_instant"]))
    fill_at = parse_instant(str(s4["inputs"]["fill_instant"]))
    held = number(s4["inputs"]["held_qty"])
    entry_price = Fraction(120)
    wallet = Fraction(100_000) - held * entry_price / 1000
    check_number(s4["inputs"]["entry_fee"], Fraction(100_000) - wallet, where="04 s4 fee")
    check_number(s4["inputs"]["wallet"], wallet, where="04 s4 wallet")
    outcome = risk_policy.untradeable_held_asset_outcome(
        world=world,
        instrument_id=ccc,
        held_quantity=held,
        entry_price=entry_price,
        starting_wallet=wallet,
        decision_instant_utc=decision,
        fill_instant_utc=fill_at,
        target_weight=Fraction(0),
    )
    events = s4["events"]
    assert outcome.reason.value == events[1]["reason_code"] == "no_trade"
    assert outcome.stale_flag is events[1]["stale_flag"] is True
    check_number(events[1]["filled_qty"], outcome.filled_quantity, where="04 s4 filled")
    check_number(events[1]["fee"], outcome.fee, where="04 s4 fee 0")
    check_number(events[0]["order_qty"], outcome.intended_quantity, where="04 s4 order qty")
    check_number(events[1]["position"], outcome.position, where="04 s4 carried")
    check_number(events[1]["equity"], outcome.equity, where="04 s4 equity")
    check_number(events[5]["fee"], held * entry_price / 1000, where="04 s4 re-entry fee")
    check_number(
        events[5]["wallet_after"], wallet - held * entry_price / 1000, where="04 s4 wallet 2"
    )
    assert outcome.first_capacity_instant_utc is not None
    assert (
        outcome.first_capacity_instant_utc.strftime("%Y-%m-%dT%H:%M:%S")
        == s4["events"][3]["first_capacity_hour"][:19]
    )
    assert outcome.auto_retry is False
    check_number(events[3]["executed_qty"], Fraction(0), where="04 s4 no retry")


def test_collateral_depeg(parameters: LedgerParameters) -> None:
    """(D5) both figures and the currency limitation (PD12/PD28)."""
    s5 = document("04_stress.yaml")["sections"]["s5_collateral_depeg"]
    check_number(s5["inputs"]["depeg_factor"], DEPEG_FACTOR, where="04 s5 factor")
    outcome = risk_policy.collateral_depeg_outcome(
        collateral_native=Fraction(65_000),
        spot_leg_native=Fraction(50_000),
        depeg_factor=DEPEG_FACTOR,
    )
    check_number(
        s5["figures"]["at_par"]["collateral_usd"], outcome.collateral_at_par_usd, where="04 s5 par"
    )
    check_number(
        s5["figures"]["at_par"]["total_committed_usd"],
        outcome.total_committed_at_par_usd,
        where="04 s5 par total",
    )
    check_number(
        s5["figures"]["depegged"]["collateral_usd"],
        outcome.collateral_depegged_usd,
        where="04 s5 depeg",
    )
    check_number(
        s5["figures"]["depegged"]["total_committed_usd"],
        outcome.total_committed_depegged_usd,
        where="04 s5 depeg total",
    )
    check_number(s5["figures"]["depegged"]["loss"], outcome.loss_usd, where="04 s5 loss")
    check_number(
        s5["figures"]["depegged"]["loss_fraction"], outcome.loss_fraction, where="04 s5 loss frac"
    )
    assert outcome.total_committed_at_par_usd == parameters.starting_equity_usd * Fraction(115, 100)
    assert (
        "stablecoin-denominated return is not automatically a USD return"
        in outcome.currency_limitation
    )
    assert outcome.label.startswith("project stress scenario")


# ----------------------------------------------------------------------------- 05 delay / volume
def test_delay_and_halved_volume(
    world: MarketWorld, fixture_world: FixtureWorld, parameters: LedgerParameters
) -> None:
    """(E) the +1-bar delay recompute and the halved-volume capacity case."""
    doc = document("05_delay_volume.yaml")["sections"]
    report = pb4_fixture_report(FIXTURE_DIR).items["capacity"]
    d1 = doc["d1_delay_plus_one_bar"]
    decision = parse_instant(str(d1["decision_instant"]))
    assert (
        risk_policy.fill_instant(decision).strftime("%Y-%m-%dT%H:%M:%S")
        == d1["baseline_fill_instant"][:19]
    )
    assert (
        risk_policy.fill_instant(decision, extra_bars=1).strftime("%Y-%m-%dT%H:%M:%S")
        == d1["stress_fill_instant"][:19]
    )
    assert Fraction(str(report["cap_notional_usd"])) == number(d1["cap_notional"])
    ccc = next(i for i in world.instrument_ids() if world.instrument(i).symbol == "CCCUSDT")
    completed = world.completed_bars(ccc, decision)[-parameters.participation_window_hours :]
    quote_volumes = sorted(bar.quote_volume for bar in completed)
    quote_median = (
        quote_volumes[len(quote_volumes) // 2 - 1] + quote_volumes[len(quote_volumes) // 2]
    ) / 2
    cap_notional = parameters.participation_max * quote_median
    check_number(d1["cap_notional"], cap_notional, where="05 d1 cap")
    lot = world.instrument(ccc).lot_step
    for label, extra_bars, node in (
        ("baseline", 0, d1["baseline"]),
        ("stress_delay", 1, d1["stress_delay"]),
    ):
        fill_at = risk_policy.fill_instant(decision, extra_bars=extra_bars)
        fill_price = world.executable_read(ccc, fill_at).price
        assert fill_price == number({"fraction": node["fill_price"]}), f"05 {label} price"
        raw = number({"fraction": "1/5"}) * parameters.starting_equity_usd / fill_price
        check_number(node["desired_qty_raw"], raw, where=f"05 {label} raw")
        desired = lot_round_toward_zero(raw, lot).rounded
        check_number(node["desired_qty"], desired, where=f"05 {label} q")
        cap_qty = cap_notional / fill_price
        check_number(node["cap_qty"], cap_qty, where=f"05 {label} cap q")
        filled = lot_round_toward_zero(min(desired, cap_qty), lot).rounded
        check_number(node["filled_qty"], filled, where=f"05 {label} fill")
        check_number(node["filled_notional"], filled * fill_price, where=f"05 {label} notional")
        fee = filled * fill_price * parameters.cost_rate_per_side
        check_number(node["fee"], fee, where=f"05 {label} fee")
        check_number(
            node["equity_after"], parameters.starting_equity_usd - fee, where=f"05 {label} equity"
        )
        check_number(
            node["shortfall_vs_target"],
            (desired - filled) * fill_price,
            where=f"05 {label} shortfall",
        )
    d2 = doc["d2_halved_volume"]
    halved = risk_policy.volume_scaled_world(world, Fraction(1, 2))
    for row in d2["halved_multiset"]:
        volume = Fraction(str(row["volume"]))
        hours = int(row["hours"])
        assert hours == sum(
            1
            for bar in halved.completed_bars(ccc, decision)[
                -parameters.participation_window_hours :
            ]
            if bar.volume == volume
        ), f"05 d2 multiset {volume}"
    halved_quote_volumes = sorted(
        bar.quote_volume
        for bar in halved.completed_bars(ccc, decision)[-parameters.participation_window_hours :]
    )
    halved_median = (
        halved_quote_volumes[len(halved_quote_volumes) // 2 - 1]
        + halved_quote_volumes[len(halved_quote_volumes) // 2]
    ) / 2
    check_number(d2["median_volume"], halved_median / 120, where="05 d2 median")
    check_number(d2["median_quote_volume"], halved_median, where="05 d2 quote")
    halved_cap = parameters.participation_max * halved_median
    check_number(d2["cap_notional"], halved_cap, where="05 d2 cap")
    fill_at = risk_policy.fill_instant(decision)
    fill_price = halved.executable_read(ccc, fill_at).price
    assert fill_price == number({"fraction": d2["fill"]["fill_price"]})
    desired = lot_round_toward_zero(
        number({"fraction": "1/5"}) * parameters.starting_equity_usd / fill_price, lot
    ).rounded
    check_number(d2["fill"]["desired_qty"], desired, where="05 d2 q")
    cap_qty = halved_cap / fill_price
    check_number(d2["fill"]["cap_qty"], cap_qty, where="05 d2 cap q")
    filled = lot_round_toward_zero(min(desired, cap_qty), lot).rounded
    check_number(d2["fill"]["filled_qty"], filled, where="05 d2 fill")
    check_number(d2["fill"]["filled_notional"], filled * fill_price, where="05 d2 notional")
    check_number(
        d2["fill"]["fee"], filled * fill_price * parameters.cost_rate_per_side, where="05 d2 fee"
    )
    check_number(
        d2["fill"]["shortfall_vs_target"], (desired - filled) * fill_price, where="05 d2 shortfall"
    )
    check_number(
        d2["fill"]["shortfall_vs_intended"],
        number({"fraction": "1/5"}) * parameters.starting_equity_usd - filled * fill_price,
        where="05 d2 intended",
    )
    halved_world = risk_policy.volume_scaled_world(world, Fraction(1, 2))
    assert halved_world.instrument_ids() == world.instrument_ids()
    assert halved_world.epoch_start_utc == world.epoch_start_utc
    ccc = next(i for i in world.instrument_ids() if world.instrument(i).symbol == "CCCUSDT")
    first = world.bars_of(ccc)[0]
    half_first = halved_world.bars_of(ccc)[0]
    assert half_first.volume == first.volume / 2
    assert half_first.quote_volume == first.quote_volume / 2
    assert half_first.open == first.open


# -------------------------------------------------------------------------- 06 class-(iii)
def test_class_iii_orderings(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """(F) both orderings of the same-hour collision, their paths and the 24.00 sensitivity."""
    doc = document("06_ordering_iii.yaml")
    eee = ids["EEEUSDT"]
    check_number(doc["opening_state"]["position"], CLASS_III_OPENING_QUANTITY, where="06 q0")
    check_number(doc["opening_state"]["wallet"], CLASS_III_OPENING_WALLET, where="06 wallet")
    assert Fraction(str(doc["opening_state"]["entry"])) == CLASS_III_OPENING_ENTRY
    assert doc["input_parameters"]["liquidation_rule"].startswith(
        "close the WHOLE position to flat"
    )
    assert doc["input_parameters"]["label"].startswith("liquidation realism limited")
    check_number(
        doc["input_parameters"]["maintenance_fraction"],
        risk_policy.MarginModel().maintenance_fraction,
        where="06 mm",
    )
    collision = risk_policy.SameHourCollision(
        instrument_id=eee,
        decision_instant_utc=parse_instant(str(doc["collision"]["decision_instant"])),
        collision_instant_utc=parse_instant("2026-08-09T04:00:00.000Z"),
        opening_quantity=CLASS_III_OPENING_QUANTITY,
        opening_entry_price=CLASS_III_OPENING_ENTRY,
        opening_wallet=CLASS_III_OPENING_WALLET,
        target_quantity=CLASS_III_TARGET_QUANTITY,
    )
    orderings = risk_policy.same_hour_orderings(
        world=world, parameters=parameters, collision=collision
    )
    for label, path, expected in (
        ("A", orderings.check_then_target, doc["ordering_A_check_then_target"]["events"]),
        ("B", orderings.target_then_check, doc["ordering_B_target_then_check"]["events"]),
    ):
        assert len(path) == len(expected), f"06 {label}: {len(path)} events vs {len(expected)}"
        for event, node in zip(path, expected, strict=True):
            if "equity" in node:
                check_number(
                    node["equity"], event.equity, where=f"06 {label} e{event.index} equity"
                )
            if "wallet" in node:
                check_number(
                    node["wallet"], event.wallet, where=f"06 {label} e{event.index} wallet"
                )
            if "threshold" in node:
                assert event.threshold is not None
                check_number(
                    node["threshold"], event.threshold, where=f"06 {label} e{event.index} thr"
                )
            if "position" in node:
                check_number(
                    node["position"], event.position, where=f"06 {label} e{event.index} pos"
                )
            if "cost" in node:
                check_number(node["cost"], event.fee, where=f"06 {label} e{event.index} cost")
            if "realized" in node:
                check_number(
                    node["realized"],
                    event.realized_pnl,
                    where=f"06 {label} e{event.index} realized",
                )
            if "closed_qty" in node:
                check_number(
                    node["closed_qty"],
                    event.closed_quantity,
                    where=f"06 {label} e{event.index} closed",
                )
            if "filled_qty" in node:
                check_number(
                    node["filled_qty"],
                    event.filled_quantity,
                    where=f"06 {label} e{event.index} filled",
                )
            if "fee" in node:
                check_number(node["fee"], event.fee, where=f"06 {label} e{event.index} fee")
    sensitivity = doc["sensitivity"]
    check_number(sensitivity["equity_A"], orderings.equity_check_then_target, where="06 equity A")
    check_number(sensitivity["equity_B"], orderings.equity_target_then_check, where="06 equity B")
    check_number(sensitivity["difference_B_minus_A"], orderings.sensitivity, where="06 sensitivity")
    assert orderings.equity_check_then_target == Fraction(164)
    assert orderings.equity_target_then_check == Fraction(188)
    assert orderings.sensitivity == Fraction(24)
    check_number(sensitivity["difference_B_minus_A"], orderings.forced_close_cost, where="06 cost")
    assert orderings.equity_differs is True
    assert orderings.sensitivity_explained is True
    assert orderings.liquidation_price == Fraction(24, 10)
    assert orderings.label == "liquidation realism limited"


def test_class_iii_reduction_through_the_pb3_engines(
    world: MarketWorld, ids: Mapping[str, str], parameters: LedgerParameters
) -> None:
    """The venue reduction convention: the 06 collision reproduces through both PB3 engines.

    The fixture's ordering-B target change (reduce +10,000 -> +5,000 at 2.40; D113(a)) must not
    re-average the entry: wallet 688, entry 2.50, realized -500, equity 188. The re-average
    counterfactual (wallet 1,188, entry 2.466..., equity 854.67) fails these assertions, and the
    production slow-vs-fast parity path must pass on the same case.
    """
    doc = document("06_ordering_iii.yaml")
    eee = ids["EEEUSDT"]
    collision_hour = parse_instant("2026-08-09T04:00:00.000Z")
    program = Program(
        program_id="pb4_class_iii_reduction",
        start_time_utc=parse_instant(str(doc["collision"]["decision_instant"])),
        end_time_utc=collision_hour,
        starting_wallet=CLASS_III_OPENING_WALLET,
        initial_positions={eee: CLASS_III_OPENING_QUANTITY},
        initial_entries={eee: CLASS_III_OPENING_ENTRY},
        fills=(
            FixedQuantityFill(
                instrument_id=eee, instant_utc=collision_hour, quantity=Fraction(-5_000)
            ),
        ),
        final_mark_time_utc=collision_hour,
    )
    reference = slow.run_program(world=world, program=program, parameters=parameters)
    fill_row = reference.events[1]
    assert fill_row.kind == "fill"
    assert fill_row.wallet == Fraction(688)
    assert fill_row.entries[eee] == CLASS_III_OPENING_ENTRY
    assert fill_row.extra["realized_delta"] == Fraction(-500)
    assert fill_row.unrealized_pnl == Fraction(-500)
    assert fill_row.equity == 188
    assert reference.final_wallet == 688
    assert reference.realized_pnl_cum == -500
    assert reference.final_equity == 188
    assert all(event.residual == 0 for event in reference.events)
    check_number(doc["sensitivity"]["equity_B"], reference.final_equity, where="06 pb3 equity B")
    # the fast engine's float64 twin lands on the same numbers (float64 noise only)
    fast = fast_engine.run_program_fast(world=world, program=program, parameters=parameters)
    fast_fill = fast.events[1]
    assert abs(fast_fill.wallet - 688.0) < 1e-9
    assert abs(fast_fill.entries[eee] - float(CLASS_III_OPENING_ENTRY)) < 1e-12
    assert abs(fast_fill.extra["realized_delta"] - (-500.0)) < 1e-9
    assert abs(fast.final_equity - 188.0) < 1e-9
    assert fast.max_abs_residual < 1e-9
    # the production slow-vs-fast parity path passes on the reduction case
    _reference, report, problems = run_and_check(
        world=world,
        program=program,
        parameters=parameters,
        tolerance=ParityTolerance.from_parameters(parameters),
    )
    assert not problems
    assert report.passed
    assert report.largest_single_event_residual <= report.applied_total_tolerance


# ------------------------------------------------------------------------------- 07 tolerance
def test_tolerance_streams(parameters: LedgerParameters) -> None:
    """(G) the PD13 v2 per-event bounds, the materiality cap and the three verdict streams."""
    doc = document("07_tolerance_application.yaml")
    tolerance = ParityTolerance.from_parameters(parameters)
    events = [
        ToleranceEvent(
            index=int(row["index"]),
            kind="fill" if row["rounding_event"] else "mark",
            instrument_id=row["instrument"],
            price=Fraction(str(row["price"])),
            equity=number(row["equity"]),
            lot_step=Fraction(str(doc["lot_steps"][row["instrument"]])),
            rounding_event=bool(row["rounding_event"]),
            time_utc=parse_instant("2026-08-30T00:00:00.000Z"),
        )
        for row in doc["events"]
    ]
    for event, row in zip(events, doc["events"], strict=True):
        check_number(
            row["per_event_bound"],
            tolerance.per_event_bound(
                lot_step_notional_2x=2 * event.lot_step * event.price, small_fixture=False
            ),
            where=f"07 bound {event.index}",
        )
    check_number(
        doc["mean_equity"], sum(e.equity for e in events) / len(events), where="07 mean equity"
    )
    check_number(
        doc["materiality_cap"],
        tolerance.materiality_cap(number(doc["mean_equity"])),
        where="07 cap",
    )
    for stream in doc["streams"]:
        report = apply_residual_stream(
            name=stream["name"],
            events=events,
            residuals=[Fraction(str(value)) for value in stream["residuals"]],
            tolerance=tolerance,
        )
        check_number(
            stream["sum_of_bounds"] if "sum_of_bounds" in stream else doc["sum_of_bounds"],
            report.sum_of_bounds,
            where=f"07 {stream['name']} bounds",
        )
        check_number(stream["total"], report.total_residual, where=f"07 {stream['name']} total")
        check_number(
            stream["largest"],
            report.largest_single_event_residual,
            where=f"07 {stream['name']} largest",
        )
        assert report.largest_single_event_index == int(stream["largest_event"])
        assert report.verdict.value == stream["verdict"] == stream["verdict_expected"]
        assert list(report.unexplained_events) == list(stream["unexplained_events"])
        assert report.cap_exceeded is bool(stream["cap_exceeded"])
        assert report.per_event_bounds_satisfied is bool(stream["per_event_bounds_satisfied"])
        assert report.blocks_promotion is (stream["verdict"] == "BLOCK")
    check_number(
        doc["sum_of_bounds"],
        sum(
            tolerance.per_event_bound(
                lot_step_notional_2x=2 * e.lot_step * e.price, small_fixture=False
            )
            for e in events
        ),
        where="07 sum of bounds",
    )
    check_number(
        doc["applied_tolerance"],
        min(number(doc["sum_of_bounds"]), tolerance.materiality_cap(number(doc["mean_equity"]))),
        where="07 applied",
    )


# ---------------------------------------------------------------------------------- the report
def test_pb4_report_matches_the_fixture_and_is_stable() -> None:
    """The pb4 world's replay: the report's own numbers match the fixtures and two runs agree."""
    first = pb4_fixture_report(FIXTURE_DIR)
    second = pb4_fixture_report(FIXTURE_DIR)
    assert first.digest == second.digest
    assert first.as_text() == second.as_text()
    items = first.items
    assert items["spec_status"] == "FROZEN_v3"
    assert items["spec_sha256"]
    assert items["cost_model"]["total_bp_per_side"] == "10"
    assert items["cost_model"]["worked_example"]["1x"]["cost_usd"] == "4"
    assert items["cost_model"]["worked_example"]["2x"]["net_return_bp"] == "-2"
    assert items["turnover"]["turnover"] == "0.4"
    assert items["capacity"]["cap_notional_usd"] == "12000"
    assert items["capacity"]["halved_volume"]["cap_notional_usd"] == "6000"
    assert items["class_iii"]["equity_check_then_target"] == "164"
    assert items["class_iii"]["equity_target_then_check"] == "188"
    assert items["class_iii"]["sensitivity"] == "24"
    assert items["carry"]["stressed"]["transfer_from_spot"] == "0"
    assert items["carry"]["stressed"]["survives"] is True
    assert items["untradeable"]["reason_code"] == "no_trade"
    assert items["depeg"]["loss_usd"] == "3250"
    assert items["tolerance"]["verdict"] == "PASS"
    assert items["labels"]["liquidation_realism"] == "liquidation realism limited"


def test_cli_replays_pb4_with_a_stable_digest() -> None:
    """``--fixture pb4`` twice: identical output, one digest, the load-bearing lines."""
    first = _cli_output()
    second = _cli_output()
    assert first == second
    lines = first.splitlines()
    assert lines[0].startswith("pb4  ")
    digest = lines[0].split()[1]
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")
    assert "class-(iii) equity 164 vs 188" in first
    assert "liquidation" in first or "carry stress survives" in first
    assert "declared scenario, not a venue fee quote" in first


def _cli_output() -> str:
    """Run the ledger CLI's pb4 replay in-process and return its stdout."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli_main(
            ["--fixture", "pb4", "--fixture-dir", str(FIXTURE_DIR), "--spec", str(SPEC_PATH)]
        )
    assert status == 0, err.getvalue()
    return out.getvalue()


def test_cli_refusals_still_hold_for_pb4(tmp_path: Path) -> None:
    """A broken manifest and a non-frozen spec are refused for the pb4 family too."""
    out, err = io.StringIO(), io.StringIO()
    empty = tmp_path / "empty"
    empty.mkdir()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli_main(["--fixture", "pb4", "--fixture-dir", str(empty)])
    assert status == 1
    assert "FIXTURE MANIFEST VIOLATED" in err.getvalue()
    draft = tmp_path / "spec.yaml"
    draft.write_text(
        SPEC_PATH.read_text(encoding="utf-8").replace('value: "FROZEN_v3"', 'value: "DRAFT_v9"', 1),
        encoding="utf-8",
    )
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli_main(
            ["--fixture", "pb4", "--fixture-dir", str(FIXTURE_DIR), "--spec", str(draft)]
        )
    assert status == 2
    assert "REFUSED" in err.getvalue()


def test_rejection_paths_are_loud(parameters: LedgerParameters) -> None:
    """Every rejection path of the PB4 layer is loud (no silent absolute values)."""
    model = CostModel.from_parameters(parameters)
    with pytest.raises(InputError):
        model.fill_cost(instrument_id="X", fill_notional=Fraction(-1))
    with pytest.raises(InputError):
        model.rate_per_side(4)
    with pytest.raises(InputError):
        scenario_arithmetic(model=model, equity_usd=Fraction(0), traded_notional_usd=Fraction(1))
    with pytest.raises(InputError):
        participation_cap_notional(
            median_hourly_quote_volume=Fraction(-1), participation_max=Fraction(1, 1000)
        )
    with pytest.raises(InputError):
        participation_cap_notional(
            median_hourly_quote_volume=Fraction(1), participation_max=Fraction(0)
        )
    with pytest.raises(InputError):
        lot_round_toward_zero(Fraction(1), Fraction(0))
    with pytest.raises(InputError):
        risk_policy.fill_instant(parse_instant("2026-08-30T00:00:00.000Z"), extra_bars=-1)
    with pytest.raises(InputError):
        risk_policy.volume_scaled_world(MarketWorld.__new__(MarketWorld), Fraction(-1))
    with pytest.raises(InputError):
        risk_policy.collateral_depeg_outcome(
            collateral_native=Fraction(1), spot_leg_native=Fraction(1), depeg_factor=Fraction(2)
        )
    with pytest.raises(InputError):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(1),
            typical_rate=Fraction(0),
            adverse_rate=Fraction(1),
        )
    with pytest.raises(InputError):
        risk_policy.adverse_funding_scenario(
            quantity=Fraction(1),
            settlement_mark_price=Fraction(1),
            typical_rate=Fraction(1, 1000),
            adverse_rate=Fraction(2, 1000),
        )
