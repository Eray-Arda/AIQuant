"""WP3 Gate A1: every hand fixture against the reference simulator and the vector engine.

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.8]).
2. The reference simulator (exact ``Fraction`` arithmetic) reproduces every ``expected`` event,
   field by field: non-rounded values exactly, rounded values equal to ``exact_fraction`` and
   within ``tolerance_abs`` (1e-10, [G p.12]) of the printed 15 s.f. value; strings, booleans and
   ``null`` exactly; event order and the key sets exactly.
3. The optional analytic blocks of the schema (drift formula, funded identity, spread identity,
   dividend total return, exposure, constant-target flag) are recomputed independently by
   ``aiquant.engine.diagnostics`` and compared the same way.
4. The vector engine (NumPy float64) matches the fixture's close-level and execution-level
   numbers within ``tolerance_abs``, and the two engines agree at every close and execution.
5. Fixtures 13, 14 and 14b are rejected with their named codes before any event exists (13 and
   14b at load, 14 at run time by both engines).
6. The reference simulator in ``precision="decimal34"`` reproduces every fixture too, and lies
   within 1e-20 of the exact run in every numeric field (decision D21, [G p.7]).
7. Labels (v1.1, C17) are computed by each engine and compared with the fixture's ``labels``.

The engines never read ``expected``; only this test does.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from aiquant.engine.canonical import events_hash
from aiquant.engine.diagnostics import DIAGNOSTICS
from aiquant.engine.errors import (
    DoubleCountedDividendError,
    ScenarioError,
    TerminatedWithoutEventError,
)
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import Scenario, load_scenario, load_yaml_exact
from aiquant.engine.vector_engine import VectorResult, run_vector

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
FIXTURE_PATHS = sorted(FIXTURE_DIR.glob("*.yaml"))
REJECTED_FIXTURE = "13_double_counted_dividend_trap"
REJECTED_FIXTURES = (
    REJECTED_FIXTURE,
    "14_terminated_quote_without_event",
    "14b_terminated_quote_targeted_without_event",
)
OK_FIXTURE_PATHS = [p for p in FIXTURE_PATHS if p.stem not in REJECTED_FIXTURES]
#: Decimal34 must lie this close to the exact run in every numeric field (decision D21).
DECIMAL34_TOLERANCE = Fraction(1, 10**20)

#: Optional blocks of SCHEMA.md; verified by ``aiquant.engine.diagnostics``, not by key equality.
DIAGNOSTIC_KEYS = frozenset(DIAGNOSTICS)

ZERO = Fraction(0)


# --------------------------------------------------------------------------- manifest guard


def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    return entries


def _manifest_problems() -> list[str]:
    """Equivalent of ``sha256sum -c MANIFEST.sha256`` plus a check that no fixture is unlisted."""
    entries = _manifest_entries()
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    problems.extend(
        f"{path.name}: fixture not listed in MANIFEST.sha256"
        for path in FIXTURE_PATHS
        if path.name not in entries
    )
    return problems


@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    problems = _manifest_problems()
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


def test_manifest_intact() -> None:
    assert len(_manifest_entries()) == 18
    assert _manifest_problems() == []


# --------------------------------------------------------------------------- comparison walker


def _is_node(value: object) -> bool:
    return isinstance(value, Mapping) and "value" in value and "derivation" in value


def _as_fraction(value: object) -> Fraction | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Decimal):
        return Fraction(value)
    return None


def compare(
    expected: object,
    actual: object,
    path: str,
    tolerance: Fraction,
    errors: list[str],
    numeric_tol: Fraction | None = None,
) -> None:
    """Append a message to ``errors`` for every difference between expected and actual.

    ``numeric_tol=None`` (exact engine): non-rounded values must be equal, rounded values must
    equal ``exact_fraction``. With a ``numeric_tol`` (decimal34) numbers may differ by at most
    that, from ``exact_fraction`` when given, else from the printed value.
    """
    if _is_node(expected):
        assert isinstance(expected, Mapping)
        exact = _as_fraction(actual)
        printed = _as_fraction(expected["value"])
        assert printed is not None
        reference = (
            Fraction(expected["exact_fraction"]) if "exact_fraction" in expected else printed
        )
        if exact is None:
            errors.append(f"{path}: expected number {printed}, got {actual!r}")
        elif numeric_tol is not None:
            if abs(exact - reference) > numeric_tol:
                errors.append(
                    f"{path}: {exact} differs from {reference} by more than {numeric_tol}"
                )
            if abs(exact - printed) > tolerance:
                errors.append(f"{path}: {exact} differs from printed {printed} by more than tol")
        elif "exact_fraction" in expected:
            if exact != Fraction(expected["exact_fraction"]):
                errors.append(f"{path}: {exact} != exact_fraction {expected['exact_fraction']}")
            if abs(exact - printed) > tolerance:
                errors.append(f"{path}: {exact} differs from printed {printed} by more than tol")
        elif exact != printed:
            errors.append(f"{path}: {exact} != {printed} (exact value expected)")
    elif isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            errors.append(f"{path}: expected a mapping, got {actual!r}")
            return
        expected_keys = {k for k in expected if k not in DIAGNOSTIC_KEYS}
        if expected_keys != set(actual):
            errors.append(
                f"{path}: keys differ; missing {sorted(expected_keys - set(actual))}, "
                f"unexpected {sorted(set(actual) - expected_keys)}"
            )
        for key in sorted(expected_keys & set(actual)):
            compare(expected[key], actual[key], f"{path}.{key}", tolerance, errors, numeric_tol)
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        if expected != actual or type(expected) is not type(actual):
            errors.append(f"{path}: expected {expected!r}, got {actual!r}")
    elif isinstance(expected, Decimal):  # a plain echo number
        exact = _as_fraction(actual)
        if exact is None or abs(exact - Fraction(expected)) > (numeric_tol or 0):
            errors.append(f"{path}: echo {expected} != {actual!r}")
    else:
        errors.append(f"{path}: unsupported expected value {expected!r}")


# --------------------------------------------------------------------------- shared loading


def _load(path: Path) -> tuple[Scenario, dict[str, Any], SimulationResult]:
    scenario = load_scenario(path)
    expected_doc: dict[str, Any] = load_yaml_exact(path)
    return scenario, expected_doc, simulate(scenario)


def _tolerance(expected_block: Mapping[str, Any]) -> Fraction:
    value = _as_fraction(expected_block["tolerance_abs"])
    assert value == Fraction(1, 10**10), "fixture tolerance must be the [G p.12] 1e-10"
    return value


# --------------------------------------------------------------------------- reference simulator


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_reference_simulator_matches_fixture(path: Path) -> None:
    scenario, doc, result = _load(path)
    expected = doc["expected"]
    tolerance = _tolerance(expected)
    assert expected["outcome"] == "ok"
    assert result.scenario == doc["scenario"] == path.stem
    # v1.1 (C17, D19): labels are computed by the engine and compared as an ordered list.
    assert list(result.labels) == list(doc.get("labels", []))
    assert list(result.labels) == sorted(result.labels)  # ascending code-point order

    expected_events = expected["events"]
    errors: list[str] = []
    if len(expected_events) != len(result.events):
        errors.append(f"event count: expected {len(expected_events)}, got {len(result.events)}")
    for i, (exp_event, act_event) in enumerate(zip(expected_events, result.events, strict=False)):
        assert act_event["seq"] == i
        errors.extend(
            f"event {i}.{key}: {exp_event.get(key)!r} != {act_event.get(key)!r}"
            for key in ("type", "session", "subtype", "asset")
            if exp_event.get(key) != act_event.get(key)
        )
        compare(exp_event, act_event, f"events[{i}]", tolerance, errors)
        for key in sorted(DIAGNOSTIC_KEYS & set(exp_event)):
            computed = DIAGNOSTICS[key](scenario, result.events, i)
            compare(exp_event[key], computed, f"events[{i}].{key}", tolerance, errors)
    assert not errors, f"{path.stem}: {len(errors)} differences:\n" + "\n".join(errors[:40])


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_decimal34_simulator_matches_fixture(path: Path) -> None:
    """Precision mode decimal34 (decision D21): same events, numbers within 1e-20 of the oracle."""
    scenario = load_scenario(path)
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    tolerance = _tolerance(expected)
    result = simulate(scenario, precision="decimal34")
    assert list(result.labels) == list(doc.get("labels", []))
    assert result.metadata.precision == "decimal34"
    assert result.metadata.decimal_precision == 34
    assert result.metadata.rounding == "ROUND_HALF_EVEN"
    assert result.metadata.operations is not None
    assert result.metadata.operations > 0  # the count is real, not a placeholder
    expected_events = expected["events"]
    errors: list[str] = []
    if len(expected_events) != len(result.events):
        errors.append(f"event count: expected {len(expected_events)}, got {len(result.events)}")
    for i, (exp_event, act_event) in enumerate(zip(expected_events, result.events, strict=False)):
        errors.extend(
            f"event {i}.{key}: {exp_event.get(key)!r} != {act_event.get(key)!r}"
            for key in ("type", "session", "subtype", "asset")
            if exp_event.get(key) != act_event.get(key)
        )
        compare(exp_event, act_event, f"events[{i}]", tolerance, errors, DECIMAL34_TOLERANCE)
    assert not errors, f"{path.stem}: {len(errors)} differences:\n" + "\n".join(errors[:40])


def _assert_within(exact: object, other: object, path: str, tol: Fraction) -> None:
    """Walk two event logs: numbers within ``tol``, everything else identical."""
    if isinstance(exact, Mapping):
        assert isinstance(other, Mapping), path
        assert set(exact) == set(other), path
        for key in exact:
            _assert_within(exact[key], other[key], f"{path}.{key}", tol)
    elif isinstance(exact, list | tuple):
        assert isinstance(other, list | tuple), path
        assert len(exact) == len(other), path
        for i, (a, b) in enumerate(zip(exact, other, strict=True)):
            _assert_within(a, b, f"{path}[{i}]", tol)
    elif isinstance(exact, Fraction):
        assert isinstance(other, Decimal), f"{path}: {other!r}"
        assert abs(exact - Fraction(other)) <= tol, f"{path}: {exact} vs {other}"
    else:
        assert exact == other, f"{path}: {exact!r} vs {other!r}"
        assert type(exact) is type(other), f"{path}: {exact!r} vs {other!r}"


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_decimal34_is_within_1e20_of_exact_in_every_field(path: Path) -> None:
    scenario = load_scenario(path)
    exact = simulate(scenario)
    decimal34 = simulate(scenario, precision="decimal34")
    assert exact.metadata.precision == "exact"
    assert exact.metadata.inexact_operations == 0
    assert exact.metadata.operations is None
    assert exact.labels == decimal34.labels
    _assert_within(list(exact.events), list(decimal34.events), path.stem, DECIMAL34_TOLERANCE)
    # the checked-precision record is deterministic, like the output itself
    again = simulate(scenario, precision="decimal34")
    assert again.metadata == decimal34.metadata
    assert events_hash(again.events) == events_hash(decimal34.events)


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_reference_ledger_identity_is_exactly_zero_and_balances(path: Path) -> None:
    _scenario, _doc, result = _load(path)
    for event in result.events:
        if event["type"] != "close":
            continue
        if event.get("status") == "UNRESOLVED_TERMINAL":
            assert event["equity"] is None  # missing is never zero
            for scenario_block in event["scenarios"].values():
                assert scenario_block["ledger_identity"]["residual"] == 0
        else:
            assert event["ledger_identity"]["residual"] == 0
            market = sum((p["market_value"] for p in event["positions"].values()), ZERO)
            assert event["equity"] == event["cash"] + market


def test_reference_output_hash_is_stable_across_two_runs() -> None:
    first = {p.stem: events_hash(simulate(load_scenario(p)).events) for p in OK_FIXTURE_PATHS}
    second = {p.stem: events_hash(simulate(load_scenario(p)).events) for p in OK_FIXTURE_PATHS}
    assert first == second
    # 11 and 11b share every number (same market data); they differ only in the label
    # (v1.1, C17), which is not part of the event log. Every other pair differs.
    assert first["11_short_borrow_cost_scenario"] == first["11b_short_with_borrow_provenance"]
    distinct = {k: v for k, v in first.items() if k != "11b_short_with_borrow_provenance"}
    assert len(set(distinct.values())) == len(distinct)


# --------------------------------------------------------------------------- fixture 13


def test_double_counted_dividend_trap_is_rejected_before_any_event() -> None:
    path = FIXTURE_DIR / f"{REJECTED_FIXTURE}.yaml"
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    assert expected["outcome"] == "rejected"
    assert expected["events"] == []
    assert expected["rejected_before_any_event"] is True
    # Nothing under diagnostic_only may be asserted (it is an illustration, asserted: false).
    assert expected["diagnostic_only"]["asserted"] is False

    with pytest.raises(DoubleCountedDividendError) as excinfo:
        load_scenario(path)  # the loader raises, so no scenario and no engine run can exist
    error = excinfo.value
    assert isinstance(error, ScenarioError)
    assert error.code == expected["error_code"] == "DOUBLE_COUNTED_DIVIDEND"
    message = str(error).lower()
    for needle in expected["error_message_must_contain"]:
        assert needle.lower() in message


@pytest.mark.parametrize("name", REJECTED_FIXTURES[1:], ids=lambda n: n)
def test_terminated_without_event_fixtures_are_rejected_before_any_event(name: str) -> None:
    """C23 (v1.1, D18): 14 (held) is rejected at run time by both engines, 14b at load."""
    path = FIXTURE_DIR / f"{name}.yaml"
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    assert expected["outcome"] == "rejected"
    assert expected["events"] == []
    assert expected["rejected_before_any_event"] is True
    assert expected["error_code"] == TerminatedWithoutEventError.CODE
    trigger = expected["rejection_trigger"]
    errors: list[ScenarioError] = []
    if trigger["kind"] == "targeted":
        with pytest.raises(TerminatedWithoutEventError) as load_error:
            load_scenario(path)  # decidable from the inputs: no scenario, so no engine can run
        errors.append(load_error.value)
    else:
        assert trigger["kind"] == "held"
        scenario = load_scenario(path)  # depends on realised holdings: both engines must stop
        with pytest.raises(TerminatedWithoutEventError) as ref_error:
            simulate(scenario)
        with pytest.raises(TerminatedWithoutEventError) as decimal_error:
            simulate(scenario, precision="decimal34")
        with pytest.raises(TerminatedWithoutEventError) as vec_error:
            run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
        errors += [ref_error.value, decimal_error.value, vec_error.value]
    for error in errors:
        assert error.code == expected["error_code"]
        assert isinstance(error, TerminatedWithoutEventError)
        assert (error.asset, error.session, error.kind) == (
            trigger["asset"],
            trigger["session"],
            trigger["kind"],
        )
        message = str(error).lower()
        for needle in expected["error_message_must_contain"]:
            assert needle.lower() in message


# --------------------------------------------------------------------------- vector engine

_FLOAT_TOL = 1e-10


def _close_to(expected: Fraction | None, actual: float, what: str) -> None:
    assert expected is not None, what
    assert math.isfinite(actual), f"{what}: vector value {actual} is not finite"
    diff = abs(float(expected) - actual)
    assert diff <= _FLOAT_TOL, f"{what}: vector {actual!r} vs exact {expected} (|diff| {diff:.3e})"


def _session_row(scenario: Scenario, session: str) -> int:
    return scenario.session_dates.index(session)


def _compare_vector_with_events(
    scenario: Scenario,
    events: Sequence[Mapping[str, Any]],
    vec: VectorResult,
    label: str,
    labels: Sequence[str],
) -> None:
    """Close- and execution-level agreement of a vector result with an event log."""
    assert vec.asset_ids == scenario.asset_ids
    assert vec.session_dates == scenario.session_dates
    assert vec.labels == tuple(labels)  # computed by the vector engine from its own holdings
    assert vec.tolerance == FIXTURE_TOLERANCE
    for event in events:
        if event["type"] == "execution":
            t = _session_row(scenario, event["session"])
            where = f"{label} {event['session']}"
            assert vec.executed[t]
            _close_to(event["pre_trade"]["equity"], vec.pretrade_equity[t], f"{where} E_pre")
            _close_to(event["traded_notional"], vec.traded_notional[t], f"{where} traded_notional")
            _close_to(event["turnover_realized"], vec.turnover_realized[t], f"{where} turnover")
            _close_to(event["costs"], vec.costs[t], f"{where} costs")
            _close_to(event["post_trade"]["cash"], vec.cash_post_trade[t], f"{where} post cash")
            _close_to(event["post_trade"]["equity"], vec.equity_post_trade[t], f"{where} post E")
        elif event["type"] == "close":
            t = _session_row(scenario, event["session"])
            where = f"{label} {event['session']}"
            _close_to(event["cash"], vec.cash[t], f"{where} cash")
            _close_to(event["short_notional"], vec.short_notional[t], f"{where} short_notional")
            _close_to(event["borrow_accrual"], vec.borrow[t], f"{where} borrow")
            for a, pos in event["positions"].items():
                j = scenario.asset_ids.index(a)
                _close_to(pos["shares"], vec.shares[t, j], f"{where} shares {a}")
                _close_to(pos["market_value"], vec.market_value[t, j], f"{where} mv {a}")
                assert bool(vec.stale[t, j]) is pos["stale"], f"{where} stale {a}"
                if pos["price_used"] is None:
                    assert math.isnan(vec.price_used[t, j]), f"{where} price_used {a} must be NaN"
                else:
                    _close_to(pos["price_used"], vec.price_used[t, j], f"{where} price_used {a}")
            if event.get("status") == "UNRESOLVED_TERMINAL":
                assert math.isnan(vec.equity[t]), f"{where}: missing equity must be NaN, not 0"
                assert math.isnan(vec.period_return[t])
                for key, block in event["scenarios"].items():
                    k = vec.scenario_keys.index(key)
                    _close_to(block["equity"], vec.scenario_equity[k, t], f"{where} {key} equity")
                    _close_to(
                        block["period_return"], vec.scenario_return[k, t], f"{where} {key} return"
                    )
                    ledger = block["ledger_identity"]
                    _close_to(
                        ledger["price_pnl"], vec.scenario_price_pnl[k, t], f"{where} {key} pnl"
                    )
                    assert abs(vec.scenario_ledger_residual[k, t]) <= _FLOAT_TOL
            else:
                _close_to(event["equity"], vec.equity[t], f"{where} equity")
                _close_to(event["previous_equity"], vec.previous_equity[t], f"{where} prev equity")
                _close_to(event["period_return"], vec.period_return[t], f"{where} return")
                ledger = event["ledger_identity"]
                _close_to(ledger["dividends"], vec.dividends[t], f"{where} dividends")
                _close_to(ledger["costs"], vec.costs[t], f"{where} costs (ledger)")
                _close_to(ledger["price_pnl"], vec.price_pnl[t], f"{where} price_pnl")
                assert abs(vec.ledger_residual[t]) <= _FLOAT_TOL, f"{where} ledger residual"


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_vector_engine_matches_fixture(path: Path) -> None:
    """Vector engine vs the fixture's own expected numbers (tolerance 1e-10, [G p.12])."""
    scenario = load_scenario(path)
    doc = load_yaml_exact(path)
    # Rebuild plain Fractions from the fixture nodes so the same comparison helper can be used.
    events = [_strip_nodes(e) for e in doc["expected"]["events"]]
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    _compare_vector_with_events(scenario, events, vec, "fixture-vs-vector", doc.get("labels", []))


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_engines_agree_at_every_close_and_execution(path: Path) -> None:
    """Reference and vector engines agree on their own, independently of ``expected``."""
    scenario = load_scenario(path)
    result = simulate(scenario)
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    _compare_vector_with_events(scenario, result.events, vec, "ref-vs-vector", result.labels)


def _strip_nodes(value: Any) -> Any:
    """Replace ``{value, derivation}`` nodes by their number; echo Decimals become Fractions."""
    if _is_node(value):
        return Fraction(value["value"])
    if isinstance(value, Mapping):
        return {k: _strip_nodes(v) for k, v in value.items() if k not in DIAGNOSTIC_KEYS}
    if isinstance(value, Decimal):
        return Fraction(value)
    return value


def test_fixture_set_is_the_expected_one() -> None:
    assert [p.stem for p in FIXTURE_PATHS] == [
        "01_cash_only",
        "02_one_asset",
        "03_two_assets_rebalance",
        "04_split",
        "05_cash_dividend",
        "05b_short_dividend_debit",
        "06_missing_quote",
        "07_terminal_event",
        "07b_terminal_event_unresolved",
        "08_drifted_weight_rebalance",
        "09_funded_long_short",
        "10_economic_spread",
        "11_short_borrow_cost_scenario",
        "11b_short_with_borrow_provenance",
        "12_unfilled_trade",
        "13_double_counted_dividend_trap",
        "14_terminated_quote_without_event",
        "14b_terminated_quote_targeted_without_event",
    ]
    assert np.float64 is not None  # numpy is a hard dependency of the vector engine
