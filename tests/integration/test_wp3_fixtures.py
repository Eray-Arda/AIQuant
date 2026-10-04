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
5. Fixture 13 is rejected with the named code before any event exists.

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
from aiquant.engine.errors import DoubleCountedDividendError, ScenarioError
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import Scenario, load_scenario, load_yaml_exact
from aiquant.engine.vector_engine import VectorResult, run_vector

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
FIXTURE_PATHS = sorted(FIXTURE_DIR.glob("*.yaml"))
REJECTED_FIXTURE = "13_double_counted_dividend_trap"
OK_FIXTURE_PATHS = [p for p in FIXTURE_PATHS if p.stem != REJECTED_FIXTURE]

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
    assert len(_manifest_entries()) == 15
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
    expected: object, actual: object, path: str, tolerance: Fraction, errors: list[str]
) -> None:
    """Append a message to ``errors`` for every difference between expected and actual."""
    if _is_node(expected):
        assert isinstance(expected, Mapping)
        exact = _as_fraction(actual)
        printed = _as_fraction(expected["value"])
        assert printed is not None
        if exact is None:
            errors.append(f"{path}: expected number {printed}, got {actual!r}")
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
            compare(expected[key], actual[key], f"{path}.{key}", tolerance, errors)
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        if expected != actual or type(expected) is not type(actual):
            errors.append(f"{path}: expected {expected!r}, got {actual!r}")
    elif isinstance(expected, Decimal):  # a plain echo number
        exact = _as_fraction(actual)
        if exact != Fraction(expected):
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
    assert list(result.labels) == list(doc.get("labels", []))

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
    assert len(set(first.values())) == len(first)  # distinct scenarios, distinct hashes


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
    scenario: Scenario, events: Sequence[Mapping[str, Any]], vec: VectorResult, label: str
) -> None:
    """Close- and execution-level agreement of a vector result with an event log."""
    assert vec.asset_ids == scenario.asset_ids
    assert vec.session_dates == scenario.session_dates
    assert vec.labels == scenario.labels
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
    _compare_vector_with_events(scenario, events, run_vector(scenario), "fixture-vs-vector")


@pytest.mark.parametrize("path", OK_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_engines_agree_at_every_close_and_execution(path: Path) -> None:
    """Reference and vector engines agree on their own, independently of ``expected``."""
    scenario = load_scenario(path)
    result = simulate(scenario)
    _compare_vector_with_events(scenario, result.events, run_vector(scenario), "ref-vs-vector")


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
        "12_unfilled_trade",
        "13_double_counted_dividend_trap",
    ]
    assert np.float64 is not None  # numpy is a hard dependency of the vector engine
