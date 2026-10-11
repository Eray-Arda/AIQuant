"""Runner phase 1 against the hand fixtures (independent oracle ``tests/fixtures/hand/runner``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. File 01 (counts and distributions): U, base exclusions with data-level reasons, post-screen N,
   per-factor eligible N, ``fraction_excluded`` (exact), breakdowns, rebalance status and details,
   leg sizes, signal exclusions, stale-mark and terminal counts, open cases, signal distributions.
3. File 02 (the typed WP8 gate and every per-security WP8 record).
4. Files 03 and 04 (every exact momentum signal and low-volatility variance, positions, legs,
   weights, ties, exclusions with their codes, gap runs, 25-digit volatilities).
5. File 06 (prefix versus full: variant a of D78 U-R1, extreme values after the decision, three
   input orders) and the sensitivity of the one documented exception (no split evidence).
6. File 05 is phase 2: phase 1 must produce no return output.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction`` and exact squares); nothing is loosened.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import random
from collections.abc import Mapping, Sequence
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

import aiquant.runs as runs_package
from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.equity.universe import MonthUniverse, SecurityRecord, decision_window
from aiquant.factors.lowvol import LowVolFormation, LowVolResult
from aiquant.factors.momentum import MomentumFormation, SignalResult
from aiquant.factors.months import month_end_session, month_label, month_ordinal
from aiquant.factors.portfolios import RebalanceOutcome, rank_signals
from aiquant.runs.holding import STATUS_BEYOND_DATA
from aiquant.runs.numbers import decimal_text, sqrt_json
from aiquant.runs.phase1 import PHASE1_STAGES, Phase1Parameters, run_phase1
from aiquant.runs.report import build_report, detail_rows, month_json, no_performance_keys
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
    FactorMonth,
    MonthResult,
    Phase1Result,
)
from aiquant.runs.synthetic import (
    BarRecord,
    FixtureInputs,
    load_fixture_inputs,
    synthetic_world,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "runner"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
EXPECTED_FILES = (
    "00_inputs.yaml",
    "01_counts_and_distributions.yaml",
    "02_wp8_gate.yaml",
    "03_momentum.yaml",
    "04_lowvol.yaml",
    "05_academic_returns.yaml",
    "06_prefix_vs_full.yaml",
    "SCHEMA.md",
    "bars.csv",
    "build_fixture.py",
    "verify_oracle.py",
)
INDICES = range(4)
#: The B3 data-level DETAIL text of an absent row before the first row (``pre_listing``) or after
#: the last row (``terminated``) is specified nowhere (SCHEMA.md U-R4: "no detail string is
#: specified"); the fixture writes ``before_first_row`` / ``null`` and ``equity.universe`` writes
#: its own strings.
#: The reason CODE is asserted for every case, the detail text only where a vendor row decides it
#: (zero-OHLC rows). Reported as a spec ambiguity, not chosen here.
_DETAIL_UNSPECIFIED_REASONS = frozenset({"pre_listing", "terminated"})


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
        f"{n}: file not listed in MANIFEST.sha256" for n in sorted(on_disk - set(entries))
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


def frac(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def d(text: str) -> date:
    return date.fromisoformat(text)


def check_number(node: Mapping[str, Any] | None, value: Fraction | None) -> None:
    """Exact fraction; the decimal flag and display string are those of the same value."""
    if value is None:
        assert node is None
        return
    assert node is not None
    assert frac(node) == value
    text, exact = decimal_text(value)
    assert node["decimal_is_exact"] is exact
    assert node["decimal"] == text


def check_sqrt(node: Mapping[str, Any], square: Fraction, *, negative: bool) -> None:
    """Exact square and 25-significant-digit decimal of ``+-sqrt(square)``."""
    assert dict(node) == sqrt_json(square, negative=negative)


def month_of(result: Phase1Result, day: date) -> MonthResult:
    return next(m for m in result.months if m.decision_date == day)


def momentum_formation(month: MonthResult) -> MomentumFormation:
    formation = month.momentum.formation
    assert isinstance(formation, MomentumFormation)
    return formation


def lowvol_formation(month: MonthResult) -> LowVolFormation:
    formation = month.lowvol.formation
    assert isinstance(formation, LowVolFormation)
    return formation


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def params(spec: CalibrationSpec) -> Phase1Parameters:
    return Phase1Parameters.from_spec(spec)


@pytest.fixture(scope="module")
def inputs() -> FixtureInputs:
    return load_fixture_inputs(FIXTURE_DIR)


@pytest.fixture(scope="module")
def result(inputs: FixtureInputs, params: Phase1Parameters) -> Phase1Result:
    return run_phase1(synthetic_world(inputs), inputs.decision_dates, params)


@pytest.fixture(scope="module")
def fx01() -> dict[str, Any]:
    return _load("01_counts_and_distributions.yaml")


@pytest.fixture(scope="module")
def fx02() -> dict[str, Any]:
    return _load("02_wp8_gate.yaml")


@pytest.fixture(scope="module")
def fx03() -> dict[str, Any]:
    return _load("03_momentum.yaml")


@pytest.fixture(scope="module")
def fx04() -> dict[str, Any]:
    return _load("04_lowvol.yaml")


def test_run_covers_the_four_decision_dates(result: Phase1Result, inputs: FixtureInputs) -> None:
    assert [m.decision_date for m in result.months] == list(inputs.decision_dates)
    assert [m.decision_date.isoformat() for m in result.months] == [
        "2024-01-31",
        "2024-02-29",
        "2024-03-28",
        "2024-04-30",
    ]
    assert result.stages == PHASE1_STAGES


# =========================================================================== file 01
def _check_distribution_momentum(node: Mapping[str, Any], fm: FactorMonth) -> None:
    summary = fm.distribution
    assert node["count"] == summary.count
    check_number(node["min"], summary.minimum)
    check_number(node["max"], summary.maximum)
    check_number(node["median"], summary.median)
    if node["median_rule"].startswith("odd"):
        assert summary.median_rule == "odd"
        assert node["middle_values"] is None
        assert summary.middle_values == ()
    else:
        assert summary.median_rule == "even"
        assert [Fraction(v) for v in node["middle_values"]] == list(summary.middle_values)


def _check_distribution_lowvol(
    node: Mapping[str, Any], fm: FactorMonth, published: Mapping[str, Any]
) -> None:
    summary = fm.distribution
    assert node["count"] == summary.count
    assert summary.minimum is not None
    assert summary.maximum is not None
    assert summary.median is not None
    # signal = -vol: the minimum signal is -sqrt(largest annualised variance)
    check_sqrt(node["signal_min"], summary.maximum, negative=True)
    check_sqrt(node["signal_max"], summary.minimum, negative=True)
    variance = node["annualised_variance_distribution"]
    assert variance["count"] == summary.count
    check_number(variance["min"], summary.minimum)
    check_number(variance["max"], summary.maximum)
    check_number(variance["median"], summary.median)
    if node["median_rule"].startswith("odd"):
        assert summary.median_rule == "odd"
        check_sqrt(node["signal_median"], summary.median, negative=True)
    else:
        assert summary.median_rule == "even"
        low, high = summary.middle_values
        first, second = node["signal_median_middle_values"]
        check_sqrt(first, low, negative=True)
        check_sqrt(second, high, negative=True)
        # the mean of two square roots is irrational: a 25-significant-digit decimal
        assert node["signal_median_decimal"] == published["signal_median_decimal"]


def _check_exclusions_block(
    node: Mapping[str, Any], fm: FactorMonth, month: MonthResult, key: str
) -> None:
    del month, key
    excl = fm.signal_exclusions
    assert node["count"] == excl.count
    assert dict(node["by_reason_code"]) == dict(excl.by_reason_code)
    assert dict(node["by_detail"]) == dict(excl.by_detail)
    assert list(node["ids"]) == list(excl.ids)


def _check_holding_events(node: Mapping[str, Any], fm: FactorMonth) -> None:
    events = fm.holding
    assert node["stale_mark_count"] == len(node["stale_mark_ids"])
    assert list(node["stale_mark_ids"]) == list(events.stale_mark_ids or ())
    assert node["stale_mark_count"] == events.stale_mark_count
    assert list(node["terminal_event_ids"]) == list(events.terminal_event_ids or ())
    assert node["terminal_event_count"] == events.terminal_event_count


@pytest.mark.parametrize("index", INDICES)
def test_01_counts_table(result: Phase1Result, fx01: dict[str, Any], index: int) -> None:
    row = fx01["count_table"][index]
    month = month_of(result, d(row["decision_date"]))
    assert month.universe.universe_count == row["U"]
    assert month.universe.eligible_count == row["post_screen_N"]
    assert month.momentum.eligible_count == row["momentum_N"]
    assert month.momentum.rebalance_available is row["momentum_available"]
    assert month.momentum.leg_size == row["momentum_k"]
    assert month.lowvol.eligible_count == row["lowvol_N"]
    assert month.lowvol.rebalance_available is row["lowvol_available"]
    assert month.lowvol.leg_size == row["lowvol_k"]


@pytest.mark.parametrize("index", INDICES)
def test_01_universe_and_base_exclusions(
    result: Phase1Result, fx01: dict[str, Any], index: int
) -> None:
    expected = fx01["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    assert month.formation_month == month_ordinal(
        *(int(p) for p in expected["formation_month"].split("-"))
    )
    assert month_label(month.holding_month) == expected["holding_month"]
    assert month.universe.universe_count == expected["U"]["count"]
    base = expected["base_exclusions_outside_U"]
    universe = month.universe
    assert sum(universe.base_exclusions_by_reason.values()) == base["count"]
    assert dict(universe.base_exclusions_by_reason) == dict(base["by_reason"])
    outside = {r.security_id: r for r in universe.records if not r.in_universe}
    assert sorted(outside) == sorted(item["id"] for item in base["ids"])
    for item in base["ids"]:
        record = outside[item["id"]]
        assert record.base_exclusion_reason == item["reason_code"]
        reason = record.base_exclusion_data_reason
        if item["data_level_reason"] is None:
            assert reason is None
            assert item["detail"] is None
        else:
            assert reason is not None
            assert reason.reason_code == item["data_level_reason"]
            if reason.reason_code not in _DETAIL_UNSPECIFIED_REASONS:
                assert reason.detail == item["detail"]


@pytest.mark.parametrize("index", INDICES)
def test_01_wp8_screens_and_flags(result: Phase1Result, fx01: dict[str, Any], index: int) -> None:
    expected = fx01["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    screens = expected["wp8_screens"]
    universe = month.universe
    assert universe.eligible_count == screens["post_screen_count"]
    assert universe.excluded_count == screens["screen_failures"]
    check_number(screens["fraction_excluded_post_screen"], universe.fraction_excluded)
    assert dict(universe.primary_reason_breakdown) == dict(screens["primary_reason_breakdown"])
    assert dict(universe.incidence_by_reason) == dict(screens["incidence_by_reason"])
    assert sum(universe.primary_reason_breakdown.values()) == universe.excluded_count
    failing = {name: (primary, list(reasons)) for name, primary, reasons in universe.excluded}
    assert failing == {
        item["id"]: (item["primary_reason"], item["failing_reasons"]) for item in screens["failing"]
    }
    flags = expected["financial_flags"]
    assert {k: len(v) for k, v in universe.financial_flags_in_universe.items()} == flags["in_U"]
    assert {k: len(v) for k, v in universe.financial_flags_in_eligible.items()} == flags[
        "in_post_screen_N"
    ]


@pytest.mark.parametrize("factor", [FACTOR_MOMENTUM, FACTOR_LOWVOL])
@pytest.mark.parametrize("index", INDICES)
def test_01_per_factor_counts_exclusions_and_open_cases(
    result: Phase1Result, fx01: dict[str, Any], index: int, factor: str
) -> None:
    expected = fx01["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    fm = month.factor_month(factor)
    node = expected[factor]
    assert fm.eligible_count == node["eligible_count"]
    assert fm.leg_size == node["leg_size_floor_0_2_N"]
    rebalance = fm.formation.rebalance
    assert rebalance.status.value == node["rebalance"]["status"]
    assert (None if rebalance.reason_code is None else rebalance.reason_code.value) == node[
        "rebalance"
    ]["reason_code"]
    assert [x.value for x in rebalance.details] == node["rebalance"]["details"]
    check_number(node["fraction_excluded"], fm.fraction_excluded)
    _check_exclusions_block(node["signal_exclusions"], fm, month, factor)
    # U - N = screen failures + signal exclusions (design invariant I1)
    assert month.universe.universe_count - fm.eligible_count == (
        len(month.gate.pre_exclusions) + fm.signal_exclusions.count
    )
    _check_holding_events(node["holding_month_events"], fm)
    assert (
        node["open_cases_no_valid_formation_close"]["count"]
        == len(fm.no_valid_formation_close)
        == 0
    )
    if factor == FACTOR_MOMENTUM:
        _check_distribution_momentum(node["signal_distribution"], fm)
    else:
        published = month_json(month, export_first_date=result.export_first_date)[factor][
            "signal_distribution"
        ]
        _check_distribution_lowvol(node["signal_distribution"], fm, published)


def test_01_holding_month_counts_named_in_the_schema(result: Phase1Result) -> None:
    """SCHEMA.md section 5 item 5: stale marks D1 mom/lv, D2 lv, D3 mom; terminal D1, D4."""
    stale = {
        (m.decision_date.isoformat(), f): m.factor_month(f).holding.stale_mark_count
        for m in result.months
        for f in (FACTOR_MOMENTUM, FACTOR_LOWVOL)
    }
    terminal = {
        (m.decision_date.isoformat(), f): m.factor_month(f).holding.terminal_event_count
        for m in result.months
        for f in (FACTOR_MOMENTUM, FACTOR_LOWVOL)
    }
    assert {k: v for k, v in stale.items() if v} == {
        ("2024-01-31", "momentum"): 1,
        ("2024-01-31", "lowvol"): 1,
        ("2024-02-29", "lowvol"): 1,
        ("2024-03-28", "momentum"): 1,
    }
    assert {k: v for k, v in terminal.items() if v} == {
        ("2024-01-31", "momentum"): 1,
        ("2024-01-31", "lowvol"): 1,
        ("2024-04-30", "momentum"): 1,
        ("2024-04-30", "lowvol"): 1,
    }


# =========================================================================== file 02
def _declared_after(inputs: FixtureInputs, name: str, day: date) -> list[str]:
    return sorted(
        s.effective_date.isoformat()
        for s in inputs.declared_splits
        if s.security_id == name and s.effective_date > day
    )


def _zero_volume_sessions(inputs: FixtureInputs, name: str, day: date) -> int:
    window = set(decision_window(day))
    return sum(
        1
        for b in inputs.bars
        if b.security_id == name
        and b.session in window
        and Fraction(b.close) != 0
        and b.volume == 0
    )


@pytest.mark.parametrize("index", INDICES)
def test_02_the_typed_gate(
    result: Phase1Result, fx02: dict[str, Any], spec: CalibrationSpec, index: int
) -> None:
    expected = fx02["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    gate = month.gate
    assert gate.decision_date == d(expected["gate"]["decision_date"])
    assert list(gate.universe_ids) == expected["gate"]["universe_ids"]
    assert {
        name: (record.reason.value, [r.value for r in record.failing_reasons])
        for name, record in gate.pre_exclusions.items()
    } == {
        name: (item["primary_reason"], item["failing_reasons"])
        for name, item in expected["gate"]["pre_exclusions"].items()
    }
    assert gate.calibration_spec_sha256 == spec.sha256
    assert list(month.universe.eligible_ids) == expected["post_screen_eligible_ids"]
    # the factor formations were run with exactly this gate (spec hash recorded, D54, D66)
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        rebalance = month.factor_month(factor).formation.rebalance
        assert rebalance.wp8_screens_applied is True
        assert rebalance.calibration_spec_sha256 == spec.sha256
        assert rebalance.wp8_decision_date == gate.decision_date


def _check_record(
    record: SecurityRecord, item: Mapping[str, Any], inputs: FixtureInputs, day: date
) -> None:
    assert record.security_id == item["id"]
    assert record.in_universe is item["in_U"]
    assert record.base_exclusion_reason == item["base_exclusion"]
    reason = record.base_exclusion_data_reason
    if item["base_data_reason"] is None:
        assert reason is None
    else:
        assert reason is not None
        assert reason.reason_code == item["base_data_reason"]["reason_code"]
        if reason.reason_code not in _DETAIL_UNSPECIFIED_REASONS:
            assert reason.detail == item["base_data_reason"]["detail"]
    assert record.eligible is item["eligible"]
    if not item["in_U"]:
        assert list(record.all_failing_base_conditions) == item["all_failing_base_conditions"]
        assert record.price is None
        assert record.dollar_volume is None
        return
    price = record.price
    assert price is not None
    expected_price = item["price"]
    assert price.cumulative_factor == expected_price["cumulative_factor"]
    # applied splits: the declared ones strictly after d, and their product is the factor
    applied = expected_price["applied_splits"]
    assert applied == _declared_after(inputs, item["id"], day)
    product = 1
    for s in inputs.declared_splits:
        if s.security_id == item["id"] and s.effective_date > day:
            product *= s.factor
    assert price.cumulative_factor == product
    check_number(expected_price["raw_close"], price.raw_close)
    check_number(expected_price["band"], price.band)
    check_number(expected_price["band_low"], price.band_low)
    check_number(expected_price["band_high"], price.band_high)
    assert price.status == expected_price["status"]
    assert price.exclusion_code == expected_price["code"]
    volume = record.dollar_volume
    assert volume is not None
    expected_volume = item["dollar_volume"]
    assert volume.status == expected_volume["status"]
    assert volume.n_usable == expected_volume["n_usable"]
    assert volume.n_missing == expected_volume["n_missing"]
    if volume.status == "available":
        check_number(expected_volume["x30"], volume.x30)
        check_number(expected_volume["x31"], volume.x31)
        check_number(expected_volume["median"], volume.median)
        assert volume.passes is expected_volume["passes"]
        assert expected_volume["n_zero_volume_sessions"] == _zero_volume_sessions(
            inputs, item["id"], day
        )
    else:
        assert volume.median is None
        assert [
            {"session": s.session.isoformat(), "reason_code": s.reason_code, "detail": s.detail}
            for s in volume.missing_sessions
        ] == expected_volume["missing_sessions"]
    assert list(record.failing_reasons) == item["failing_reasons"]
    assert record.primary_reason == item["primary_reason"]


@pytest.mark.parametrize("index", INDICES)
def test_02_every_wp8_record(
    result: Phase1Result, fx02: dict[str, Any], inputs: FixtureInputs, index: int
) -> None:
    expected = fx02["months"][index]
    day = d(expected["decision_date"])
    month = month_of(result, day)
    records = {r.security_id: r for r in month.universe.records}
    assert sorted(records) == [item["id"] for item in expected["records"]]
    for item in expected["records"]:
        _check_record(records[item["id"]], item, inputs, day)


# =========================================================================== file 03
def _ranking_ties(
    signals: Mapping[str, Fraction], legs: int | None
) -> list[tuple[str, list[str], Fraction, bool, bool]]:
    """Tie groups of the global order D33 (written from the rule, not read from the code).

    ``legs`` is the leg size of an available rebalance; ``None`` (unavailable: no legs exist) gives
    no boundary flags, as the fixture does.
    """
    ranked = sorted(signals.items(), key=lambda kv: (-kv[1], kv[0]))
    count = len(ranked)
    groups: list[tuple[str, list[str], Fraction, bool, bool]] = []
    start = 0
    while start < count:
        stop = start
        while stop + 1 < count and ranked[stop + 1][1] == ranked[start][1]:
            stop += 1
        if stop > start:
            first, last = start + 1, stop + 1
            groups.append(
                (
                    f"{first}..{last}",
                    [name for name, _ in ranked[start : stop + 1]],
                    ranked[start][1],
                    legs is not None and first <= legs < last,
                    legs is not None and first <= count - legs < last,
                )
            )
        start = stop + 1
    return groups


def _check_weights(node: Mapping[str, Any], rebalance: RebalanceOutcome) -> None:
    for key, weights in (
        ("economic_factor_spread", rebalance.economic),
        ("funded_research_portfolio", rebalance.funded),
    ):
        assert weights is not None
        block = node[key]
        check_number(block["winner_weight"], weights.winner_weight)
        check_number(block["loser_weight"], weights.loser_weight)
        check_number(block["gross_exposure"], weights.gross_exposure)
        net = sum(weights.weights.values(), Fraction(0))
        check_number(block["net_exposure"], net)
        assert sum(abs(w) for w in weights.weights.values()) == weights.gross_exposure


@pytest.mark.parametrize("index", INDICES)
def test_03_momentum_signals_ranks_legs_weights(
    result: Phase1Result, fx03: dict[str, Any], index: int
) -> None:
    expected = fx03["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    formation = momentum_formation(month)
    rebalance = formation.rebalance
    assert expected["eligible_count"] == formation.eligible_count == rebalance.eligible_count
    assert expected["leg_size_floor_0_2_N"] == rebalance.leg_size
    assert rebalance.status.value == expected["rebalance"]["status"]
    assert [x.value for x in rebalance.details] == expected["rebalance"]["details"]
    assert (None if rebalance.reason_code is None else rebalance.reason_code.value) == expected[
        "rebalance"
    ]["reason_code"]
    eligible = {s.security_id: s for s in formation.signals if s.eligible}
    assert sorted(item["id"] for item in expected["signals"]) == sorted(eligible)
    positions = {r.id: r for r in rebalance.ranking}
    for item in expected["signals"]:
        result_item: SignalResult[Fraction] = eligible[item["id"]]
        assert result_item.signal == frac(item["signal"])
        check_number(item["signal"], result_item.signal)
        # the TR identity: product form equals TR_(t-2)/TR_(t-13) - 1 exactly (exact path, D53)
        assert result_item.identity_ratio == result_item.signal
        if item.get("tr_identity_endpoint_ratio") is not None:
            assert frac(item["tr_identity_endpoint_ratio"]) == result_item.identity_ratio
        if rebalance.available:
            ranked = positions[item["id"]]
            assert (ranked.position, ranked.leg.value) == (item["pos"], item["leg"])
            assert ranked.signal == result_item.signal
        else:
            assert item["pos"] is None
            assert item["leg"] is None
    if rebalance.available:
        assert [r.id for r in rebalance.ranking] == [item["id"] for item in expected["signals"]]
    else:
        assert rebalance.ranking == ()
        assert rebalance.winners is None
        assert rebalance.losers is None
    # exclusions: no signal, the earliest missing month-end gives the reason (P6, D31)
    excluded = {s.security_id: s for s in formation.signal_exclusions}
    assert sorted(excluded) == sorted(item["id"] for item in expected["excluded"])
    for item in expected["excluded"]:
        res = excluded[item["id"]]
        assert res.signal is None
        assert res.window_returns is None
        assert res.reason is not None
        assert res.reason.value == item["reason_code"]
        assert res.detail is not None
        assert res.detail.value == item["detail"]
        assert [
            {
                "month": month_label(e.month),
                "session": month_end_session(e.month).isoformat(),
                "reason_code": e.reason.value,
            }
            for e in res.missing_month_ends
        ] == [
            {"month": e["month"], "session": e["session"], "reason_code": e["reason_code"]}
            for e in item["missing_month_ends"]
        ]
        assert [month_label(m) for m in res.invalid_return_months] == item["invalid_return_months"]
        assert res.valid_return_count == item["valid_return_count"]
    # ties: exactly equal signals ordered by id (D33), also published for an unavailable month
    tie_signals = {name: s.signal for name, s in eligible.items() if s.signal is not None}
    k = rebalance.leg_size
    assert _ranking_ties(tie_signals, k if rebalance.available else None) == [
        (
            g["positions"],
            g["ids"],
            frac(g["signal"]),
            g["straddles_winner_boundary"],
            g["straddles_loser_boundary"],
        )
        for g in expected["tie_groups"]
    ]
    assert [r.id for r in rank_signals(tie_signals, 0)] == [
        name for name, _ in sorted(tie_signals.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    if rebalance.available:
        assert list(rebalance.winners or ()) == expected["winners"]
        assert list(rebalance.losers or ()) == expected["losers"]
        assert len(rebalance.ranking) - 2 * k == expected["middle_count"]
        _check_weights(expected["weights"], rebalance)


# =========================================================================== file 04
@pytest.mark.parametrize("index", INDICES)
def test_04_lowvol_variance_ranks_legs_weights(
    result: Phase1Result, fx04: dict[str, Any], params: Phase1Parameters, index: int
) -> None:
    expected = fx04["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    formation = lowvol_formation(month)
    rebalance = formation.rebalance
    assert expected["max_gap_sessions"] == params.max_gap_sessions == formation.max_gap_sessions
    assert expected["eligible_count"] == formation.eligible_count
    assert expected["leg_size_floor_0_2_N"] == rebalance.leg_size
    assert rebalance.status.value == expected["rebalance"]["status"]
    assert [x.value for x in rebalance.details] == expected["rebalance"]["details"]
    assert (None if rebalance.reason_code is None else rebalance.reason_code.value) == expected[
        "rebalance"
    ]["reason_code"]
    window = expected["window"]
    results = {r.security_id: r for r in formation.results}
    assert window["return_slots"] == 252
    assert window["closes_required"] == 253
    sample = next(iter(results.values()))
    assert sample.anchor_session.isoformat() == window["anchor_session"]
    assert sample.first_return_session.isoformat() == window["first_return_session"]
    assert sample.formation_session.isoformat() == window["last_return_session"]
    eligible = {name: r for name, r in results.items() if r.eligible}
    assert sorted(item["id"] for item in expected["signals"]) == sorted(eligible)
    positions = {r.id: r for r in rebalance.ranking}
    for item in expected["signals"]:
        res: LowVolResult = eligible[item["id"]]
        assert res.variance_sample is not None
        assert res.variance_annualised is not None
        check_number(item["variance_sample"], res.variance_sample)
        check_number(item["annualised_variance"], res.variance_annualised)
        assert res.variance_annualised == 252 * res.variance_sample
        check_sqrt(item["vol"], res.variance_annualised, negative=False)
        check_sqrt(item["signal_negative_vol"], res.variance_annualised, negative=True)
        assert (item["n_valid"], item["n_invalid"], item["longest_gap"]) == (
            res.valid_observation_count,
            res.invalid_return_count,
            res.longest_gap_sessions,
        )
        if rebalance.available:
            ranked = positions[item["id"]]
            assert (ranked.position, ranked.leg.value) == (item["pos"], item["leg"])
            assert ranked.signal == -res.variance_sample  # the exact ranking key (D53, D61)
        else:
            assert item["pos"] is None
            assert item["leg"] is None
    if rebalance.available:
        assert [r.id for r in rebalance.ranking] == [item["id"] for item in expected["signals"]]
    else:
        assert rebalance.ranking == ()
    excluded = {name: r for name, r in results.items() if not r.eligible}
    assert sorted(excluded) == sorted(item["id"] for item in expected["excluded"])
    for item in expected["excluded"]:
        res = excluded[item["id"]]
        assert res.variance_sample is None
        assert res.signal is None
        assert res.reason_code is not None
        assert res.reason_code.value == item["reason_code"]
        assert [x.value for x in res.details] == item["details"]
        assert (item["n_valid"], item["n_invalid"], item["longest_gap"]) == (
            res.valid_observation_count,
            res.invalid_return_count,
            res.longest_gap_sessions,
        )
        assert [
            {
                "first_session": g.first_session.isoformat(),
                "last_session": g.last_session.isoformat(),
                "length": g.length,
            }
            for g in res.gap_runs
        ] == item["gap_runs"]
    # ties on the exact variance, ordered by id (D33, D61 P-L11)
    variances = {name: -(r.variance_sample or Fraction(0)) for name, r in eligible.items()}
    k = rebalance.leg_size
    assert [
        (positions_text, ids, -signal * 252, long_flag, short_flag)
        for positions_text, ids, signal, long_flag, short_flag in _ranking_ties(
            variances, k if rebalance.available else None
        )
    ] == [
        (
            g["positions"],
            g["ids"],
            frac(g["annualised_variance"]),
            g["straddles_long_boundary"],
            g["straddles_short_boundary"],
        )
        for g in expected["tie_groups"]
    ]
    if rebalance.available:
        assert list(rebalance.winners or ()) == expected["winners_long_low_vol"]
        assert list(rebalance.losers or ()) == expected["losers_short_high_vol"]
        assert len(rebalance.ranking) - 2 * k == expected["middle_count"]
        _check_weights(expected["weights"], rebalance)
    else:
        assert rebalance.winners is None
        assert rebalance.losers is None


# =========================================================================== file 06
def _view(result: Phase1Result, day: date) -> dict[str, Any]:
    """Everything a decision at ``day`` publishes except what reads after it (holding month)."""
    month = month_of(result, day)
    report = month_json(month, export_first_date=result.export_first_date)
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        report[factor].pop("holding_month_events")
        report[factor]["open_cases"].pop("flat_month_precounts")
    detail = [
        {k: v for k, v in row.items() if not k.endswith("holding_event")}
        for row in detail_rows(result)
        if row["decision_date"] == day
    ]
    gate = month.gate
    ranking = {
        factor: (
            [
                (r.id, r.signal, r.position, r.leg.value)
                for r in month.factor_month(factor).formation.rebalance.ranking
            ],
            month.factor_month(factor).formation.rebalance.winners,
            month.factor_month(factor).formation.rebalance.losers,
        )
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL)
    }
    return {
        "gate": (
            gate.decision_date,
            gate.universe_ids,
            {k: (r.reason, r.failing_reasons) for k, r in gate.pre_exclusions.items()},
            gate.calibration_spec_sha256,
        ),
        "records": [dataclasses.asdict(r) for r in month.universe.records],
        "report": report,
        "detail": detail,
        "ranking": ranking,
        "no_valid_formation_close": {
            f: month.factor_month(f).no_valid_formation_close
            for f in (FACTOR_MOMENTUM, FACTOR_LOWVOL)
        },
    }


def _run(
    inputs: FixtureInputs,
    params: Phase1Parameters,
    bars: Sequence[BarRecord],
    dates: Sequence[date],
) -> Phase1Result:
    return run_phase1(synthetic_world(inputs, bars), dates, params)


@pytest.mark.parametrize("index", INDICES)
def test_06_prefix_equals_full_variant_a(
    result: Phase1Result, inputs: FixtureInputs, params: Phase1Parameters, index: int
) -> None:
    """The prefix run gets the SAME dated split table (D78 U-R1): everything identical."""
    day = inputs.decision_dates[index]
    prefix = [b for b in inputs.bars if b.session <= day]
    assert len(prefix) < len(inputs.bars)
    short = _run(inputs, params, prefix, [day])
    assert _view(short, day) == _view(result, day)
    # the holding month is beyond the truncated data: no count, never 0 (design R-2)
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = short.months[0].factor_month(factor)
        if fm.rebalance_available:
            assert fm.holding.status == STATUS_BEYOND_DATA
            assert fm.holding.stale_mark_count is None
            assert fm.holding.terminal_event_count is None


@pytest.mark.parametrize("index", INDICES)
def test_06_extreme_values_after_the_decision_change_nothing(
    result: Phase1Result, inputs: FixtureInputs, params: Phase1Parameters, index: int
) -> None:
    day = inputs.decision_dates[index]
    extreme = [
        b
        if b.session <= day
        else BarRecord(b.security_id, b.session, "1000000.00", 10**9, "1000.00")
        for b in inputs.bars
    ]
    perturbed = _run(inputs, params, extreme, [day])
    assert _view(perturbed, day) == _view(result, day)


def _orders(bars: Sequence[BarRecord]) -> dict[str, list[BarRecord]]:
    shuffled = list(bars)
    random.Random(20240131).shuffle(shuffled)  # noqa: S311  (fixed seed, a test permutation)
    return {"descending": list(reversed(bars)), "shuffled": shuffled}


@pytest.mark.parametrize("order", ["descending", "shuffled"])
def test_06_input_order_permutations(
    result: Phase1Result, inputs: FixtureInputs, params: Phase1Parameters, order: str
) -> None:
    permuted = _run(inputs, params, _orders(inputs.bars)[order], inputs.decision_dates)
    for day in inputs.decision_dates:
        assert _view(permuted, day) == _view(result, day)
    # holding-month counts and the open-case precounts are order independent too
    assert build_report(permuted, {}) == build_report(result, {})


def test_06_without_split_evidence_only_the_two_split_names_differ_at_d1(
    result: Phase1Result, inputs: FixtureInputs, params: Phase1Parameters
) -> None:
    """Sensitivity of the documented exception (variant c): only the split evidence matters."""
    no_splits = dataclasses.replace(inputs, declared_splits=())
    other = run_phase1(synthetic_world(no_splits), inputs.decision_dates, params)
    day1 = inputs.decision_dates[0]
    full1, other1 = _view(result, day1), _view(other, day1)
    assert full1 != other1
    differing = {
        a["security_id"] for a, b in zip(full1["records"], other1["records"], strict=True) if a != b
    }
    assert differing == {"SPL1", "SPL2"}
    for day in inputs.decision_dates[1:]:
        assert _view(other, day) == _view(result, day)


# =========================================================================== file 05 (phase 2)
def _collect_keys(node: Any, out: set[str]) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            out.add(str(key))
            _collect_keys(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_keys(value, out)


def test_05_is_phase_two_phase_one_produces_no_return_output(
    result: Phase1Result, inputs: FixtureInputs
) -> None:
    fx05 = _load("05_academic_returns.yaml")
    keys05: set[str] = set()
    _collect_keys(fx05, keys05)
    return_keys = {"R_high", "R_low", "economic_factor_spread", "funded_research_portfolio"}
    assert return_keys <= keys05  # file 05 does hold the return series (phase 2)
    report = build_report(result, {})
    produced: set[str] = set()
    _collect_keys(report, produced)
    _collect_keys(dict.fromkeys(detail_rows(result)[0]), produced)
    for month in result.months:
        for fm in (month.momentum, month.lowvol):
            produced.update(f.name for f in dataclasses.fields(fm))
        produced.update(f.name for f in dataclasses.fields(month))
    produced.update(f.name for f in dataclasses.fields(result))
    assert produced.isdisjoint(return_keys)
    assert no_performance_keys(report) == []
    assert no_performance_keys(dict.fromkeys(detail_rows(result)[0])) == []
    # counts and distributions are the only stages, in this order
    assert result.stages == PHASE1_STAGES
    assert not any("return" in stage or "perform" in stage for stage in result.stages)


_FORBIDDEN_NAMES = frozenset(
    {
        "holding_period_returns",
        "academic_holding_result",
        "StaleMark",
        "TerminalEvent",
        "TerminalScenario",
        "LegReturns",
        "HoldingPeriodReturns",
        "total_return",
        "daily_total_return",
        "monthly_returns",
        "one_period_total_return",
        "freeze_targets",
        "run_vector",
        "simulate",
    }
)


#: The ONE phase-2 module of ``aiquant.runs``: the equity ACCOUNT path through the WP3 segmented
#: engine (runner phase 2b, ``specs/runner_phase2b_design.md``; D69, conventions C24-C28). It is the
#: phase-2 return path BY DESIGN and it imports ``aiquant.engine``. The phase-1 structural guarantee
#: of ``specs/runner_design.md`` section 1 is about "the phase-1 entry point
#: (``runs.phase1.run_phase1``) and every module it imports", so the engine ban below is enforced on
#: every OTHER module of the package, which is exactly the phase-1 set. The exemption is pinned in
#: both directions: the listed module MUST import the engine and no other module MAY, so the set
#: cannot grow by accident and a phase-1 module can never join it. Widening it is a phase-2 decision
#: recorded with the work package that needs it.
PHASE2_ENGINE_MODULES: frozenset[str] = frozenset({"phase2b.py"})
#: The return-path names that module drives (the engine's own types and entry point, plus
#: its own monthly panel). A new one appearing there is a phase-2 decision, not an accident.
_PHASE2_ALLOWED_NAMES: frozenset[str] = frozenset(
    {"TerminalEvent", "TerminalScenario", "simulate", "monthly_returns"}
)


def test_05_the_runner_package_has_no_return_code_path() -> None:
    package_dir = Path(runs_package.__file__).parent
    imported: set[str] = set()
    phase1_names: set[str] = set()
    engine_users: set[str] = set()
    for path in sorted(package_dir.glob("*.py")):
        exempt = path.name in PHASE2_ENGINE_MODULES
        names = imported if exempt else phase1_names
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names.update(alias.name for alias in node.names)
                if (node.module or "").startswith("aiquant.engine"):
                    engine_users.add(path.name)
                    assert exempt, path.name
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
                if any(a.name.startswith("aiquant.engine") for a in node.names):
                    engine_users.add(path.name)
                    assert exempt, path.name
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
    # the phase-1 modules never touch the engine nor a return-path name; the exemption is exact
    assert engine_users == set(PHASE2_ENGINE_MODULES), sorted(engine_users)
    assert phase1_names.isdisjoint(_FORBIDDEN_NAMES), sorted(phase1_names & _FORBIDDEN_NAMES)
    # the phase-2 module may use the engine's return-path names, and ONLY these
    allowed = imported & _FORBIDDEN_NAMES
    assert allowed <= _PHASE2_ALLOWED_NAMES, sorted(allowed - _PHASE2_ALLOWED_NAMES)


def test_universe_records_are_exactly_the_fixture_securities(
    result: Phase1Result, inputs: FixtureInputs
) -> None:
    """All 123 fixture securities are in every month's records (inside or outside U)."""
    ids = sorted(s.security_id for s in inputs.securities)
    assert len(ids) == 123
    for month in result.months:
        universe: MonthUniverse = month.universe
        assert [r.security_id for r in universe.records] == ids
