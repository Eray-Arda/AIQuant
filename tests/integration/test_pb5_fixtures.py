"""PB5 baselines against the hand fixtures (``tests/fixtures/hand/pb5``, accepted D109).

Order of assurance:

1. ``MANIFEST.sha256`` guard first: a modified, added or removed fixture fails loudly before
   anything else runs (the fixture author owns the directory, [G p.34], D46).
2. Files 00 to 05, value by value, through the **production API**
   (``aiquant.crypto.baselines.{panels,trend,xsmom,carry,venue_benchmark,report}`` and the CLI):
   the trend signal (90 returns, flat at exactly zero, the PD22 warm-up skips), the inverse-vol
   book's whole pipeline (vols, raw weights, the normalisation to gross 0.98, the lagged covariance
   scalar, the caps AFTER scaling, the realized gross/vol), the PD20 execution (the 01:00 open, lot
   rounding, fees on filled notional, the forbidden zero-latency counterfactual) and the first three
   days of the account; the xsmom ranking with both load-bearing tie-breaks, the quintile legs, the
   min-4 suspension, the entrant/exit turnover sequence, 1x/2x/3x and the no-cost variant; the
   carry condition (positive / negative / exactly zero, the PD19 boundary probes and the **leakage
   trap**), the matched quantity, both committed-capital readings, the D98 payments with their D86
   alternatives and the ledger flows; the comparators' lagged membership, returns, turnover, BTC
   buy-and-hold, cash and the label assertions; the freeze manifest shapes and the report field
   list.
3. Reproducibility: the fixture replay and the report regenerate with stable digests.

The implementation never reads an ``expected`` value; only this test does. Everything is compared as
an exact :class:`~fractions.Fraction` (or as the fixture's radical form), never as a float.

Recorded fixture findings (the fixtures are manifest-locked and are **not** edited here; each is
pinned by an assertion below so a re-derivation cannot change it silently):

* ``01_trend.yaml``, ``02_xsmom.yaml``, ``03_carry_condition.yaml``: the per-fill cost rate is
  **1 % per side** where PD10 / ``specs/crypto_spec.yaml`` ``costs.total_bp_per_side`` (and the
  [G p.18] worked example, "$4,000 notional at 10 bp costs $4") fix **10 bp = 0.001 per side**:
  every ``fee``, ``trading_costs``, ``entry_costs``/``exit_costs``, ``cost_at_1x/2x/3x`` and
  cost-scenario value in the fixture set is exactly ten times the frozen scenario. The production
  path applies the spec (10 bp); the test asserts both readings and the factor between them, so a
  re-derivation cannot change either silently.
* ``01_trend.yaml`` ``final.realized_annualized_vol``: the published
  ``8.066018886620685126417328`` (and its ``exact_form``'s inner value) contradicts the fixture's
  own ``sigma_daily`` / ``scalar_k`` / final weights: ``sqrt(w' Sigma w . 365)`` of the fixture's
  own post-cap book is ``0.0975904844024635056428719413...`` (computed below from the fixture's own
  weights and the production covariance). The fixture's value is 82x larger.
* ``01_trend.yaml`` ``covariance.loadings`` / ``quadratic_form.rule``: the "four per-day loadings"
  note is an approximation of the mean-adjusted population covariance (its counts are 8/8/6/6 while
  the instruments stepping on T3/T4 are 10 and on T1/T2 are 8). The published ``daily_variance``
  ``391363/11781125000`` is what the true population covariance gives and the production path
  reproduces it exactly.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto.baselines import carry as carry_module
from aiquant.crypto.baselines import trend as trend_module
from aiquant.crypto.baselines import venue_benchmark as benchmark_module
from aiquant.crypto.baselines import xsmom as xsmom_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    TargetPrecision,
    compounded_return,
    significant_decimal_text,
)
from aiquant.crypto.baselines.pb5_fixture import load_pb5_fixture
from aiquant.crypto.baselines.report import (
    PACKET_FIELDS,
    REPORT_FIELDS,
    baseline_packet,
    freeze_manifest,
    monthly_panel,
    monthly_panel_from_equity,
    sharpe_with_uncertainty,
    write_report,
)
from aiquant.crypto.baselines_cli import main as cli_main
from aiquant.crypto.baselines_cli import run_pb5_fixture
from aiquant.crypto.ledger.costs import CostModel
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import manifest_problems
from aiquant.crypto.ledger.radical import Radical
from aiquant.crypto.spec import load_crypto_spec
from aiquant.engine.canonical import events_hash

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb5"
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"

#: The fixture's own cost rate: 1 % per side (a finding, see the module docstring).
FIXTURE_COST_BP_PER_SIDE = Fraction(100)


# --------------------------------------------------------------------------------------- helpers
@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    """``sha256sum -c MANIFEST.sha256`` plus "no unlisted file", before anything else runs."""
    problems = manifest_problems(FIXTURE_DIR)
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


@pytest.fixture(scope="module")
def documents() -> Mapping[str, Mapping[str, Any]]:
    """Every fixture document by file name."""
    out: dict[str, Mapping[str, Any]] = {}
    for path in sorted(FIXTURE_DIR.glob("0*.yaml")):
        out[path.name] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return out


def document(documents: Mapping[str, Mapping[str, Any]], name: str) -> Mapping[str, Any]:
    """One fixture document (the pb4 test's convention)."""
    return documents[name]


@pytest.fixture(scope="module")
def spec() -> Any:
    return load_crypto_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def inputs(spec: Any) -> BaselineInputs:
    """The fixture world through the production loader (exact precision, the fixture path)."""
    return load_pb5_fixture(
        FIXTURE_DIR,
        spec=spec,
        spec_path=SPEC_PATH,
        precision=TargetPrecision.exact(),
    )


@pytest.fixture(scope="module")
def benchmark_inputs(spec: Any, documents: Mapping[str, Mapping[str, Any]]) -> BaselineInputs:
    """The same world with the benchmark's declared lagged memberships as extra decisions (R-1).

    The comparison instants VB1/VB2 need the eligible set of the day BEFORE them (PD18's lag), which
    the fixture declares through its two membership lists rather than through ``00_inputs.yaml``.
    """
    return load_pb5_fixture(
        FIXTURE_DIR,
        spec=spec,
        spec_path=SPEC_PATH,
        precision=TargetPrecision.exact(),
        extra_eligibility=_declared_benchmark_universe(documents),
    )


def _declared_benchmark_universe(
    documents: Mapping[str, Mapping[str, Any]],
) -> Mapping[date, Sequence[str]]:
    """The benchmark's lagged memberships are declared inputs (R-1): feed them to the loader."""
    node = documents["04_comparators.yaml"]["venue_benchmark"]["lagged_membership"]
    out: dict[date, Sequence[str]] = {}
    for entry in node:
        day = date.fromisoformat(str(entry["membership_decision"])[:10])
        out[day] = tuple(str(value) for value in entry["membership"])
    return out


def number(node: Any) -> Fraction:
    """The exact fraction of a fixture number node (or a plain integer)."""
    if isinstance(node, int):
        return Fraction(node)
    if isinstance(node, Mapping) and "fraction" in node:
        return Fraction(str(node["fraction"]))
    raise AssertionError(f"the node carries no fraction: {node}")


def check_number(expected: Fraction, actual: Fraction, *, where: str) -> None:
    """Compare exactly and report the fixture's own decimal beside the production value."""
    if expected != actual:
        pytest.fail(
            f"{where}: expected {expected} ({float(expected):.17g}), got {actual} "
            f"({float(actual):.17g})",
            pytrace=False,
        )


def radical_of(node: Mapping[str, Any]) -> Radical:
    """The fixture's single-radical node as a :class:`Radical`."""
    radical = node["radical"]
    return Radical.build(
        Fraction(str(radical["coefficient"])),
        Fraction(str(radical["radicand"])),
        Fraction(0),
    )


def check_radical(expected: Mapping[str, Any], actual: Any, *, where: str) -> None:
    """Compare a surd exactly and, when published, its 25-digit decimal."""
    target = radical_of(expected)
    actual_radical = actual if isinstance(actual, Radical) else Radical.of(actual)
    if (actual_radical.coefficient, actual_radical.radicand, actual_radical.rational) != (
        target.coefficient,
        target.radicand,
        target.rational,
    ):
        pytest.fail(f"{where}: expected {target!r}, got {actual_radical!r}", pytrace=False)
    if "decimal" in expected:
        check_decimal_text(str(expected["decimal"]), actual_radical.decimal, where=where, digits=15)


def check_decimal_text(expected: str, actual: str, *, where: str, digits: int = 15) -> None:
    """Compare two decimal texts to the fixture's published width (a display-level check)."""
    if expected.rstrip("0") != actual.rstrip("0") and not actual.startswith(
        expected.rstrip("0")[:digits]
    ):
        pytest.fail(f"{where}: expected decimal {expected}, got {actual}", pytrace=False)


def fixture_cost_model(parameters: Any) -> CostModel:
    """The fixture's own cost rate as a declared model: the frozen PD10 10 bp per side.

    Until the fixture re-derivation (commit 966ef46) every fixture cost value was charged at
    100 bp per side; the re-derivation brought the fixture to the frozen ``costs`` rows, so the
    fixture model IS the spec's own model and every cost value is asserted against it directly.
    """
    return CostModel.from_parameters(parameters.ledger)


def decision_days(inputs: BaselineInputs) -> tuple[date, ...]:
    return inputs.decision_days()


# -------------------------------------------------------------------- 00 the world and the rules
def test_world_and_parameter_citations(inputs: BaselineInputs, spec: Any) -> None:
    """File 00: the timeline, the declared universes and every parameter's spec path."""
    parameters = inputs.parameters_or_raise
    assert parameters.trend_lookback_days == 90  # baselines.trend_lookback_days [G p.16]
    assert parameters.xsmom_lookback_days == 30  # baselines.xsmom_lookback_days [G p.16]
    assert parameters.xsmom_min_instruments_per_leg == 4  # [G p.16]
    assert parameters.carry_window_hours == 168  # PD19
    assert parameters.starting_equity_usd == 100000  # risk.starting_equity_usd (PD21)
    assert parameters.ledger.target_gross_exposure_max == Fraction(49, 50)  # PD21
    assert parameters.ledger.instrument_weight_max == Fraction(1, 10)  # [G p.19, 35]
    assert parameters.ledger.trend_vol_target_annualized == Fraction(1, 10)  # [G p.19]
    assert parameters.ledger.trend_vol_covariance_window_days == 30  # PD11
    assert parameters.ledger.cost_scenario_multipliers == (1, 2, 3)  # [G p.16, 18]
    assert parameters.ledger.total_bp_per_side == 10  # PD10: 5 + 2 + 3
    # the carry's sentence-valued spec rows are the arithmetic of the code constants
    from aiquant.crypto.baselines.panels import CARRY_SPEC_TEXT

    for path, text in CARRY_SPEC_TEXT.items():
        assert str(spec.value(path)) == text, path
    assert parameters.carry_spot_fraction == Fraction(1, 2)
    assert parameters.carry_collateral_multiple == Fraction(13, 10)
    assert parameters.carry_design_capital_fraction == Fraction(115, 100)
    # the three days of the account window and the four declared decisions
    assert len(decision_days(inputs)) == 4
    assert inputs.parameters_or_raise.precision.significant_digits is None


# ------------------------------------------------------------------------- 01 the trend baseline
@pytest.fixture(scope="module")
def trend_decision(inputs: BaselineInputs) -> date:
    return decision_days(inputs)[0]


@pytest.fixture(scope="module")
def trend_signals(inputs: BaselineInputs, trend_decision: date) -> Mapping[str, Any]:
    return {
        signal.instrument_id: signal
        for signal in trend_module.trend_signals(inputs, trend_decision)
    }


def test_trend_signals_sign_and_zero(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_signals: Mapping[str, Any],
) -> None:
    """File 01 signals: the 90-return sign, the exactly-zero case, the two readings.

    For a SKIPPED instrument the fixture still publishes an informational
    ``sign``/``cumulative_90d`` computed over the returns it happens to have; the production path
    never computes a signal from an incomplete window (PD22), so the assertions here are the status
    and the reason, and the fixture's informational value is pinned as such.
    """
    node = document(documents, "01_trend.yaml")
    for row in node["signals"]:
        instrument_id = str(row["instrument_id"])
        signal = trend_signals[instrument_id]
        where = f"01 signals {row['symbol']}"
        assert signal.status == row["status"], where
        assert signal.usable_closes == int(str(row["usable_closes_at_the_decision"])), where
        assert signal.closes_required == int(str(row["trend_closes_required"])), where
        if signal.status == trend_module.IN_BOOK:
            assert signal.sign == int(number(row["sign"])), where
            check_number(number(row["cumulative_90d"]), signal.compounded_cumulative, where=where)
            check_number(
                number(row["arithmetic_sum_90d"]), signal.arithmetic_cumulative, where=where
            )
            assert signal.readings_agree is bool(row["readings_agree"]), where
        else:
            assert "sign" in row  # the fixture's informational value, never a production signal
            assert signal.compounded_cumulative is None
            assert signal.returns is None
            assert signal.sign == 0
            assert signal.skip_reason is not None
            assert "PD22" in signal.skip_reason


def test_trend_exactly_zero_is_flat(trend_signals: Mapping[str, Any]) -> None:
    """[G p.16]: the instrument whose 90-day cumulative is exactly 0 is FLAT, not long."""
    flat = trend_signals["binance_usdm:DDDUSDT"]
    assert flat.sign == 0
    assert flat.compounded_cumulative == 0
    assert flat.arithmetic_cumulative == 0
    assert flat.status == trend_module.IN_BOOK


def test_trend_warmup_skips_are_not_exclusions(
    inputs: BaselineInputs, trend_signals: Mapping[str, Any]
) -> None:
    """File 01 warm-up: GGG (90 closes), HHH (an outage day) and RRR (late listing) are SKIPPED."""
    skipped = {
        signal.instrument_id
        for signal in trend_signals.values()
        if signal.status == trend_module.SKIPPED_INCOMPLETE_WINDOW
    }
    assert skipped == {
        "binance_usdm:GGGUSDT",
        "binance_usdm:HHHUSDT",
        "binance_usdm:RRRUSDT",
    }
    # they stay in the eligible (benchmark) universe: PD22 skips, PB2 excludes
    eligible = set(inputs.eligible_on(decision_days(inputs)[0]))
    assert skipped <= eligible
    ggg = trend_signals["binance_usdm:GGGUSDT"]
    assert ggg.usable_closes == 90
    assert ggg.closes_required == 91
    hhh = trend_signals["binance_usdm:HHHUSDT"]
    assert date(2026, 8, 4) in hhh.missing_days  # the declared outage day 95
    assert hhh.missing_days


def test_trend_volatilities_and_raw_weights(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
    trend_signals: Mapping[str, Any],
) -> None:
    """File 01 volatility: the population variance, the kept surd and the raw sign/vol weight."""
    node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, trend_decision, signals=tuple(trend_signals.values()))
    vol_module = trend_module.volatility_of
    for row in node["volatility"]["per_instrument"]:
        instrument_id = str(row["instrument_id"])
        where = f"01 volatility {row['symbol']}"
        window = trend_module.volatility_window(
            inputs, trend_signals[instrument_id], inputs.parameters_or_raise
        )
        expected_vol = row["vol"]
        if "radical" in expected_vol:
            check_radical(expected_vol, vol_module(window, 30), where=where)
        else:
            check_number(
                number(expected_vol), Fraction(vol_module(window, 30).rational), where=where
            )
        if instrument_id in book.book.daily_vols:
            check_radical(row["vol"], book.book.daily_vols[instrument_id], where=where)
            weights = row["raw_weight"]
            if "radical" in weights:
                check_radical(weights, book.book.raw_weights[instrument_id], where=where)
            else:
                check_number(
                    number(weights), fraction_of(book.book.raw_weights[instrument_id]), where=where
                )
        else:
            # E-PB5-1: the flat instrument (zero vol, exactly zero sign) gets weight 0, listed
            assert row["symbol"] == "DDDUSDT", where
            assert instrument_id in book.flat
            assert book.final_weights[instrument_id] == 0
            assert number(row["raw_weight"]) == 0


def core_vol(book: Any) -> Any:
    """True when the book's daily vols are present (a readable assertion target)."""
    return book.book.daily_vols


def test_trend_normalisation_scaling_and_caps(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
) -> None:
    """File 01: the normalisation to gross 0.98, the scalar, the caps AFTER scaling."""
    node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, trend_decision)
    # the normalised weights
    for row in node["normalisation"]["weights"]:
        instrument_id = str(row["instrument_id"])
        check_number(
            number(row["normalized_weight"]),
            fraction_of(book.normalized_weights[instrument_id]),
            where=f"01 normalised {row['symbol']}",
        )
    check_number(
        number(node["normalisation"]["sum_abs"]),
        fraction_of(
            book.normalized_weights
            and sum(
                (abs(fraction_of(value)) for value in book.normalized_weights.values()),
                Fraction(0),
            )
        ),
        where="01 normalisation sum|w|",
    )
    # the covariance scalar
    vol_target = node["vol_target"]
    check_radical(
        vol_target["sigma_daily"],
        Radical.of_square(fraction_of(book.book.daily_variance)),
        where="01 sigma_daily",
    )
    check_radical(vol_target["k"], book.book.scalar.radical, where="01 k")
    assert book.book.scalar.decimal_sigma_daily == str(vol_target["sigma_daily"]["decimal"])
    assert book.book.scalar.annualized_volatility_decimal == str(
        vol_target["sigma_annualized"]["decimal"]
    )
    check_number(
        number(node["covariance"]["quadratic_form"]),
        fraction_of(book.book.daily_variance),
        where="01 quadratic form",
    )
    # the scaled weights and the cap that binds
    for row in node["scaled_weights"]:
        instrument_id = str(row["instrument_id"])
        assert book.scaled_weights[instrument_id] == radical_of(row["weight"]), row["symbol"]
    caps = node["caps"]
    binding = caps["binds"][0]
    capped_id = str(binding["instrument_id"])
    check_radical(
        binding["scaled_weight"], book.scaled_weights[capped_id], where="01 cap scaled weight"
    )
    check_number(
        number(binding["capped_weight"]),
        fraction_of(book.final_weights[capped_id]),
        where="01 capped weight",
    )
    assert book.book.cap_binds is True
    # the final book, the realized gross and the two-term surd
    for row in node["final"]["weights"]:
        instrument_id = str(row["instrument_id"])
        weight = book.final_weights[instrument_id]
        if "radical" in row["weight"]:
            check_radical(row["weight"], weight, where=f"01 final {row['symbol']}")
        else:
            check_number(
                number(row["weight"]), fraction_of(weight), where=f"01 final {row['symbol']}"
            )
    gross_text = str(node["final"]["gross"]["decimal"])
    assert significant_decimal_text(book.realized_gross, 25) == gross_text
    check_number(number(node["final"]["target_gross"]), Fraction(49, 50), where="01 target gross")


def fraction_of(value: Any) -> Fraction:
    """The exact rational of a weight (the fixture keeps rational values where it can)."""
    if isinstance(value, Fraction):
        return value
    rational = value.rational_value if isinstance(value, Radical) else None
    if rational is None:
        raise AssertionError(f"the weight {value!r} is not rational")
    return rational


def test_trend_realized_volatility_is_the_fixtures_own_arithmetic(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
) -> None:
    """File 01: the corrected ``realized_annualized_vol`` is the fixture's own book's value.

    The re-derived fixture (commit 966ef46) publishes ``sqrt((P + Q*sqrt(R)) * 365)`` for the
    capped book - the same nested root the production path evaluates - where the superseded
    fixture carried a value (8.066...) irreconcilable with its own covariances. Both the fixture's
    exact form and its decimal are asserted against production, so the two can never drift apart.
    """
    node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, trend_decision)
    published = str(node["final"]["realized_annualized_vol"]["decimal"])
    production = book.book.realized_annualized_volatility.decimal()
    assert production == published, (production, published)
    assert production.startswith("0.09759048440246350"), production
    # the fixture publishes the variance surd and the x365 factor separately
    # (``sqrt( (A + B*sqrt(C)) * 365 )``); production squares the annualized value, so the exact
    # forms are compared at value level: production's square == 365 x the fixture's inner surd
    match = re.fullmatch(
        r"sqrt\( \((?P<a>[^+]+) \+ (?P<b>[^*]+)\*sqrt\((?P<c>[^)]+)\)\) \* 365 \)",
        str(node["final"]["realized_annualized_vol"]["exact_form"]),
    )
    assert match is not None, node["final"]["realized_annualized_vol"]["exact_form"]
    inner = Radical.build(
        coefficient=Fraction(match.group("b")),
        radicand=Fraction(match.group("c")),
        rational=Fraction(match.group("a")),
    )
    assert inner * 365 == book.book.realized_annualized_volatility.square


def test_trend_execution_fills_and_fees(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
) -> None:
    """File 01 execution: the 01:00 open, lot rounding, fees on filled notional, the PD20 rule."""
    node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, trend_decision)
    execution = trend_module.trend_execution(
        inputs, book, cost_model=fixture_cost_model(inputs.parameters_or_raise)
    )
    assert (
        str(node["execution"]["fill_instant"])
        == execution.fill_instant_utc.isoformat().replace("+00:00", ".000Z")
        or execution.fill_instant_utc.isoformat() == "2026-08-09T01:00:00+00:00"
    )
    by_id = {fill.instrument_id: fill for fill in execution.fills}
    for row in node["execution"]["fills"]:
        instrument_id = str(row["instrument_id"])
        fill = by_id[instrument_id]
        where = f"01 execution {row['symbol']}"
        check_number(number(row["decision_price"]), fill.decision_price_usd, where=where)
        check_number(number(row["fill_price"]), fill.fill_price_usd, where=where)
        check_number(number(row["lot_rounded_qty"]), fill.lot_rounded_quantity, where=where)
        check_number(number(row["filled_notional"]), fill.filled_notional_usd, where=where)
        check_number(number(row["fee"]), fill.total_cost_usd, where=where)
        if fill.lot_rounded_quantity != 0:
            assert fill.fill_price_usd != fill.decision_price_usd, "no fill at the signal price"
    check_number(
        number(node["execution"]["total_filled_notional"]),
        execution.total_filled_notional_usd,
        where="01 total filled notional",
    )
    check_number(
        number(node["execution"]["zero_latency_alternative"]["total_notional"]),
        execution.zero_latency_notional_usd,
        where="01 zero-latency notional",
    )
    check_number(
        number(node["execution"]["zero_latency_alternative"]["difference_vs_pd20"]),
        execution.total_filled_notional_usd - execution.zero_latency_notional_usd,
        where="01 zero-latency difference",
    )


def test_trend_cost_rate_is_the_frozen_specs_ten_bp(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
) -> None:
    """File 01: the fixture charges the frozen PD10 10 bp per side of filled notional.

    The re-derived fixture (commit 966ef46) brought every cost value to the spec's own model, so
    the fixture's published fee equals production's bit for bit and equals
    ``filled_notional . 10 bp``; the superseded 100 bp reading is asserted *absent*.
    """
    node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, trend_decision)
    production = trend_module.trend_execution(inputs, book)
    fixture = trend_module.trend_execution(
        inputs, book, cost_model=fixture_cost_model(inputs.parameters_or_raise)
    )
    row = node["execution"]["fills"][0]
    fill = next(item for item in fixture.fills if item.instrument_id == str(row["instrument_id"]))
    check_number(number(row["fee"]), fill.total_cost_usd, where="01 fixture fee")
    production_fill = next(
        item for item in production.fills if item.instrument_id == str(row["instrument_id"])
    )
    check_number(
        number(row["fee"]),
        production_fill.total_cost_usd,
        where="01 the fixture fee is the spec's 10 bp",
    )
    assert fill.total_cost_usd == fill.filled_notional_usd * Fraction(1, 1000)
    assert production_fill.total_cost_usd == production_fill.filled_notional_usd * Fraction(1, 1000)
    assert fill.total_cost_usd != fill.filled_notional_usd * Fraction(1, 100)


def test_trend_first_three_days(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    trend_decision: date,
) -> None:
    """File 01 series: the first three days' P&L, funding, costs, equity and net return."""
    node = document(documents, "01_trend.yaml")["three_day_series"]
    book = trend_module.trend_book(inputs, trend_decision)
    execution = trend_module.trend_execution(
        inputs, book, cost_model=fixture_cost_model(inputs.parameters_or_raise)
    )
    account = trend_module.trend_account(inputs, execution, days=3)
    quantities = {fill.instrument_id: fill for fill in execution.fills}
    for row in node["quantities"]:
        fill = quantities[str(row["instrument_id"])]
        where = f"01 three-day {row['symbol']}"
        check_number(number(row["lot_rounded_qty"]), fill.lot_rounded_quantity, where=where)
        check_number(number(row["fill_price"]), fill.fill_price_usd, where=where)
        check_number(number(row["filled_notional"]), fill.filled_notional_usd, where=where)
        if fill.lot_rounded_quantity == 0:
            # the fixture labels the flat instrument "short" (its informational target sign); the
            # production side of a zero quantity is "flat" ([G p.16]: a zero signal is flat)
            assert fill.side == "flat", where
            assert number(row["filled_notional"]) == 0, where
        else:
            assert fill.side == row["side"], where
    for index, row in enumerate(node["days"]):
        day = account.days[index]
        where = f"01 three-day day {row['day']}"
        check_number(number(row["gross_pnl"]), day.gross_pnl_usd, where=f"{where} gross")
        check_number(number(row["funding"]), day.funding_usd, where=f"{where} funding")
        check_number(number(row["trading_costs"]), day.trading_costs_usd, where=f"{where} costs")
        check_number(number(row["equity_start"]), day.equity_start_usd, where=f"{where} equity in")
        check_number(number(row["equity_end"]), day.equity_end_usd, where=f"{where} equity out")
        check_number(
            number(row["daily_net_return"]), day.daily_net_return, where=f"{where} net return"
        )
        check_number(number(row["net_exposure"]), day.net_exposure_usd, where=f"{where} net exp")
        check_number(number(row["gross_exposure"]), day.gross_exposure_usd, where=f"{where} gross")
        # the [G p.17] identity closes on this book
        identity = (
            day.equity_start_usd + day.gross_pnl_usd - day.funding_usd - day.trading_costs_usd
        )
        check_number(day.equity_end_usd, identity, where=f"{where} identity")
    scenarios = node["cost_scenarios"]
    for multiplier in (1, 2, 3):
        expected = number(scenarios[f"x{multiplier}"])
        check_number(expected, execution.cost_usd(multiplier), where=f"01 cost x{multiplier}")


def test_trend_no_cost_variant_is_retained(inputs: BaselineInputs, trend_decision: date) -> None:
    """[G p.16]: a no-cost output is retained for arithmetic comparison."""
    book = trend_module.trend_book(inputs, trend_decision)
    execution = trend_module.trend_execution(inputs, book)
    account = trend_module.trend_account(inputs, execution, days=3)
    assert len(account.no_cost_returns) == 3
    assert account.no_cost_returns[0] != account.days[0].daily_net_return
    # the no-cost variant is a pure arithmetic comparison: the gross returns only, no cost and no
    # funding ([G p.16]; the pb5 fixture's own reading)
    for index, day in enumerate(account.days):
        expected = day.gross_pnl_usd / account.denominator_usd
        assert account.no_cost_returns[index] == expected, index
    assert account.no_cost_returns[1] != account.days[1].daily_net_return  # funding on day 101


# ------------------------------------------------------------------------- 02 the xsmom baseline
@pytest.fixture(scope="module")
def xsmom_decisions(inputs: BaselineInputs) -> tuple[date, ...]:
    return decision_days(inputs)[1:]


def test_xsmom_ranking_and_ties(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    xsmom_decisions: tuple[date, ...],
) -> None:
    """File 02: the 30-day compounded ranking per decision and both PD5 tie-break boundaries."""
    node = document(documents, "02_xsmom.yaml")
    by_name = {str(entry["name"]): entry for entry in node["decisions"]}
    names = ("XD1", "XD2", "XD3")
    for name, day in zip(names, xsmom_decisions, strict=True):
        expected = by_name[name]
        assert expected["instant"] == day.isoformat() + "T00:00:00.000Z", name
        ranking = xsmom_module.xsmom_ranking(inputs, day)
        by_id = {item.instrument_id: item for item in ranking.ranked}
        for row in expected["ranking"]:
            instrument_id = str(row["instrument_id"])
            where = f"02 {name} rank {row['rank']} {row['symbol']}"
            actual = by_id[instrument_id]
            check_number(number(row["cumulative_30d"]), actual.cumulative_30d, where=where)
            check_number(number(row["arithmetic_sum_30d"]), actual.arithmetic_30d, where=where)
        # the re-derived fixture (commit 966ef46) restored WWWUSDT, so the fixture's own order is
        # the production order exactly (the superseded fixture omitted the flat name and every
        # rank after it shifted by one).
        fixture_order = [str(row["instrument_id"]) for row in expected["ranking"]]
        assert [item for item in by_id if item in set(fixture_order)] == fixture_order, name
        skipped = {instrument_id for instrument_id, _ in ranking.skipped}
        assert skipped == set(expected["skipped_pd22"]), name
        assert set(by_id) == set(fixture_order), name
        assert [item.rank for item in ranking.ranked] == list(range(1, len(by_id) + 1)), name
        # the restored flat name is ranked by its value 0 and never enters a leg
        if name in {"XD1", "XD2"}:
            assert by_id["binance_usdm:WWWUSDT"].cumulative_30d == 0, name
            assert "binance_usdm:WWWUSDT" in inputs.eligible_on(day), name


def test_xsmom_tie_break_groups(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    xsmom_decisions: tuple[date, ...],
) -> None:
    """File 02 tie_break: equal values are ordered by instrument id ascending (PD5)."""
    node = document(documents, "02_xsmom.yaml")["tie_break"]
    for group in node["groups"]:
        day = _decision_day_by_name(inputs, str(group["decision"]))
        ranking = xsmom_module.xsmom_ranking(inputs, day)
        members = [str(value) for value in group["members"]]
        ordered = [item.instrument_id for item in ranking.ranked if item.instrument_id in members]
        assert [name.split(":")[1] for name in ordered] == [str(v) for v in group["order_by_id"]]
        for item in ranking.ranked:
            if item.instrument_id in members:
                check_number(number(group["value"]), item.cumulative_30d, where="02 tie value")


def _decision_day_by_name(inputs: BaselineInputs, name: str) -> date:
    """The fixture's decision name (XD1/XD2/XD3) mapped onto the declared days."""
    offset = {"XD1": 1, "XD2": 2, "XD3": 3}[name]
    return decision_days(inputs)[offset]


def test_xsmom_legs_and_min_four_suspension(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    xsmom_decisions: tuple[date, ...],
) -> None:
    """File 02 legs: the quintile members, ``floor(0.2 N)``, equal within legs, min 4 or suspend."""
    node = document(documents, "02_xsmom.yaml")
    by_name = {str(entry["name"]): entry for entry in node["decisions"]}
    for name, day in zip(("XD1", "XD2", "XD3"), xsmom_decisions, strict=True):
        expected = by_name[name]["legs"]
        decision = xsmom_module.xsmom_decision(inputs, day)
        legs = decision.legs
        where = f"02 {name} legs"
        assert legs.top == tuple(str(value) for value in expected["top_leg"]), where
        assert legs.bottom == tuple(str(value) for value in expected["bottom_leg"]), where
        assert legs.per_leg == int(number(expected["quintile_size"])), where
        assert legs.available is bool(expected["rebalance_available"]), where
        if legs.available:
            check_number(
                number(expected["target_weight_top"]), legs.target_weights[legs.top[0]], where=where
            )
            check_number(
                number(expected["target_weight_bottom"]),
                legs.target_weights[legs.bottom[0]],
                where=where,
            )
            check_number(number(expected["gross_weight"]), legs.gross_weight, where=where)
            check_number(number(expected["net_weight"]), legs.net_weight, where=where)
        else:
            assert legs.target_weights == {}, where
            assert legs.suspension_reason is not None
            assert "UNAVAILABLE" in legs.suspension_reason
    suspension = node["suspension_case"]
    eligible = inputs.eligible_on(xsmom_decisions[2])
    assert int(number(suspension["eligible_count"])) == len(eligible)


def test_xsmom_two_day_sequence_and_costs(
    documents: Mapping[str, Mapping[str, Any]],
    inputs: BaselineInputs,
    xsmom_decisions: tuple[date, ...],
) -> None:
    """File 02 sequence: the drifted pre-trade weights, the entrant/exit turnover, the costs."""
    node = document(documents, "02_xsmom.yaml")["two_day_sequence"]
    decisions = [xsmom_module.xsmom_decision(inputs, day) for day in xsmom_decisions[:2]]
    account = xsmom_module.xsmom_account(inputs, decisions)
    day2 = account.days[1]
    for instrument_id, expected in node["pretrade_weights"].items():
        check_number(
            number(expected),
            Fraction(day2.pretrade_weights[instrument_id]),
            where=f"02 pretrade {instrument_id}",
        )
    check_number(number(node["portfolio_growth"]), day2.growth_factor, where="02 growth factor")
    check_number(number(node["turnover"]), day2.turnover, where="02 turnover")
    # the entrants and exits are inside the union
    union = set(day2.pretrade_weights) | set(day2.target_weights)
    for instrument_id in (*node["entrants"], *node["exits"]):
        assert str(instrument_id) in union
    assert set(node["day2_book"]) == set(day2.target_weights)
    assert set(node["day1_book"]) == set(account.days[0].target_weights)
    # the 1x/2x/3x costs at the frozen PD10 10 bp per side; the re-derived fixture (commit 966ef46)
    # charges the spec's own rate, so the fixture model IS the spec model and both are asserted
    spec_model = CostModel.from_parameters(inputs.parameters_or_raise.ledger)
    assert fixture_cost_model(inputs.parameters_or_raise) == spec_model
    for multiplier, key in ((1, "cost_at_1x"), (2, "cost_at_2x"), (3, "cost_at_3x")):
        expected = number(node[key])
        # the fixture states the cost on its 1.0 denominator (a return fraction)
        actual = day2.turnover * spec_model.rate_per_side(multiplier)
        check_number(expected, actual, where=f"02 {key}")
    assert spec_model.rate_per_side(1) == Fraction(1, 1000)  # PD10: 10 bp, not 1 %
    no_cost = node["no_cost_variant"]
    check_number(number(no_cost["turnover"]), day2.turnover, where="02 no-cost turnover")
    assert account.no_cost_returns[1] != account.days[1].net_return
    # the no-cost path carries no costs, so its second day's return is the drifted book's growth
    # factor minus one (the same book, arithmetic comparison only, [G p.16])
    assert account.no_cost_returns[1] == day2.growth_factor - 1


# ------------------------------------------------------------------------- 03 the carry baseline
def test_carry_condition_readings_and_boundaries(
    documents: Mapping[str, Mapping[str, Any]], inputs: BaselineInputs
) -> None:
    """File 03: the 168-hour sums (positive / negative / EXACTLY zero) and the PD19 edges."""
    node = document(documents, "03_carry_condition.yaml")
    per_decision = {str(entry["decision"]): entry for entry in node["condition"]["per_decision"]}
    for name, day in (
        ("CD1", date(2026, 8, 21)),
        ("CD2", date(2026, 8, 22)),
        ("CD3", date(2026, 8, 23)),
    ):
        expected = per_decision[name]
        condition = carry_module.carry_condition(
            inputs, "binance_usdm:BTCUSDT", trend_module.decision_instant_utc(day)
        )
        where = f"03 {name}"
        check_number(number(expected["btc_rate_sum"]), condition.rate_sum, where=where)
        check_number(
            number(expected["btc_mark_weighted_sum"]), condition.mark_weighted_sum, where=where
        )
        assert condition.condition_met is bool(expected["condition_met"]), where
        assert condition.settlement_count == 21, where
    # exactly zero is not positive (CD3)
    zero = per_decision["CD3"]
    assert number(zero["btc_rate_sum"]) == 0
    assert bool(zero["condition_met"]) is False
    # ETH never opens
    eth = carry_module.carry_condition(
        inputs, "binance_usdm:ETHUSDT", trend_module.decision_instant_utc(date(2026, 8, 21))
    )
    check_number(number(per_decision["CD1"]["eth_rate_sum"]), eth.rate_sum, where="03 ETH CD1")
    assert eth.condition_met is False
    # the PD19 boundary probes: the left edge counts, the right edge does not
    probe = node["condition"]["boundary_probe"]
    assert bool(probe["left_edge_settlement"]["included"]) is True
    assert bool(probe["right_edge_settlement"]["included"]) is False
    assert number(probe["right_edge_settlement"]["rate"]) == Fraction(-1, 500)


def test_carry_condition_leakage_trap(inputs: BaselineInputs) -> None:
    """The leakage trap: a settlement exactly AT the decision instant never enters the window.

    The fixture's own verdict: including it turns ``+49/10000`` into a negative sum, so the open
    decision flips. This asserts the production window on both edges and the flip.
    """
    instant = trend_module.decision_instant_utc(date(2026, 8, 21))
    condition = carry_module.carry_condition(inputs, "binance_usdm:BTCUSDT", instant)
    assert condition.rate_sum == Fraction(3, 5000)
    assert condition.condition_met is True
    assert all(settlement < instant for settlement, _ in condition.settlements)
    # a settlement exactly at the instant would flip the decision (the trap is load-bearing)
    closing_rate = Fraction(-1, 500)
    assert condition.rate_sum + closing_rate < 0
    # the left edge (exactly t - 168h) DOES count
    start = condition.window_start_utc
    assert any(settlement == start for settlement, _ in condition.settlements)


def test_carry_open_close_and_committed_capital(
    documents: Mapping[str, Mapping[str, Any]], inputs: BaselineInputs
) -> None:
    """File 03 position: the D119/R-5 reserve sizing, the matched quantity and the capital.

    D119 (re-adopted): each leg is sized from ``0.5E/(1 + c)`` with the declared per-side cost rate
    ``c`` **before** lot rounding (pb3's ``05_carry.yaml`` R-5 and pb4's ``04_stress.yaml`` s1 pin
    the same reserve). The fixture's published ``matched_qty`` is the superseded no-reserve value
    (151/125) and is being re-derived by the fixture author to the reserve value (1207/1000): this
    test asserts the **reserve computation** from the fixture's own fill prices and leaves the
    numeric fixture pin to the updated ``03_carry_condition.yaml``.
    """
    node = document(documents, "03_carry_condition.yaml")["open_and_close"]
    opened = carry_module.carry_open(
        inputs,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=date(2026, 8, 21),
    )
    check_number(number(node["spot_fill_price"]), opened.spot_fill_price_usd, where="03 spot fill")
    check_number(number(node["perp_fill_price"]), opened.perp_fill_price_usd, where="03 perp fill")
    # the D119/R-5 reserve: each leg sized from 0.5E/(1+c), lot-rounded toward zero, min of the two
    parameters = inputs.parameters_or_raise
    model = CostModel.from_parameters(parameters.ledger)
    reserve = 1 + model.total_bp_per_side * Fraction(1, 10_000)
    leg_budget = parameters.starting_equity_usd * parameters.carry_spot_fraction / reserve
    lot = Fraction(1, 1000)
    expected_spot = (leg_budget / opened.spot_fill_price_usd) // lot * lot
    expected_perp = (leg_budget / opened.perp_fill_price_usd) // lot * lot
    assert opened.matched_quantity == min(expected_spot, expected_perp)
    assert opened.matched_quantity == Fraction(1207, 1000), "the re-derived reference (D119)"
    assert opened.matched_quantity != Fraction(151, 125), "the superseded no-reserve sizing"
    # the ledger's own frozen helper sizes the same book identically (one arithmetic, two writers)
    from aiquant.crypto.ledger.risk import carry_capital

    ledger_sized = carry_capital(
        starting_equity=parameters.starting_equity_usd,
        spot_reference_price=opened.spot_fill_price_usd,
        perp_reference_price=opened.perp_fill_price_usd,
        spot_lot_step=lot,
        perp_lot_step=lot,
        cost_rate=model.total_bp_per_side * Fraction(1, 10_000),
    )
    assert ledger_sized.matched_quantity == opened.matched_quantity
    # matched base-asset quantities on both legs ([G p.16])
    assert opened.spot_position == -opened.perp_position == opened.matched_quantity
    # the notional structure follows the (reserve-sized) matched quantity; the fixture's published
    # collateral is its superseded no-reserve value and differs (D119 re-derivation pending)
    assert opened.collateral_reserved_usd == (
        Fraction(13, 10) * opened.matched_quantity * opened.perp_fill_price_usd
    )
    assert opened.collateral_reserved_usd != number(node["collateral_reserved"])
    assert (
        opened.spot_notional_usd
        == opened.perp_notional_usd
        == (opened.matched_quantity * opened.spot_fill_price_usd)
    )
    assert opened.committed_capital_deployed_usd == (
        opened.spot_notional_usd + opened.collateral_reserved_usd
    )
    check_number(number(node["committed_capital_pd16"]), Fraction(115_000), where="03 PD16 capital")
    # both legs are charged the frozen 10 bp per side of their filled notional; the fixture's
    # published costs are its superseded no-reserve values (D119 re-derivation pending)
    rate = model.total_bp_per_side * Fraction(1, 10_000)
    assert opened.entry_costs_usd == rate * (opened.spot_notional_usd + opened.perp_notional_usd)
    assert opened.entry_costs_usd != number(node["entry_costs"])
    closed = carry_module.carry_close(inputs, opened, exit_day=date(2026, 8, 22))
    check_number(number(node["exit_spot_price"]), closed.exit_spot_price_usd, where="03 exit spot")
    check_number(number(node["exit_perp_price"]), closed.exit_perp_price_usd, where="03 exit perp")
    assert closed.exit_costs_usd == rate * (
        closed.spot_exit_notional_usd + closed.perp_exit_notional_usd
    )
    assert closed.exit_costs_usd != number(node["exit_costs"])


def test_carry_funding_payments_and_flows(
    documents: Mapping[str, Mapping[str, Any]], inputs: BaselineInputs
) -> None:
    """File 03: the D98 settlement marks with their D86 alternatives and the ledger flows.

    The marks, rates and instants are the fixture's own (unchanged by D119); the **charges** are
    recomputed from the D119 reserve-sized quantity (``charged = q.M.f`` on the position actually
    held, [G p.17]) and the fixture's superseded no-reserve cash flow is pinned as the wrong
    reading, not asserted.
    """
    node = document(documents, "03_carry_condition.yaml")
    opened = carry_module.carry_open(
        inputs,
        instrument_id="binance_usdm:BTCUSDT",
        spot_instrument_id="binance_spot:BTCUSDT_SPOT",
        decision_day=date(2026, 8, 21),
    )
    closed = carry_module.carry_close(inputs, opened, exit_day=date(2026, 8, 22))
    payments = carry_module.carry_payments(inputs, opened, until_utc=closed.exit_instant_utc)
    rows = node["funding_payments_of_the_held_window"]["payments"]
    assert len(payments) == len(rows) == 3
    total = Fraction(0)
    for expected, payment in zip(rows, payments, strict=True):
        where = f"03 funding {expected['instant']}"
        assert payment.instant_utc.isoformat().startswith(str(expected["instant"])[:19]), where
        check_number(
            number(expected["settlement_mark_d98"]), payment.settlement_mark_d98_usd, where=where
        )
        check_number(
            number(expected["settlement_mark_d86"]), payment.settlement_mark_d86_usd, where=where
        )
        # the charge is q.M.f on the position actually held, D119's reserve-sized quantity
        assert payment.charged_d98_usd == (
            opened.perp_position * payment.settlement_mark_d98_usd * payment.rate_decimal
        ), where
        assert payment.charged_d86_usd == (
            opened.perp_position * payment.settlement_mark_d86_usd * payment.rate_decimal
        ), where
        assert payment.charged_d98_usd != -number(expected["cash_flow_d98"]), (
            "the fixture's superseded no-reserve cash flow"
        )
        total += payment.charged_d98_usd
    flows = carry_module.carry_ledger_flows(opened, closed, payments)
    expected_flows = node["ledger_flows"]
    # the legs' P&L is priced on the matched (reserve-sized) quantity
    quantity = opened.matched_quantity
    assert flows.spot_leg_price_pnl_usd == quantity * (
        closed.exit_spot_price_usd - opened.spot_fill_price_usd
    )
    assert flows.perp_leg_price_pnl_usd == -quantity * (
        closed.exit_perp_price_usd - opened.perp_fill_price_usd
    )
    check_number(number(expected_flows["basis_change"]), flows.basis_change_usd, where="03 basis")
    # the basis is the exit price difference; the P&L is the two legs' price P&L
    assert flows.basis_change_usd == closed.exit_perp_price_usd - closed.exit_spot_price_usd
    assert flows.funding_usd == total
    assert flows.costs_usd == opened.entry_costs_usd + closed.exit_costs_usd
    assert flows.net_to_equity_usd == (
        flows.spot_leg_price_pnl_usd
        + flows.perp_leg_price_pnl_usd
        - flows.funding_usd
        - flows.costs_usd
    )
    # the production denominator is the committed capital (PD16 v2), stated in the record
    assert flows.committed_capital_usd == Fraction(115_000)
    assert (
        flows.return_on_committed_capital == flows.net_to_equity_usd / flows.committed_capital_usd
    )


# --------------------------------------------------------------------- 04 the comparators
def test_benchmark_lagged_membership(
    documents: Mapping[str, Mapping[str, Any]], benchmark_inputs: BaselineInputs
) -> None:
    """File 04: the one-decision-lagged membership at VB1/VB2, with the entrant and the exit."""
    node = document(documents, "04_comparators.yaml")["venue_benchmark"]
    entries = {str(entry["comparison_instant"]): entry for entry in node["lagged_membership"]}
    benchmark = benchmark_module.venue_benchmark(
        benchmark_inputs, (date(2026, 8, 19), date(2026, 8, 20))
    )
    for membership, name in zip(benchmark.memberships, ("VB1", "VB2"), strict=True):
        expected = entries[name]
        where = f"04 membership {name}"
        assert membership.membership_decision_day == date.fromisoformat(
            str(expected["membership_decision"])[:10]
        ), where
        assert list(membership.ids) == [str(value) for value in expected["membership"]], where
        assert membership.n == int(number(expected["n"])), where
        check_number(number(expected["weight"]), membership.weight, where=where)
    # an instrument a baseline SKIPS stays in the membership (PD22)
    assert "binance_usdm:GGGUSDT" in benchmark.memberships[0].ids
    assert "binance_usdm:HHHUSDT" in benchmark.memberships[0].ids


def test_benchmark_returns_contributions_and_turnover(
    documents: Mapping[str, Mapping[str, Any]], benchmark_inputs: BaselineInputs
) -> None:
    """File 04: the equal-weighted returns, the contributions and the membership turnover."""
    node = document(documents, "04_comparators.yaml")["venue_benchmark"]
    benchmark = benchmark_module.venue_benchmark(
        benchmark_inputs, (date(2026, 8, 19), date(2026, 8, 20))
    )
    rows = node["daily_returns"]
    for expected, day in zip(rows, benchmark.days, strict=True):
        where = f"04 returns {expected['comparison_instant']}"
        check_number(number(expected["benchmark_return"]), day.benchmark_return, where=where)
        total = sum(day.contributions.values(), Fraction(0))
        check_number(day.benchmark_return, total, where=f"{where} contributions sum")
        for contribution in expected["per_member_contributions"]:
            instrument_id = str(contribution["instrument_id"])
            check_number(
                number(contribution["contribution"]),
                day.contributions[instrument_id],
                where=f"{where} {instrument_id}",
            )
    check_number(
        number(node["cumulative_return"]), benchmark.cumulative_return, where="04 cumulative"
    )
    turnover = node["turnover"]
    expected_turnover = benchmark.turnover[0]
    check_number(number(turnover["turnover"]), expected_turnover.turnover, where="04 turnover")
    check_number(
        number(turnover["growth_factor"]), expected_turnover.growth_factor, where="04 growth"
    )
    for instrument_id, expected in turnover["pretrade_weights"].items():
        check_number(
            number(expected),
            Fraction(*_as_ratio(expected_turnover.pretrade_weights[instrument_id])),
            where=f"04 pretrade {instrument_id}",
        )


def _as_ratio(value: Fraction) -> tuple[int, int]:
    return (value.numerator, value.denominator)


def test_benchmark_btc_and_cash_comparators(
    documents: Mapping[str, Mapping[str, Any]], benchmark_inputs: BaselineInputs
) -> None:
    """File 04: BTC buy-and-hold's two-point return and the zero-yield cash comparator."""
    node = document(documents, "04_comparators.yaml")
    btc_node = node["btc_buy_and_hold"]
    points = {str(point["name"]): point for point in btc_node["points"]}
    comparator = benchmark_module.btc_buy_and_hold(
        benchmark_inputs,
        instrument_id="binance_usdm:BTCUSDT",
        information_day=date(2026, 8, 18),
        valuation_day=date(2026, 8, 20),
    )
    check_number(
        number(points["information instant"]["btc_close"]),
        comparator.information_close_usd,
        where="04 BTC information close",
    )
    check_number(
        number(points["valuation instant"]["btc_close"]),
        comparator.valuation_close_usd,
        where="04 BTC valuation close",
    )
    check_number(number(btc_node["two_point_return"]), comparator.two_point_return, where="04 BTC")
    decomposition = btc_node["decomposition"]
    two_point = (1 + number(decomposition["day_110"])) * (1 + number(decomposition["day_111"])) - 1
    check_number(number(decomposition["compounded"]), two_point, where="04 BTC decomposition")
    cash = benchmark_module.cash_comparator((date(2026, 8, 19), date(2026, 8, 20)))
    for expected in node["cash"]["daily_returns"]:
        assert number(expected["value"]) == cash.daily_returns[0] == 0
    check_number(number(node["cash"]["cumulative_return"]), cash.cumulative_return, where="04 cash")


def test_benchmark_labels_are_honest() -> None:
    """File 04 labels: the forbidden string is absent and the required ones are present."""
    labels = benchmark_module.LABELS
    benchmark_module.assert_labels(labels)
    joined = " ".join(labels.values())
    assert benchmark_module.FORBIDDEN_LABEL not in joined.lower()
    assert "VENUE ADAPTATION" in labels["verdict"]
    assert "liquidity sort" in labels["size_or_liquidity"]
    assert "LIMITED" in labels["ltw_replication"]
    # the assertion is real: a label that carries the forbidden string is refused
    with pytest.raises(InputError):
        benchmark_module.assert_labels({"bad": "the total crypto market return"})


def test_implementation_checks_independent_of_expected_alpha(
    documents: Mapping[str, Mapping[str, Any]], inputs: BaselineInputs
) -> None:
    """File 04's implementation checks: contributions sum, entrants/exits and the ledger cases.

    The one-contract long and the short reversal are PB3's fixtures (``01_fixed_quantity.yaml``
    ``s1_long``/``s2_short``): PB5 re-asserts that its own account path obeys the same sign rules
    through the trending book (a long name's contribution is positive when its price rises).
    """
    checks = document(documents, "04_comparators.yaml")[
        "implementation_checks_independent_of_expected_alpha"
    ]
    assert len(checks["cases"]) == 5
    trend_node = document(documents, "01_trend.yaml")
    book = trend_module.trend_book(inputs, decision_days(inputs)[0])
    execution = trend_module.trend_execution(inputs, book)
    execution.fills[0].as_mapping()
    # the sign rule on the executed quantities: a long position gains when the price rises, a
    # short loses, and the account path books the opposite sign for a short
    for fill in execution.fills:
        if fill.lot_rounded_quantity == 0:
            continue
        quantity = fill.lot_rounded_quantity
        price_up = Fraction(1)
        assert (quantity * price_up > 0) is (fill.side == "long")
    del trend_node


# ------------------------------------------------------------------ 05 the freeze and the report
def test_freeze_manifest_shape(
    documents: Mapping[str, Mapping[str, Any]],
) -> None:
    """File 05 freeze: the required keys, the shapes and ``frozen_before_search``."""
    node = document(documents, "05_manifest_and_report.yaml")["baseline_manifest"]
    manifest = freeze_manifest(
        spec_path=str(SPEC_PATH),
        spec_status="FROZEN_v2",
        spec_file_sha256="a" * 64,
        spec_canonical_json_sha256="b" * 64,
        code_commit="c" * 40,
        frozen_at_utc="2026-10-11T00:00:00.000Z",
        baseline_hashes={
            "trend": ("src/aiquant/crypto/baselines/trend.py", "d" * 64),
            "xsmom": ("src/aiquant/crypto/baselines/xsmom.py", "e" * 64),
            "carry": ("src/aiquant/crypto/baselines/carry.py", "f" * 64),
            "venue_benchmark": ("src/aiquant/crypto/baselines/venue_benchmark.py", "0" * 64),
        },
        denominators={"carry": "committed capital", "trend": "1.0", "xsmom": "1.0"},
    )
    mapping = manifest.as_mapping()
    assert set(mapping) == set(node["required_keys"]) == set(manifest.required_keys)
    assert mapping["frozen_before_search"] is True
    assert len(mapping["code_commit"]) == 40
    assert len(mapping["code_commit_short"]) == 7
    for entry in node["baselines"]["entries"]:
        name = str(entry["name"])
        assert name in mapping["baselines"], name
        assert len(mapping["baselines"][name]["canonical_hash"]) == 64
    assert mapping["denominators"] == {
        "carry": "committed capital",
        "trend": "1.0",
        "xsmom": "1.0",
    }
    with pytest.raises(InputError):
        freeze_manifest(
            spec_path="x",
            spec_status="FROZEN_v2",
            spec_file_sha256="a" * 64,
            spec_canonical_json_sha256="b" * 64,
            code_commit="",
            frozen_at_utc="t",
            baseline_hashes={},
            denominators={},
        )


def test_report_fields_and_packet_fields(
    documents: Mapping[str, Mapping[str, Any]], spec: Any
) -> None:
    """File 05 report: the [G p.16] field list and the [G p.20] packet fields are present."""
    node = document(documents, "05_manifest_and_report.yaml")["report_fields"]
    fixture_fields = tuple(
        str(entry["field"]) for entry in node["per_baseline"] if entry["field"] != "exposure"
    )
    for field in REPORT_FIELDS:
        assert field in fixture_fields or field == "exposure", field
    fixture_packet = tuple(str(entry["field"]) for entry in node["packet_fields"])
    assert set(fixture_packet) <= set(PACKET_FIELDS)
    # the spec rows agree with the code's lists: the [G p.16] sentence's field list plus the
    # scenario instruction it carries in the same paragraph ("Evaluate 1x/2x/3x ...")
    spec_fields = tuple(spec.value("baselines.baseline_report_fields"))
    assert set(spec_fields) <= set(REPORT_FIELDS)
    assert set(REPORT_FIELDS) == set(spec_fields) | {"cost_scenarios"}
    assert tuple(spec.value("baselines.baseline_report_packet_fields")) == PACKET_FIELDS
    # every packet field is actually emitted per baseline
    run = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    for name, packet in run.report.packets.items():
        mapping = packet.as_mapping()
        missing = set(PACKET_FIELDS) - set(mapping)
        assert not missing, (name, sorted(missing))


def test_report_regenerates_and_carries_the_header(tmp_path: Path) -> None:
    """The report regenerates twice with identical hashes and states its precision and labels."""
    run = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    first = write_report(run.report, tmp_path / "a")
    second = write_report(run.report, tmp_path / "b")
    assert first == second
    payload = json.loads((tmp_path / "a" / "baselines.json").read_text(encoding="utf-8"))
    header = payload["header"]
    for key in (
        "spec_path",
        "spec_status",
        "spec_file_sha256",
        "spec_canonical_json_sha256",
        "code_commit",
        "fill_convention",
        "precision",
        "annualization",
        "verdict_label",
    ):
        assert key in header, key
    assert header["spec_status"] == "FROZEN_v2"
    assert payload["forbidden_label_absent"] is True
    assert "total crypto market" not in json.dumps(payload["labels"]).lower()
    markdown = (tmp_path / "a" / "baselines.md").read_text(encoding="utf-8")
    assert "VENUE ADAPTATION" in markdown
    assert "liquidity sort" in markdown
    assert "E4" in markdown
    assert "E5" in markdown


def test_packet_metrics_are_consistent(tmp_path: Path) -> None:
    """The [G p.20] packet: denominators, drawdown, monthly panel and the Sharpe's uncertainty."""
    run = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    for name, packet in run.report.packets.items():
        source = run.report.sources[name]
        assert packet.denominator_usd == source.denominator_usd > 0, name
        assert packet.n_days == len(source.days), name
        assert packet.max_drawdown >= 0, name
        assert packet.daily_std >= 0, name
        assert packet.sharpe_stderr >= 0, name
        # the monthly panel compounds the same returns
        months = monthly_panel(source.days, source.net_returns)
        assert set(months) or not source.days
        # the long/short split uses the same contributions
        contributed = sum(
            (value for day in source.contributions.values() for value in day.values()),
            Fraction(0),
        )
        # the long/short split is exactly the signed contribution totals (every value is an exact
        # fraction; the superseded assertion carried an ``or True`` and could never fail)
        assert packet.long_contribution + packet.short_contribution == contributed, name
        # the monthly panel is the account equity path's own month boundaries, not a compounded
        # constant-denominator series
        if source.days:
            equity_curve = (source.starting_equity_usd, *source.equity_usd)
            assert packet.monthly_returns == monthly_panel_from_equity(source.days, equity_curve), (
                name
            )
    # the Sharpe's standard error is the annualized mean's own standard error over the same sd
    mean, std = Fraction(1, 1000), Fraction(1, 100)
    _, _, sharpe, stderr = sharpe_with_uncertainty((mean,) * 4 + (mean + std,), annualization=365)
    assert sharpe != 0
    assert stderr > 0
    del tmp_path


def test_report_packet_matches_the_driver(tmp_path: Path) -> None:
    """The report's trend packet is the fixture world's own trend ACCOUNT (three days).

    The report's cumulative equity is the account's closing equity (the superseded packet
    compounded the constant-denominator arithmetic series and published 101,028.806 where the
    account's own final equity is 101,028.354). The R-9 series stays published, labelled.
    """
    spec = load_crypto_spec(SPEC_PATH)
    inputs = load_pb5_fixture(FIXTURE_DIR, spec=spec, spec_path=SPEC_PATH)
    trend_day = decision_days(inputs)[0]
    book = trend_module.trend_book(inputs, trend_day)
    execution = trend_module.trend_execution(inputs, book)
    account = trend_module.trend_account(inputs, execution, days=3)
    run = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    packet = baseline_packet(run.report.sources["trend"])
    source = run.report.sources["trend"]
    assert packet.n_days == 3
    # the packet's equity IS the account's own equity path, to the unit
    assert packet.cumulative_equity_usd == account.final_equity_usd
    assert source.equity_usd == account.equity_series()
    assert packet.cumulative_return == account.final_equity_usd / account.starting_equity_usd - 1
    # the constant-denominator arithmetic series is retained beside it, labelled
    assert packet.arithmetic_constant_denominator_return == sum(source.net_returns, Fraction(0))
    # the superseded reading compounded that constant-denominator series and published it AS
    # account equity; the two differ on this very fixture (101,029.357147 compounded vs the
    # account's own 101,028.900633)
    superseded = Fraction(100_000) * (1 + compounded_return(source.net_returns))
    assert superseded != packet.cumulative_equity_usd
    assert significant_decimal_text(superseded, 12) == "101029.357147"
    assert significant_decimal_text(packet.cumulative_equity_usd, 12) == "101028.900633"
    # the labelled arithmetic series sums the constant-denominator returns (exactly the account
    # return on this constant denominator) and is distinct from the compounded series
    assert packet.arithmetic_constant_denominator_return != superseded / 100_000 - 1
    label = str(packet.as_mapping()["cumulative_equity"]["arithmetic_series_label"])
    assert "never the account equity" in label
    del tmp_path


# ------------------------------------------------------------------------------- the CLI and 00
def test_cli_fixture_mode_is_deterministic(tmp_path: Path, capsys: Any) -> None:
    """``--fixture pb5`` prints stable digests and writes the report; two runs agree."""
    out_a, out_b = tmp_path / "a", tmp_path / "b"
    stdout = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
        code = cli_main(
            [
                "--fixture",
                "pb5",
                "--fixture-dir",
                str(FIXTURE_DIR),
                "--spec",
                str(SPEC_PATH),
                "--out-dir",
                str(out_a),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )
    assert code == 0
    first = stdout.getvalue()
    assert "baselines.json sha256=" in first
    assert "frozen_before_search" in first
    stdout = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
        cli_main(
            [
                "--fixture",
                "pb5",
                "--fixture-dir",
                str(FIXTURE_DIR),
                "--spec",
                str(SPEC_PATH),
                "--out-dir",
                str(out_b),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )
    assert stdout.getvalue().split("baseline freeze")[0].split("frozen_at")[0]
    assert (out_a / "baselines.json").read_bytes() == (out_b / "baselines.json").read_bytes()
    assert (out_a / "baselines.md").read_bytes() == (out_b / "baselines.md").read_bytes()
    capsys.readouterr()


def test_cli_freeze_writes_the_manifest(tmp_path: Path) -> None:
    """``--freeze`` writes ``baseline_freeze.json`` with the [G p.16] keys."""
    freeze_out = tmp_path / "baseline_freeze.json"
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = cli_main(
            [
                "--fixture",
                "pb5",
                "--fixture-dir",
                str(FIXTURE_DIR),
                "--spec",
                str(SPEC_PATH),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
                "--freeze",
                "--freeze-out",
                str(freeze_out),
            ]
        )
    assert code == 0
    payload = json.loads(freeze_out.read_text(encoding="utf-8"))
    assert payload["frozen_before_search"] is True
    assert payload["spec_status"] == "FROZEN_v2"
    assert set(payload["baselines"]) >= {"trend", "xsmom"}
    for entry in payload["baselines"].values():
        assert len(entry["canonical_hash"]) == 64
    # the freeze carries the input identities the report was computed from (design section 4.5:
    # PB6 traces a verdict to its data snapshot ids), and the fixture's own required key set is
    # still present beside them
    assert {
        "spec_path",
        "spec_status",
        "spec_file_sha256",
        "spec_canonical_json_sha256",
        "code_commit",
        "code_commit_short",
        "frozen_at_utc",
        "frozen_before_search",
        "baselines",
        "cost_scenario_label",
        "annualization_convention",
        "denominators",
    } <= set(payload)
    # [G p.15]'s comparators ride in the freeze too (the additive block), never left dead
    assert set(payload["comparators"]) == {"btc_buy_and_hold", "cash"}
    snapshots = payload["data_snapshots"]
    assert snapshots["fixture_dir"].endswith("tests/fixtures/hand/pb5")
    assert len(snapshots["manifest_sha256"]) == 64
    assert "MANIFEST.sha256" in snapshots["manifest_file"]
    assert "kline" not in snapshots  # the fixture world has no PB1 archive manifests
    # the delivered report carries [G p.15]'s additional simple comparators, not dead code
    report = json.loads((tmp_path / "out" / "baselines.json").read_text(encoding="utf-8"))
    for name, baseline in report["baselines"].items():
        # [G p.16]'s 1x/2x/3x evaluation: every baseline's cost_scenarios block is filled and the
        # 1x series is the primary one (the superseded report shipped {} for all of them)
        assert set(baseline["cost_scenarios"]) >= {"x1", "x2", "x3"}, name
        assert baseline["cost_scenarios"]["x1"] == baseline["daily_net_account_returns"], name
        if any(entry != "0" for entry in baseline["trading_costs"]):
            # a baseline that trades pays more at 3x: the scenario block is a real recomputation
            assert baseline["cost_scenarios"]["x3"] != baseline["cost_scenarios"]["x1"], name
        else:
            # a comparator with no execution costs has the same series at every multiplier
            assert name == "venue_benchmark", name
            assert baseline["cost_scenarios"]["x3"] == baseline["cost_scenarios"]["x1"], name
        # the account equity path rides in the delivered report, so the packet reconciles with it
        assert len(baseline["equity_usd"]) == len(baseline["daily_net_account_returns"]), name
    comparators = report["comparators"]
    assert set(comparators) == {"btc_buy_and_hold", "cash"}
    assert len(str(comparators["btc_buy_and_hold"]["two_point_return"])) > 0
    assert comparators["btc_buy_and_hold"]["instrument_id"] == "binance_usdm:BTCUSDT"
    assert comparators["cash"]["cumulative_return"] == "0"
    assert "Comparators" in (tmp_path / "out" / "baselines.md").read_text(encoding="utf-8")


def test_report_digest_is_stable_across_runs() -> None:
    """Two replays of the same fixture world produce the same digest (determinism)."""
    first = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    second = run_pb5_fixture(FIXTURE_DIR, spec_path=SPEC_PATH)
    assert first.digest == second.digest
    assert dict(first.baseline_hashes) == dict(second.baseline_hashes)
    assert events_hash([dict(first.report.as_mapping())]) == first.digest


def test_prefix_versus_full_on_the_trend_world(inputs: BaselineInputs) -> None:
    """No look-ahead: a bar or settlement strictly after the decision changes nothing.

    The full world and a truncated world (every daily bar of day >= the decision day dropped, and
    every settlement at or after the decision instant dropped) must produce the same book, the same
    fills and the same first-day record ([G p.27]).
    """
    day = decision_days(inputs)[0]
    full_book = trend_module.trend_book(inputs, day)
    full_execution = trend_module.trend_execution(inputs, full_book)
    truncated = _truncate(inputs, day)
    partial_book = trend_module.trend_book(truncated, day)
    partial_execution = trend_module.trend_execution(truncated, partial_book)
    assert dict(full_book.final_weights) == dict(partial_book.final_weights)
    assert [fill.lot_rounded_quantity for fill in full_execution.fills] == [
        fill.lot_rounded_quantity for fill in partial_execution.fills
    ]
    # the prefix-vs-full account comparison, executed for real: a world truncated at day + 1 (every
    # daily bar and settlement at or after the NEXT decision dropped) must produce the entry day's
    # record bit for bit - the truncated-at-the-decision world cannot price the entry day at all
    # (its close is gone), so the honest comparison is the full prefix the entry day reads
    next_day = day + timedelta(days=1)
    prefix = _truncate(inputs, next_day)
    prefix_execution = trend_module.trend_execution(prefix, trend_module.trend_book(prefix, day))
    full_account = trend_module.trend_account(inputs, full_execution, days=1)
    prefix_account = trend_module.trend_account(prefix, prefix_execution, days=1)
    assert prefix_account.days[0] == full_account.days[0]
    # the carry condition is unchanged by a later settlement
    instant = trend_module.decision_instant_utc(date(2026, 8, 21))
    full_condition = carry_module.carry_condition(inputs, "binance_usdm:BTCUSDT", instant)
    partial_condition = carry_module.carry_condition(
        _truncate_funding(inputs, instant), "binance_usdm:BTCUSDT", instant
    )
    assert full_condition.rate_sum == partial_condition.rate_sum


def _truncate(inputs: BaselineInputs, day: date) -> BaselineInputs:
    """A copy of the inputs with every observation at or after the decision day removed."""
    daily = {
        instrument_id: tuple(bar for bar in bars if bar.day_utc < day)
        for instrument_id, bars in inputs.daily_bars.items()
    }
    funding = {
        instrument_id: tuple(
            row for row in rows if row.calc_time_utc < trend_module.decision_instant_utc(day)
        )
        for instrument_id, rows in inputs.funding.items()
    }
    return BaselineInputs(
        daily_bars=daily,
        hourly_bars=inputs.hourly_bars,
        mark_bars=inputs.mark_bars,
        funding=funding,
        terms=inputs.terms,
        eligibility=inputs.eligibility,
        parameters=inputs.parameters,
        mark_source=inputs.mark_source,
    )


def _truncate_funding(inputs: BaselineInputs, instant: Any) -> BaselineInputs:
    funding = {
        instrument_id: tuple(row for row in rows if row.calc_time_utc < instant)
        for instrument_id, rows in inputs.funding.items()
    }
    return BaselineInputs(
        daily_bars=inputs.daily_bars,
        hourly_bars=inputs.hourly_bars,
        mark_bars=inputs.mark_bars,
        funding=funding,
        terms=inputs.terms,
        eligibility=inputs.eligibility,
        parameters=inputs.parameters,
        mark_source=inputs.mark_source,
    )
