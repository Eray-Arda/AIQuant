"""WP3 v1.3 property tests on random SEGMENTED scenarios (hypothesis, ``derandomize=True``).

Properties (plan section 6: nondeterminism is a defect, so every run is derandomised):

* parity: the exact reference simulator and the float64 vector engine either stop with the same
  typed error at the same session, or agree on every close, every execution and the whole segment
  overlay (labels, legs, segment totals, flat-exit status, execution kinds) within 1e-9;
* continuity (C27 rule 3): per session the legs chain to the session return, per account the
  chain of segment returns equals the account return (exact in the Fraction engine, within 1e-10
  in the vector engine), the costs and the borrow of the segments partition the costs and the
  borrow of the run;
* C26 "the tag changes only validation and reporting": a segmented scenario whose targets all carry
  one portfolio tag has exactly the accounting events (overlay stripped) of the unsegmented
  scenario with that scenario-level label (the v1.2 path);
* flat-segment rules: a fully flat close has zero shares and zero borrow;
* no look-ahead: truncating the sample leaves the accounting events before the cut unchanged.
"""

from __future__ import annotations

import dataclasses
import math
from decimal import Decimal
from fractions import Fraction
from typing import Any

import numpy as np
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from aiquant.engine.canonical import canonical_json
from aiquant.engine.errors import ScenarioError, UnsupportedScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import Scenario, parse_scenario
from aiquant.engine.vector_engine import VectorResult, run_vector

FUNDED = "FUNDED_RESEARCH_PORTFOLIO"
SPREAD = "ECONOMIC_FACTOR_SPREAD"
FLAT = "FLAT_UNAVAILABLE"
IDS = ("A", "B")
DATES = (
    "2024-02-01",
    "2024-02-02",
    "2024-02-05",
    "2024-02-06",
    "2024-02-07",
    "2024-02-08",
    "2024-02-09",
    "2024-02-12",
)
SETTINGS = settings(
    derandomize=True,
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
OVERLAY_KEYS = frozenset(
    {
        "segment_series",
        "segment_series_reason",
        "unowned_pre_open_leg",
        "segment_tag_of_target",
        "target_exposure_check",
        "execution_kind",
        "flat_exit",
        "flat_period_status",
        "retry_of_execution_session",
    }
)


def _cents(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def _num(text: str) -> Decimal:
    return Decimal(text)


@st.composite
def segmented_docs(
    draw: st.DrawFn, *, with_flat: bool = True, hole_pct: int = 15, override_pct: int = 8
) -> dict[str, Any]:
    """A random, mostly valid, segmented scenario; invalid ones are discarded by the loader."""
    n_sessions = draw(st.integers(5, len(DATES)))
    dates = DATES[:n_sessions]
    quotes: list[dict[str, Any]] = [{} for _ in dates]
    for asset in IDS:
        close = draw(st.integers(2000, 20000))
        for t in range(n_sessions):
            open_px = max(100, close * draw(st.integers(88, 114)) // 100)
            close = max(100, open_px * draw(st.integers(88, 114)) // 100)
            if draw(st.integers(0, 99)) < hole_pct:
                quotes[t][asset] = {"open": None, "close": None, "missing_reason": "no_trade"}
            else:
                quotes[t][asset] = {"open": _cents(open_px), "close": _cents(close)}

    label = draw(st.sampled_from([FUNDED, SPREAD]))
    unit = _num("0.5") if label == FUNDED else _num("1")
    decision_idx = sorted(draw(st.sets(st.integers(0, n_sessions - 2), min_size=1, max_size=4)))
    targets: list[dict[str, Any]] = []
    for t in decision_idx:
        if with_flat and draw(st.integers(0, 99)) < 40:
            tag, weights = FLAT, {a: _num("0") for a in IDS}
        else:
            sign = draw(st.sampled_from([1, -1]))
            tag, weights = label, {"A": unit * sign, "B": -unit * sign}
        targets.append({"decision_date": dates[t], "segment": tag, "weights": weights})

    dividends: list[dict[str, Any]] = []
    splits: list[dict[str, Any]] = []
    taken: set[tuple[str, int]] = set()
    for _ in range(draw(st.integers(0, 2))):
        asset, t = draw(st.sampled_from(IDS)), draw(st.integers(0, n_sessions - 1))
        if (asset, t) not in taken:
            taken.add((asset, t))
            dividends.append(
                {
                    "asset": asset,
                    "ex_date": dates[t],
                    "amount_per_share": _cents(draw(st.integers(10, 300))),
                }
            )
    if draw(st.integers(0, 99)) < 25:
        asset, t = draw(st.sampled_from(IDS)), draw(st.integers(0, n_sessions - 1))
        if (asset, t) not in taken:
            splits.append(
                {"asset": asset, "effective_date": dates[t], "ratio_new_shares_per_old": _num("2")}
            )

    exec_sessions = {dates[dates.index(x["decision_date"]) + 1] for x in targets}
    overrides: list[dict[str, Any]] = []
    for session_date in sorted(exec_sessions):
        t = dates.index(session_date)
        overrides.extend(
            {
                "session": session_date,
                "asset": asset,
                "status": "unfilled",
                "reason_code": "no_trade",
            }
            for asset in IDS
            if draw(st.integers(0, 99)) < override_pct and quotes[t][asset]["open"] is not None
        )

    inputs: dict[str, Any] = {
        "currency": "USD",
        "starting_cash": _num(str(draw(st.integers(500, 5000)))),
        "cost_rate": {
            "fee": _num("0.0005"),
            "half_spread": _num("0.0002"),
            "slippage": _num("0.0003"),
            "total": _num("0.001"),
        },
        "borrow_rate_daily": _num(draw(st.sampled_from(["0", "0.0001", "0.0004"]))),
        "cash_rate_daily": _num("0"),
        "assets": [{"id": a, "price_basis": "raw"} for a in IDS],
        "sessions": [{"date": d, "quotes": q} for d, q in zip(dates, quotes, strict=True)],
        "dividends": dividends,
        "splits": splits,
        "terminal_events": [],
        "targets": targets,
        "fill_overrides": overrides,
    }
    if draw(st.booleans()):
        inputs["borrow_data_provenance"] = "FEED"
    return {"schema_version": _num("1"), "scenario": "random", "inputs": inputs}


@st.composite
def retry_docs(draw: st.DrawFn) -> dict[str, Any]:
    """Funded, then a flat exit whose execution session often lacks a quote or is overridden.

    The structure is fixed so that the retry paths (success, still blocked, override, stale to the
    end of the sample, a new decision at the retry open) are all reached by many examples.
    """
    n_sessions = 8
    dates = DATES[:n_sessions]
    flat_decision = draw(st.integers(1, 6))  # the exit executes at flat_decision + 1
    exit_row = flat_decision + 1
    quotes: list[dict[str, Any]] = [{} for _ in dates]
    for asset in IDS:
        close = draw(st.integers(2000, 9000))
        for t in range(n_sessions):
            open_px = max(100, close * draw(st.integers(90, 112)) // 100)
            close = max(100, open_px * draw(st.integers(90, 112)) // 100)
            quotes[t][asset] = {"open": _cents(open_px), "close": _cents(close)}
    missing_asset = draw(st.sampled_from(IDS))
    if draw(st.integers(0, 99)) < 75:
        blocked = {"open": None, "close": None, "missing_reason": "no_trade"}
        quotes[exit_row][missing_asset] = blocked
        if exit_row + 1 < n_sessions and draw(st.integers(0, 99)) < 30:
            quotes[exit_row + 1][missing_asset] = dict(blocked)
    targets = [
        {
            "decision_date": dates[0],
            "segment": FUNDED,
            "weights": {"A": _num("0.5"), "B": _num("-0.5")},
        },
        {
            "decision_date": dates[flat_decision],
            "segment": FLAT,
            "weights": {a: _num("0") for a in IDS},
        },
    ]
    if flat_decision < 6 and draw(st.booleans()):
        reentry = draw(st.integers(flat_decision + 1, 6))
        targets.append(
            {
                "decision_date": dates[reentry],
                "segment": FUNDED,
                "weights": {"A": _num("0.5"), "B": _num("-0.5")},
            }
        )
    overrides = [
        {"session": dates[exit_row], "asset": a, "status": "unfilled", "reason_code": "no_trade"}
        for a in IDS
        if quotes[exit_row][a]["open"] is not None and draw(st.integers(0, 99)) < 15
    ]
    inputs: dict[str, Any] = {
        "currency": "USD",
        "starting_cash": _num("1000"),
        "cost_rate": {
            "fee": _num("0.0005"),
            "half_spread": _num("0.0002"),
            "slippage": _num("0.0003"),
            "total": _num("0.001"),
        },
        "borrow_rate_daily": _num("0.0004"),
        "cash_rate_daily": _num("0"),
        "assets": [{"id": a, "price_basis": "raw"} for a in IDS],
        "sessions": [{"date": d, "quotes": q} for d, q in zip(dates, quotes, strict=True)],
        "dividends": [],
        "splits": [],
        "terminal_events": [],
        "targets": targets,
        "fill_overrides": overrides,
    }
    return {"schema_version": _num("1"), "scenario": "retry", "inputs": inputs}


def _parse_or_discard(doc: dict[str, Any]) -> Scenario:
    try:
        return parse_scenario(doc)
    except ScenarioError:
        assume(False)
        raise


def _outcome(run: Any, scenario: Scenario) -> Any:
    try:
        return run(scenario)
    except UnsupportedScenarioError as error:
        return (error.code, error.location)


def _vector(scenario: Scenario) -> VectorResult:
    return run_vector(scenario, tolerance=FIXTURE_TOLERANCE)


def _close(expected: Fraction | None, actual: float) -> bool:
    if expected is None:
        return math.isnan(actual)
    return math.isclose(float(expected), actual, rel_tol=1e-9, abs_tol=1e-9)


# ----------------------------------------------------------------------------------- parity


def _assert_overlay_agrees(scenario: Scenario, result: SimulationResult, vec: VectorResult) -> None:
    seg = vec.segments
    assert seg is not None
    assert len(seg.tags) == len(result.segments)
    for i, rec in enumerate(result.segments):
        assert seg.tags[i] == rec["tag"]
        assert list(seg.labels[i]) == rec["labels"]
        assert scenario.session_dates[int(seg.opened_row[i])] == rec["opened_at_session_open"]
        assert [scenario.session_dates[int(r)] for r in seg.close_rows[i]] == rec["close_sessions"]
        for key, value in (
            ("start_equity", seg.start_equity[i]),
            ("end_equity", seg.end_equity[i]),
            ("return", seg.segment_return[i]),
            ("costs_total", seg.costs_total[i]),
            ("borrow_total", seg.borrow_total[i]),
        ):
            assert _close(rec[key], float(value)), (key, rec[key], value)
        assert bool(seg.short_held[i]) is rec["short_held_at_a_close"]
        if "not_fully_flat" in rec:
            assert bool(seg.not_fully_flat[i]) is rec["not_fully_flat"]
    assert result.account_continuity is not None
    assert _close(
        result.account_continuity["account_return_from_equities"],
        seg.account_return_from_equities,
    )
    assert seg.account_return_from_equities == np.float64(seg.account_return_from_equities)
    assert abs(seg.account_return_from_equities - seg.account_return_from_segment_chain) <= 1e-10
    for event in result.events:
        if event["type"] == "execution":
            t = scenario.session_dates.index(event["session"])
            kind = event.get("execution_kind", "decision")
            assert int(vec.execution_kind[t]) == (2 if kind == "retry" else 1)
        elif event["type"] == "close":
            t = scenario.session_dates.index(event["session"])
            series = event["segment_series"]
            if series is None:
                assert int(seg.main_leg_owner[t]) == 0
                continue
            for obs in series["observations"]:
                prior_open = obs["leg"] == "prior_close_to_open"
                owner = seg.pre_leg_owner[t] if prior_open else seg.main_leg_owner[t]
                ret = seg.pre_leg_return[t] if prior_open else seg.main_leg_return[t]
                assert int(owner) == obs["segment_id"]
                assert _close(obs["return"], float(ret))


@SETTINGS
@given(segmented_docs())
def test_engines_agree_on_random_segmented_scenarios(doc: dict[str, Any]) -> None:
    scenario = _parse_or_discard(doc)
    result = _outcome(simulate, scenario)
    vec = _outcome(_vector, scenario)
    decimal = _outcome(lambda s: simulate(s, precision="decimal34"), scenario)
    if isinstance(result, tuple):  # the reference stopped: the other modes stop the same way
        assert vec == result
        assert decimal == result
        return
    assert not isinstance(vec, tuple), f"vector engine stopped with {vec}, reference did not"
    assert not isinstance(decimal, tuple), f"decimal34 stopped with {decimal}, reference did not"
    assert vec.labels == result.labels == decimal.labels
    for event in result.events:
        if event["type"] == "close":
            t = scenario.session_dates.index(event["session"])
            assert _close(event["equity"], vec.equity[t])
            assert _close(event["cash"], vec.cash[t])
        elif event["type"] == "execution":
            t = scenario.session_dates.index(event["session"])
            assert _close(event["pre_trade"]["equity"], vec.pretrade_equity[t])
            assert _close(event["costs"], vec.costs[t])
    _assert_overlay_agrees(scenario, result, vec)
    # decimal34 carries the same segment structure as the exact engine
    assert [r["labels"] for r in decimal.segments] == [r["labels"] for r in result.segments]
    assert [r["close_sessions"] for r in decimal.segments] == [
        r["close_sessions"] for r in result.segments
    ]
    assert len(decimal.events) == len(result.events)


@SETTINGS
@given(segmented_docs(hole_pct=40, override_pct=25))
def test_engines_agree_when_flat_exits_are_often_blocked_or_unfilled(doc: dict[str, Any]) -> None:
    """Retry-heavy inputs: both engines retry, or stop with the same D74 error and session."""
    scenario = _parse_or_discard(doc)
    result = _outcome(simulate, scenario)
    vec = _outcome(_vector, scenario)
    if isinstance(result, tuple):
        assert vec == result
        assert _outcome(lambda s: simulate(s, precision="decimal34"), scenario) == result
        return
    assert not isinstance(vec, tuple)
    _assert_overlay_agrees(scenario, result, vec)


@SETTINGS
@given(retry_docs())
def test_retry_paths_agree_and_every_d74_error_is_raised_by_all_engines(
    doc: dict[str, Any],
) -> None:
    scenario = _parse_or_discard(doc)
    result = _outcome(simulate, scenario)
    vec = _outcome(_vector, scenario)
    decimal = _outcome(lambda s: simulate(s, precision="decimal34"), scenario)
    if isinstance(result, tuple):
        assert result[0].startswith(("U26_", "U1_")), result
        assert vec == result
        assert decimal == result
        return
    assert not isinstance(vec, tuple)
    assert not isinstance(decimal, tuple)
    _assert_overlay_agrees(scenario, result, vec)
    retries = [
        e for e in result.events if e["type"] == "execution" and e.get("execution_kind") == "retry"
    ]
    for retry in retries:
        # a retry follows its incomplete attempt at the very next listed session, same decision
        position = scenario.session_dates.index(retry["session"])
        assert retry["retry_of_execution_session"] == scenario.session_dates[position - 1]
        attempt = next(
            e
            for e in result.events
            if e["type"] == "execution" and e["session"] == retry["retry_of_execution_session"]
        )
        assert attempt["flat_exit"]["complete"] is False
        assert attempt["decision_date"] == retry["decision_date"]
    check_identities_exact(result)


def check_identities_exact(result: SimulationResult) -> None:
    """Legs chain to the session return and the segment chain to the account return, exactly."""
    for close in (e for e in result.events if e["type"] == "close"):
        series = close["segment_series"]
        if series is None:
            continue
        factor = Fraction(1)
        for obs in series["observations"]:
            factor *= 1 + obs["return"]
        assert factor == 1 + close["period_return"]
    continuity = result.account_continuity
    assert continuity is not None
    assert (
        continuity["account_return_from_equities"]
        == (continuity["account_return_from_segment_chain"])
    )


# -------------------------------------------------------------------------------- continuity


@SETTINGS
@given(segmented_docs())
def test_segment_return_chains_equal_the_account_return_exactly(doc: dict[str, Any]) -> None:
    scenario = _parse_or_discard(doc)
    result = _outcome(simulate, scenario)
    assume(not isinstance(result, tuple))
    events = result.events
    closes = [e for e in events if e["type"] == "close"]
    for close in closes:  # every session: the legs chain to the session return
        series = close["segment_series"]
        if series is None:
            continue
        factor = Fraction(1)
        for obs in series["observations"]:
            factor *= 1 + obs["return"]
        assert factor == 1 + close["period_return"]
    continuity = result.account_continuity
    assert continuity is not None
    chain = Fraction(1)
    for rec in result.segments:
        chain *= 1 + rec["return"]
    assert chain - 1 == continuity["account_return_from_segment_chain"]
    assert (
        continuity["account_return_from_segment_chain"]
        == (continuity["account_return_from_equities"])
    )
    # the costs and the borrow of the segments partition those of the run
    assert sum((r["costs_total"] for r in result.segments), Fraction(0)) == sum(
        (e["costs"] for e in events if e["type"] == "execution"), Fraction(0)
    )
    owned = {s for r in result.segments for s in r["close_sessions"]}
    assert sum((r["borrow_total"] for r in result.segments), Fraction(0)) == sum(
        (c["borrow_accrual"] for c in closes if c["session"] in owned), Fraction(0)
    )
    # every session before the first execution is outside every segment
    first_exec = next(e["session"] for e in events if e["type"] == "execution")
    assert all(c["session"] in owned for c in closes if c["session"] >= first_exec)
    assert all(c["segment_series"] is None for c in closes if c["session"] < first_exec)
    # a fully flat close of a flat segment: zero shares, zero borrow, a cash-only account that
    # does not move (genuine zero return, C26), except through the costs of an exit at the open
    for rec in result.segments:
        if rec["tag"] != FLAT:
            continue
        for close in closes:
            if close["session"] not in rec["close_sessions"]:
                continue
            if any(p["shares"] != 0 for p in close["positions"].values()):
                continue
            assert close["borrow_accrual"] == 0
            for obs in close["segment_series"]["observations"]:
                if obs["segment_id"] == rec["segment_id"] and obs["leg"] == "prior_close_to_close":
                    assert obs["return"] == 0


@SETTINGS
@given(segmented_docs())
def test_vector_segment_chain_equals_the_account_return(doc: dict[str, Any]) -> None:
    scenario = _parse_or_discard(doc)
    vec = _outcome(_vector, scenario)
    assume(not isinstance(vec, tuple))
    seg = vec.segments
    assert seg is not None
    assert abs(seg.account_return_from_equities - seg.account_return_from_segment_chain) <= 1e-10
    for t in range(len(scenario.sessions)):
        if seg.main_leg_owner[t] == 0:
            continue
        factor = 1.0 + seg.main_leg_return[t]
        if not math.isnan(seg.pre_leg_return[t]) and seg.pre_leg_owner[t] > 0:
            factor *= 1.0 + seg.pre_leg_return[t]
        if seg.unowned_pre_open_leg[t]:
            assert abs(seg.pre_leg_return[t]) <= 1e-12  # a cash-only account does not move
        assert abs(factor - (1.0 + vec.period_return[t])) <= 1e-10


# ----------------------------------------------------------------- C26: tags change nothing


def _accounting(events: tuple[dict[str, Any], ...]) -> list[str]:
    return [canonical_json([{k: v for k, v in e.items() if k not in OVERLAY_KEYS}]) for e in events]


@SETTINGS
@given(segmented_docs(with_flat=False))
def test_a_tag_changes_only_validation_and_reporting(doc: dict[str, Any]) -> None:
    """All targets tagged with one portfolio label == the unsegmented scenario-level label (v1.2).

    The accounting events are identical once the segment overlay keys are removed, and the
    account labels differ only by the portfolio label (D73 U20: a segmented account carries
    ``cost_scenario`` only).
    """
    segmented = _parse_or_discard(doc)
    label = doc["inputs"]["targets"][0]["segment"]
    plain = _json_copy(doc)
    plain["inputs"]["portfolio_label"] = label
    for item in plain["inputs"]["targets"]:
        del item["segment"]
    unsegmented = _parse_or_discard(plain)
    assert segmented.segmented
    assert not unsegmented.segmented
    first, second = _outcome(simulate, segmented), _outcome(simulate, unsegmented)
    if isinstance(first, tuple):
        assert second == first
        return
    assert not isinstance(second, tuple)
    assert _accounting(first.events) == _accounting(second.events)
    assert second.segments == ()
    assert tuple(x for x in second.labels if x != label) == first.labels
    vec_first, vec_second = _vector(segmented), _vector(unsegmented)
    assert vec_second.segments is None
    for name in ("cash", "equity", "period_return", "costs", "borrow", "shares"):
        assert getattr(vec_first, name).tobytes() == getattr(vec_second, name).tobytes()


def _json_copy(doc: dict[str, Any]) -> dict[str, Any]:
    import copy

    result: dict[str, Any] = copy.deepcopy(doc)
    return result


# ----------------------------------------------------------------------------- no look-ahead


def _truncate(scenario: Scenario, k: int) -> Scenario:
    kept = scenario.sessions[: k + 1]
    last = kept[-1].date
    return dataclasses.replace(
        scenario,
        sessions=kept,
        dividends=tuple(d for d in scenario.dividends if d.ex_date <= last),
        splits=tuple(s for s in scenario.splits if s.effective_date <= last),
        targets=tuple(t for t in scenario.targets if t.decision_date < last),
        fill_overrides=tuple(o for o in scenario.fill_overrides if o.session <= last),
    )


@SETTINGS
@given(segmented_docs())
def test_segmented_accounting_is_prefix_invariant(doc: dict[str, Any]) -> None:
    """The accounting events up to the cut do not depend on later sessions (I9, v1.3).

    The hindsight reporting fields (final segment labels, the D72 key group) are outside the
    accounting events; ``U26_STALE_UNTIL_END_OF_SAMPLE`` is the one error a truncated sample may
    raise on its own, because it is a property of where the sample ends (B32).
    """
    scenario = _parse_or_discard(doc)
    full = _outcome(simulate, scenario)
    for k, day in enumerate(scenario.session_dates):
        cut = _outcome(simulate, _truncate(scenario, k))
        if isinstance(cut, tuple):
            if cut[0] == "U26_STALE_UNTIL_END_OF_SAMPLE":
                assert cut[1] == day
                continue
            assert full == cut, f"cut at {day} stopped with {cut}, the full run gave {full}"
            continue
        if isinstance(full, tuple):
            assert full[1] > day, f"the full run stopped at {full[1]} but the cut at {day} ran"
            continue
        end = next(
            i for i, e in enumerate(full.events) if e["type"] == "close" and e["session"] == day
        )
        assert _accounting(cut.events) == _accounting(full.events[: end + 1])


# ---------------------------------------------------- unsegmented scenarios carry no v1.3 data


@st.composite
def unsegmented_docs(draw: st.DrawFn) -> dict[str, Any]:
    """Random unsegmented scenarios, including flat targets and blocked quotes (v1.2 inputs)."""
    doc = draw(segmented_docs())
    for item in doc["inputs"]["targets"]:
        del item["segment"]
    return doc


@SETTINGS
@given(unsegmented_docs())
def test_unsegmented_scenarios_have_no_segment_output_and_the_v12_labels(
    doc: dict[str, Any],
) -> None:
    scenario = _parse_or_discard(doc)
    assert not scenario.segmented
    result = _outcome(simulate, scenario)
    vec = _outcome(_vector, scenario)
    if isinstance(result, tuple):
        assert vec == result
        return
    assert not isinstance(vec, tuple)
    assert result.segments == ()
    assert result.account_continuity is None
    assert vec.segments is None
    assert all(not (OVERLAY_KEYS & set(e)) for e in result.events)
    assert not np.any(vec.execution_kind == 2)  # no retry exists outside a segmented run
    short_held = any(
        p["shares"] < 0
        for e in result.events
        if e["type"] == "close"
        for p in e["positions"].values()
    )
    declared = doc["inputs"].get("borrow_data_provenance") is not None
    assert list(result.labels) == (["cost_scenario"] if short_held and not declared else [])
