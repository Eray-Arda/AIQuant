"""Runner phase 2a against the hand fixtures (independent oracle ``tests/fixtures/hand/runner``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   runs (the fixtures are owned by the independent fixture author).
2. File 05 (academic returns): for BOTH factors and EVERY decision date the synthetic world gives,
   the per-name holding returns (regular, stale mark, terminal), the leg aggregates ``R_high`` and
   ``R_low``, the economic factor spread, the funded research portfolio, the three D55 recovery
   scenarios side by side, the affected weights, the MISSING months (never zero, never carried) and
   the stale/terminal ids.
3. The D79 (b) holding flags: none in this world; a perturbed world proves that a flagged month
   keeps the computed return and that every flagged case is listed in the report.
4. Two runs are byte-identical; a perturbation AFTER a decision date's holding month end changes
   nothing of that month (no look-ahead: a month's holding period is future by design).
5. The report: schema, header facts, counts, and no cost/borrow/account key anywhere.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction``); nothing is loosened.
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.equity.calibration import CalibrationSpec, load_frozen_calibration_spec
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.runs.numbers import exact_number_json
from aiquant.runs.phase1 import PHASE1_STAGES, Phase1Parameters, run_phase1
from aiquant.runs.phase2a import (
    KIND_REGULAR,
    KIND_STALE_MARK,
    KIND_TERMINAL,
    MONTH_STATUS_AVAILABLE,
    MONTH_STATUS_BEYOND_DATA,
    MONTH_STATUS_MISSING,
    PERFORMANCE_DETAIL_NAME,
    PERFORMANCE_DETAIL_SCHEMA,
    PHASE2A_STAGES,
    FactorMonthPerformance,
    NameHoldingReturn,
    Phase2aParameters,
    Phase2aResult,
    build_performance_report,
    no_account_path_keys,
    performance_detail_frame,
    performance_detail_rows,
    run_phase2a,
    write_performance_outputs,
)
from aiquant.runs.report import canonical_json
from aiquant.runs.results import Phase1Result
from aiquant.runs.synthetic import BarRecord, FixtureInputs, load_fixture_inputs, synthetic_world
from aiquant.runs.world import RunnerWorld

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
#: The lowest number of value comparisons the whole file-05 test must perform (a guard against a
#: comparison loop that silently stops comparing, e.g. an empty fixture list).
MIN_SERIES_CHECKS = 400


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


def frac(node: Any) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def plain(text: Any) -> Fraction:
    """The exact value of a plain decimal string (a fixture price or dividend)."""
    return Fraction(str(text))


def _by_key(result: Phase2aResult) -> dict[tuple[str, str], FactorMonthPerformance]:
    return {(month.factor, month.decision_date.isoformat()): month for month in result.months}


def _member(month: FactorMonthPerformance, name: str) -> NameHoldingReturn:
    return next(member for member in month.members if member.security_id == name)


def _expected_members(series: dict[str, Any]) -> list[dict[str, Any]]:
    return [*series["winner_members"], *series["loser_members"]]


def _same(got: Any, want: Any) -> bool:
    """Exact equality that never confuses a bool with an int (True is not 1 here)."""
    if isinstance(got, bool) or isinstance(want, bool):
        return got is want
    return bool(got == want)


def _series_checks(
    series: dict[str, Any], month: FactorMonthPerformance
) -> list[tuple[str, Any, Any]]:
    """Every file-05 value of one series entry, as (label, computed, expected) comparisons."""
    tag = f"{series['factor']} {series['decision_date']}"
    checks: list[tuple[str, Any, Any]] = []
    check = checks.append
    check((f"{tag} status", month.status, series["status"]))
    if series["status"] == "MISSING":
        check((f"{tag} reason", month.reason_code, series["reason_code"]))
        check((f"{tag} details", list(month.details), list(series["details"])))
        check((f"{tag} spread", month.spread, None))
        check((f"{tag} funded", month.funded, None))
        check((f"{tag} r_high", month.r_high, None))
        check((f"{tag} r_low", month.r_low, None))
        check((f"{tag} leg_size", month.leg_size, None))
        check((f"{tag} members", list(month.members), []))
        check((f"{tag} cases", list(month.recovery_cases), []))
        check((f"{tag} affected", list(month.affected_weights), []))
        return checks
    check((f"{tag} leg_size", month.leg_size, series["leg_size"]))
    check((f"{tag} winners", list(month.winners), series["winners"]))
    check((f"{tag} losers", list(month.losers), series["losers"]))
    check(
        (
            f"{tag} member ids",
            [member.security_id for member in month.members],
            [entry["id"] for entry in _expected_members(series)],
        )
    )
    for entry in _expected_members(series):
        member = _member(month, entry["id"])
        where = f"{tag} {entry['id']}"
        check((f"{where} leg", member.leg, entry["leg"]))
        check((f"{where} kind", member.kind, entry["kind"]))
        check((f"{where} start", member.start_close_usd, plain(entry["start_close"])))
        if entry["kind"] == KIND_REGULAR:
            check((f"{where} end", member.end_close_usd, plain(entry["end_close"])))
            check((f"{where} dividends", member.dividends_usd, plain(entry["dividends"])))
            check((f"{where} r", member.holding_return_decimal, frac(entry["r"])))
            check((f"{where} last_valid", member.last_valid_session, None))
            check((f"{where} cases", member.recovery_cases, ()))
            continue
        check(
            (
                f"{where} last_valid_session",
                member.last_valid_session.isoformat() if member.last_valid_session else None,
                entry["last_valid_session"],
            )
        )
        check(
            (
                f"{where} last_valid_close",
                member.last_valid_close_usd,
                plain(entry["last_valid_close"]),
            )
        )
        key = (
            "dividends_before"
            if entry["kind"] == KIND_STALE_MARK
            else "dividends_before_termination"
        )
        check((f"{where} dividends_before", member.dividends_before_usd, plain(entry[key])))
        if entry["kind"] == KIND_STALE_MARK:
            check((f"{where} r", member.holding_return_decimal, frac(entry["r"])))
            check((f"{where} cases", member.recovery_cases, ()))
        else:
            check((f"{where} r is None", member.holding_return_decimal, None))
            check(
                (
                    f"{where} scenario labels",
                    [case.label for case in member.recovery_cases],
                    [item["recovery_fraction"] for item in entry["scenarios"]],
                )
            )
            for case, wanted in zip(member.recovery_cases, entry["scenarios"], strict=True):
                check(
                    (
                        f"{where} rho {wanted['recovery_fraction']}",
                        case.return_decimal,
                        frac(wanted["r"]),
                    )
                )
    check((f"{tag} stale ids", list(month.stale_mark_ids or ()), series["stale_mark_ids"]))
    check(
        (f"{tag} terminal ids", list(month.terminal_event_ids or ()), series["terminal_event_ids"])
    )
    check((f"{tag} stale count", len(month.stale_mark_ids or ()), series["stale_mark_count"]))
    check(
        (
            f"{tag} terminal count",
            len(month.terminal_event_ids or ()),
            series["terminal_event_count"],
        )
    )
    check((f"{tag} headline", month.headline_available, series["headline_available"]))
    if series["headline_available"]:
        check((f"{tag} R_high", month.r_high, frac(series["R_high"])))
        check((f"{tag} R_low", month.r_low, frac(series["R_low"])))
        check((f"{tag} spread", month.spread, frac(series["economic_factor_spread"])))
        check((f"{tag} funded", month.funded, frac(series["funded_research_portfolio"])))
        check((f"{tag} funded half", month.funded, (month.spread or 0) / 2))
        check((f"{tag} cases", list(month.recovery_cases), []))
        check((f"{tag} affected", list(month.affected_weights), []))
    else:
        check((f"{tag} R_high", month.r_high, None))
        check((f"{tag} R_low", month.r_low, None))
        check((f"{tag} spread", month.spread, None))
        check((f"{tag} funded", month.funded, None))
        check(
            (
                f"{tag} case labels",
                [case.label for case in month.recovery_cases],
                [item["recovery_fraction"] for item in series["scenarios"]],
            )
        )
        check(
            (
                f"{tag} affected ids",
                [affected.security_id for affected in month.affected_weights],
                [item["id"] for item in series["affected_weights"]],
            )
        )
    for wanted, computed in zip(series.get("scenarios", []), month.recovery_cases, strict=True):
        tag_case = f"{tag} rho {wanted['recovery_fraction']}"
        check((f"{tag_case} R_high", computed.r_high, frac(wanted["R_high"])))
        check((f"{tag_case} R_low", computed.r_low, frac(wanted["R_low"])))
        check((f"{tag_case} spread", computed.spread, frac(wanted["economic_factor_spread"])))
        check((f"{tag_case} funded", computed.funded, frac(wanted["funded_research_portfolio"])))
        check((f"{tag_case} funded half", computed.funded, computed.spread / 2))
    for wanted, computed in zip(
        series.get("affected_weights", []), month.affected_weights, strict=True
    ):
        where = f"{tag} affected {wanted['id']}"
        check((f"{where} leg", computed.leg, wanted["leg"]))
        check((f"{where} economic", computed.weight_economic, frac(wanted["economic_weight"])))
        check((f"{where} funded", computed.weight_funded, frac(wanted["funded_weight"])))
    return checks


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def spec() -> CalibrationSpec:
    return load_frozen_calibration_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def parameters(spec: CalibrationSpec) -> Phase2aParameters:
    return Phase2aParameters.from_spec(spec)


@pytest.fixture(scope="module")
def inputs() -> FixtureInputs:
    return load_fixture_inputs(FIXTURE_DIR)


@pytest.fixture(scope="module")
def world(inputs: FixtureInputs) -> RunnerWorld:
    return synthetic_world(inputs)


@pytest.fixture(scope="module")
def phase1(world: RunnerWorld, inputs: FixtureInputs, spec: CalibrationSpec) -> Phase1Result:
    return run_phase1(world, inputs.decision_dates, Phase1Parameters.from_spec(spec))


@pytest.fixture(scope="module")
def result(
    world: RunnerWorld, phase1: Phase1Result, parameters: Phase2aParameters
) -> Phase2aResult:
    return run_phase2a(world, phase1, parameters)


@pytest.fixture(scope="module")
def fx05() -> dict[str, Any]:
    return _load("05_academic_returns.yaml")


# --------------------------------------------------------------------------- file 05
def test_the_fixture_gives_one_series_per_factor_and_decision_date(
    result: Phase2aResult, fx05: dict[str, Any], inputs: FixtureInputs
) -> None:
    expected_order = [(series["factor"], series["decision_date"]) for series in fx05["series"]]
    assert expected_order == [
        (factor, day.isoformat())
        for day in inputs.decision_dates
        for factor in ("momentum", "lowvol")
    ]
    assert [(month.factor, month.decision_date.isoformat()) for month in result.months] == (
        expected_order
    )


@pytest.mark.parametrize("index", INDICES)
def test_05_series_values(result: Phase2aResult, fx05: dict[str, Any], index: int) -> None:
    """Every value of one file-05 series entry, on the exact fraction (or exact null)."""
    series = fx05["series"][index]
    month = _by_key(result)[(series["factor"], series["decision_date"])]
    checks = _series_checks(series, month)
    assert len(checks) >= (10 if series["status"] == "MISSING" else 20)
    assert [(label, got, want) for label, got, want in checks if not _same(got, want)] == []


def test_05_every_series_entry_is_compared(result: Phase2aResult, fx05: dict[str, Any]) -> None:
    """The full file-05 comparison in one place, with a guard against a silent short-circuit."""
    months = _by_key(result)
    checks: list[tuple[str, Any, Any]] = []
    for series in fx05["series"]:
        checks.extend(_series_checks(series, months[(series["factor"], series["decision_date"])]))
    assert len(checks) >= MIN_SERIES_CHECKS
    assert [(label, got, want) for label, got, want in checks if not _same(got, want)] == []


@pytest.mark.parametrize("index", INDICES)
def test_05_member_weights_are_the_m08_weights(
    result: Phase2aResult, fx05: dict[str, Any], index: int
) -> None:
    """Each leg name carries exactly ``+1/k`` economic and ``+1/(2k)`` funded (M08, [G p.9])."""
    series = fx05["series"][index]
    month = _by_key(result)[(series["factor"], series["decision_date"])]
    if series["status"] == "MISSING":
        assert month.members == ()
        return
    leg_size = Fraction(series["leg_size"])
    assert len(month.winners) == len(month.losers) == int(leg_size)
    for member in month.members:
        expected = Fraction(1) / leg_size if member.leg == "winner" else -Fraction(1) / leg_size
        assert member.weight_economic == expected
        assert member.weight_funded == expected / 2


def test_05_stale_marks_use_the_last_valid_close_inside_the_holding_month(
    result: Phase2aResult, fx05: dict[str, Any]
) -> None:
    """D68/U-R6: the mark is the last valid close, with the dividends ex-dated on or before it."""
    months = _by_key(result)
    found = 0
    for series in fx05["series"]:
        if series["status"] != MONTH_STATUS_AVAILABLE or series["stale_mark_count"] == 0:
            continue
        month = months[(series["factor"], series["decision_date"])]
        holding_end = month_end_session(month.holding_month)
        for entry in _expected_members(series):
            if entry["kind"] != KIND_STALE_MARK:
                continue
            member = _member(month, entry["id"])
            assert member.last_valid_session is not None
            assert month.decision_date < member.last_valid_session <= holding_end
            assert member.last_valid_close_usd == plain(entry["last_valid_close"])
            assert member.holding_return_decimal is not None
            assert member.recovery_cases == ()
            found += 1
    assert found == 4  # HLT1 (D1 momentum and low-vol), HLT3 (D2 low-vol), HLT2 (D3 momentum)


def test_a_zero_ohlc_holding_month_end_stays_a_missing_quote(
    result: Phase2aResult, world: RunnerWorld
) -> None:
    """D65/D104: HLT1's month-end bar is a zero-OHLC row, so the stale mark stands (never 0.00)."""
    month = _by_key(result)[("momentum", "2024-01-31")]
    member = _member(month, "HLT1")
    assert member.kind == KIND_STALE_MARK
    row = world.bars.filter(
        (world.bars["security_id"] == "HLT1") & (world.bars["Date"] == date(2024, 2, 29))
    )
    assert row.height == 1
    assert row["quote_status"].to_list() == ["missing"]
    assert row["Close"].to_list() == [0.0]
    assert row["missing_reason"].to_list() == ["no_trade"]
    # the mark uses the last USABLE quote, not the zero-OHLC row (a usable 0.00 close is a quote)
    assert member.last_valid_close_usd == Fraction(17776, 100)
    assert member.holding_return_decimal == Fraction(121, 2850)


def test_05_terminal_months_have_no_headline_and_three_scenarios(
    result: Phase2aResult, fx05: dict[str, Any]
) -> None:
    """D55/D76: three scenarios side by side, affected weights listed, no selected value."""
    months = _by_key(result)
    found = 0
    for series in fx05["series"]:
        if series["status"] != MONTH_STATUS_AVAILABLE or series["terminal_event_count"] == 0:
            continue
        month = months[(series["factor"], series["decision_date"])]
        assert month.spread is None
        assert month.funded is None
        assert month.r_high is None
        assert month.r_low is None
        assert [case.label for case in month.recovery_cases] == ["1.0", "0.7", "0.0"]
        assert [case.fraction for case in month.recovery_cases] == [
            Fraction(1),
            Fraction(7, 10),
            Fraction(0),
        ]
        assert [affected.security_id for affected in month.affected_weights] == list(
            series["terminal_event_ids"]
        )
        for affected in month.affected_weights:
            member = _member(month, affected.security_id)
            assert member.kind == KIND_TERMINAL
            assert member.holding_return_decimal is None
            assert affected.weight_economic == member.weight_economic
            assert affected.weight_funded == member.weight_funded
        found += 1
    assert found == 4  # momentum and low-vol at D1 (TRM1) and at D4 (TRM2)


def test_05_the_missing_months_are_never_zero_and_skipped_in_the_cumulative(
    result: Phase2aResult, fx05: dict[str, Any]
) -> None:
    """D63: an unavailable rebalance has no factor return; comparisons skip the month."""
    months = _by_key(result)
    expected_missing = {
        (series["factor"], series["decision_date"])
        for series in fx05["series"]
        if series["status"] == "MISSING"
    }
    assert expected_missing == {("momentum", "2024-02-29"), ("lowvol", "2024-03-28")}
    for factor, day in sorted(expected_missing):
        month = months[(factor, day)]
        assert month.status == MONTH_STATUS_MISSING
        assert month.spread is None
        assert month.funded is None
        assert month.r_high is None
        assert month.r_low is None
        assert month.members == ()
        assert month.recovery_cases == ()
        assert month.leg_size is None
        for track in result.cumulative[factor]:
            point = next(p for p in track.points if p.decision_date.isoformat() == day)
            assert point.status == "skipped_missing_month"
            assert point.monthly_spread is None
            assert point.monthly_funded is None
    # a skipped month is not carried as a zero return: the running total is the previous one
    for tracks in result.cumulative.values():
        for track in tracks:
            for earlier, later in pairwise(track.points):
                if later.status != "compounded":
                    assert later.cumulative_spread == earlier.cumulative_spread
                    assert later.cumulative_funded == earlier.cumulative_funded


def test_cumulative_tracks_compound_the_fixture_values_per_recovery_fraction(
    result: Phase2aResult, fx05: dict[str, Any]
) -> None:
    """An independent recomputation of the chain from file 05's own monthly values."""
    for factor in ("momentum", "lowvol"):
        series = [entry for entry in fx05["series"] if entry["factor"] == factor]
        assert len(result.cumulative[factor]) == 3
        for index, track in enumerate(result.cumulative[factor]):
            running_spread = Fraction(0)
            running_funded = Fraction(0)
            points = list(track.points)
            assert len(points) == len(series)
            for point, entry in zip(points, series, strict=True):
                assert point.decision_date.isoformat() == entry["decision_date"]
                if entry["status"] == "MISSING":
                    assert point.status == "skipped_missing_month"
                    assert point.monthly_spread is None
                else:
                    scenario = entry["scenarios"][index] if "scenarios" in entry else entry
                    spread = frac(scenario["economic_factor_spread"])
                    funded = frac(scenario["funded_research_portfolio"])
                    assert point.monthly_spread == spread
                    assert point.monthly_funded == funded
                    running_spread = (1 + running_spread) * (1 + spread) - 1
                    running_funded = (1 + running_funded) * (1 + funded) - 1
                assert point.cumulative_spread == running_spread
                assert point.cumulative_funded == running_funded


def test_cumulative_tracks_agree_where_no_terminal_exposure_exists(
    result: Phase2aResult,
) -> None:
    """Where the month has a headline, the three recovery tracks carry the same number."""
    for factor, tracks in result.cumulative.items():
        months = {m.decision_date: m for m in result.months if m.factor == factor}
        for track in tracks:
            for point in track.points:
                month = months[point.decision_date]
                if month.headline_available:
                    assert point.monthly_spread == month.spread
                    assert point.monthly_funded == month.funded


# --------------------------------------------------------------------------- D79 (b) flags
def test_no_holding_flags_in_the_fixture_world(result: Phase2aResult) -> None:
    """This world has no unexplained holding-month pair; every month is unmarked."""
    for month in result.months:
        assert month.month_flag is None
        assert month.flagged_names == ()
        assert month.non_leg_flagged_names == ()
        assert not month.has_holding_flags
    report = build_performance_report(result, {})
    assert report["flagged_cases"] == []
    assert report["header"]["counts"]["total_holding_flags"] == 0


def test_a_flagged_holding_month_keeps_its_return(
    inputs: FixtureInputs,
    world: RunnerWorld,
    phase1: Phase1Result,
    parameters: Phase2aParameters,
    spec: CalibrationSpec,
) -> None:
    """D79 (b)/(c): a 22x move in a leg name's holding month flags the month and KEEPS it."""
    baseline = run_phase2a(world, phase1, parameters)
    day = date(2024, 2, 20)
    previous = max(
        bar.session for bar in inputs.bars if bar.security_id == "K007" and bar.session < day
    )
    original = {
        bar.session: Decimal(bar.close)
        for bar in inputs.bars
        if bar.security_id == "K007" and bar.session in (day, previous)
    }
    perturbed = [
        BarRecord(
            bar.security_id,
            bar.session,
            str(Decimal(bar.close) * 22)
            if bar.security_id == "K007" and bar.session >= day
            else bar.close,
            bar.volume,
            bar.dividend,
        )
        for bar in inputs.bars
    ]
    other_world = synthetic_world(inputs, perturbed)
    other_phase1 = run_phase1(other_world, inputs.decision_dates, Phase1Parameters.from_spec(spec))
    other = run_phase2a(other_world, other_phase1, parameters)
    first = next(
        month
        for month in other.months
        if month.decision_date == inputs.decision_dates[0] and month.factor == "momentum"
    )
    assert first.status == MONTH_STATUS_AVAILABLE
    assert first.month_flag == "price_discontinuity_in_holding"
    assert [record.security_id for record in first.flagged_names or ()] == ["K007"]
    record = (first.flagged_names or ())[0]
    assert record.leg == "winner"
    assert [pair.session for pair in record.pairs] == [day]
    assert record.pairs[0].prev_session == previous
    assert record.pairs[0].ratio == 22 * original[day] / original[previous]
    # the computed return is KEPT and equals the perturbed formula, not the baseline one
    base_month = next(
        month
        for month in baseline.months
        if month.decision_date == inputs.decision_dates[0] and month.factor == "momentum"
    )
    base_member = _member(base_month, "K007")
    changed = _member(first, "K007")
    assert base_member.kind == KIND_REGULAR
    assert changed.kind == KIND_REGULAR
    assert changed.start_close_usd == base_member.start_close_usd
    assert base_member.end_close_usd is not None
    assert changed.end_close_usd is not None
    assert changed.end_close_usd == 22 * base_member.end_close_usd
    assert (
        changed.holding_return_decimal
        == 22 * base_member.end_close_usd / (base_member.start_close_usd) - 1
    )
    # nothing else moved: the perturbation is inside the holding month only
    for member in first.members:
        if member.security_id == "K007":
            continue
        assert member == _member(base_month, member.security_id)
    report = build_performance_report(other, {})
    assert report["header"]["counts"]["total_holding_flags"] == 1
    case = report["flagged_cases"][0]
    assert case["id"] == "K007"
    assert case["factor"] == "momentum"
    assert case["kept_return"] == exact_number_json(changed.holding_return_decimal)
    assert no_account_path_keys(report) == []


# --------------------------------------------------------------------------- determinism
def test_two_runs_are_byte_identical(
    world: RunnerWorld,
    phase1: Phase1Result,
    parameters: Phase2aParameters,
    result: Phase2aResult,
    tmp_path: Path,
) -> None:
    """The committed pair AND the gitignored detail parquet are byte-identical on two runs."""
    again = run_phase2a(world, phase1, parameters)
    assert again == result
    detail_dir = tmp_path / "detail"
    one = write_performance_outputs(
        result, {}, tmp_path / "one", detail_dir, max_fraction_chars=None
    )
    detail_bytes = (detail_dir / PERFORMANCE_DETAIL_NAME).read_bytes()
    two = write_performance_outputs(
        again, {}, tmp_path / "two", detail_dir, max_fraction_chars=None
    )
    assert one == two
    for name in ("performance.json", "performance.md"):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    assert (detail_dir / PERFORMANCE_DETAIL_NAME).read_bytes() == detail_bytes


# --------------------------------------------------------------------------- no look-ahead
@pytest.mark.parametrize("index", [0, 1, 2])
def test_perturbation_after_the_holding_month_end_changes_nothing(
    inputs: FixtureInputs,
    result: Phase2aResult,
    parameters: Phase2aParameters,
    spec: CalibrationSpec,
    index: int,
) -> None:
    """A month never reads a bar after its holding month end (the holding month is future)."""
    day = inputs.decision_dates[index]
    holding_end = month_end_session(month_ordinal(day.year, day.month) + 1)
    assert holding_end < max(bar.session for bar in inputs.bars)  # there IS data after it
    extreme = [
        bar
        if bar.session <= holding_end
        else BarRecord(bar.security_id, bar.session, "1000000.00", 10**9, "1000.00")
        for bar in inputs.bars
    ]
    world = synthetic_world(inputs, extreme)
    phase1 = run_phase1(world, inputs.decision_dates, Phase1Parameters.from_spec(spec))
    other = run_phase2a(world, phase1, parameters)
    assert [m for m in other.months if m.decision_date == day] == [
        m for m in result.months if m.decision_date == day
    ]


def test_the_last_holding_month_ends_at_the_data_end(inputs: FixtureInputs) -> None:
    """Why the perturbation test covers three dates: the last holding month has no future bar."""
    day = inputs.decision_dates[-1]
    holding_end = month_end_session(month_ordinal(day.year, day.month) + 1)
    assert max(bar.session for bar in inputs.bars) == holding_end


# --------------------------------------------------------------------------- counts first
def test_counts_and_distributions_run_before_any_academic_return(
    phase1: Phase1Result, result: Phase2aResult
) -> None:
    """[G p.10]: counts and distributions exist first; the entry point refuses an incomplete run."""
    assert phase1.stages == PHASE1_STAGES
    assert "counts_and_distributions" in phase1.stages
    assert result.stages == PHASE2A_STAGES  # no counts stage runs after the returns
    assert not any("count" in stage for stage in result.stages)


# --------------------------------------------------------------------------- the report
def test_report_header_and_counts(result: Phase2aResult, parameters: Phase2aParameters) -> None:
    header = {
        "release_ids": {"simfin_equity_bar": "simfin_equity_bar@v1-test"},
        "release_file_sha256": {"simfin_equity_bar": "0" * 64},
        "code_commit": "0123456789abcdef0123456789abcdef01234567",
    }
    report = build_performance_report(result, header)
    out = report["header"]
    assert out["release_ids"] == {"simfin_equity_bar": "simfin_equity_bar@v1-test"}
    assert set(out["release_file_sha256"]) == {"simfin_equity_bar"}
    assert out["code_commit"].startswith("0123456789")
    assert out["calibration_spec_sha256"] == parameters.spec_sha256
    assert out["path_label"] == "ACADEMIC_CLOSE_TO_CLOSE_GROSS"
    assert out["portfolio_labels"] == {
        "path": "ACADEMIC_CLOSE_TO_CLOSE_GROSS",
        "economic_factor_spread": "ECONOMIC_FACTOR_SPREAD",
        "funded_research_portfolio": "FUNDED_RESEARCH_PORTFOLIO",
    }
    assert out["recovery_scenarios"] == ["1.0", "0.7", "0.0"]
    assert out["decision_dates"] == {"first": "2024-01-31", "last": "2024-04-30", "count": 4}
    counts = out["counts"]
    assert counts["total_stale_marks"] == 4
    assert counts["total_terminal_events"] == 4
    assert counts["total_holding_flags"] == 0
    assert counts["total_months_missing_unavailable_rebalance"] == 2
    assert counts["total_months_holding_month_beyond_data"] == 0
    for factor in ("momentum", "lowvol"):
        assert counts["per_factor"][factor]["months"] == 4
        assert counts["per_factor"][factor]["months_available"] == 3
        assert counts["per_factor"][factor]["months_missing_unavailable_rebalance"] == 1
        assert counts["per_factor"][factor]["holding_month_beyond_data_dates"] == []
    assert no_account_path_keys(report) == []
    assert report["schema"] == "runner_phase2a_performance_v1"
    assert len(report["months"]) == 8
    assert report["flagged_cases"] == []
    # the committed report is a SUMMARY: per-name records live in the gitignored detail only
    for document in report["months"]:
        assert "members" not in document
        assert "winners" not in document
        assert "losers" not in document
        assert document["winner_count"] is not None or document["status"] == "MISSING"


def test_the_committed_summary_is_small_and_the_detail_carries_every_member(
    result: Phase2aResult,
) -> None:
    """The split: a small committed summary, every per-name value in the gitignored parquet."""
    report = build_performance_report(result, {})
    assert len(canonical_json(report).encode("utf-8")) < 200_000  # a summary, not the 68.9 MB shape
    frame = performance_detail_frame(result)
    assert frame.height == sum(len(month.members) for month in result.months) == 240
    assert list(frame.columns) == list(PERFORMANCE_DETAIL_SCHEMA)
    for document in report["months"]:
        assert "members" not in document
        assert "winners" not in document
        assert "losers" not in document
        assert document["holding_flag"]["month_flag"] is None
        assert document["holding_flag"]["flagged_names"] == []
    rows = performance_detail_rows(result)
    assert {row["kind"] for row in rows} == {"regular", "stale_mark", "terminal"}
    assert all(row["holding_return"] is not None for row in rows if row["kind"] != "terminal")
    terminal = [row for row in rows if row["kind"] == "terminal"]
    assert len(terminal) == 4  # momentum and low-vol at D1 (TRM1) and at D4 (TRM2)
    for row in terminal:
        assert row["holding_return"] is None  # D55: no headline value
        assert row["last_valid_session"] is not None
        for label in ("1.0", "0.7", "0.0"):
            assert row[f"recovery_return_{label}"] is not None


def test_report_marks_the_holding_month_status_of_every_month(result: Phase2aResult) -> None:
    report = build_performance_report(result, {})
    for month, document in zip(result.months, report["months"], strict=True):
        assert document["holding_month_status"] == month.holding_status
        assert document["status"] == month.status
        assert document["factor"] == month.factor
        assert document["decision_date"] == month.decision_date.isoformat()


def test_the_result_types_hold_no_cost_borrow_or_account_field(result: Phase2aResult) -> None:
    """The account path is phase 2b: no field of a phase-2a result names a cost or a borrow."""
    names: set[str] = set()
    for month in result.months:
        names.update(field.name for field in dataclasses.fields(month))
        for member in month.members:
            names.update(field.name for field in dataclasses.fields(member))
    for tracks in result.cumulative.values():
        for track in tracks:
            names.update(field.name for field in dataclasses.fields(track))
    assert not any(part in name.lower() for name in names for part in ("cost", "borrow", "account"))


def test_the_result_statuses_are_the_three_defined_ones(result: Phase2aResult) -> None:
    statuses = {month.status for month in result.months}
    assert statuses <= {MONTH_STATUS_AVAILABLE, MONTH_STATUS_MISSING, MONTH_STATUS_BEYOND_DATA}
