"""Tolerance policy (D20, review item M3) and precision policy (D21, review item M4).

* M3: the float64 engine hard-codes no tolerance. 1e-10 is the [G p.12] value for small Float64
  fixtures; at a cash scale of 1e7 float64 noise is of order 1e-9, which is rounding, not an
  accounting error ("investigate larger production rounding differences at their actual cash
  scale"). The caller must pass a ``ToleranceSpec``; there is no default.
* D51 (closes D20 / O1): production runs pass ``production_tolerance(starting_equity)`` =
  ``ToleranceSpec(return_abs=1e-10, cash_abs=1e-10 x starting_equity)``; a breach raises.
* M4: the reference simulator has ``precision="exact"`` and ``precision="decimal34"``
  ("decimals or checked precision for the final ledger", [G p.7]); hashing never fails on large
  exact values.
"""

from __future__ import annotations

import datetime
import decimal
import hashlib
import sys
import time
from decimal import Decimal
from fractions import Fraction
from typing import Any

import numpy as np
import pytest

from aiquant.engine.canonical import canonical_json, events_hash, format_int
from aiquant.engine.errors import LedgerIdentityError, ToleranceNotSpecifiedError
from aiquant.engine.ledger import FIXTURE_TOLERANCE, ToleranceSpec, production_tolerance
from aiquant.engine.numeric import (
    DECIMAL_PRECISION,
    CheckedDecimal,
    DecimalArithmetic,
    DecimalRun,
    ExactArithmetic,
    make_arithmetic,
)
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, parse_scenario
from aiquant.engine.vector_engine import run_vector

_MASK = (1 << 64) - 1


class _Lcg:
    """Tiny deterministic generator (no dependency on the stdlib RNG algorithm)."""

    def __init__(self, seed: int) -> None:
        self.state = seed & _MASK

    def randint(self, low: int, high: int) -> int:
        self.state = (6364136223846793005 * self.state + 1442695040888963407) & _MASK
        return low + (self.state >> 33) % (high - low + 1)


def market_doc(
    *, n_sessions: int, n_assets: int, cash: str, seed: int, rebalance_every: int = 21
) -> dict[str, Any]:
    """Long-only book of ``n_assets`` equal weights (0.95 in total) rebalanced periodically.

    Prices are random-walk cents. 0.95 leaves a 5 percent cash buffer, so the book never needs
    leverage even with costs (C03, U1).
    """
    rng = _Lcg(seed)
    ids = [f"A{i}" for i in range(n_assets)]
    dates: list[str] = []
    day = datetime.date(2020, 1, 1)
    while len(dates) < n_sessions:
        if day.weekday() < 5:
            dates.append(day.isoformat())
        day += datetime.timedelta(days=1)
    close = {a: rng.randint(2000, 20000) for a in ids}
    sessions: list[dict[str, Any]] = []
    for date in dates:
        quotes: dict[str, Any] = {}
        for a in ids:
            open_px = max(100, close[a] * rng.randint(97, 103) // 100)
            close[a] = max(100, open_px * rng.randint(97, 103) // 100)
            quotes[a] = {
                "open": Decimal(open_px).scaleb(-2),
                "close": Decimal(close[a]).scaleb(-2),
            }
        sessions.append({"date": date, "quotes": quotes})
    weight = Decimal("0.95") / n_assets
    return {
        "schema_version": Decimal(1),
        "scenario": "market",
        "inputs": {
            "currency": "USD",
            "starting_cash": Decimal(cash),
            "cost_rate": {
                "fee": Decimal("0.0005"),
                "half_spread": Decimal("0.0002"),
                "slippage": Decimal("0.0003"),
                "total": Decimal("0.001"),
            },
            "borrow_rate_daily": Decimal(0),
            "cash_rate_daily": Decimal(0),
            "assets": [{"id": a, "price_basis": "raw"} for a in ids],
            "sessions": sessions,
            "dividends": [],
            "splits": [],
            "terminal_events": [],
            "targets": [
                {"decision_date": s["date"], "weights": dict.fromkeys(ids, weight)}
                for s in sessions[20 : n_sessions - 1 : rebalance_every]
            ],
            "fill_overrides": [],
        },
    }


def reviewer_scenario() -> Scenario:
    """10,000,000 starting cash, 250 sessions, 5 assets, monthly (21-session) rebalance."""
    return parse_scenario(market_doc(n_sessions=250, n_assets=5, cash="10000000", seed=7))


# ----------------------------------------------------------------------------- M3 tolerance


def test_vector_engine_requires_an_explicit_tolerance(builders: Any) -> None:
    scenario = parse_scenario(builders.base_doc())
    for call in (lambda: run_vector(scenario), lambda: run_vector(scenario, tolerance=None)):
        with pytest.raises(ToleranceNotSpecifiedError) as excinfo:
            call()
        message = str(excinfo.value)
        assert "ToleranceSpec" in message
        assert "production_tolerance" in message  # D51: the production constructor is named
        assert "FIXTURE_TOLERANCE" in message
        assert "fixture" in message
    assert isinstance(ToleranceNotSpecifiedError("x"), ValueError)


def test_tolerance_spec_validates_its_values() -> None:
    assert ToleranceSpec(return_abs=1e-10, cash_abs=1e-10) == FIXTURE_TOLERANCE
    assert ToleranceSpec(return_abs=0, cash_abs=0.0).cash_abs == 0.0
    for bad in (-1e-10, float("nan"), float("inf"), True, "1e-10", None):
        with pytest.raises(ValueError, match="return_abs"):
            ToleranceSpec(return_abs=bad, cash_abs=1.0)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="cash_abs"):
            ToleranceSpec(return_abs=1.0, cash_abs=bad)  # type: ignore[arg-type]


def test_reviewer_case_fails_loudly_at_fixture_scale_and_passes_at_cash_scale() -> None:
    scenario = reviewer_scenario()

    # The exact reference has residual 0 everywhere: any float residual is rounding noise.
    exact = simulate(scenario)
    closes = [e for e in exact.events if e["type"] == "close"]
    assert len(closes) == 250
    assert all(e["ledger_identity"]["residual"] == 0 for e in closes)

    # 1e-10 USD is a fixture-scale tolerance: at 1e7 it fails loudly (it must not pass silently,
    # and it must not be quietly widened by the engine).
    with pytest.raises(LedgerIdentityError, match="exceeds tolerance 1e-10"):
        run_vector(scenario, tolerance=FIXTURE_TOLERANCE)

    # Under the production tolerance (D51: 1e-10 x starting equity = 1e-3 USD here) the same run
    # passes, and the float run agrees with the exact one at every close. The agreement bound is
    # kept at the stricter 1e-6 USD of the original test (float noise is of order 1e-9).
    production = production_tolerance(float(scenario.starting_cash))
    vec = run_vector(scenario, tolerance=production)
    assert vec.tolerance == production
    assert float(abs(vec.ledger_residual).max()) > FIXTURE_TOLERANCE.cash_abs  # real float noise
    assert float(abs(vec.ledger_residual).max()) <= production.cash_abs
    agreement_usd = 1e-6
    assert agreement_usd < production.cash_abs
    for t, event in enumerate(closes):
        assert abs(float(event["equity"]) - float(vec.equity[t])) <= agreement_usd
        assert abs(float(event["cash"]) - float(vec.cash[t])) <= agreement_usd


def test_production_tolerance_is_one_e_minus_ten_of_starting_equity() -> None:
    """D51: return_abs 1e-10, cash_abs 1e-10 x starting equity ([G p.12])."""
    one_million = production_tolerance(1_000_000)
    assert one_million.return_abs == 1e-10
    assert one_million.cash_abs == 1e-10 * 1_000_000.0
    assert one_million.cash_abs == pytest.approx(0.0001, rel=1e-12)  # $0.0001 on $1M (D51)
    ten_million = production_tolerance(10_000_000.0)
    assert ten_million == ToleranceSpec(return_abs=1e-10, cash_abs=1e-10 * 10_000_000.0)
    assert ten_million.cash_abs == pytest.approx(1e-3, rel=1e-12)
    # a fixture-scale equity gives back the fixture value: 1e-10 x 1 = 1e-10
    assert production_tolerance(1) == FIXTURE_TOLERANCE
    # the fixture constant is unchanged by D51
    assert ToleranceSpec(return_abs=1e-10, cash_abs=1e-10) == FIXTURE_TOLERANCE


@pytest.mark.parametrize(
    "bad", [0, 0.0, -1.0, -1_000_000, float("nan"), float("inf"), -float("inf"), True, "1e6", None]
)
def test_production_tolerance_validates_starting_equity(bad: Any) -> None:
    with pytest.raises(ValueError, match="starting_equity"):
        production_tolerance(bad)


def test_b19_evidence_scenario_passes_under_production_tolerance() -> None:
    """10,000,000 cash, 250 sessions, 5 assets, monthly rebalance: float noise is below 1e-3 USD."""
    scenario = reviewer_scenario()
    assert scenario.starting_cash == 10_000_000
    assert len(scenario.sessions) == 250
    assert len(scenario.assets) == 5
    tolerance = production_tolerance(float(scenario.starting_cash))
    vec = run_vector(scenario, tolerance=tolerance)  # no LedgerIdentityError
    worst_usd = float(np.nanmax(np.abs(vec.ledger_residual)))
    assert 0.0 < worst_usd <= tolerance.cash_abs  # real noise (about 2e-9), far below 1e-3
    assert worst_usd > FIXTURE_TOLERANCE.cash_abs  # which is why the fixture value cannot be used
    worst_return = float(np.nanmax(np.abs(vec.ledger_residual) / vec.previous_equity))
    assert worst_return <= tolerance.return_abs


def _inject_residual(monkeypatch: pytest.MonkeyPatch, session: str, amount: float) -> None:
    """Add ``amount`` USD to the price P&L of one session so the ledger residual moves by it."""
    import aiquant.engine.vector_engine as vector_module

    real = vector_module.check_ledger_identity

    def shifted(**kwargs: Any) -> float:
        if kwargs["context"] == session:
            kwargs["price_pnl"] = kwargs["price_pnl"] + amount
        return float(real(**kwargs))

    monkeypatch.setattr(vector_module, "check_ledger_identity", shifted)


def test_a_residual_above_one_e_minus_ten_of_equity_raises_under_production_tolerance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D51: a breach raises and stops the run; a residual just inside the bound passes."""
    scenario = reviewer_scenario()
    tolerance = production_tolerance(float(scenario.starting_cash))  # 1e-3 USD at 1e7
    day = scenario.session_dates[100]
    # injected 1.5e-4 USD = 0.15 x the cash bound (real noise is about 1e-9): inside, passes
    _inject_residual(monkeypatch, day, 0.15 * tolerance.cash_abs)
    run_vector(scenario, tolerance=tolerance)
    monkeypatch.undo()
    # injected 2 x the cash bound (> 1e-10 x equity): raises, naming the session
    _inject_residual(monkeypatch, day, 2 * tolerance.cash_abs)
    with pytest.raises(LedgerIdentityError, match=f"ledger identity failed at {day}"):
        run_vector(scenario, tolerance=tolerance)
    # no silent pass: the same injected run under a tolerance of 4 x the bound passes, which
    # shows the raise comes from the production bound and not from some other check
    run_vector(scenario, tolerance=ToleranceSpec(return_abs=1e-9, cash_abs=4 * tolerance.cash_abs))


def test_return_scale_tolerance_binds_independently() -> None:
    # float noise is non-zero on the 1e7 book (see the reviewer case); a generous cash tolerance
    # does not excuse a residual that exceeds return_abs
    strict_return = ToleranceSpec(return_abs=0.0, cash_abs=1e6)
    with pytest.raises(LedgerIdentityError, match="return_abs"):
        run_vector(reviewer_scenario(), tolerance=strict_return)


# ----------------------------------------------------------------------------- M4 precision


def test_unknown_precision_is_rejected(builders: Any) -> None:
    scenario = parse_scenario(builders.base_doc())
    with pytest.raises(ValueError, match="precision"):
        simulate(scenario, precision="float64")
    with pytest.raises(ValueError, match="precision"):
        make_arithmetic("float64")
    assert isinstance(make_arithmetic("exact"), ExactArithmetic)
    assert isinstance(make_arithmetic("decimal34"), DecimalArithmetic)


def test_decimal_context_is_the_specified_one() -> None:
    ctx = DecimalRun().ctx
    assert ctx.prec == DECIMAL_PRECISION == 34
    assert ctx.rounding == decimal.ROUND_HALF_EVEN
    trapped = {signal for signal, on in ctx.traps.items() if on}
    assert trapped == {decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow}


def test_checked_decimal_arithmetic_comparisons_and_traps() -> None:
    run = DecimalRun()

    def dec(text: str) -> CheckedDecimal:
        return CheckedDecimal(Decimal(text), run)

    three, four = dec("3"), dec("4")
    assert (three + four).value == 7
    assert (three - four).value == -1
    assert (three * four).value == 12
    assert (dec("12") / four).value == 3
    assert (1 + three).value == 4
    assert (10 - three).value == 7
    assert (2 * three).value == 6
    assert (12 / four).value == 3
    assert (three + 1).value == 4
    assert (three - 1).value == 2
    assert (-three).value == -3
    assert abs(dec("-2.5")).value == Decimal("2.5")
    assert three == dec("3.0")
    assert three == 3
    assert three != 4
    assert three != "3"
    assert three != 3.0
    assert three != True  # noqa: E712  (a bool is not a number here)
    assert three < four
    assert three <= 3
    assert four > three
    assert four >= 4
    assert bool(three)
    assert not bool(dec("0"))
    assert hash(three) == hash(dec("3"))
    assert str(dec("1.50")) == "1.50"
    assert repr(three) == "CheckedDecimal(3)"
    assert sum([three, four], dec("0")).value == 7
    assert sum([three, four]).value == 7  # int start through __radd__
    # the traps of the specified context are loud
    with pytest.raises(decimal.DivisionByZero):
        _ = three / dec("0")
    with pytest.raises(decimal.InvalidOperation):
        _ = dec("0") / dec("0")
    with pytest.raises(decimal.Overflow):
        _ = dec("9e999999") * dec("10")


def test_inexact_operations_are_counted_exactly() -> None:
    run = DecimalRun()
    one, three, four = (CheckedDecimal(Decimal(x), run) for x in (1, 3, 4))
    assert (run.operations, run.inexact) == (0, 0)
    quarter = one / four  # 0.25: exact
    assert (run.operations, run.inexact) == (1, 0)
    _ = one / three  # 0.333...: digits lost
    assert (run.operations, run.inexact) == (2, 1)
    _ = quarter * four + one  # exact
    assert (run.operations, run.inexact) == (4, 1)
    wide = CheckedDecimal(Decimal("1." + "0" * 33), run)  # 34 digits
    _ = wide + CheckedDecimal(Decimal("1e-40"), run)  # needs 41 digits: rounded, inexact
    assert (run.operations, run.inexact) == (5, 2)
    # ROUND_HALF_EVEN: 10^33 + 0.5 has 35 digits and is a tie; the even neighbour is 10^33.
    base = 10**33
    before = run.inexact
    tie_down = CheckedDecimal(Decimal(base), run) + CheckedDecimal(Decimal("0.5"), run)
    assert tie_down.value == Decimal(base)
    # 10^33 + 1.5 is a tie between ...1 and ...2; the even neighbour is ...2.
    tie_up = CheckedDecimal(Decimal(base + 1), run) + CheckedDecimal(Decimal("0.5"), run)
    assert tie_up.value == Decimal(base + 2)
    assert run.inexact == before + 2


def test_decimal_arithmetic_conversion_budget_and_metadata() -> None:
    arithmetic = DecimalArithmetic()
    assert arithmetic.convert(Fraction(1, 4)).value == Decimal("0.25")
    assert arithmetic.convert(Fraction(7)).value == 7
    assert arithmetic.inexact_count() == 0  # finite decimals convert exactly
    assert arithmetic.convert(Fraction(1, 4)) is arithmetic.convert(Fraction(1, 4))  # cached
    arithmetic.convert(Fraction(1, 3))
    arithmetic.convert(Fraction(10**40 + 1))  # 41 digits do not fit 34: inexact
    assert arithmetic.inexact_count() == 2
    one = arithmetic.one
    # budget: zero without inexact operations or without scale, else units in the last place
    assert arithmetic.budget(arithmetic.convert(Fraction(1000)), 0) == 0
    assert arithmetic.budget(arithmetic.zero, 5) == 0
    unit = arithmetic.budget(one, 1).value
    assert unit == Decimal("1e-33")  # one ulp of a 34-digit number of magnitude 1
    assert arithmetic.budget(one, 3).value == Decimal("3e-33")
    assert arithmetic.budget(arithmetic.convert(Fraction(12345)), 1).value == Decimal("1e-29")
    meta = arithmetic.metadata()
    assert meta.precision == "decimal34"
    assert (meta.decimal_precision, meta.rounding) == (34, "ROUND_HALF_EVEN")
    assert meta.inexact_operations == 2
    assert meta.operations is not None
    assert meta.operations >= 4
    unwrapped = arithmetic.unwrap({"a": [one, (one,)], "b": "x", "c": None})
    assert unwrapped == {"a": [Decimal(1), [Decimal(1)]], "b": "x", "c": None}
    exact = ExactArithmetic()
    assert exact.budget(Fraction(1), 99) == 0
    assert exact.inexact_count() == 0
    assert exact.unwrap(Fraction(1, 3)) == Fraction(1, 3)
    assert exact.metadata().operations is None


def test_a_non_terminating_division_is_reported_as_inexact(builders: Any) -> None:
    b = builders
    doc = b.base_doc()
    doc["inputs"]["sessions"][1]["quotes"]["A"] = b.quote("3", "3")  # 500 / 3 shares: 1/3-type
    scenario = parse_scenario(doc)
    exact = simulate(scenario)
    decimal34 = simulate(scenario, precision="decimal34")
    assert exact.metadata.inexact_operations == 0
    assert decimal34.metadata.inexact_operations > 0
    # still within 1e-20 of the exact oracle in every close value
    for e, d in zip(
        (x for x in exact.events if x["type"] == "close"),
        (x for x in decimal34.events if x["type"] == "close"),
        strict=True,
    ):
        assert abs(e["equity"] - Fraction(d["equity"])) <= Fraction(1, 10**20)


def test_decimal34_at_cash_scale_is_within_1e20_of_exact() -> None:
    scenario = reviewer_scenario()
    exact = simulate(scenario)
    decimal34 = simulate(scenario, precision="decimal34")
    worst = Fraction(0)
    for e, d in zip(exact.events, decimal34.events, strict=True):
        if e["type"] != "close":
            continue
        for key in ("equity", "cash", "period_return"):
            worst = max(worst, abs(e[key] - Fraction(d[key])))
    assert worst <= Fraction(1, 10**20), float(worst)
    assert decimal34.metadata.inexact_operations > 0


def test_decimal34_runs_the_2520_session_20_asset_case_in_reasonable_time(
    capfd: pytest.CaptureFixture[str],
) -> None:
    scenario = parse_scenario(
        market_doc(n_sessions=2520, n_assets=20, cash="10000000", seed=3, rebalance_every=21)
    )
    start = time.perf_counter()
    result = simulate(scenario, precision="decimal34")
    simulate_seconds = time.perf_counter() - start
    start = time.perf_counter()
    digest = events_hash(result.events)  # decimal text: never fails on size
    hash_seconds = time.perf_counter() - start
    with capfd.disabled():
        sys.stdout.write(
            f"\n[M4] decimal34 2520 sessions x 20 assets: simulate {simulate_seconds:.2f} s, "
            f"hash {hash_seconds:.2f} s, {result.metadata.operations} operations, "
            f"{result.metadata.inexact_operations} inexact\n"
        )
    closes = [e for e in result.events if e["type"] == "close"]
    assert len(closes) == 2520
    assert result.metadata.operations is not None
    assert 0 < result.metadata.inexact_operations < result.metadata.operations
    # every ledger residual is rounding noise far below one cent at a 1e7 book
    assert all(abs(e["ledger_identity"]["residual"]) < Decimal("1e-20") for e in closes)
    assert len(digest) == 64
    # deterministic, including the checked-precision record
    again = simulate(scenario, precision="decimal34")
    assert again.metadata == result.metadata
    assert events_hash(again.events) == digest
    # generous sanity bound only (the measured time is printed above); not a performance claim
    assert simulate_seconds < 120


# ----------------------------------------------------------------------------- M4 canonical


def test_canonical_json_and_hash_never_fail_on_large_exact_values() -> None:
    huge_numerator = 10**5000 + 12345
    huge_denominator = 3 * 10**4800 + 7
    assert len(str(10**200)) == 201  # ordinary str still works below the limit
    limit = sys.get_int_max_str_digits()
    assert limit == 4300  # the default is untouched by the engine
    events = [{"v": Fraction(huge_numerator, huge_denominator), "i": huge_numerator, "n": 5}]
    text = canonical_json(events)  # would raise ValueError through str(Fraction)
    assert events_hash(events) == events_hash(list(events))
    assert sys.get_int_max_str_digits() == limit  # still untouched

    # the text is the exact decimal expansion, checked against a temporarily unlimited str()
    sys.set_int_max_str_digits(0)
    try:
        reference_numerator, reference_denominator = str(huge_numerator), str(huge_denominator)
    finally:
        sys.set_int_max_str_digits(limit)
    assert format_int(huge_numerator) == reference_numerator
    assert format_int(huge_denominator) == reference_denominator
    assert (
        f'"v":"{reference_numerator}/{reference_denominator}"' in text
    )  # Fraction is p/q in lowest terms (they are coprime here)
    assert f'"i":{reference_numerator}' in text
    assert format_int(-huge_numerator) == "-" + reference_numerator


def _largest_integer_digits(value: Any) -> int:
    if isinstance(value, Fraction):
        return max(value.numerator.bit_length(), value.denominator.bit_length()) * 30103 // 100000
    if isinstance(value, dict):
        return max((_largest_integer_digits(v) for v in value.values()), default=0)
    if isinstance(value, list | tuple):
        return max((_largest_integer_digits(v) for v in value), default=0)
    return 0


def test_a_long_exact_run_hashes_although_its_fractions_exceed_the_str_limit() -> None:
    """Review item M4: an exact run with daily rebalancing outgrows ``str(int)`` (4300 digits)."""
    scenario = parse_scenario(
        market_doc(n_sessions=130, n_assets=3, cash="10000000", seed=11, rebalance_every=1)
    )
    result = simulate(scenario)
    digits = _largest_integer_digits(list(result.events))
    assert digits > sys.get_int_max_str_digits(), digits  # the run really produces such values
    closes = [e for e in result.events if e["type"] == "close"]
    big = max(
        (e["equity"] for e in closes),
        key=lambda v: max(v.numerator.bit_length(), v.denominator.bit_length()),
    )
    with pytest.raises(ValueError, match="Exceeds the limit"):
        str(big)  # what the old canonical_json did
    text = canonical_json(result.events)
    assert f'"equity":"{format_int(big.numerator)}/{format_int(big.denominator)}"' in text
    digest = events_hash(result.events)
    assert digest == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_format_int_matches_str_around_the_switch_over() -> None:
    for exponent in (0, 1, 18, 100, 600, 601, 700, 1000):
        for value in (10**exponent, -(10**exponent), 10**exponent + 7, 2**exponent):
            assert format_int(value) == str(value)
    assert format_int(0) == "0"
    assert format_int(2**1999) == str(2**1999)
    assert format_int(2**2000) == str(2**2000)
    assert format_int(2**2001) == str(2**2001)


def test_canonical_json_serialises_decimals_and_rejects_non_finite_ones() -> None:
    assert canonical_json([{"d": Decimal("1.50"), "z": Decimal("0")}]) == '[{"d":"1.50","z":"0"}]'
    assert canonical_json([{"e": Decimal("1E+2")}]) == '[{"e":"100"}]'
    for bad in (Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(TypeError, match="non-finite"):
            canonical_json([{"x": bad}])
    # exact and decimal logs of the same integer value hash alike (same text), by design
    assert canonical_json([{"x": Fraction(5)}]) == canonical_json([{"x": Decimal(5)}])
