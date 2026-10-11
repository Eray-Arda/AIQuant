"""Runner phase 2b against the hand fixtures (oracle ``tests/fixtures/hand/runner_account``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. File 01 (the targets): U, pre-exclusions, N, k, availability, the exact ranking with its
   positions and legs, the frozen weights and the D69 segment tag of every decision date.
3. File 02 (the 1x account): every event's holdings, cash, equity, traded notional, costs and
   borrow, the C19 ledger identity, the C27 segment series and the segment records.
4. File 03 (the flat period): the D72 blocked exit, ``not_fully_flat``, the residual exposure, the
   retry, the flat segment record and the D77 key group; the U26 (a) raise case.
5. File 04 (the D76 variants): the three recovery fractions side by side, no headline.
6. File 05 (the D49 scenarios): 1x, 2x and 3x with the label reading.
7. File 06: the D71 boundary attribution, the account continuity and the end-of-sample report.

The production API is driven exactly as the real run drives it (``runs.phase2b``): the phase-1
factor code produces the legs, the account is one continuous segmented WP3 account, and nothing from
files 01-06 is read by the implementation. Comparisons are exact: the fixture's own fraction, or --
when the fixture publishes a digest instead of a long fraction -- its exact fraction SHA-256; the
15-significant-digit decimal is asserted whenever it is what the fixture carries.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.factors.portfolios import PortfolioLabel
from aiquant.runs.numbers import decimal_text
from aiquant.runs.phase1 import Phase1Parameters
from aiquant.runs.phase2b import (
    RECORDED_RAISE_CODES,
    FactorMonthPlan,
    Phase2bParameters,
    Phase2bResult,
    load_account_fixture_inputs,
    parse_exact_number,
    run_phase2b,
    synthetic_account_world,
)
from aiquant.runs.report2b import build_report

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner_account"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
EXPECTED_FILES = (
    "00_inputs.yaml",
    "01_targets.yaml",
    "02_accounts.yaml",
    "03_flat_periods.yaml",
    "04_terminal_variants.yaml",
    "05_cost_scenarios.yaml",
    "06_boundary_attribution.yaml",
    "SCHEMA.md",
    "bars.csv",
    "build_fixture.py",
    "verify_oracle.py",
)


# --------------------------------------------------------------------------- manifest guard
def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    return entries


def _manifest_problems() -> list[str]:
    """Equivalent of ``sha256sum -c MANIFEST.sha256`` plus a check that no file is unlisted."""
    entries = _manifest_entries()
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    on_disk = {p.name for p in FIXTURE_DIR.iterdir() if p.name != MANIFEST.name}
    problems.extend(
        f"{name}: file not listed in MANIFEST.sha256" for name in sorted(on_disk - set(entries))
    )
    return problems


@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    problems = _manifest_problems()
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


def test_manifest_intact() -> None:
    assert sorted(_manifest_entries()) == sorted(EXPECTED_FILES)
    assert _manifest_problems() == []


# --------------------------------------------------------------------------- helpers
def _load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _fraction(value: object) -> Fraction:
    """The exact value of a fixture number node, or of a plain fraction text (``"1/40"``)."""
    if isinstance(value, Mapping):
        node = dict(value)
        if "fraction" in node:
            return Fraction(str(node["fraction"]))
        assert node.get("decimal_is_exact") is False, f"a rounded decimal without a digest: {node}"
        return Fraction(str(node["decimal"]))
    return Fraction(str(value))


def _fraction_text(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _agrees(mine: Fraction, node: Mapping[str, Any]) -> bool:
    """Exact when the fixture carries the fraction; else its 15-significant-digit decimal."""
    if "fraction" in node:
        return mine == Fraction(str(node["fraction"]))
    return decimal_text(mine)[0] == node["decimal"]


def _check(mine: Fraction, node: Mapping[str, Any], where: str) -> None:
    assert isinstance(node, Mapping), f"{where}: the fixture wrote a bare value {node!r}"
    assert _agrees(mine, node), f"{where}: {decimal_text(mine)[0]} != {node['decimal']}"
    if node.get("decimal_is_exact") is False and "fraction" not in node:
        digest = hashlib.sha256(_fraction_text(mine).encode("utf-8")).hexdigest()
        expected = str(node["fraction_digest"]).removeprefix("sha256:")
        assert digest == expected, f"{where}: the exact fraction digest differs"
        assert node["fraction_chars"] == len(_fraction_text(mine)), f"{where}: fraction_chars"


def _close_by_session(result_events: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(event["session"]): event for event in result_events if event["type"] == "close"}


def _execution_by_session(
    result_events: Sequence[Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    return {str(event["session"]): event for event in result_events if event["type"] == "execution"}


def _orders_with_a_real_order(execution: Mapping[str, Any]) -> dict[str, Any]:
    """The orders the fixture publishes: every order that is not ``no_order`` (reading R3)."""
    return {
        asset: order
        for asset, order in execution["orders"].items()
        if order["fill_status"] != "no_order"
    }


# --------------------------------------------------------------------------- the run (shared)
@pytest.fixture(scope="module")
def phase2b() -> Phase2bResult:
    """The production run: the hand fixture through ``runs.phase2b`` in exact arithmetic."""
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    world = synthetic_account_world(inputs)
    spec = load_frozen_calibration_spec(SPEC_PATH)
    parameters = Phase2bParameters.from_spec(spec, starting_cash=inputs.starting_cash)
    return run_phase2b(
        world,
        inputs.decision_dates,
        Phase1Parameters.from_spec(spec),
        parameters,
        precision="exact",
    )


def _momentum_funded(
    result: Phase2bResult, multiplier: int = 1, recovery: Fraction = Fraction(1)
) -> Any:
    matches = [
        account
        for account in result.accounts
        if account.plan.factor == "momentum"
        and account.plan.label == PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
        and account.multiplier == multiplier
        and account.recovery_fraction == recovery
    ]
    assert len(matches) == 1, len(matches)
    return matches[0]


_EVENT_CACHE: dict[tuple[str, str, int, str], tuple[Mapping[str, Any], ...]] = {}


def _events(account: Any) -> Sequence[Mapping[str, Any]]:
    """The engine events of one account (simulated once per account, then cached)."""
    from aiquant.runs.phase2b import build_scenario, simulate

    key = (
        account.plan.factor,
        account.plan.label,
        account.multiplier,
        _fraction_text(account.recovery_fraction),
    )
    cached = _EVENT_CACHE.get(key)
    if cached is None:
        world = _world()
        parameters = _parameters()
        scenario = build_scenario(
            account.plan,
            world,
            parameters,
            multiplier=account.multiplier,
            recovery_fraction=account.recovery_fraction,
        )
        cached = tuple(simulate(scenario, precision="exact").events)
        _EVENT_CACHE[key] = cached
    return cached


def _world() -> Any:
    return synthetic_account_world(load_account_fixture_inputs(FIXTURE_DIR))


def _parameters() -> Phase2bParameters:
    spec = load_frozen_calibration_spec(SPEC_PATH)
    return Phase2bParameters.from_spec(spec, starting_cash=Fraction(1_000_000))


# --------------------------------------------------------------------------- file 00 (inputs)
def test_file_00_inputs_round_trip() -> None:
    inputs = load_account_fixture_inputs(FIXTURE_DIR)
    declared = _load("00_inputs.yaml")
    assert len(inputs.securities) == len(declared["securities"]) == 102
    assert len(inputs.bars) == declared["bars_file"]["row_count"] == 36097
    assert inputs.account_session_first == date.fromisoformat(
        str(declared["account_sessions_first"])
    )
    assert inputs.starting_cash == Fraction(
        str(declared["calibration_values_used"]["starting_cash"])
    )
    assert inputs.cost_bp_per_side_1x == Fraction(
        str(declared["calibration_values_used"]["cost_bp_per_side_1x"])
    )
    assert inputs.cost_scenario_multipliers == tuple(
        int(x) for x in declared["calibration_values_used"]["cost_scenario_multipliers"]
    )
    assert inputs.borrow_rate_per_session == parse_exact_number(
        str(declared["calibration_values_used"]["borrow_rate_per_session"])
    )
    assert inputs.borrow_rate_per_session == Fraction(1, 100800)
    assert inputs.recovery_fractions == tuple(
        Fraction(str(x)) for x in declared["calibration_values_used"]["recovery_fractions"]
    )
    assert inputs.split_events_accepted == (("W01", date(2024, 3, 20), 2),)
    assert inputs.decision_dates == tuple(
        date.fromisoformat(str(item["decision_date"]))
        for item in declared["calendar"]["decision_dates"]
    )
    assert inputs.terminal_assets == ("TRM1",)
    assert inputs.flat_exit_assets == ("STL1",)
    assert inputs.bars[0].security_id == "DV1"
    assert len({bar.session for bar in inputs.bars}) == declared["calendar"]["session_count"]


# --------------------------------------------------------------------------- file 01 (targets)
def test_file_01_targets(phase2b: Phase2bResult) -> None:
    expected = _load("01_targets.yaml")["decisions"]
    plans = {
        (plan.label, month.decision_date): month
        for plan in phase2b.plans
        if plan.factor == "momentum"
        for month in plan.months
    }
    funded = PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
    assert len(expected) == 4
    for entry in expected:
        decision = date.fromisoformat(str(entry["decision_date"]))
        month = plans[(funded, decision)]
        assert month.execution_session == date.fromisoformat(str(entry["execution_session"]))
        assert month.eligible_count == entry["eligible_count_N"]
        assert month.leg_size == entry["leg_size_k"]
        assert month.available is entry["available"]
        assert month.segment_tag == entry["segment_tag"]
        if not entry["available"]:
            assert month.weights == {}
            excluded = entry.get("pre_exclusions", {})
            assert month.eligible_count == entry["universe_count_U"] - len(excluded)
            continue
        winners = list(entry["winners"])
        losers = list(entry["losers"])
        assert sorted(month.weights) == sorted([*winners, *losers])
        k = entry["leg_size_k"]
        for name in winners:
            assert month.weights[name] == Fraction(1, 2 * k), name
        for name in losers:
            assert month.weights[name] == Fraction(-1, 2 * k), name
        for name, node in entry["weights"].items():
            assert month.weights[name] == _fraction(node), name
            assert _fraction_text(month.weights[name]) == node["fraction"], name


def test_file_01_ranking_positions(phase2b: Phase2bResult) -> None:
    """The exact ranking: position and leg of every eligible name (D33, M08)."""
    expected = _load("01_targets.yaml")["decisions"]
    plans = {
        (plan.label, month.decision_date): month
        for plan in phase2b.plans
        if plan.factor == "momentum"
        for month in plan.months
    }
    funded = PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
    for entry in expected:
        if not entry["available"]:
            assert entry.get("ranking") or [] == []
            continue
        decision = date.fromisoformat(str(entry["decision_date"]))
        month = plans[(funded, decision)]
        ranking = entry["ranking"]
        assert [row["id"] for row in ranking[: month.leg_size]] == list(entry["winners"])
        assert [row["id"] for row in ranking[-month.leg_size :]] == list(entry["losers"])
        for row in ranking:
            weight = month.weights.get(str(row["id"]), Fraction(0))
            leg = str(row["leg"])
            if leg == "winner":
                assert weight > 0, row["id"]
                assert row["position"] <= month.leg_size, row["id"]
            elif leg == "loser":
                assert weight < 0, row["id"]
                assert row["position"] > len(ranking) - month.leg_size, row["id"]
            else:
                assert weight == 0, row["id"]


def test_economic_factor_spread_weights(phase2b: Phase2bResult) -> None:
    """The spread account uses unit legs (M08): +1/k and -1/k, gross 2 and net 0 (D52)."""
    expected = _load("01_targets.yaml")["decisions"]
    spread = PortfolioLabel.ECONOMIC_FACTOR_SPREAD.value
    plans = {
        (plan.label, month.decision_date): month
        for plan in phase2b.plans
        if plan.factor == "momentum"
        for month in plan.months
    }
    for entry in expected:
        decision = date.fromisoformat(str(entry["decision_date"]))
        month = plans[(spread, decision)]
        if not entry["available"]:
            assert month.weights == {}
            continue
        k = entry["leg_size_k"]
        gross = sum((abs(w) for w in month.weights.values()), Fraction(0))
        net = sum(month.weights.values(), Fraction(0))
        assert gross == 2
        assert net == 0
        assert month.weights[next(iter(entry["winners"]))] == Fraction(1, k)
        assert month.weights[next(iter(entry["losers"]))] == Fraction(-1, k)


# ----------------------------------------------------------------------- file 02 (the 1x account)
def test_file_02_segment_plan(phase2b: Phase2bResult) -> None:
    expected = _load("02_accounts.yaml")["account"]
    account = _momentum_funded(phase2b)
    assert [m.segment_tag for m in account.plan.months] == [
        "FUNDED_RESEARCH_PORTFOLIO",
        "FUNDED_RESEARCH_PORTFOLIO",
        "FLAT_UNAVAILABLE",
        "FUNDED_RESEARCH_PORTFOLIO",
    ]
    assert len(account.plan.sessions) == expected["sessions_count"] == 84
    assert account.plan.sessions[0].isoformat() == expected["session_list"][0]
    assert account.plan.sessions[-1].isoformat() == expected["session_list"][-1]
    assert account.labels == tuple(expected["labels"][0].split(","))
    assert account.plan.assets == tuple(sorted({n for m in account.plan.months for n in m.weights}))
    assert len(account.plan.assets) == 42


def test_file_02_events(phase2b: Phase2bResult) -> None:
    """Every close: cash, equity, borrow, the ledger identity and every published position."""
    expected = _load("02_accounts.yaml")["account"]["events"]
    account = _momentum_funded(phase2b)
    events = _events(account)
    closes = _close_by_session(events)
    executions = _execution_by_session(events)
    assert len(expected) == 85
    assert expected[0]["type"] == "initial"
    assert _fraction(expected[0]["equity"]) == Fraction(1_000_000)
    checked = 0
    for record in expected[1:]:
        session = str(record["session"])
        event = closes[session]
        _check(Fraction(event["cash"]), record["cash"], f"{session} cash")
        _check(Fraction(event["equity"]), record["equity"], f"{session} equity")
        _check(Fraction(event["borrow_accrual"]), record["borrow_accrued"], f"{session} borrow")
        _check(Fraction(event["short_notional"]), record["short_notional"], f"{session} shorts")
        positions = record["positions"]
        held = {
            asset
            for asset, position in event["positions"].items()
            if Fraction(position["shares"]) != 0
        }
        assert held == set(positions), f"{session}: the published position set differs"
        for asset, node in positions.items():
            position = event["positions"][asset]
            _check(Fraction(position["shares"]), node["shares"], f"{session} {asset} shares")
            assert Fraction(position["price_used"]) == Fraction(str(node["price_used"]))
            assert bool(position["stale"]) == bool(node.get("stale", False))
        ledger = record["ledger_identity"]
        mine = event["ledger_identity"]
        for key in ("equity_change", "dividends", "costs", "borrow", "price_pnl", "residual"):
            _check(Fraction(mine[key]), ledger[key], f"{session} identity {key}")
        assert Fraction(mine["residual"]) == 0
        by_asset = record["ledger_identity"].get("price_pnl_by_asset", {})
        assert set(mine["price_pnl_by_asset"]) >= set(by_asset)
        for asset, node in by_asset.items():
            _check(Fraction(mine["price_pnl_by_asset"][asset]), node, f"{session} pnl {asset}")
        if "execution" in record:
            _test_execution(executions[session], record["execution"], session)
        else:
            assert session not in executions, f"{session}: an unexpected execution"
        checked += 1
    assert checked == 84


def _test_execution(mine: Mapping[str, Any], node: Mapping[str, Any], where: str) -> None:
    _check(Fraction(mine["pre_trade"]["equity"]), node["pre_trade"]["equity"], f"{where} E_pre")
    _check(Fraction(mine["traded_notional"]), node["traded_notional"], f"{where} traded")
    _check(Fraction(mine["costs"]), node["costs"], f"{where} costs")
    _check(Fraction(mine["post_trade"]["cash"]), node["post_trade"]["cash"], f"{where} post cash")
    assert mine["execution_kind"] == node["execution_kind"]
    assert mine["decision_date"] == node["decision_date"]
    assert mine["segment_tag_of_target"] == node["segment_tag_of_target"]
    orders = _orders_with_a_real_order(mine)
    assert set(orders) == set(node["orders"]), f"{where}: the published order set differs"
    for asset, order in node["orders"].items():
        got = orders[asset]
        assert got["fill_status"] == order["fill_status"], f"{where} {asset}"
        assert got["reason_code"] == order["reason_code"], f"{where} {asset}"
        _check(
            Fraction(got["target_notional"]), order["target_notional"], f"{where} {asset} target"
        )
        _check(
            Fraction(got["filled_signed_notional"]),
            order["filled_signed_notional"],
            f"{where} {asset} filled",
        )
        if order["fill_price"] is None:
            assert got["fill_price"] is None
        else:
            assert Fraction(got["fill_price"]) == Fraction(str(order["fill_price"]))
    check = node["target_exposure_check"]
    assert mine["target_exposure_check"]["tag"] == check["tag"]
    assert mine["target_exposure_check"]["required_gross"] == check["required_gross"]
    _check(
        Fraction(mine["target_exposure_check"]["target_gross"]),
        check["target_gross"],
        f"{where} target gross",
    )
    _check(
        Fraction(mine["target_exposure_check"]["target_net"]),
        check["target_net"],
        f"{where} target net",
    )


def test_file_02_segment_series(phase2b: Phase2bResult) -> None:
    """The C27 leg chain of every close, including the two D71 boundary switches."""
    expected = _load("02_accounts.yaml")["account"]["events"]
    account = _momentum_funded(phase2b)
    closes = _close_by_session(_events(account))
    seen_legs: set[str] = set()
    for record in expected[1:]:
        session = str(record["session"])
        series = record["segment_series"]
        mine = closes[session]["segment_series"]
        if series is None:
            assert mine is None
            assert closes[session]["segment_series_reason"] == record["segment_series_reason"]
            continue
        assert mine is not None, session
        theirs = list(series["observations"])
        ours = list(mine["observations"])
        unowned = closes[session].get("unowned_pre_open_leg")
        unowned_leg = (
            {
                "leg": "unowned_pre_open_leg",
                "segment_id": None,
                "tag": None,
                "labels": [],
                **unowned,
            }
            if unowned
            else None
        )
        ours = [*([unowned_leg] if unowned_leg else []), *ours]
        assert len(ours) == len(theirs), session
        for got, want in zip(ours, theirs, strict=True):
            assert got["leg"] == want["leg"], session
            assert got["segment_id"] == want["segment_id"], session
            assert got["tag"] == want["tag"], session
            assert list(got["labels"]) == list(want["labels"]), session
            seen_legs.add(str(want["leg"]))
            for key in ("start_equity", "end_equity", "return"):
                _check(Fraction(got[key]), want[key], f"{session} {want['leg']} {key}")
            if "cumulative_return_in_segment" in got:
                _check(
                    Fraction(got["cumulative_return_in_segment"]),
                    want["cumulative_return_in_segment"],
                    f"{session} cumulative",
                )
            for key in ("costs_charged_at_open", "borrow_accrued_at_close"):
                if key in got and key in want:
                    _check(Fraction(got[key]), want[key], f"{session} {want['leg']} {key}")
                elif key in want:
                    assert Fraction(str(want[key]["decimal"])) == 0, session
    assert seen_legs == {
        "open_to_close",
        "prior_close_to_open",
        "prior_close_to_close",
        "unowned_pre_open_leg",
    }


def test_file_02_segment_records(phase2b: Phase2bResult) -> None:
    expected = _load("02_accounts.yaml")["account"]["segments"]
    account = _momentum_funded(phase2b)
    assert len(account.segments) == len(expected) == 3
    for segment, node in zip(account.segments, expected, strict=True):
        assert segment.segment_id == node["segment_id"]
        assert segment.tag == node["tag"]
        assert list(segment.labels) == list(node["labels"])
        assert segment.opened_at_session == node["opened_at_session_open"]
        assert segment.close_sessions == len(node["close_sessions"])
        assert segment.short_held_at_a_close == node["short_held_at_a_close"]
        for key in ("start_equity", "end_equity", "return", "costs_total", "borrow_total"):
            attribute = "return_fraction" if key == "return" else key
            _check(
                Fraction(getattr(segment, attribute)), node[key], f"seg {segment.segment_id} {key}"
            )


def test_file_02_account_continuity(phase2b: Phase2bResult) -> None:
    node = _load("02_accounts.yaml")["account"]["account_continuity"]
    account = _momentum_funded(phase2b)
    _check(
        Fraction(account.continuity["first_segment_start_equity"]),
        node["first_start_equity"],
        "first",
    )
    _check(Fraction(account.continuity["final_equity"]), node["final_equity"], "final")
    _check(
        Fraction(account.continuity["account_return_from_equities"]),
        node["return_from_equities"],
        "from equities",
    )
    _check(
        Fraction(account.continuity["account_return_from_segment_chain"]),
        node["return_from_chain"],
        "from chain",
    )
    assert account.continuity["agrees"] is True
    assert node["agrees"] is True


# -------------------------------------------------------------------- file 03 (the flat period)
def test_file_03_flat_decision(phase2b: Phase2bResult) -> None:
    node = _load("03_flat_periods.yaml")["flat_decision"]
    account = _momentum_funded(phase2b)
    month = next(
        m for m in account.plan.months if m.decision_date.isoformat() == node["decision_date"]
    )
    assert month.available is False
    assert month.segment_tag == node["segment_tag"]
    assert month.eligible_count == node["eligible_count_N"]
    assert month.leg_size == node["leg_size_k"]
    assert list(month.details) == list(node["details"])
    assert month.execution_session.isoformat() == node["execution_session"]
    assert month.weights == {}
    assert set(node["weights"]) >= set(account.plan.assets)
    assert all(Fraction(str(value)) == 0 for value in node["weights"].values())


def test_file_03_blocked_exit_and_residual(phase2b: Phase2bResult) -> None:
    node = _load("03_flat_periods.yaml")
    account = _momentum_funded(phase2b)
    events = _events(account)
    executions = _execution_by_session(events)
    closes = _close_by_session(events)
    flat = node["flat_period_events"][0]
    mine = executions[str(flat["session"])]
    assert mine["execution_kind"] == flat["execution_kind"] == "decision"
    assert mine["flat_exit"]["complete"] is False
    assert flat["flat_exit"]["complete"] is False
    assert list(mine["flat_exit"]["blocked_assets"]) == list(flat["blocked_order"])
    assert mine["flat_exit"]["retry_at_next_session_open"] is True
    _check(Fraction(mine["pre_trade"]["equity"]), flat["pre_trade_equity"], "flat E_pre")
    _check(Fraction(mine["traded_notional"]), flat["traded_notional"], "flat traded")
    _check(Fraction(mine["costs"]), flat["costs"], "flat costs")
    _check(Fraction(mine["post_trade"]["cash"]), flat["post_trade_cash"], "flat post cash")
    orders = _orders_with_a_real_order(mine)
    assert len(orders) == flat["orders_count"]
    assert sorted(a for a, o in orders.items() if o["fill_status"] == "blocked") == list(
        flat["blocked_assets"]
    )
    for asset, detail in flat["blocked_order"].items():
        assert orders[asset]["fill_status"] == detail["fill_status"]
        assert orders[asset]["reason_code"] == detail["reason_code"]
    status = node["flat_period_status"]
    close = closes[str(status["session"])]
    flat_status = close["flat_period_status"]
    assert flat_status["not_fully_flat"] is True
    assert flat_status["not_fully_flat"] == status["not_fully_flat"]
    residual = flat_status["residual_exposure"]
    expected = status["residual_exposure"]
    assert set(residual["positions"]) == set(expected["positions"])
    for asset, position in expected["positions"].items():
        _check(Fraction(residual["positions"][asset]["shares"]), position["shares"], asset)
        assert residual["positions"][asset]["stale"] is True
        assert position["stale"] is True
        assert _fraction(residual["positions"][asset]["price_used"]) == _fraction(
            position["price_used"]
        )
        _check(
            Fraction(residual["positions"][asset]["market_value"]),
            position["market_value"],
            f"{asset} mv",
        )
    for key in ("gross", "net", "gross_over_equity", "net_over_equity"):
        _check(Fraction(residual[key]), expected[key], key)
    _check(Fraction(close["borrow_accrual"]), status["borrow_on_the_stale_short"], "borrow")


def test_file_03_retry_and_flat_segment(phase2b: Phase2bResult) -> None:
    node = _load("03_flat_periods.yaml")
    account = _momentum_funded(phase2b)
    executions = _execution_by_session(_events(account))
    retry = node["flat_period_events"][1]
    mine = executions[str(retry["session"])]
    assert mine["execution_kind"] == retry["execution_kind"] == "retry"
    assert mine["retry_of_execution_session"] == retry["retry_of_execution_session"]
    assert mine["decision_date"] == retry["decision_date"]
    assert mine["flat_exit"]["complete"] is True
    assert retry["flat_exit"]["complete"] is True
    _check(Fraction(mine["pre_trade"]["equity"]), retry["pre_trade_equity"], "retry E_pre")
    _check(Fraction(mine["traded_notional"]), retry["traded_notional"], "retry traded")
    _check(Fraction(mine["costs"]), retry["costs"], "retry costs")
    _check(Fraction(mine["post_trade"]["cash"]), retry["post_trade_cash"], "retry post cash")
    record = node["flat_segment_record"]
    segment = account.segments[record["segment_id"] - 1]
    assert segment.tag == record["tag"]
    assert list(segment.labels) == list(record["labels"])
    assert segment.not_fully_flat is True
    assert record["not_fully_flat"] is True
    assert list(segment.residual_exposure_closes) == list(record["residual_exposure_closes"])
    assert segment.short_held_at_a_close is True
    assert record["short_held_at_a_close"] is True
    _check(Fraction(segment.start_equity), record["start_equity"], "flat start")
    _check(Fraction(segment.end_equity), record["end_equity"], "flat end")
    _check(Fraction(segment.return_fraction), record["return"], "flat return")
    _check(Fraction(segment.costs_total), record["costs_total"], "flat costs")
    _check(Fraction(segment.borrow_total), record["borrow_total"], "flat borrow")
    group = node["d77_key_group"]
    assert group["emitted"] is True
    assert sorted(group["keys"]) == [
        "execution_kind",
        "flat_exit",
        "flat_period_status",
        "not_fully_flat",
        "residual_exposure_closes",
    ]
    assert all(key in mine for key in ("execution_kind", "flat_exit"))


def test_file_03_flat_period_closes(phase2b: Phase2bResult) -> None:
    """The flat period's closes are the listed sessions up to the re-entry (C27 rule 2)."""
    node = _load("03_flat_periods.yaml")["flat_decision"]
    account = _momentum_funded(phase2b)
    segment = account.segments[1]
    listed = set(node["flat_period_closes"])
    assert segment.first_close_session in listed
    assert segment.last_close_session in listed
    assert len(segment.residual_exposure_closes) == 1
    assert segment.closed_at_session == node["flat_period_end_open_of_session"]


def _tiny_world(case: Mapping[str, Any]) -> Any:
    """The four-session world of the fixture's U26 (a) raise case (two fictional securities)."""
    import polars as pl

    from aiquant.runs.world import RunnerWorld

    sessions = [date.fromisoformat(str(day)) for day in case["sessions"]]
    keys = {"SEC_A": 1, "SEC_B": 2}
    bars: list[dict[str, Any]] = []
    raw: list[dict[str, Any]] = []
    for name, key in keys.items():
        for day in sessions:
            price = case["quotes"].get(day.isoformat(), {}).get(name)
            usable = price is not None
            bars.append(
                {
                    "SimFinId": key,
                    "security_id": name,
                    "Date": day,
                    "Open": 0.0 if not usable else float(price),
                    "Close": 0.0 if not usable else float(price),
                    "Volume": 0 if not usable else 1_000,
                    "Dividend": None,
                    "quote_status": "ok" if usable else "missing",
                    "missing_reason": None if usable else "no_trade",
                    "missing_detail": None if usable else "zero_ohlc_zero_volume",
                }
            )
            raw.append(
                {
                    "simfin_id": key,
                    "Date": day,
                    "raw_close": None if not usable else float(price),
                    "raw_close_band": None if not usable else 0.005,
                    "cumulative_split_factor": None if not usable else 1,
                    "raw_close_status": "ok" if usable else "quote_missing",
                    "raw_close_missing_reason": None if usable else "no_trade",
                    "raw_close_missing_detail": None if usable else "quote_missing",
                    "split_date_uncertain": False,
                    "includes_post_export_factor": False,
                }
            )
    bar_schema = {
        "SimFinId": pl.Int64,
        "security_id": pl.Utf8,
        "Date": pl.Date,
        "Open": pl.Float64,
        "Close": pl.Float64,
        "Volume": pl.Int64,
        "Dividend": pl.Float64,
        "quote_status": pl.Utf8,
        "missing_reason": pl.Utf8,
        "missing_detail": pl.Utf8,
    }
    raw_schema = {
        "simfin_id": pl.Int64,
        "Date": pl.Date,
        "raw_close": pl.Float64,
        "raw_close_band": pl.Float64,
        "cumulative_split_factor": pl.Int64,
        "raw_close_status": pl.Utf8,
        "raw_close_missing_reason": pl.Utf8,
        "raw_close_missing_detail": pl.Utf8,
        "split_date_uncertain": pl.Boolean,
        "includes_post_export_factor": pl.Boolean,
    }
    name_of = {key: name for name, key in keys.items()}
    return RunnerWorld(
        bars=pl.DataFrame(bars, schema=bar_schema).sort(["SimFinId", "Date"]),
        raw_close=pl.DataFrame(raw, schema=raw_schema).sort(["simfin_id", "Date"]),
        keys=tuple(sorted(name_of)),
        name_of=name_of,
        type_decision=lambda _key, _day: (None, None),
        identifier_exclusion=dict.fromkeys(name_of),
        financial_class=lambda _key, _day: None,
        export_first_date=sessions[0],
        export_last_date=sessions[-1],
        first_row_date=dict.fromkeys(keys.values(), sessions[0]),
        accepted_splits={},
        accepted_split_events={},
    )


def _raise_case_plan(case: Mapping[str, Any]) -> Any:
    from aiquant.runs.phase2b import AccountPlan as Plan

    sessions = tuple(date.fromisoformat(str(day)) for day in case["sessions"])
    funded = PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value
    weights = case["weights"]
    return Plan(
        factor="momentum",
        label=funded,
        sessions=sessions,
        assets=("SEC_A", "SEC_B"),
        months=(
            FactorMonthPlan(
                decision_date=sessions[0],
                execution_session=sessions[1],
                segment_tag=funded,
                available=True,
                eligible_count=100,
                leg_size=1,
                reason_code=None,
                details=(),
                weights={n: _fraction(v) for n, v in weights["2024-01-31"].items()},
                winner_weight=Fraction(1, 2),
                loser_weight=Fraction(-1, 2),
            ),
            FactorMonthPlan(
                decision_date=sessions[1],
                execution_session=sessions[2],
                segment_tag="FLAT_UNAVAILABLE",
                available=False,
                eligible_count=0,
                leg_size=0,
                reason_code="unknown",
                details=("BELOW_MIN_TOTAL_NAMES",),
                weights={},
                winner_weight=None,
                loser_weight=None,
            ),
            FactorMonthPlan(
                decision_date=sessions[2],
                execution_session=sessions[3],
                segment_tag=funded,
                available=True,
                eligible_count=100,
                leg_size=1,
                reason_code=None,
                details=(),
                weights={n: _fraction(v) for n, v in weights["2024-02-02"].items()},
                winner_weight=Fraction(1, 2),
                loser_weight=Fraction(-1, 2),
            ),
        ),
    )


def test_file_03_u26_raise_case_records_the_rejection() -> None:
    """The U26 (a) case raises the fixed code, and the runner RECORDS it (D74, never a swallow)."""
    from aiquant.engine.errors import UnsupportedScenarioError
    from aiquant.runs.phase2b import build_scenario, run_account, simulate

    node = _load("03_flat_periods.yaml")["raise_case_u26_a"]
    case = node["case_inputs"]
    world = _tiny_world(case)
    plan = _raise_case_plan(case)
    parameters = _parameters()
    scenario = build_scenario(plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1))
    with pytest.raises(UnsupportedScenarioError) as caught:
        simulate(scenario, precision="exact")
    assert caught.value.code == node["expected_error_code"] == "U26_NEW_DECISION_AT_PENDING_RETRY"
    assert caught.value.code in RECORDED_RAISE_CODES
    run = run_account(
        plan, world, parameters, multiplier=1, recovery_fraction=Fraction(1), precision="exact"
    )
    assert run.status == "unavailable"
    assert run.result is None
    assert len(run.raises) == 1
    recorded = run.raises[0]
    assert recorded.code == node["expected_error_code"]
    assert recorded.session == "2024-02-05"
    assert recorded.decision_date == "2024-02-02"
    assert recorded.affected_assets == ("SEC_B",)
    assert recorded.factor == "momentum"
    assert recorded.multiplier == 1
    assert recorded.recovery_fraction == Fraction(1)
    assert "U26" in recorded.message


# --------------------------------------------------------------------------- file 04 (variants)
def test_file_04_terminal_variants(phase2b: Phase2bResult) -> None:
    node = _load("04_terminal_variants.yaml")
    assert node["headline_available"] is False
    expected = node["variants"]
    accounts = [
        _momentum_funded(phase2b, 1, Fraction(str(entry["recovery_fraction"])))
        for entry in expected
    ]
    assert len(accounts) == 3
    for account, entry in zip(accounts, expected, strict=True):
        assert _fraction_text(account.recovery_fraction) == str(entry["recovery_fraction_exact"])
        _check(Fraction(account.final_equity), entry["final_equity"], "variant equity")
        _check(Fraction(account.final_cash), entry["final_cash"], "variant cash")
        assert account.labels[0] == "cost_scenario"
    # a SHORT position: a lower recovery leaves MORE equity (fixture design intent 6)
    equities = [Fraction(account.final_equity) for account in accounts]
    assert equities[0] < equities[1] < equities[2]
    event = node["terminal_event"]
    assert event["asset"] == "TRM1"
    assert Fraction(str(event["last_valid_close"]["fraction"])) == Fraction(1601, 100)
    affected = event["affected_weights"]
    assert Fraction(str(affected["funded_research_portfolio"])) == Fraction(-1, 40)
    assert Fraction(str(affected["economic_factor_spread"])) == Fraction(-1, 20)


def test_file_04_report_has_no_headline(phase2b: Phase2bResult) -> None:
    report = build_report(phase2b, {"run_kind": "test"})
    assert report["summary"]["headline_available"] is False
    for account in report["accounts"]:
        assert account["recovery_variant"]["is_headline"] is False


# --------------------------------------------------------------------------- file 05 (scenarios)
def test_file_05_cost_scenarios(phase2b: Phase2bResult) -> None:
    node = _load("05_cost_scenarios.yaml")
    assert node["labels"]["net_label_value"] == "cost scenario"
    published = [entry for entry in node["scenarios"] if int(entry["multiplier"]) > 0]
    assert len(published) == 3
    gross = [entry for entry in node["scenarios"] if int(entry["multiplier"]) == 0]
    assert gross, "the fixture publishes a labelled gross counterpart"
    for entry in published:
        multiplier = int(entry["multiplier"])
        account = _momentum_funded(phase2b, multiplier)
        assert account.labels == ("cost_scenario",)
        for key, attribute in (
            ("total_costs", "total_costs"),
            ("total_borrow", "total_borrow"),
            ("total_traded_notional", "total_traded_notional"),
            ("final_cash", "final_cash"),
            ("final_equity", "final_equity"),
        ):
            _check(Fraction(getattr(account, attribute)), entry[key], f"{multiplier}x {key}")
    isolation = [
        entry for entry in node["scenario_isolation"]["2024-03-01"] if int(entry["multiplier"]) > 0
    ]
    assert len(isolation) == 3
    for entry in isolation:
        multiplier = int(entry["multiplier"])
        event = _execution_by_session(_events(_momentum_funded(phase2b, multiplier)))["2024-03-01"]
        _check(Fraction(event["pre_trade"]["equity"]), entry["epre"], f"{multiplier}x E_pre")
        _check(Fraction(event["traded_notional"]), entry["traded_notional"], f"{multiplier}x ntnl")
        _check(Fraction(event["costs"]), entry["costs"], f"{multiplier}x costs")


def test_file_05_first_execution_scales_with_the_multiplier(phase2b: Phase2bResult) -> None:
    """The D49 multipliers scale the EXECUTION cost only; borrow is unchanged (reading R6)."""
    first = {}
    for multiplier in (1, 2, 3):
        account = _momentum_funded(phase2b, multiplier)
        events = _execution_by_session(_events(account))["2024-03-01"]
        first[multiplier] = (
            Fraction(events["traded_notional"]),
            Fraction(events["costs"]),
            Fraction(account.total_borrow),
        )
    assert first[1][0] == Fraction(1_000_000)
    assert first[2][0] == first[1][0]
    assert first[3][0] == first[1][0]
    assert first[1][1] == Fraction(1_000)
    assert first[2][1] == Fraction(2_000)
    assert first[3][1] == Fraction(3_000)
    scenarios = _load("05_cost_scenarios.yaml")["scenarios"][:3]
    for multiplier, entry in zip((1, 2, 3), scenarios, strict=True):
        _check(first[multiplier][2], entry["total_borrow"], f"{multiplier}x borrow")


# --------------------------------------------------------------------------- file 06 (boundaries)
def test_file_06_boundaries(phase2b: Phase2bResult) -> None:
    node = _load("06_boundary_attribution.yaml")
    account = _momentum_funded(phase2b)
    events = _events(account)
    executions = _execution_by_session(events)
    closes = _close_by_session(events)
    ids = {segment.segment_id: segment for segment in account.segments}
    for boundary in node["boundaries"]:
        session = str(boundary["session"])
        mine = executions.get(session)
        if mine is None:
            assert boundary["execution_kind"] == "retry"
            continue
        assert mine["execution_kind"] == boundary["execution_kind"]
        legs = {
            observation["leg"]: observation
            for observation in closes[session]["segment_series"]["observations"]
        }
        want = boundary["open_to_close"]
        assert legs["open_to_close"]["tag"] == want["tag"]
        _check(
            Fraction(legs["open_to_close"]["start_equity"]), want["start_equity"], "boundary start"
        )
        _check(Fraction(legs["open_to_close"]["end_equity"]), want["end_equity"], "boundary end")
        if boundary["is_a_segment_switch"]:
            prior = boundary["prior_close_to_open"]
            assert prior["owner"] == boundary["old_segment_id"]
            assert "prior_close_to_open" in legs
            _check(
                Fraction(legs["prior_close_to_open"]["end_equity"]),
                prior["end_equity"],
                "prior leg end",
            )
        elif boundary["old_segment_id"] is not None:
            assert boundary["old_segment_id"] == boundary["new_segment_id"]
    assert ids[1].tag == "FUNDED_RESEARCH_PORTFOLIO"
    assert ids[2].tag == "FLAT_UNAVAILABLE"
    assert ids[3].tag == "FUNDED_RESEARCH_PORTFOLIO"


def test_file_06_end_of_sample(phase2b: Phase2bResult) -> None:
    node = _load("06_boundary_attribution.yaml")["end_of_sample"]
    account = _momentum_funded(phase2b)
    assert account.plan.sessions[-1].isoformat() == node["last_session"]
    _check(Fraction(account.final_equity), node["last_close_equity"], "end-of-sample equity")
    assert node["liquidation_target"] is None
    report = build_report(phase2b, {"run_kind": "test"})
    assert report["accounts"][0]["account"]["sessions_published"] == 84
    assert "liquidation" in report["summary"]["end_of_sample_liquidation"]
    assert len(account.segments) == 3
    assert account.segments[-1].closed_at_session is None


def test_file_06_leg_chain(phase2b: Phase2bResult) -> None:
    """C27 rule 3: the product of the observation returns equals the session return."""
    node = _load("06_boundary_attribution.yaml")["leg_chain_check"]
    account = _momentum_funded(phase2b)
    events = _events(account)
    checked = 0
    for event in events:
        if event["type"] != "close" or event.get("segment_series") is None:
            continue
        total = Fraction(1)
        for observation in event["segment_series"]["observations"]:
            total *= 1 + Fraction(observation["return"])
        assert total == 1 + Fraction(event["period_return"]), event["session"]
        checked += 1
    assert checked == node["checked"]
    assert node["failed"] == 0


def test_account_continuity_identity(phase2b: Phase2bResult) -> None:
    """I2: the product of the segment returns equals final / first start equity (C27 rule 3)."""
    account = _momentum_funded(phase2b)
    chain = Fraction(1)
    for segment in account.segments:
        chain *= 1 + Fraction(segment.return_fraction)
    first = Fraction(account.segments[0].start_equity)
    final = Fraction(account.segments[-1].end_equity)
    assert chain == final / first
    assert Fraction(account.continuity["account_return_from_segment_chain"]) == final / first - 1


def test_ledger_identity_on_every_close(phase2b: Phase2bResult) -> None:
    """I1: dE = dividends - costs - borrow + price_pnl exactly, at every close of every run."""
    for account in phase2b.accounts:
        for row in account.daily:
            assert row.equity >= 0
        assert account.ledger_residual_max_abs == 0


# --------------------------------------------------------------------------- the report
def test_report_json_is_deterministic_and_has_no_float(phase2b: Phase2bResult) -> None:
    import json

    from aiquant.runs.report2b import build_report as build
    from aiquant.runs.report2b import render_markdown as render

    first = build(phase2b, {"run_kind": "test"})
    second = build(phase2b, {"run_kind": "test"})
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert render(first) == render(second)
    assert _no_float(first)
    assert first["segment_combination"]["unresolved"] == "U21"


def _no_float(value: object) -> bool:
    if isinstance(value, float):
        return False
    if isinstance(value, Mapping):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return all(_no_float(item) for item in value)
    return True
