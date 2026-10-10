"""Runner phase 1 against the D79 price-discontinuity hand fixture (``tests/fixtures/hand/d79``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. File 01 (pair evaluations): the exact ratio test on every declared level shift, the two float64
   traps, the split explanation (deviation, band, date) and the whole-series flagged counts under
   the consecutive-usable (U) and adjacent-only (Ad) readings.
3. File 02 (formation outcomes): U, the WP8 pre-exclusions, the counts of all four reading
   combinations, the per-name states and the headline windows, in-window pairs and failed tests.
4. File 03 (rankings and legs): the full headline ranking with exact signals / exact annualised
   variances, legs and weights, and N / k / legs for the other three reading combinations.
5. File 04 (holding months): the D79 (b) month flag, the flagged leg names and the non-leg
   listings of every reading; the return values of that file are phase 2 and are asserted only as
   "not produced".
6. File 05 (attribution): the WP8 reasons, the discontinuity per momentum window, the failed-test
   sets, the history data-level reasons and the D81 primary code.
7. File 06 (prefix versus full): truncation at ``d``, extreme values after ``d``, input orders.
8. File 07 (probes): the explanation matrix, daily versus month-end levels, the window edge.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction`` and exact squares); nothing is loosened. The three reading combinations other than
the headline are asserted where the fixtures give them (``MW`` in A/B, ``GP`` in U/Ad); the probe
axes (EDGE, EXD, BAND) are asserted on the probe world of file 07.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import random
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.factors.discontinuity import (
    EXCLUSION_CODE,
    EXCLUSION_DETAIL,
    EXCLUSION_REASON_CODE,
    AcceptedSplit,
    DiscontinuityReadings,
    FlaggedSeries,
    MomentumWindow,
    PairConvention,
    SplitBand,
    SplitDateRule,
    UsableClose,
    WindowEdge,
    evaluate_window,
    flagged_series,
    is_flagged_pair,
    lowvol_window_sessions,
    momentum_window,
    pair_record,
)
from aiquant.factors.lowvol import LowVolFormation
from aiquant.factors.momentum import MomentumFormation
from aiquant.factors.months import month_ordinal
from aiquant.runs.holding import HoldingFlagRecord
from aiquant.runs.numbers import decimal_text, sqrt_json
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.report import build_report, detail_rows, month_json, no_performance_keys
from aiquant.runs.results import (
    FACTOR_LOWVOL,
    FACTOR_MOMENTUM,
    DiscontinuityNameRecord,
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
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "d79"
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
EXPECTED_FILES = (
    "00_inputs.yaml",
    "01_pair_evaluations.yaml",
    "02_formation_outcomes.yaml",
    "03_rankings_and_legs.yaml",
    "04_holding_months.yaml",
    "05_attribution.yaml",
    "06_prefix_vs_full.yaml",
    "07_probes.yaml",
    "SCHEMA.md",
    "bars.csv",
    "build_fixture.py",
    "probes_bars.csv",
    "verify_oracle.py",
)
INDICES = range(4)
COMBOS = ("B_U", "A_U", "B_Ad", "A_Ad")
READINGS = {
    "B_U": DiscontinuityReadings(),
    "A_U": DiscontinuityReadings(momentum_window=MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2),
    "B_Ad": DiscontinuityReadings(pairs=PairConvention.ADJACENT_SESSIONS_ONLY),
    "A_Ad": DiscontinuityReadings(
        momentum_window=MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2,
        pairs=PairConvention.ADJACENT_SESSIONS_ONLY,
    ),
}
#: The low-volatility fixture labels its legs long/short; the production ranking uses the WP10
#: LegName winner/middle/loser for both factors (P-L10). The mapping goes from the fixture
#: label to the production leg value.
FIXTURE_LEG = {
    FACTOR_MOMENTUM: {"winner": "winner", "middle": "middle", "loser": "loser"},
    FACTOR_LOWVOL: {"long": "winner", "middle": "middle", "short": "loser"},
}
#: The reverse mapping: the production leg value of a low-volatility name as the fixture labels it.
FIXTURE_LEG_LABEL = {value: label for label, value in FIXTURE_LEG[FACTOR_LOWVOL].items()}
PROBE_DATES = {
    "D1": "2024-01-31",
    "D2": "2024-02-29",
    "D3": "2024-03-28",
    "D4": "2024-04-30",
}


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
def inputs00() -> dict[str, Any]:
    return _load("00_inputs.yaml")


@pytest.fixture(scope="module")
def results(inputs: FixtureInputs, params: Phase1Parameters) -> dict[str, Phase1Result]:
    world = synthetic_world(inputs)
    return {
        combo: run_phase1(world, inputs.decision_dates, replace(params, discontinuity=readings))
        for combo, readings in READINGS.items()
    }


@pytest.fixture(scope="module")
def result(results: dict[str, Phase1Result]) -> Phase1Result:
    return results["B_U"]


@pytest.fixture(scope="module")
def closes_by_id(inputs: FixtureInputs) -> dict[str, tuple[UsableClose, ...]]:
    """Every usable close (``Close > 0``) of every security of the main world, ascending."""
    rows: dict[str, list[UsableClose]] = {}
    for bar in inputs.bars:
        value = Decimal(bar.close)
        if value > 0:
            rows.setdefault(bar.security_id, []).append(UsableClose(bar.session, Fraction(value)))
    return {name: tuple(sorted(series, key=lambda c: c.session)) for name, series in rows.items()}


@pytest.fixture(scope="module")
def series(closes_by_id: dict[str, tuple[UsableClose, ...]]) -> dict[str, FlaggedSeries]:
    return {name: flagged_series(rows) for name, rows in closes_by_id.items()}


@pytest.fixture(scope="module")
def probe_closes() -> dict[str, tuple[UsableClose, ...]]:
    rows: dict[str, list[UsableClose]] = {}
    with (FIXTURE_DIR / "probes_bars.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            value = Decimal(row["close"])
            if value > 0:
                rows.setdefault(row["id"], []).append(
                    UsableClose(d(row["session"]), Fraction(value))
                )
    return {name: tuple(sorted(series, key=lambda c: c.session)) for name, series in rows.items()}


@pytest.fixture(scope="module")
def probe_series(
    probe_closes: dict[str, tuple[UsableClose, ...]],
) -> dict[str, FlaggedSeries]:
    return {name: flagged_series(rows) for name, rows in probe_closes.items()}


@pytest.fixture(scope="module")
def fx01() -> dict[str, Any]:
    return _load("01_pair_evaluations.yaml")


@pytest.fixture(scope="module")
def fx02() -> dict[str, Any]:
    return _load("02_formation_outcomes.yaml")


@pytest.fixture(scope="module")
def fx03() -> dict[str, Any]:
    return _load("03_rankings_and_legs.yaml")


@pytest.fixture(scope="module")
def fx04() -> dict[str, Any]:
    return _load("04_holding_months.yaml")


@pytest.fixture(scope="module")
def fx05() -> dict[str, Any]:
    return _load("05_attribution.yaml")


@pytest.fixture(scope="module")
def fx07() -> dict[str, Any]:
    return _load("07_probes.yaml")


def _splits(inputs00: dict[str, Any], key: str) -> dict[str, tuple[AcceptedSplit, ...]]:
    events: dict[str, list[AcceptedSplit]] = {}
    for event in inputs00[key]:
        events.setdefault(event["id"], []).append(
            AcceptedSplit(
                effective_date=d(event["effective_date"]),
                factor=int(event["factor"]),
                uncertain_from_date=d(event["uncertain_from_date"]),
                kind=str(event["kind"]),
            )
        )
    return {name: tuple(rows) for name, rows in events.items()}


@pytest.fixture(scope="module")
def splits(inputs00: dict[str, Any]) -> dict[str, tuple[AcceptedSplit, ...]]:
    return _splits(inputs00, "split_events_accepted")


@pytest.fixture(scope="module")
def probe_splits(inputs00: dict[str, Any]) -> dict[str, tuple[AcceptedSplit, ...]]:
    return _splits(inputs00, "probe_split_events_accepted")


def test_the_run_covers_the_four_decision_dates(
    result: Phase1Result, inputs: FixtureInputs, inputs00: dict[str, Any]
) -> None:
    assert [m.decision_date for m in result.months] == list(inputs.decision_dates)
    assert [m.decision_date.isoformat() for m in result.months] == [
        "2024-01-31",
        "2024-02-29",
        "2024-03-28",
        "2024-04-30",
    ]
    assert result.readings == DiscontinuityReadings()
    assert len(inputs.securities) == 131
    assert len(inputs.bars) == inputs00["bars_files"]["main"]["rows"] == 44061
    assert len(_load("00_inputs.yaml")["decision_dates"]) == 4


# =========================================================================== file 01
def test_01_every_declared_jump_pair(
    fx01: dict[str, Any],
    closes_by_id: dict[str, tuple[UsableClose, ...]],
    splits: dict[str, tuple[AcceptedSplit, ...]],
) -> None:
    """The exact ratio, the flags, the adjacency and the split explanation of every shift."""
    for case in fx01["cases"]:
        name = case["id"]
        rows = {close.session: close for close in closes_by_id[name]}
        for jump in case["jump_pairs"]:
            previous = rows[d(jump["prev_session"])]
            current = rows[d(jump["session"])]
            assert previous.close_usd == Fraction(jump["prev_close"]), (name, jump["session"])
            assert current.close_usd == Fraction(jump["close"]), (name, jump["session"])
            assert current.close_usd / previous.close_usd == frac(jump["ratio"]), name
            exact = is_flagged_pair(current.close_usd, previous.close_usd)
            assert exact is jump["flagged_raw"], (name, jump["session"])
            if not exact:
                assert jump["explained_by_accepted_split"] is False
                assert jump.get("split_explanation") is None
                continue
            pair = pair_record(
                previous, current, readings=READINGS["B_U"], splits=splits.get(name, ())
            )
            assert pair.adjacent_sessions is jump["adjacent_sessions"], name
            assert pair.explained is jump["explained_by_accepted_split"], name
            expected_explanations = jump.get("split_explanation", [])
            assert len(pair.explanations) == len(expected_explanations), name
            for record, expected in zip(pair.explanations, expected_explanations, strict=True):
                assert record.factor == expected["split"]["factor"]
                assert record.effective_date.isoformat() == expected["split"]["effective_date"]
                assert record.deviation_usd * 100 == frac(expected["deviation_cents"])
                assert record.band_usd * 100 == frac(expected["tolerance_cents_d1"])
                assert (
                    record.step_session_equals_effective_date
                    is expected["step_session_equals_effective_date"]
                )
                assert record.explained is expected["explained_exd_X_band_d1"]


def test_01_the_two_float_traps(fx01: dict[str, Any]) -> None:
    """BND_FT10 / BND_FTM10: the exact test flags both, the float64 quotient misses them."""
    cases = {case["id"]: case for case in fx01["cases"]}
    for name in ("BND_FT10", "BND_FTM10"):
        jump = cases[name]["jump_pairs"][0]
        assert jump["float64_agrees_with_exact"] is False
        previous = Fraction(jump["prev_close"])
        current = Fraction(jump["close"])
        assert is_flagged_pair(current, previous) is True
        float_ratio = float(current) / float(previous)
        assert repr(float_ratio) == jump["float64_ratio"]
        assert (float_ratio >= 10.0) is jump["float64_ge_10"]
        assert (float_ratio <= 0.1) is jump["float64_le_0_1"]
        assert jump["float64_ge_10"] is False
        assert jump["float64_le_0_1"] is False


def test_01_whole_series_counts_under_u_and_ad(
    fx01: dict[str, Any],
    series: dict[str, FlaggedSeries],
    splits: dict[str, tuple[AcceptedSplit, ...]],
) -> None:
    for case in fx01["cases"]:
        name = case["id"]
        for key, reading in (
            ("usable_consecutive", READINGS["B_U"]),
            ("adjacent_only", READINGS["B_Ad"]),
        ):
            block = case[f"flagged_pairs_full_series_{key}"]
            pairs = [
                pair
                for pair in series[name].pairs
                if reading.pairs is PairConvention.CONSECUTIVE_USABLE_CLOSES
                or pair.adjacent_sessions
            ]
            assert len(pairs) == block["raw_count"], (name, key)
            unexplained = [
                pair
                for pair in pairs
                if not pair_record(
                    pair.prev_close,
                    pair.close,
                    readings=reading,
                    splits=splits.get(name, ()),
                ).explained
            ]
            assert [
                (pair.prev_session.isoformat(), pair.session.isoformat(), pair.ratio)
                for pair in unexplained
            ] == [
                (item["prev_session"], item["session"], frac(item["ratio"]))
                for item in block["unexplained"]
            ], (name, key)


def test_01_the_core_names_have_no_flagged_pair(
    fx01: dict[str, Any],
    series: dict[str, FlaggedSeries],
    closes_by_id: dict[str, tuple[UsableClose, ...]],
) -> None:
    expected = fx01["core_names"]
    names = sorted(name for name in series if name.startswith("C"))
    assert len(names) == expected["count"] == 109
    assert all(series[name].pairs == () for name in names)
    ratios = [
        (rows[index].close_usd / rows[index - 1].close_usd, name)
        for name in names
        for rows in (closes_by_id[name],)
        for index in range(1, len(rows))
    ]
    smallest = min(ratios)
    largest = max(ratios)
    assert smallest[0] == frac(expected["smallest_pair_ratio"]["ratio"])
    assert smallest[1] == expected["smallest_pair_ratio"]["id"]
    assert largest[0] == frac(expected["largest_pair_ratio"]["ratio"])
    assert largest[1] == expected["largest_pair_ratio"]["id"]


# =========================================================================== file 02
@pytest.mark.parametrize("combo", COMBOS)
@pytest.mark.parametrize("index", INDICES)
def test_02_wp8_and_counts_by_reading(
    results: dict[str, Phase1Result], fx02: dict[str, Any], index: int, combo: str
) -> None:
    expected = fx02["months"][index]
    month = month_of(results[combo], d(expected["decision_date"]))
    wp8 = expected["wp8"]
    assert month.universe.universe_count == wp8["universe_size_U"]
    assert list(month.gate.universe_ids) == wp8["universe_ids"]
    assert month.universe.eligible_count == wp8["post_screen_N"]
    check_number(wp8["fraction_excluded_post_screen"], month.universe.fraction_excluded)
    assert {
        name: (record.reason.value, [r.value for r in record.failing_reasons])
        for name, record in month.gate.pre_exclusions.items()
    } == {
        name: (item["primary_reason"], item["failing_reasons"])
        for name, item in wp8["pre_exclusions"].items()
    }
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = month.factor_month(factor)
        node = expected["counts_by_reading"][combo][factor]
        assert fm.eligible_count == node["eligible_N"]
        assert fm.leg_size == node["k"]
        assert fm.rebalance_available is node["available"]
        check_number(node["fraction_excluded"], fm.fraction_excluded)
        # I1: U - N = WP8 pre-exclusions + signal exclusions
        assert month.universe.universe_count - fm.eligible_count == (
            len(month.gate.pre_exclusions) + fm.signal_exclusions.count
        )
        # every post-screen name has a D79 (a) record of that factor
        assert sorted(fm.discontinuity.by_id()) == sorted(
            name for name in month.gate.universe_ids if name not in month.gate.pre_exclusions
        )


def _state(factor: str, fm: FactorMonth, name: str) -> tuple[str, DiscontinuityNameRecord, bool]:
    """The fixture's state letter of one name, derived from the production result."""
    record = fm.discontinuity.by_id()[name]
    if factor == FACTOR_MOMENTUM:
        assert isinstance(fm.formation, MomentumFormation)
        result = {r.security_id: r for r in fm.formation.signals}[name]
        eligible = result.eligible
        history_failed = bool(result.missing_month_ends)
    else:
        assert isinstance(fm.formation, LowVolFormation)
        result = {r.security_id: r for r in fm.formation.results}[name]
        eligible = result.eligible
        history_failed = record.history_reason_code is not None
    if eligible:
        return ".", record, history_failed
    if record.flagged:
        return ("hx" if history_failed else "x"), record, history_failed
    return "h", record, history_failed


@pytest.mark.parametrize("combo", COMBOS)
@pytest.mark.parametrize("index", INDICES)
def test_02_states_and_failed_tests_by_reading(
    results: dict[str, Phase1Result], fx02: dict[str, Any], index: int, combo: str
) -> None:
    expected = fx02["months"][index]
    month = month_of(results[combo], d(expected["decision_date"]))
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = month.factor_month(factor)
        for entry in expected["non_core_names"]:
            state_letter = entry["states_by_reading"][combo].split("/")[
                0 if factor == FACTOR_MOMENTUM else 1
            ]
            if state_letter == "W":
                assert entry["id"] in month.gate.pre_exclusions
                continue
            state, record, _history = _state(factor, fm, entry["id"])
            assert state == state_letter, (entry["id"], factor, combo, expected["id"])
            # the failed-test SET is reading-independent; whether the discontinuity test is
            # among the failures follows the state of THIS reading
            expected_tests = entry[factor]["tests_failed"]
            if state in ("x", "hx"):
                assert list(record.failed_tests) == expected_tests, (entry["id"], factor, combo)
            else:
                assert list(record.failed_tests) == [
                    test for test in expected_tests if test != EXCLUSION_CODE
                ], (entry["id"], factor, combo)


@pytest.mark.parametrize("index", INDICES)
def test_02_headline_windows_pairs_and_tests(
    result: Phase1Result, fx02: dict[str, Any], index: int
) -> None:
    expected = fx02["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = month.factor_month(factor)
        block = fm.discontinuity
        for entry in expected["non_core_names"]:
            if (
                entry["states_by_reading"]["B_U"].split("/")[0 if factor == FACTOR_MOMENTUM else 1]
                == "W"
            ):
                continue
            record = block.by_id()[entry["id"]]
            node = entry[factor]
            assert block.window_first_session.isoformat() == node["window"]["first"]
            assert block.window_last_session.isoformat() == node["window"]["last"]
            expected_pairs = [item for item in node["raw_flagged_pairs"] if item["in_window"]]
            assert [
                (
                    pair.prev_session.isoformat(),
                    pair.session.isoformat(),
                    pair.ratio,
                    pair.adjacent_sessions,
                    pair.explained,
                    pair.decisive,
                )
                for pair in record.pairs
            ] == [
                (
                    item["prev_session"],
                    item["session"],
                    frac(item["ratio"]),
                    item["adjacent_sessions"],
                    item["explained"],
                    item["decisive"],
                )
                for item in expected_pairs
            ], (entry["id"], factor)
        # no pair after the decision session is ever published (only data up to d are read)
        for record in block.names:
            assert all(pair.session <= month.decision_date for pair in record.pairs)
            assert all(pair.session <= month.decision_date for pair in record.unexplained_pairs)
    # the signal-stage tally of the headline reading (SCHEMA section 2.4)
    for factor, key in ((FACTOR_MOMENTUM, "momentum"), (FACTOR_LOWVOL, "lowvol")):
        fm = month.factor_month(factor)
        states = [_state(factor, fm, record.security_id)[0] for record in fm.discontinuity.names]
        tally = expected["signal_stage_tally_headline"][key]
        assert (
            states.count("."),
            states.count("x"),
            states.count("h"),
            states.count("hx"),
        ) == (
            tally["eligible"],
            tally["discontinuity_only"],
            tally["history_only"],
            tally["history_and_discontinuity"],
        )


# =========================================================================== file 03
def _check_weights(node: Mapping[str, Any], rebalance: Any) -> None:
    for key, weights in (
        ("economic_factor_spread", rebalance.economic),
        ("funded_research_portfolio", rebalance.funded),
    ):
        assert weights is not None
        block = node[key]
        check_number(block["per_positive_name"], weights.winner_weight)
        check_number(block["per_negative_name"], weights.loser_weight)
        assert block["gross"] == weights.gross_exposure
        assert sum(weights.weights.values(), Fraction(0)) == 0


@pytest.mark.parametrize("factor", [FACTOR_MOMENTUM, FACTOR_LOWVOL])
@pytest.mark.parametrize("index", INDICES)
def test_03_headline_ranking_legs_and_weights(
    result: Phase1Result, fx03: dict[str, Any], index: int, factor: str
) -> None:
    expected = fx03["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    fm = month.factor_month(factor)
    node = expected[factor]
    assert node["eligible_N"] == fm.eligible_count
    assert node["leg_size_floor_0_2_N"] == fm.leg_size
    rebalance = fm.formation.rebalance
    assert rebalance.status.value == node["rebalance"]["status"]
    assert [x.value for x in rebalance.details] == node["rebalance"]["details"]
    positions = {ranked.id: ranked for ranked in rebalance.ranking}
    assert len(positions) == len(node["ranking"])
    if factor == FACTOR_MOMENTUM:
        assert isinstance(fm.formation, MomentumFormation)
        by_id: Mapping[str, Any] = {r.security_id: r for r in fm.formation.signals}
    else:
        assert isinstance(fm.formation, LowVolFormation)
        by_id = {r.security_id: r for r in fm.formation.results}
    for item in node["ranking"]:
        ranked = positions[item["id"]]
        assert ranked.position == item["pos"]
        assert ranked.leg.value == FIXTURE_LEG[factor][item["leg"]]
        signal_result = by_id[item["id"]]
        if factor == FACTOR_MOMENTUM:
            assert ranked.signal == frac(item["signal"]) == signal_result.signal
            assert signal_result.identity_ratio == signal_result.signal
            assert item["tr_identity_product_equals_endpoint_ratio"] is True
        else:
            variance = signal_result.variance_annualised
            assert variance is not None
            check_number(item["annualised_variance"], variance)
            check_sqrt(item["vol"], variance, negative=False)
            assert item["signal_is_negative_vol"] is True
            assert (
                item["n_valid"],
                item["n_invalid"],
                item["longest_gap"],
            ) == (
                signal_result.valid_observation_count,
                signal_result.invalid_return_count,
                signal_result.longest_gap_sessions,
            )
            assert ranked.signal == -signal_result.variance_sample
    legs = node["legs"]
    assert list(rebalance.winners or ()) == legs["positive_leg"]
    assert list(rebalance.losers or ()) == legs["negative_leg"]
    _check_weights(node["weights"], rebalance)


@pytest.mark.parametrize("combo", ["A_U", "B_Ad", "A_Ad"])
@pytest.mark.parametrize("factor", [FACTOR_MOMENTUM, FACTOR_LOWVOL])
@pytest.mark.parametrize("index", INDICES)
def test_03_alternate_readings(
    results: dict[str, Phase1Result], fx03: dict[str, Any], index: int, factor: str, combo: str
) -> None:
    """The three other reading combinations: N, k and the full leg lists of the fixture."""
    month_expected = fx03["months"][index]
    expected = month_expected[factor]["alternate_readings"][combo]
    month = month_of(results[combo], d(month_expected["decision_date"]))
    fm = month.factor_month(factor)
    assert fm.eligible_count == expected["eligible_N"]
    assert fm.leg_size == expected["leg_size"]
    assert fm.rebalance_available is expected["available"]
    rebalance = fm.formation.rebalance
    assert list(rebalance.winners or ()) == expected["positive_leg"]
    assert list(rebalance.losers or ()) == expected["negative_leg"]
    # the names entering/leaving the legs are implied by the two lists: compare them too
    baseline = set(month_expected[factor]["legs"]["positive_leg"]) | set(
        month_expected[factor]["legs"]["negative_leg"]
    )
    current = set(expected["positive_leg"]) | set(expected["negative_leg"])
    assert sorted(current - baseline) == sorted(expected["names_entering_legs"])
    assert sorted(baseline - current) == sorted(expected["names_leaving_legs"])


# =========================================================================== file 04
def _flag_records(fm: FactorMonth) -> dict[str, HoldingFlagRecord]:
    flags = fm.holding_discontinuity.flags or ()
    return {record.security_id: record for record in flags}


@pytest.mark.parametrize("index", INDICES)
def test_04_holding_flags(result: Phase1Result, fx04: dict[str, Any], index: int) -> None:
    expected = fx04["months"][index]
    month = month_of(result, d(expected["decision_date"]))
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        leg_map = FIXTURE_LEG[factor]
        fm = month.factor_month(factor)
        node = expected[factor]
        assert node["k"] == fm.leg_size
        holding = fm.holding_discontinuity
        assert holding.status == "counted"
        expected_flag = node["month_flag"]
        assert holding.month_flag == expected_flag
        assert holding.flagged is (expected_flag is not None)
        flags = _flag_records(fm)
        assert [record.security_id for record in holding.flags or ()] == [
            entry["id"] for entry in node["flagged_names"]
        ]
        for entry in node["flagged_names"]:
            record = flags[entry["id"]]
            assert record.leg == leg_map[entry["leg"]]
            assert record.pairs[0].session == d(entry["session"])
            assert record.pairs[0].prev_session == d(entry["prev_session"])
            assert record.pairs[0].ratio == frac(entry["ratio"])
        for side in ("positive_leg", "negative_leg"):
            for entry in node[side]:
                record = flags.get(entry["id"])
                assert (record is not None) is entry["flagged"], entry["id"]
                if record is None:
                    assert entry["flagged_pairs"] == []
                    continue
                assert [
                    (pair.prev_session.isoformat(), pair.session.isoformat(), pair.ratio)
                    for pair in record.pairs
                ] == [
                    (pair["prev_session"], pair["session"], frac(pair["ratio"]))
                    for pair in entry["flagged_pairs"]
                ]
        assert [record.security_id for record in holding.non_leg_flags or ()] == [
            entry["id"] for entry in node["non_leg_names_with_unexplained_holding_pair"]
        ]
        for entry in node["non_leg_names_with_unexplained_holding_pair"]:
            assert entry["flagged"] is False
            assert entry["status"] == "middle"
            assert entry["id"] not in flags


@pytest.mark.parametrize("combo", COMBOS)
@pytest.mark.parametrize("factor", [FACTOR_MOMENTUM, FACTOR_LOWVOL])
@pytest.mark.parametrize("index", INDICES)
def test_04_holding_flags_by_reading(
    results: dict[str, Phase1Result], fx04: dict[str, Any], index: int, factor: str, combo: str
) -> None:
    """The flag follows the legs of its own run: the fixture gives the per-reading name lists."""
    expected = fx04["months"][index][factor]["flagged_by_reading"][combo]
    month = month_of(results[combo], d(fx04["months"][index]["decision_date"]))
    fm = month.factor_month(factor)
    holding = fm.holding_discontinuity
    assert holding.flagged is expected["month_flag"]
    assert sorted(record.security_id for record in holding.flags or ()) == sorted(expected["names"])


def test_04_the_flagged_case_list_is_the_report_block(
    result: Phase1Result, fx04: dict[str, Any]
) -> None:
    """D79 (c), D81: the report's flagged_cases block reproduces the fixture's list and counts."""
    report = build_report(result, {})
    cases = report["flagged_cases"]
    expected = fx04["flagged_case_list"]
    assert (
        cases["counts"]
        == expected["counts"]
        == {
            "holding_flags": 5,
            "formation_exclusions": 103,
        }
    )
    produced_flags = [
        {**case, "leg": FIXTURE_LEG_LABEL[case["leg"]]}
        if case["factor"] == FACTOR_LOWVOL
        else dict(case)
        for case in cases["holding_flags"]
    ]
    assert produced_flags == expected["holding_flags"]
    assert cases["formation_exclusions"] == expected["formation_exclusions"]
    # the D79 (b) holding status of every factor-month is published (never a silent absence)
    assert len(cases["holding_status"]) == 4 * 2
    assert {item["status"] for item in cases["holding_status"]} == {"counted"}


def _collect_keys(node: Any, out: set[str]) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            out.add(str(key))
            _collect_keys(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_keys(value, out)


def test_04_holding_returns_are_phase_two(result: Phase1Result, fx04: dict[str, Any]) -> None:
    """File 04 holds the academic holding returns; phase 1 computes no return (D79 (b): kept)."""
    keys: set[str] = set()
    _collect_keys(fx04, keys)
    return_keys = {
        "holding_return",
        "R_high",
        "R_low",
        "economic_factor_spread",
        "funded_research_portfolio",
    }
    assert return_keys <= keys  # the fixture holds them (phase 2)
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


# =========================================================================== file 05
def _rule_flag(
    factor: str,
    month: MonthResult,
    name: str,
    series: Mapping[str, FlaggedSeries],
    splits: Mapping[str, tuple[AcceptedSplit, ...]],
    readings: DiscontinuityReadings,
) -> bool:
    """The D79 (a) window flag of one name, computed directly (also for pre-excluded names)."""
    if factor == FACTOR_MOMENTUM:
        first, last = momentum_window(month.formation_month, readings.momentum_window)
    else:
        first, last = lowvol_window_sessions(month.decision_date)
    outcome = evaluate_window(
        name,
        series[name],
        window_first_session=first,
        window_last_session=last,
        as_of=month.decision_date,
        readings=readings,
        splits=splits.get(name, ()),
    )
    return outcome.flagged


@pytest.mark.parametrize("index", INDICES)
def test_05_wp8_reasons_and_the_discontinuity_of_every_window(
    result: Phase1Result,
    results: dict[str, Phase1Result],
    fx05: dict[str, Any],
    series: dict[str, FlaggedSeries],
    splits: dict[str, tuple[AcceptedSplit, ...]],
    index: int,
) -> None:
    month = result.months[index]
    records = {r.security_id: r for r in month.universe.records}
    for case in fx05["cases"]:
        per_date = next(
            (item for item in case["per_date"] if item["date"] == month.decision_date.isoformat()),
            None,
        )
        if per_date is None:
            continue
        name = case["id"]
        wp8 = per_date["wp8"]
        record = records[name]
        assert record.eligible is wp8["eligible"]
        assert list(record.failing_reasons) == wp8["failing_reasons"]
        assert record.primary_reason == wp8["primary_reason"]
        price = record.price
        assert price is not None
        check_number(wp8["raw_close"], price.raw_close)
        check_number(wp8["band"], price.band)
        assert price.status == wp8["price_status"]
        volume = record.dollar_volume
        assert volume is not None
        check_number(wp8["dollar_volume_median"], volume.median)
        # the window rule itself (a pre-excluded name is never evaluated by the signal stage)
        assert (
            _rule_flag(FACTOR_MOMENTUM, month, name, series, splits, READINGS["B_U"])
            is per_date["momentum"]["discontinuity_in_window_MW_B"]
        )
        assert (
            _rule_flag(FACTOR_LOWVOL, month, name, series, splits, READINGS["B_U"])
            is per_date["lowvol"]["discontinuity_in_window_MW_B"]
        )
        assert (
            _rule_flag(FACTOR_MOMENTUM, month, name, series, splits, READINGS["A_U"])
            is per_date["momentum"]["discontinuity_in_window_MW_A"]
        )
        a_month = month_of(results["A_U"], month.decision_date)
        assert (
            _rule_flag(FACTOR_LOWVOL, a_month, name, series, splits, READINGS["A_U"])
            is per_date["lowvol"]["discontinuity_in_window_MW_A"]
        )
        for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
            fm = month.factor_month(factor)
            block = per_date[factor]
            if name in month.gate.pre_exclusions:
                assert factor not in block  # WP8 pre-exclusions carry no signal-stage listing
                continue
            record_d = fm.discontinuity.by_id()[name]
            assert sorted(record_d.failed_tests) == sorted(block["tests_failed"])
            assert record_d.flagged is block["discontinuity_in_window_MW_B"]
            if "data_level_reason_of_history_failure" in block:
                assert record_d.history_reason_code is not None
                assert (
                    record_d.history_reason_code.value
                    == block["data_level_reason_of_history_failure"]
                )


def test_05_the_primary_of_a_double_failure_is_the_discontinuity(result: Phase1Result) -> None:
    """ATT_LTD fails the history test and the discontinuity test (D81: the code comes first)."""
    month = month_of(result, d("2024-01-31"))
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = month.factor_month(factor)
        record = fm.discontinuity.by_id()["ATT_LTD"]
        assert record.failed_tests[-1] == EXCLUSION_CODE
        assert record.flagged is True
        assert record.history_reason_code is not None
        assert record.history_reason_code.value == "pre_listing"
    momentum = momentum_formation(month)
    att = next(r for r in momentum.signals if r.security_id == "ATT_LTD")
    assert att.reason is not None
    assert att.reason.value == EXCLUSION_REASON_CODE
    assert att.detail is not None
    assert att.detail.value == EXCLUSION_DETAIL
    assert att.signal is None


def test_05_the_exclusion_vocabulary_is_the_d81_one(result: Phase1Result) -> None:
    month = month_of(result, d("2024-01-31"))
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = month.factor_month(factor)
        excluded = fm.discontinuity.exclusions
        assert excluded
        assert fm.signal_exclusions.by_reason_code.get(EXCLUSION_REASON_CODE, 0) >= len(excluded)
        assert fm.signal_exclusions.by_detail.get(EXCLUSION_DETAIL, 0) >= len(excluded)
        assert all(EXCLUSION_CODE in record.failed_tests for record in excluded)
        # the new test code is not a [G p.7] reason code
        assert EXCLUSION_CODE not in fm.signal_exclusions.by_reason_code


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
            [
                (record.security_id, record.failed_tests, record.pairs, record.flagged)
                for record in month.factor_month(factor).discontinuity.names
            ],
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
    }


def _run(
    inputs: FixtureInputs,
    params: Phase1Parameters,
    bars: Sequence[BarRecord],
    dates: Sequence[date],
) -> Phase1Result:
    return run_phase1(synthetic_world(inputs, bars), dates, params)


@pytest.mark.parametrize("index", INDICES)
def test_06_prefix_equals_full(
    result: Phase1Result, inputs: FixtureInputs, params: Phase1Parameters, index: int
) -> None:
    """The prefix run gets the SAME dated split table (D78 U-R1): everything identical."""
    day = inputs.decision_dates[index]
    prefix = [b for b in inputs.bars if b.session <= day]
    assert len(prefix) < len(inputs.bars)
    short = _run(inputs, params, prefix, [day])
    assert _view(short, day) == _view(result, day)
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        fm = short.months[0].factor_month(factor)
        if fm.rebalance_available:
            assert fm.holding_discontinuity.status == "holding_month_beyond_data"
            assert fm.holding_discontinuity.month_flag is None
            assert fm.holding_discontinuity.flags is None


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
    if index == 0:
        # the extreme close of 2024-02-01 is not read at D1: TIM_AFTER is eligible
        tim_after = perturbed.months[0].momentum.discontinuity.by_id()["TIM_AFTER"]
        assert tim_after.flagged is False
        assert tim_after.pairs == ()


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
    assert build_report(permuted, {}) == build_report(result, {})


def test_06_a_jump_on_the_decision_session_is_read_but_not_after_it(result: Phase1Result) -> None:
    month = month_of(result, d("2024-01-31"))
    d1end = month.momentum.discontinuity.by_id()["TIM_D1END"]
    assert d1end.flagged is True
    assert d1end.first_unexplained is not None
    assert d1end.first_unexplained.session == d("2024-01-31")
    assert d1end.first_unexplained.prev_session == d("2024-01-30")
    after = month.momentum.discontinuity.by_id()["TIM_AFTER"]
    assert after.flagged is False
    assert after.pairs == ()
    assert after.first_unexplained is None


# =========================================================================== file 07
def test_07_the_split_explanation_matrix(
    fx07: dict[str, Any],
    probe_closes: dict[str, tuple[UsableClose, ...]],
    probe_splits: dict[str, tuple[AcceptedSplit, ...]],
) -> None:
    """Every probe reading column of the explanation probes (EXD X/W x BAND d1/d1s/d2)."""
    probes = {probe["id"]: probe for probe in fx07["probes"]}
    for name in ("PRB_SPL_E1", "PRB_SPL_BAND", "PRB_SPL_TOL"):
        probe = probes[name]
        rows = {close.session: close for close in probe_closes[name]}
        previous = rows[d(probe["pair"]["prev_session"])]
        current = rows[d(probe["pair"]["session"])]
        assert is_flagged_pair(current.close_usd, previous.close_usd) is True
        assert (
            pair_record(
                previous,
                current,
                readings=DiscontinuityReadings(
                    split_date=SplitDateRule.EFFECTIVE_DATE, split_band=SplitBand.HALF_WIDTH_F
                ),
                splits=probe_splits.get(name, ()),
            ).explained
            is probe["pair"]["explained_by_accepted_split"]
        )
        for date_rule in (SplitDateRule.EFFECTIVE_DATE, SplitDateRule.UNCERTAINTY_WINDOW):
            for band in (
                SplitBand.HALF_WIDTH_F,
                SplitBand.STRICTLY_LESS_F,
                SplitBand.HALF_WIDTH_F_PLUS_1,
            ):
                record = pair_record(
                    previous,
                    current,
                    readings=DiscontinuityReadings(split_date=date_rule, split_band=band),
                    splits=probe_splits.get(name, ()),
                )
                got = "kept" if record.explained else "excluded"
                key = f"EXD_{date_rule.value}_BAND_{band.value}"
                assert got == probe["outcome_by_reading"][key], (name, key)
                expected_band = (
                    probe["band_d2_cents"]
                    if band is SplitBand.HALF_WIDTH_F_PLUS_1
                    else probe["band_d1_cents"]
                )
                assert record.explanations[0].band_usd * 100 == frac(expected_band)
                assert record.explanations[0].deviation_usd * 100 == frac(probe["deviation_cents"])
    # D81 approves the W / d1 column
    assert probes["PRB_SPL_E1"]["outcome_by_reading"]["EXD_W_BAND_d1"] == "kept"
    assert probes["PRB_SPL_BAND"]["outcome_by_reading"]["EXD_W_BAND_d1"] == "kept"
    assert probes["PRB_SPL_TOL"]["outcome_by_reading"]["EXD_W_BAND_d1"] == "excluded"


def test_07_daily_pairs_not_month_end_levels(
    fx07: dict[str, Any], probe_series: dict[str, FlaggedSeries]
) -> None:
    probe = next(p for p in fx07["probes"] if p["id"] == "PRB_GRAD")
    assert probe["daily_pairs_flagged"] == 0
    assert probe_series["PRB_GRAD"].pairs == ()
    levels = probe["month_end_levels_detail"]["D1"]["month_end_closes"]
    cumulative = Fraction(levels[-1]) / Fraction(levels[0])
    assert cumulative >= 10  # the month-end-level reading would flag; the daily reading does not
    assert probe["month_end_levels_reading_outcome"]["D1"] == "excluded"
    assert probe["daily_reading_outcome"].startswith("kept")


@pytest.mark.parametrize("decision_id", ["D1", "D2", "D3", "D4"])
def test_07_window_edge_with_a_gap(
    fx07: dict[str, Any], probe_series: dict[str, FlaggedSeries], decision_id: str
) -> None:
    """PRB_EDGEGAP: the later close is inside at D2, the earlier close is not (EDGE readings)."""
    probe = next(p for p in fx07["probes"] if p["id"] == "PRB_EDGEGAP")
    expected = probe["by_date"][decision_id]
    day = d(PROBE_DATES[decision_id])
    month = month_ordinal(day.year, day.month)
    windows = {
        FACTOR_MOMENTUM: momentum_window(
            month, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE
        ),
        FACTOR_LOWVOL: lowvol_window_sessions(day),
    }
    for first, last in windows.values():
        for edge in (WindowEdge.BOTH_CLOSES, WindowEdge.LATER_CLOSE):
            outcome = evaluate_window(
                "PRB_EDGEGAP",
                probe_series["PRB_EDGEGAP"],
                window_first_session=first,
                window_last_session=last,
                as_of=day,
                readings=DiscontinuityReadings(edge=edge),
            )
            got = "excluded" if outcome.flagged else "kept"
            assert got == expected[f"EDGE_{edge.value}"], (decision_id, edge)
