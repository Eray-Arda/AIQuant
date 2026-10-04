"""Randomised parity: exact reference vs float64 vector engine, and split invariance.

Hypothesis runs with ``derandomize=True`` (deterministic; plan section 6: any nondeterminism is a
defect). Scenarios are random but built to be mostly valid; the few that the loader rejects are
discarded with ``assume``. Where an engine legitimately stops (U1 cash or equity cases) both must
stop with the same named code.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from functools import partial
from typing import Any

import numpy as np
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from aiquant.engine.errors import ScenarioError, UnsupportedScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, parse_scenario
from aiquant.engine.vector_engine import VectorResult, run_vector

#: Fixture-scale tolerance (1e-10, [G p.12]); the engine has no default (decision D20).
_vector = partial(run_vector, tolerance=FIXTURE_TOLERANCE)

IDS = ("A", "B", "C")
SETTINGS = settings(
    derandomize=True,
    max_examples=250,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)


def _cents(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def _num(text: str) -> Decimal:
    return Decimal(text)


@st.composite
def scenario_docs(draw: st.DrawFn, *, with_terminal: bool = True) -> dict[str, Any]:
    n_assets = draw(st.integers(1, 3))
    ids = IDS[:n_assets]
    n_sessions = draw(st.integers(3, 7))
    days = sorted(
        draw(st.lists(st.integers(1, 28), min_size=n_sessions, max_size=n_sessions, unique=True))
    )
    dates = [f"2024-02-{d:02d}" for d in days]

    quotes: list[dict[str, Any]] = [{} for _ in dates]
    for asset in ids:
        close = draw(st.integers(2000, 20000))
        for t in range(n_sessions):
            open_px = max(100, close * draw(st.integers(88, 114)) // 100)
            close = max(100, open_px * draw(st.integers(88, 114)) // 100)
            if draw(st.integers(0, 99)) < 12:
                quotes[t][asset] = {"open": None, "close": None, "missing_reason": "no_trade"}
            else:
                quotes[t][asset] = {"open": _cents(open_px), "close": _cents(close)}

    decision_idx = sorted(draw(st.sets(st.integers(0, n_sessions - 2), min_size=1, max_size=3)))
    weight_choices = ["-0.2", "-0.1", "0", "0.1", "0.2", "0.3"]
    targets: list[dict[str, Any]] = []
    for t in decision_idx:
        weights = {a: _num(draw(st.sampled_from(weight_choices))) for a in ids}
        targets.append({"decision_date": dates[t], "weights": weights})

    dividends: list[dict[str, Any]] = []
    splits: list[dict[str, Any]] = []
    taken: set[tuple[str, int]] = set()
    for _ in range(draw(st.integers(0, 3))):
        asset, t = draw(st.sampled_from(ids)), draw(st.integers(0, n_sessions - 1))
        if (asset, t) not in taken:
            taken.add((asset, t))
            amount = _cents(draw(st.integers(10, 400)))
            dividends.append({"asset": asset, "ex_date": dates[t], "amount_per_share": amount})
    for _ in range(draw(st.integers(0, 2))):
        asset, t = draw(st.sampled_from(ids)), draw(st.integers(0, n_sessions - 1))
        if (asset, t) not in taken:
            taken.add((asset, t))
            ratio = _num(str(draw(st.integers(2, 4))))
            splits.append(
                {"asset": asset, "effective_date": dates[t], "ratio_new_shares_per_old": ratio}
            )

    terminals: list[dict[str, Any]] = []
    if with_terminal and draw(st.integers(0, 99)) < 35:
        asset, t = draw(st.sampled_from(ids)), draw(st.integers(1, n_sessions - 1))
        unresolved = draw(st.booleans())
        for s in range(t, n_sessions):
            quotes[s][asset] = {"open": None, "close": None, "missing_reason": "terminated"}
        dividends = [d for d in dividends if not (d["asset"] == asset and d["ex_date"] >= dates[t])]
        splits = [
            s for s in splits if not (s["asset"] == asset and s["effective_date"] >= dates[t])
        ]
        if unresolved:
            targets = [x for x in targets if dates.index(x["decision_date"]) + 1 < t]
            dividends = [d for d in dividends if d["ex_date"] <= dates[t]]
            splits = [s for s in splits if s["effective_date"] <= dates[t]]
            terminals.append(
                {
                    "asset": asset,
                    "effective_date": dates[t],
                    "proceeds_per_share": None,
                    "recovery_scenarios": [_num("0.0"), _num("0.5")],
                }
            )
        else:
            proceeds = _cents(draw(st.integers(0, 15000)))
            terminals.append(
                {
                    "asset": asset,
                    "effective_date": dates[t],
                    "proceeds_per_share": proceeds,
                    "recovery_scenarios": [],
                }
            )

    exec_sessions = {dates[dates.index(x["decision_date"]) + 1] for x in targets}
    overrides: list[dict[str, Any]] = []
    for session_date in sorted(exec_sessions):
        t = dates.index(session_date)
        flags = [draw(st.integers(0, 99)) < 20 for _ in ids]
        overrides.extend(
            {
                "session": session_date,
                "asset": asset,
                "status": "unfilled",
                "reason_code": "no_trade",
            }
            for asset, flag in zip(ids, flags, strict=True)
            if flag and quotes[t][asset]["open"] is not None
        )

    return {
        "schema_version": _num("1"),
        "scenario": "random",
        "inputs": {
            "currency": "USD",
            "starting_cash": _num(str(draw(st.integers(500, 5000)))),
            "cost_rate": {
                "fee": _num("0.0005"),
                "half_spread": _num("0.0002"),
                "slippage": _num("0.0003"),
                "total": _num("0.001"),
            },
            "borrow_rate_daily": _num(draw(st.sampled_from(["0", "0.0001", "0.0004"]))),
            **draw(
                st.sampled_from(
                    [{}, {"borrow_data_provenance": None}, {"borrow_data_provenance": "FEED"}]
                )
            ),
            "cash_rate_daily": _num("0"),
            "assets": [{"id": a, "price_basis": "raw"} for a in ids],
            "sessions": [{"date": d, "quotes": q} for d, q in zip(dates, quotes, strict=True)],
            "dividends": dividends,
            "splits": splits,
            "terminal_events": terminals,
            "targets": targets,
            "fill_overrides": overrides,
        },
    }


def _run(fn: Callable[[Scenario], Any], scenario: Scenario) -> Any:
    """Return the engine result, or the named code if it stops with an unsupported-case error."""
    try:
        return fn(scenario)
    except UnsupportedScenarioError as error:
        return error.code


def _parse_or_discard(doc: dict[str, Any]) -> Scenario:
    try:
        return parse_scenario(doc)
    except ScenarioError:
        assume(False)
        raise


def _close(expected: Fraction | None, actual: float) -> bool:
    if expected is None:
        return math.isnan(actual)
    return math.isclose(float(expected), actual, rel_tol=1e-9, abs_tol=1e-9)


def _assert_agree(
    scenario: Scenario, events: tuple[dict[str, Any], ...], vec: VectorResult
) -> None:
    ids = scenario.asset_ids
    for event in events:
        if event["type"] == "execution":
            t = scenario.session_dates.index(event["session"])
            assert _close(event["pre_trade"]["equity"], vec.pretrade_equity[t])
            assert _close(event["traded_notional"], vec.traded_notional[t])
            assert _close(event["costs"], vec.costs[t])
            assert _close(event["post_trade"]["cash"], vec.cash_post_trade[t])
        elif event["type"] == "close":
            t = scenario.session_dates.index(event["session"])
            assert _close(event["cash"], vec.cash[t])
            assert _close(event["borrow_accrual"], vec.borrow[t])
            for asset, pos in event["positions"].items():
                j = ids.index(asset)
                assert _close(pos["shares"], vec.shares[t, j]), (event["session"], asset)
                assert _close(pos["market_value"], vec.market_value[t, j])
                assert _close(pos["price_used"], vec.price_used[t, j])
                assert bool(vec.stale[t, j]) is pos["stale"]
            if event.get("status") == "UNRESOLVED_TERMINAL":
                assert math.isnan(vec.equity[t])
                for key, block in event["scenarios"].items():
                    k = vec.scenario_keys.index(key)
                    assert _close(block["equity"], vec.scenario_equity[k, t])
                    assert _close(block["period_return"], vec.scenario_return[k, t])
            else:
                assert _close(event["equity"], vec.equity[t])
                assert _close(event["period_return"], vec.period_return[t])
                assert _close(event["ledger_identity"]["price_pnl"], vec.price_pnl[t])
                assert abs(vec.ledger_residual[t]) <= 1e-9
                assert event["ledger_identity"]["residual"] == 0


@SETTINGS
@given(scenario_docs())
def test_reference_and_vector_engines_agree_on_random_scenarios(doc: dict[str, Any]) -> None:
    scenario = _parse_or_discard(doc)
    result = _run(simulate, scenario)
    vec = _run(_vector, scenario)
    if isinstance(result, str):  # the reference stopped: the vector engine must stop the same way
        assert vec == result
        return
    assert not isinstance(vec, str), f"vector engine stopped with {vec}, reference did not"
    assert vec.labels == result.labels
    _assert_agree(scenario, result.events, vec)


@SETTINGS
@given(scenario_docs())
def test_labels_follow_the_c17_rule_on_random_scenarios(doc: dict[str, Any]) -> None:
    """``cost_scenario`` iff a short is held at some close and no provenance is declared (D19),
    recomputed here from the event log; both engines must agree with it."""
    scenario = _parse_or_discard(doc)
    result = _run(simulate, scenario)
    vec = _run(_vector, scenario)
    if isinstance(result, str):
        assert vec == result
        return
    assert not isinstance(vec, str)
    short_at_some_close = any(
        position["shares"] < 0
        for event in result.events
        if event["type"] == "close"
        for position in event["positions"].values()
    )
    declared = doc["inputs"].get("borrow_data_provenance") is not None
    expected = ["cost_scenario"] if short_at_some_close and not declared else []
    assert list(result.labels) == expected
    assert list(vec.labels) == expected


@SETTINGS
@given(scenario_docs(with_terminal=False), st.data())
def test_a_split_changes_shares_not_equity(doc: dict[str, Any], data: st.DataObject) -> None:
    """Dividing one asset's raw prices from session k on by r and adding a split of ratio r leaves
    cash, equity, returns and traded notional exactly unchanged (C09, plan WP3 test)."""
    inputs = doc["inputs"]
    sessions = inputs["sessions"]
    asset = data.draw(st.sampled_from([a["id"] for a in inputs["assets"]]))
    k = data.draw(st.integers(0, len(sessions) - 1))
    ratio = data.draw(st.sampled_from([2, 5]))
    assume(
        all(
            s["asset"] != asset or s["effective_date"] != sessions[k]["date"]
            for s in inputs["splits"]
        )
    )
    assume(
        all(d["asset"] != asset or d["ex_date"] != sessions[k]["date"] for d in inputs["dividends"])
    )
    assume(
        not any(
            s["asset"] == asset and s["effective_date"] >= sessions[k]["date"]
            for s in inputs["splits"]
        )
    )
    base = _parse_or_discard(doc)

    import copy

    scaled = copy.deepcopy(doc)
    for session in scaled["inputs"]["sessions"][k:]:
        quote = session["quotes"][asset]
        if quote["open"] is not None:
            quote["open"] = quote["open"] / ratio
            quote["close"] = quote["close"] / ratio
    for dividend in scaled["inputs"]["dividends"]:
        if dividend["asset"] == asset and dividend["ex_date"] > sessions[k]["date"]:
            dividend["amount_per_share"] = dividend["amount_per_share"] / ratio
    scaled["inputs"]["splits"] = [
        *scaled["inputs"]["splits"],
        {
            "asset": asset,
            "effective_date": sessions[k]["date"],
            "ratio_new_shares_per_old": _num(str(ratio)),
        },
    ]
    split_scenario = _parse_or_discard(scaled)

    original = _run(simulate, base)
    with_split = _run(simulate, split_scenario)
    if isinstance(original, str):
        assert with_split == original
        return
    assert not isinstance(with_split, str), f"only the split run stopped with {with_split}"
    closes = [e for e in original.events if e["type"] == "close"]
    closes_split = [e for e in with_split.events if e["type"] == "close"]
    assert len(closes) == len(closes_split)
    for a, b in zip(closes, closes_split, strict=True):
        assert a["cash"] == b["cash"]
        assert a["equity"] == b["equity"]
        assert a["period_return"] == b["period_return"]
    execs = [e for e in original.events if e["type"] == "execution"]
    execs_split = [e for e in with_split.events if e["type"] == "execution"]
    assert [e["traded_notional"] for e in execs] == [e["traded_notional"] for e in execs_split]
    assert np.isfinite(_vector(split_scenario).cash).all()
