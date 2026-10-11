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
8. v1.3 (C24-C28, D69, D71-D74): fixtures 15, 15b and 18 (segmented, one continuous account) match
   in the exact engine (events, segment records, account continuity), in decimal34 and in the
   vector engine (legs, segment totals, labels, flat-exit status); 16a-16c are rejected at load
   with their codes before any event; 17 reproduces 09 (no segment key anywhere).
9. U5 (controller decision D112, conventions v1.4): fixture 19 (a 2-for-1 split AND a 1.00
   dividend on 2024-06-18) runs through both engines and decimal34; the two extra blocks of the
   event-day close (`split_dividend_same_day_checks`, `holding_period_across_event_check`;
   SCHEMA.md section 10) are recomputed from the inputs and the run by
   ``test_u5_split_dividend_blocks_match_fixture``, so a same-day dividend on the pre-split count
   or a dividend-before-split order fails the suite.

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
#: v1.3 (C25, D73): segmented scenarios rejected at load, before any event (fixtures 16a-16c).
SEGMENT_REJECTED_FIXTURES = (
    "16a_reject_labelled_segment_net_nonzero",
    "16b_reject_flat_segment_nonzero_target",
    "16c_reject_flat_segment_carries_label",
)
#: Segmented ok fixtures (15, 15b, 18) and the unsegmented regression of 09 (17).
SEGMENTED_OK_FIXTURES = (
    "15_segment_flat_unavailable",
    "15b_segment_spread_borrow_flat",
    "18_segment_flat_exit_unfilled",
)
OK_FIXTURE_PATHS = [
    p for p in FIXTURE_PATHS if p.stem not in (*REJECTED_FIXTURES, *SEGMENT_REJECTED_FIXTURES)
]
SEGMENTED_OK_PATHS = [p for p in OK_FIXTURE_PATHS if p.stem in SEGMENTED_OK_FIXTURES]
#: Decimal34 must lie this close to the exact run in every numeric field (decision D21).
DECIMAL34_TOLERANCE = Fraction(1, 10**20)

#: Optional blocks of SCHEMA.md; verified by ``aiquant.engine.diagnostics``, not by key equality.
DIAGNOSTIC_KEYS = frozenset(DIAGNOSTICS)
#: SCHEMA.md section 10 (U5, D112): the extra expected-event blocks of fixture 19. Neither engine
#: emits them; ``test_u5_split_dividend_blocks_match_fixture`` recomputes them from the inputs and
#: the run, so they are excluded from the generic key-set walk like the diagnostic blocks.
U5_BLOCK_KEYS = frozenset({"split_dividend_same_day_checks", "holding_period_across_event_check"})
#: Expected keys the walker compares separately (or not at all): never an engine-emitted key.
ANALYTIC_BLOCK_KEYS = DIAGNOSTIC_KEYS | U5_BLOCK_KEYS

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
    # 18 v1.1/v1.2 fixtures + 15, 15b, 16a-c, 17, 18 + 19 (U5, D112)
    assert len(_manifest_entries()) == 26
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
        expected_keys = {k for k in expected if k not in ANALYTIC_BLOCK_KEYS}
        if expected_keys != set(actual):
            errors.append(
                f"{path}: keys differ; missing {sorted(expected_keys - set(actual))}, "
                f"unexpected {sorted(set(actual) - expected_keys)}"
            )
        for key in sorted(expected_keys & set(actual)):
            compare(expected[key], actual[key], f"{path}.{key}", tolerance, errors, numeric_tol)
    elif isinstance(expected, list):  # v1.3: labels, observations, segment records, sessions
        if not isinstance(actual, list | tuple):
            errors.append(f"{path}: expected a list, got {actual!r}")
            return
        if len(expected) != len(actual):
            errors.append(f"{path}: expected {len(expected)} items, got {len(actual)}")
        for i, (exp_item, act_item) in enumerate(zip(expected, actual, strict=False)):
            compare(exp_item, act_item, f"{path}[{i}]", tolerance, errors, numeric_tol)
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
    # 17 is the v1.3 regression of 09 (identical inputs and expected values): same events as 09.
    assert first["17_regression_unsegmented_reuses_09"] == first["09_funded_long_short"]
    duplicates = ("11b_short_with_borrow_provenance", "17_regression_unsegmented_reuses_09")
    distinct = {k: v for k, v in first.items() if k not in duplicates}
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
        return {k: _strip_nodes(v) for k, v in value.items() if k not in ANALYTIC_BLOCK_KEYS}
    if isinstance(value, Decimal):
        return Fraction(value)
    return value


# --------------------------------------------------------------------------- U5 (D112, fixture 19)

U5_FIXTURE = "19_same_day_split_and_dividend"


def _u5_pairs(scenario: Scenario) -> list[tuple[str, str]]:
    """(asset, date) pairs carrying BOTH a split and a dividend (the SCHEMA.md 10 trigger)."""
    split_keys = {(s.asset, s.effective_date) for s in scenario.splits}
    dividend_keys = {(d.asset, d.ex_date) for d in scenario.dividends}
    return sorted(split_keys & dividend_keys)


def _u5_owner(doc: Mapping[str, Any]) -> tuple[int, Mapping[str, Any]]:
    """Index and block-owner close event of the fixture's two U5 expected blocks."""
    owners = [(i, e) for i, e in enumerate(doc["expected"]["events"]) if set(e) >= U5_BLOCK_KEYS]
    assert len(owners) == 1, f"needs exactly one event with both U5 blocks, found {len(owners)}"
    return owners[0]


def _u5_block_errors(
    scenario: Scenario,
    events: Sequence[Mapping[str, Any]],
    doc: Mapping[str, Any],
    numeric_tol: Fraction | None,
) -> list[str]:
    """Recompute fixture 19's SCHEMA.md-10 blocks from the inputs and the run (D112).

    The engine-side checks are the point of the blocks: the split must be applied BEFORE the
    dividend, and the dividend must pay per POST-SPLIT share (``shares_after`` of the run's split
    event) on the post-split count. The declared blocks are then compared field by field.
    """
    errors: list[str] = []
    tolerance = _tolerance(doc["expected"])
    owner_index, owner = _u5_owner(doc)
    dates = scenario.session_dates
    quotes = {s.date: s.quotes for s in scenario.sessions}
    ratios = {(s.asset, s.effective_date): s.ratio for s in scenario.splits}
    amounts = {(d.asset, d.ex_date): d.amount_per_share for d in scenario.dividends}
    owner_event = events[owner_index]
    if owner_event["type"] != "close" or owner_event["session"] != owner["session"]:
        errors.append(f"block owner is not the close of {owner['session']}")

    def number(value: object) -> Fraction:
        exact = _as_fraction(value)
        assert exact is not None, f"expected a number, got {value!r}"
        return exact

    computed: list[dict[str, Any]] = []
    for asset, day in _u5_pairs(scenario):
        actions = [
            e
            for e in events
            if e["type"] == "corporate_action" and e["session"] == day and e["asset"] == asset
        ]
        splits = [e for e in actions if e["subtype"] == "split"]
        dividends = [e for e in actions if e["subtype"] == "dividend"]
        if len(splits) != 1 or len(dividends) != 1:
            errors.append(f"{asset} {day}: need exactly one split and one dividend event")
            continue
        split_event, dividend_event = splits[0], dividends[0]
        if events.index(split_event) > events.index(dividend_event):
            errors.append(f"{asset} {day}: the split must apply BEFORE the dividend (D112)")
        i = dates.index(day)
        p_pre = quotes[dates[i - 1]][asset].close
        c_end = quotes[day][asset].close
        assert p_pre is not None
        assert c_end is not None
        ratio, div = ratios[(asset, day)], amounts[(asset, day)]
        adjusted_start = p_pre / ratio
        post = number(split_event["shares_after"])  # the run's post-split count
        if number(split_event["shares_before"]) * ratio != post:
            errors.append(f"{asset} {day}: share count x F")
        if number(split_event["valuation_price_after"]) != adjusted_start:
            errors.append(f"{asset} {day}: the split reference price is prior close / F")
        if number(dividend_event["entitled_shares"]) != post:
            errors.append(f"{asset} {day}: the dividend pays on the POST-SPLIT count (D112)")
        if number(dividend_event["cash_flow"]) != post * div:
            errors.append(f"{asset} {day}: dividend cash is post-split count x D")
        computed.append(
            {
                "asset": asset,
                "ratio_new_shares_per_old": ratio,
                "prior_close_pre_split": p_pre,
                "prior_close_post_split": adjusted_start,
                "ex_date_close_post_split": c_end,
                "dividend_per_share_post_split": div,
                "entitled_shares_post_split": post,
                "dividend_cash": post * div,
                "day_total_return_adjusted_basis": (c_end + div) / adjusted_start - 1,
                "day_total_return_pre_split_units": (ratio * c_end + ratio * div) / p_pre - 1,
                "formulas_agree": True,
            }
        )
    compare(
        owner["split_dividend_same_day_checks"],
        computed,
        "split_dividend_same_day_checks",
        tolerance,
        errors,
        numeric_tol,
    )

    holding = owner["holding_period_across_event_check"]
    start, end = holding["start_session"], holding["end_session"]
    if start not in dates or end not in dates or dates.index(start) >= dates.index(end):
        errors.append(f"the declared holding period {start}..{end} must be ordered listed sessions")
    if end != owner["session"]:
        errors.append("the holding period must end at its own close event")
    if not isinstance(holding["note"], str) or not holding["note"]:
        errors.append("the holding-period block needs a note")
    returns: dict[str, Fraction] = {}
    spans_a_split = False
    for asset in holding["returns"]:
        p0, p1 = quotes[start][asset].close, quotes[end][asset].close
        assert p0 is not None
        assert p1 is not None
        factor = Fraction(1)
        for (split_asset, day), ratio in ratios.items():
            if split_asset == asset and start < day <= end:
                factor *= ratio
        dividend_sum = sum(
            (
                amount
                for (dividend_asset, day), amount in amounts.items()
                if dividend_asset == asset and start < day <= end
            ),
            ZERO,
        )
        returns[asset] = (p1 + dividend_sum) / (p0 / factor) - 1
        spans_a_split = spans_a_split or factor != 1
    if not spans_a_split:
        errors.append("the declared holding period must span a split for the check to bind")
    compare(
        holding["returns"],
        returns,
        "holding_period_across_event_check.returns",
        tolerance,
        errors,
        numeric_tol,
    )
    return errors


@pytest.mark.parametrize("precision", ["exact", "decimal34"])
def test_u5_split_dividend_blocks_match_fixture(precision: str) -> None:
    """SCHEMA.md section 10 (U5, D112): fixture 19's blocks against the run in both precisions."""
    path = FIXTURE_DIR / f"{U5_FIXTURE}.yaml"
    scenario = load_scenario(path)
    doc = load_yaml_exact(path)
    if precision == "exact":
        result: SimulationResult = simulate(scenario)
        numeric_tol: Fraction | None = None
    else:
        result = simulate(scenario, precision="decimal34")
        numeric_tol = DECIMAL34_TOLERANCE
    errors = _u5_block_errors(scenario, result.events, doc, numeric_tol)
    assert not errors, f"{U5_FIXTURE} [{precision}]: " + "\n".join(errors[:40])

    # and the vector engine realises the same post-split counts and pays the same dividend cash
    _owner_index, owner = _u5_owner(doc)
    t = _session_row(scenario, owner["session"])
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    dividend_cash = Fraction(0)
    for block in owner["split_dividend_same_day_checks"]:
        j = scenario.asset_ids.index(block["asset"])
        entitled = Fraction(block["entitled_shares_post_split"]["value"])
        assert math.isclose(vec.shares[t, j], float(entitled), abs_tol=_FLOAT_TOL), block["asset"]
        dividend_cash += Fraction(block["dividend_cash"]["value"])
    assert math.isclose(vec.dividends[t], float(dividend_cash), abs_tol=_FLOAT_TOL)


# --------------------------------------------------------------------------- v1.3 segments


@pytest.mark.parametrize("path", SEGMENTED_OK_PATHS, ids=lambda p: p.stem)
def test_segment_records_and_continuity_match_fixture(path: Path) -> None:
    """C27 rule 4 records and the continuity block: exact engine exactly, decimal34 within 1e-20."""
    scenario = load_scenario(path)
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    tolerance = _tolerance(expected)
    exact = simulate(scenario)
    errors: list[str] = []
    compare(expected["segments"], list(exact.segments), "segments", tolerance, errors)
    compare(
        expected["account_continuity"], exact.account_continuity, "continuity", tolerance, errors
    )
    decimal34 = simulate(scenario, precision="decimal34")
    compare(
        expected["segments"],
        list(decimal34.segments),
        "segments[decimal34]",
        tolerance,
        errors,
        DECIMAL34_TOLERANCE,
    )
    compare(
        expected["account_continuity"],
        decimal34.account_continuity,
        "continuity[decimal34]",
        tolerance,
        errors,
        DECIMAL34_TOLERANCE,
    )
    assert not errors, f"{path.stem}: {len(errors)} differences:\n" + "\n".join(errors[:40])
    # the exact chain of segment returns IS the account return (C27 rule 3, continuity)
    continuity = exact.account_continuity
    assert continuity is not None
    assert (
        continuity["account_return_from_equities"]
        == continuity["account_return_from_segment_chain"]
    )


@pytest.mark.parametrize("path", SEGMENTED_OK_PATHS, ids=lambda p: p.stem)
def test_account_labels_are_cost_scenario_only(path: Path) -> None:
    """D73 U20: the account label of a segmented run never carries a portfolio label."""
    doc = load_yaml_exact(path)
    result = simulate(load_scenario(path))
    assert set(result.labels) <= {"cost_scenario"}
    assert list(result.labels) == list(doc.get("labels", []))


def _rows(scenario: Scenario, sessions: Sequence[str]) -> list[int]:
    return [scenario.session_dates.index(s) for s in sessions]


@pytest.mark.parametrize("path", SEGMENTED_OK_PATHS, ids=lambda p: p.stem)
def test_vector_segments_match_fixture(path: Path) -> None:
    """The float64 overlay reproduces segment totals, labels, legs and flat-exit status (1e-10)."""
    scenario = load_scenario(path)
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    seg = vec.segments
    assert seg is not None

    def num(node: Any) -> Fraction:
        return Fraction(node["value"])

    for i, rec in enumerate(expected["segments"]):
        where = f"{path.stem} segment {rec['segment_id']}"
        assert i + 1 == rec["segment_id"]
        assert seg.tags[i] == rec["tag"]
        assert list(seg.labels[i]) == rec["labels"], where
        assert scenario.session_dates[int(seg.opened_row[i])] == rec["opened_at_session_open"]
        closed = int(seg.closed_row[i])
        closed_session = None if closed < 0 else scenario.session_dates[closed]
        assert closed_session == rec["closed_at_open_of_session"], where
        assert _rows(scenario, rec["close_sessions"]) == [int(r) for r in seg.close_rows[i]]
        for key, value in (
            ("start_equity", seg.start_equity[i]),
            ("end_equity", seg.end_equity[i]),
            ("return", seg.segment_return[i]),
            ("costs_total", seg.costs_total[i]),
            ("borrow_total", seg.borrow_total[i]),
        ):
            _close_to(num(rec[key]), float(value), f"{where} {key}")
        assert bool(seg.short_held[i]) is rec["short_held_at_a_close"], where
        if "not_fully_flat" in rec:
            assert bool(seg.not_fully_flat[i]) is rec["not_fully_flat"], where
            assert [int(r) for r in seg.residual_close_rows[i]] == _rows(
                scenario, rec["residual_exposure_closes"]
            )
        else:
            assert not (seg.tags[i] == "FLAT_UNAVAILABLE" and bool(seg.not_fully_flat[i]))
    cont = expected["account_continuity"]
    _close_to(
        num(cont["account_return_from_equities"]),
        seg.account_return_from_equities,
        "continuity equities",
    )
    _close_to(
        num(cont["account_return_from_segment_chain"]),
        seg.account_return_from_segment_chain,
        "continuity chain",
    )

    for event in doc["expected"]["events"]:
        if event["type"] == "execution":
            t = _session_row(scenario, event["session"])
            kind = event.get("execution_kind", "decision")
            assert int(vec.execution_kind[t]) == (2 if kind == "retry" else 1)
            flat_exit = event.get("flat_exit")
            blocked = [scenario.asset_ids[j] for j in np.flatnonzero(vec.flat_exit_blocked[t])]
            if flat_exit is not None:
                assert blocked == flat_exit["blocked_assets"], event["session"]
            else:
                assert blocked == [] or event["segment_tag_of_target"] != "FLAT_UNAVAILABLE"
            continue
        if event["type"] != "close":
            continue
        t = _session_row(scenario, event["session"])
        where = f"{path.stem} close {event['session']}"
        series = event["segment_series"]
        if series is None:
            assert int(seg.main_leg_owner[t]) == 0, where
            continue
        if "unowned_pre_open_leg" in event:
            assert bool(seg.unowned_pre_open_leg[t]), where
            _close_to(
                num(event["unowned_pre_open_leg"]["return"]), float(seg.pre_leg_return[t]), where
            )
        for obs in series["observations"]:
            if obs["leg"] == "prior_close_to_open":
                owner, start, end, ret, cum = (
                    seg.pre_leg_owner[t],
                    seg.pre_leg_start[t],
                    seg.pre_leg_end[t],
                    seg.pre_leg_return[t],
                    seg.pre_leg_cumulative[t],
                )
            else:
                owner, start, end, ret, cum = (
                    seg.main_leg_owner[t],
                    seg.main_leg_start[t],
                    seg.main_leg_end[t],
                    seg.main_leg_return[t],
                    seg.main_leg_cumulative[t],
                )
            tag_where = f"{where} {obs['leg']}"
            assert int(owner) == obs["segment_id"], tag_where
            assert list(seg.labels[int(owner) - 1]) == obs["labels"], tag_where
            _close_to(num(obs["start_equity"]), float(start), tag_where + " start")
            _close_to(num(obs["end_equity"]), float(end), tag_where + " end")
            _close_to(num(obs["return"]), float(ret), tag_where + " return")
            _close_to(num(obs["cumulative_return_in_segment"]), float(cum), tag_where + " cum")
        status = event.get("flat_period_status")
        if status is not None:
            residual = status["residual_exposure"]
            held = bool((vec.shares[t] != 0).any())
            assert held is status["not_fully_flat"], where
            if residual is not None:
                _close_to(num(residual["gross"]), float(seg.gross_exposure_close[t]), where)
                _close_to(num(residual["net"]), float(seg.net_exposure_close[t]), where)


@pytest.mark.parametrize("name", SEGMENT_REJECTED_FIXTURES, ids=lambda n: n)
def test_segment_rejection_fixtures_are_rejected_before_any_event(name: str) -> None:
    """C25 (D73): code, message substrings, whole-run rejection (no scenario, so no event)."""
    path = FIXTURE_DIR / f"{name}.yaml"
    doc = load_yaml_exact(path)
    expected = doc["expected"]
    assert expected["outcome"] == "rejected"
    assert expected["events"] == []
    assert expected["rejected_before_any_event"] is True
    with pytest.raises(ScenarioError) as excinfo:
        load_scenario(path)
    error = excinfo.value
    assert error.code == expected["error_code"]
    message = str(error).lower()
    for needle in expected["error_message_must_contain"]:
        assert needle.lower() in message
    assert expected["rejection_trigger"]["decision_date"] in str(error)


def test_unsegmented_regression_fixture_17_reproduces_fixture_09() -> None:
    """D69: no segment tag anywhere, so the v1.2 output (events, labels, hash) is reproduced."""
    scenario_17 = load_scenario(FIXTURE_DIR / "17_regression_unsegmented_reuses_09.yaml")
    scenario_09 = load_scenario(FIXTURE_DIR / "09_funded_long_short.yaml")
    assert not scenario_17.segmented
    result_17, result_09 = simulate(scenario_17), simulate(scenario_09)
    assert events_hash(result_17.events) == events_hash(result_09.events)
    assert result_17.labels == result_09.labels == ("FUNDED_RESEARCH_PORTFOLIO", "cost_scenario")
    assert result_17.segments == ()
    assert result_17.account_continuity is None
    segment_keys = {
        "segment_series",
        "segment_series_reason",
        "unowned_pre_open_leg",
        "segment_tag_of_target",
        "target_exposure_check",
        "execution_kind",
        "flat_exit",
        "flat_period_status",
    }
    assert all(not (segment_keys & set(e)) for e in result_17.events)
    vec = run_vector(scenario_17, tolerance=FIXTURE_TOLERANCE)
    assert vec.segments is None


def test_the_d72_key_group_appears_only_in_the_run_with_a_retry() -> None:
    """B30: fixture 18 (retry) carries execution_kind / flat_exit / flat_period_status; 15 and 15b
    (the exit fills, no retry) do not."""
    with_retry = simulate(load_scenario(FIXTURE_DIR / "18_segment_flat_exit_unfilled.yaml"))
    kinds = [e["execution_kind"] for e in with_retry.events if e["type"] == "execution"]
    assert kinds == ["decision", "decision", "retry", "decision"]
    for name in ("15_segment_flat_unavailable", "15b_segment_spread_borrow_flat"):
        result = simulate(load_scenario(FIXTURE_DIR / f"{name}.yaml"))
        assert all("execution_kind" not in e for e in result.events)
        assert all("flat_period_status" not in e for e in result.events)
        assert all("not_fully_flat" not in rec for rec in result.segments)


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
        "15_segment_flat_unavailable",
        "15b_segment_spread_borrow_flat",
        "16a_reject_labelled_segment_net_nonzero",
        "16b_reject_flat_segment_nonzero_target",
        "16c_reject_flat_segment_carries_label",
        "17_regression_unsegmented_reuses_09",
        "18_segment_flat_exit_unfilled",
        "19_same_day_split_and_dividend",
    ]
    assert np.float64 is not None  # numpy is a hard dependency of the vector engine
