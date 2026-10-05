"""Prefix invariance (no look-ahead) of both engines, for every fixture and random scenarios.

Truncating a scenario at session ``k`` (the later sessions, and every input that refers to them,
are removed) must not change anything that was computed up to the close of session ``k``:

* the reference simulator's events before the cut are byte-identical (canonical JSON) to the
  prefix of the full run, in ``exact`` and in ``decimal34`` mode;
* the vector engine's per-session arrays are bitwise identical on the rows before the cut;
* if the full run stops at session ``L`` (a named U1 error, or the C23 rejection of a held
  terminated asset), a run truncated before ``L`` must NOT stop (the future cannot cause a failure
  in the past), and a run truncated at or after ``L`` must stop with the same code.

A decision made at the last kept session would execute in a removed session, so its target is
removed with the sessions. Run-level labels are not part of the comparison: ``cost_scenario`` is a
property of the whole run (a short opened after the cut makes it appear), not of an event.

Hypothesis runs with ``derandomize=True`` (plan section 6: nondeterminism is a defect).

v1.3 (segment tags): the segment overlay is a REPORTING layer with three hindsight fields that are
specified, not accidental: the labels of a segment series observation are the FINAL labels of the
segment (C27 rule 7: ``cost_scenario`` iff some close of the segment holds a short), the D72 key
group (``execution_kind``, ``flat_exit``, ``flat_period_status``) is present iff the whole run has a
retry (builder decision B30), and ``U26_STALE_UNTIL_END_OF_SAMPLE`` is by definition a property of
where the sample ends. The accounting events (everything else, including the rest of the overlay
whenever the cut scenario is still segmented) stay byte-identical; the hindsight fields are removed
before comparing and the sample-end error is the one allowed difference of a truncated run.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

import aiquant.engine.ref_simulator as ref_module
from aiquant.engine.canonical import canonical_json
from aiquant.engine.errors import ScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, load_scenario, parse_scenario
from aiquant.engine.vector_engine import VectorResult, run_vector

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3"
IDS = ("A", "B", "C")
SETTINGS = settings(
    derandomize=True,
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)

#: Per-session arrays of the vector result (rows are sessions) and per-session-and-asset arrays.
_ROW_FIELDS = (
    "executed", "cash", "equity", "previous_equity", "period_return", "dividends", "costs",
    "borrow", "price_pnl", "ledger_residual", "short_notional", "traded_notional",
    "pretrade_equity", "turnover_realized", "cash_post_trade", "equity_post_trade",
    "shares", "market_value", "price_used", "stale",
)  # fmt: skip
_SCENARIO_FIELDS = ("scenario_equity", "scenario_return", "scenario_price_pnl")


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


# ---------------------------------------------------------------------------------- truncation


def truncate(scenario: Scenario, k: int) -> Scenario:
    """The scenario restricted to its first ``k + 1`` sessions (and the inputs inside them)."""
    kept = scenario.sessions[: k + 1]
    last = kept[-1].date
    return dataclasses.replace(
        scenario,
        sessions=kept,
        dividends=tuple(d for d in scenario.dividends if d.ex_date <= last),
        splits=tuple(s for s in scenario.splits if s.effective_date <= last),
        terminal_events=tuple(e for e in scenario.terminal_events if e.effective_date <= last),
        # a decision at the last kept session would execute in a removed session
        targets=tuple(t for t in scenario.targets if t.decision_date < last),
        fill_overrides=tuple(o for o in scenario.fill_overrides if o.session <= last),
    )


def _outcome(run: Callable[[Scenario], Any], scenario: Scenario) -> Any:
    """The result, or the ScenarioError (named rejection or unsupported case) the run raised."""
    try:
        return run(scenario)
    except ScenarioError as error:
        return error


#: v1.3 reporting overlay: tags and legs, stable under truncation while the cut run is segmented.
_OVERLAY_KEYS = (
    "segment_series",
    "segment_series_reason",
    "unowned_pre_open_leg",
    "segment_tag_of_target",
    "target_exposure_check",
)
#: v1.3 hindsight fields (see the module docstring): never compared.
_HINDSIGHT_KEYS = ("execution_kind", "flat_exit", "flat_period_status")
#: Allowed difference of a truncated run: it depends on where the sample ends (D74 d, B32).
_SAMPLE_END_CODE = "U26_STALE_UNTIL_END_OF_SAMPLE"


def _causal_view(event: dict[str, Any], *, overlay: bool) -> dict[str, Any]:
    """The event without its hindsight fields (and without the overlay if ``overlay`` is false)."""
    drop = _HINDSIGHT_KEYS if overlay else (*_HINDSIGHT_KEYS, *_OVERLAY_KEYS)
    view = {k: v for k, v in event.items() if k not in drop}
    series = view.get("segment_series")
    if series is not None:
        view["segment_series"] = {
            "observations": [{**o, "labels": None} for o in series["observations"]]
        }
    return view


def _event_bytes(events: Any, *, overlay: bool = False) -> list[bytes]:
    return [canonical_json([_causal_view(e, overlay=overlay)]).encode("utf-8") for e in events]


def _ref_prefix(full_events: Any, last_session: str) -> list[Any]:
    """Events of the full run up to and including the close of ``last_session``."""
    end = next(
        i
        for i, e in enumerate(full_events)
        if e["type"] == "close" and e["session"] == last_session
    )
    return list(full_events[: end + 1])


def _rows_equal(full: VectorResult, cut: VectorResult, rows: int) -> list[str]:
    differences = [
        name
        for name in _ROW_FIELDS
        if getattr(full, name)[:rows].tobytes() != getattr(cut, name)[:rows].tobytes()
    ]
    if full.scenario_keys == cut.scenario_keys:
        differences += [
            name
            for name in _SCENARIO_FIELDS
            if getattr(full, name)[:, :rows].tobytes() != getattr(cut, name)[:, :rows].tobytes()
        ]
    return differences


def _stopped_in_the_past(error: ScenarioError, session_date: str) -> bool:
    return bool(error.location) and error.location <= session_date


def check_prefix_invariance(scenario: Scenario) -> None:
    """Truncate at every session; compare both engines and both precisions with the full run."""
    dates = scenario.session_dates
    engines: dict[str, Callable[[Scenario], Any]] = {
        "exact": simulate,
        "decimal34": lambda s: simulate(s, precision="decimal34"),
        "vector": lambda s: run_vector(s, tolerance=FIXTURE_TOLERANCE),
    }
    for name, run in engines.items():
        full = _outcome(run, scenario)
        for k, day in enumerate(dates):
            cut_scenario = truncate(scenario, k)
            cut = _outcome(run, cut_scenario)
            where = f"{scenario.name} {name} cut at {day}"
            if isinstance(cut, ScenarioError) and cut.code == _SAMPLE_END_CODE:
                assert cut.location == day, where  # the sample end is the cut itself
                continue
            if isinstance(full, ScenarioError):
                if _stopped_in_the_past(full, day):
                    # the full run stops at or before the cut: so does the truncated one
                    assert isinstance(cut, ScenarioError), where
                    assert cut.code == full.code, where
                else:
                    assert not isinstance(cut, ScenarioError), f"{where}: the future failed it"
                continue
            assert not isinstance(cut, ScenarioError), f"{where}: {cut}"
            if name == "vector":
                assert _rows_equal(full, cut, k + 1) == [], where
            else:
                overlay = cut_scenario.segmented
                expected = _event_bytes(_ref_prefix(full.events, day), overlay=overlay)
                assert _event_bytes(cut.events, overlay=overlay) == expected, where


# ------------------------------------------------------------------------------------- tests


def _fixture_scenarios() -> list[Scenario]:
    scenarios: list[Scenario] = []
    for path in sorted(FIXTURE_DIR.glob("*.yaml")):
        try:
            scenarios.append(load_scenario(path))
        except ScenarioError:
            continue  # fixtures 13 and 14b are rejected at load: there is nothing to truncate
    return scenarios


@pytest.mark.parametrize("scenario", _fixture_scenarios(), ids=lambda s: s.name)
def test_every_fixture_is_prefix_invariant_in_both_engines_and_precisions(
    scenario: Scenario,
) -> None:
    check_prefix_invariance(scenario)


def test_the_fixture_set_covers_the_interesting_cases() -> None:
    names = {s.name for s in _fixture_scenarios()}
    assert {"07_terminal_event", "07b_terminal_event_unresolved", "06_missing_quote"} <= names
    assert "14_terminated_quote_without_event" in names  # held case: rejected only at run time


def test_truncation_before_the_unevidenced_termination_is_not_rejected() -> None:
    scenario = load_scenario(FIXTURE_DIR / "14_terminated_quote_without_event.yaml")
    assert isinstance(_outcome(simulate, scenario), ScenarioError)  # the full run is rejected
    assert not isinstance(
        _outcome(simulate, truncate(scenario, 1)), ScenarioError
    )  # the past is fine
    assert np.isfinite(run_vector(truncate(scenario, 1), tolerance=FIXTURE_TOLERANCE).cash).all()


def test_the_check_detects_a_look_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    """Meta test: an engine whose early events depend on the number of sessions must be caught."""
    original = ref_module._Simulation._emit

    def leaky(self: Any, event_type: str, **fields: Any) -> Any:
        return original(self, event_type, lookahead=len(self.sc.sessions), **fields)

    monkeypatch.setattr(ref_module._Simulation, "_emit", leaky)
    scenario = load_scenario(FIXTURE_DIR / "03_two_assets_rebalance.yaml")
    with pytest.raises(AssertionError, match="cut at"):
        check_prefix_invariance(scenario)


def _parse_or_discard(doc: dict[str, Any]) -> Scenario:
    try:
        return parse_scenario(doc)
    except ScenarioError:
        assume(False)
        raise


@SETTINGS
@given(scenario_docs())
def test_random_scenarios_are_prefix_invariant(doc: dict[str, Any]) -> None:
    check_prefix_invariance(_parse_or_discard(doc))
