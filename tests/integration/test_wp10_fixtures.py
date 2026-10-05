"""WP10 low-volatility signal and portfolio against the hand fixtures (independent oracle).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. The calendar of the fixtures: every session date is a real NYSE session of ``aiquant.calendar``,
   the windows of F1 and F2 equal the fixture windows, the formations are month ends.
3. Fixture 01: the daily total-return cases DR1-DR5, mean, SSD, sample variance, daily sd,
   annualised variance, vol and the signal of S001-S003, compared on the exact fraction / exact
   square (and 1e-10 on the float64 vol, [G p.12]).
4. Fixture 02: every observation-boundary and gap case (240/239, gaps 2..6, leading and trailing
   runs) at the frozen ``max_gap_sessions`` = 5 (D37) and at the illustrative 2 as a parameter
   value; the absent-parameter rejection; the not-proposed interior-only rule is NOT what is
   implemented.
5. Fixture 03: zero-return stretches versus stale prices.
6. Fixture 04: the forward-vol leakage trap (calm = wild at F1 although the future differs, F2
   differs), with a mapping that fails the test on any lookup after the formation close.
7. Fixture 05: 100 ranked names from exact vols, full ranking order, tie groups, legs, weights,
   counts, the two availability cases, for ascending, descending and shuffled input order.
8. Fixture 06: the terminal rule, its precedence and the leakage guard of terminal information.
9. Every mutation reference of the fixtures is reproduced by a deliberately wrong test helper
   (so the comparison is shown to be sensitive) and asserted NOT to be what the implementation
   produces.

The implementation never reads ``expected``; only this test does.
"""

from __future__ import annotations

import dataclasses
import hashlib
import random
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.calendar import nyse
from aiquant.engine.errors import DoubleCountedDividendError
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.lowvol import (
    CloseObservation,
    LowVolFormation,
    LowVolResult,
    LowVolStatus,
    TerminalEventRecord,
    compute_lowvol,
    daily_total_return,
    form_lowvol_portfolio_from_results,
    lowvol_window,
)
from aiquant.factors.months import formation_session, month_end_session, month_ordinal
from aiquant.factors.portfolios import PortfolioLabel, Wp8Gate
from aiquant.factors.tr_index import PriceBasis
from aiquant.storage.reasons import MissingReason

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp10"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
EXPECTED_FILES = (
    "01_vol_definition.yaml",
    "02_obs_boundary.yaml",
    "03_zero_and_stale.yaml",
    "04_forward_leakage_trap.yaml",
    "05_ranking.yaml",
    "06_terminal_event.yaml",
    "SCHEMA.md",
    "verify_oracle.py",
)
#: Absolute tolerance for the float64 vol, [G p.12] (small Float64 fixtures).
FLOAT_TOLERANCE_ABS = 1e-10
#: D37: the frozen maximum gap (sessions). The code has no default; the tests pass it explicitly.
FROZEN_GAP = 5
#: The fixtures also give the illustrative value 2 (NOT a project default): a parameter value only.
ILLUSTRATIVE_GAP = 2
BASIS = PriceBasis.SPLIT_ADJUSTED
F1 = date(2024, 1, 31)
F2 = date(2024, 2, 29)
FORMATION_DATE = {"F1": F1, "F2": F2}
FORMATION_MONTH = {"F1": month_ordinal(2024, 1), "F2": month_ordinal(2024, 2)}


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


# --------------------------------------------------------------------------- loading helpers


def _load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def frac(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def square(node: Mapping[str, Any]) -> Fraction:
    """The exact square of a vol or daily-sd node.

    ``{exact_square, ...}`` for an irrational root; ``{fraction, ...}`` when the value is rational
    (vol 0 of a constant-close name), whose square is the square of the fraction.
    """
    if "exact_square" in node:
        return Fraction(str(node["exact_square"]))
    return Fraction(str(node["fraction"])) ** 2


def decimal_float(node: Mapping[str, Any]) -> float:
    return float(Decimal(str(node["decimal"])))


def _date(text: str) -> date:
    return date.fromisoformat(text)


def session_by_index(fx: Mapping[str, Any]) -> dict[int, date]:
    block = fx["sessions"]
    base = int(block["first_index_j"])
    return {base + i: _date(day) for i, day in enumerate(block["dates"])}


def observations(
    fx: Mapping[str, Any], security: Mapping[str, Any]
) -> dict[date, CloseObservation]:
    """The input of one fixture security as exact observations (flags ``.``, ``S``, ``M``)."""
    sessions = session_by_index(fx)
    dividends = {
        _date(day): Fraction(str(amount))
        for day, amount in security["dividends_per_share_split_adjusted"].items()
    }
    reasons = {_date(day): MissingReason(code) for day, code in security["missing_reasons"].items()}
    assert len(security["closes"]) == len(security["flags"])
    out: dict[date, CloseObservation] = {}
    for position, (close, flag) in enumerate(
        zip(security["closes"], security["flags"], strict=True)
    ):
        session = sessions[int(security["first_index_j"]) + position]
        if flag == "M":
            assert close is None
            out[session] = CloseObservation(
                session,
                None,
                missing_reason=reasons[session],
                dividend_split_adjusted=dividends.get(session),
            )
        else:
            assert close is not None
            out[session] = CloseObservation(
                session,
                Fraction(close),
                stale=flag == "S",
                dividend_split_adjusted=dividends.get(session),
            )
    return out


def terminal_events(security: Mapping[str, Any]) -> list[TerminalEventRecord]:
    events: list[TerminalEventRecord] = []
    for event in security["terminal_events"]:
        proceeds = event["proceeds_per_share"]
        assert (event["status"] == "resolved") == (proceeds is not None)
        events.append(
            TerminalEventRecord(
                _date(event["effective_date"]), None if proceeds is None else Fraction(proceeds)
            )
        )
    return events


def run(
    fx: Mapping[str, Any],
    security: Mapping[str, Any],
    formation: str,
    gap: int,
    *,
    mapping: Mapping[date, CloseObservation] | None = None,
) -> LowVolResult:
    return compute_lowvol(
        str(security["id"]),
        mapping if mapping is not None else observations(fx, security),
        FORMATION_DATE[formation],
        max_gap_sessions=gap,
        price_basis=BASIS,
        terminal_events=terminal_events(security),
    )


def gap_runs(result: LowVolResult) -> list[tuple[str, str, int]]:
    return [
        (g.first_session.isoformat(), g.last_session.isoformat(), g.length) for g in result.gap_runs
    ]


def assert_matches(result: LowVolResult, expected: Mapping[str, Any]) -> None:
    """Compare one result with a fixture result block (exact fractions, exact squares, 1e-10)."""
    assert result.status.value == expected["status"]
    reason = None if result.reason_code is None else result.reason_code.value
    assert reason == expected["reason_code"]
    assert [d.value for d in result.details] == expected["details"]
    assert result.valid_observation_count == expected["valid_observation_count"]
    if "invalid_return_count" in expected:
        assert result.invalid_return_count == expected["invalid_return_count"]
        assert result.longest_gap_sessions == expected["longest_gap_sessions"]
        assert gap_runs(result) == [
            (g["first_session"], g["last_session"], g["length"]) for g in expected["gap_runs"]
        ]
    if expected["status"] == "excluded":
        # missing is never zero: no statistic, no vol, no signal
        assert result.variance_sample is None
        assert result.mean_return is None
        assert result.vol_annualised_float is None
        assert result.signal is None
        assert "vol" not in expected
        return
    assert result.variance_sample == frac(expected["variance_sample_n_minus_1"])
    assert result.variance_annualised == frac(expected["annualised_variance"])
    assert result.variance_annualised == square(expected["vol"])  # vol^2 = 252 x variance
    if "daily_sd" in expected:
        assert result.variance_sample == square(expected["daily_sd"])  # daily sd^2 = variance
    if "mean" in expected:
        assert result.mean_return == frac(expected["mean"])
        assert result.sum_squared_deviations == frac(expected["sum_squared_deviations"])
    signal = expected["signal_negative_vol"]
    assert signal.get("sign", "negative") == "negative"  # a rational zero has no sign field
    assert result.variance_annualised is not None
    assert -result.variance_annualised == -square(signal)  # the signal is -vol (exact square)
    assert result.signal == -result.variance_sample  # the exact ranking key
    vol = result.vol_annualised_float
    assert vol is not None
    assert abs(vol - decimal_float(expected["vol"])) <= FLOAT_TOLERANCE_ABS
    assert abs(-vol - decimal_float(signal)) <= FLOAT_TOLERANCE_ABS


# --------------------------------------------------------------------------- independent helpers


def deviation_variance(returns: list[Fraction]) -> Fraction:
    """Sample variance sum (x - mean)^2 / (n - 1), written independently of the module."""
    n = len(returns)
    mean = sum(returns, Fraction(0)) / n
    return sum(((x - mean) ** 2 for x in returns), Fraction(0)) / (n - 1)


def slot_returns(
    fx: Mapping[str, Any],
    security: Mapping[str, Any],
    first_j: int,
    last_j: int,
    *,
    dividend_weight: int = 1,
    flags_matter: bool = True,
) -> list[Fraction]:
    """Returns of the slots ``first_j..last_j`` from the raw fixture lists (no module code).

    ``flags_matter`` False reproduces the stale-as-zero mutation (a carried close is a return);
    ``dividend_weight`` 0 drops the dividend, 2 counts it twice.
    """
    sessions = session_by_index(fx)
    base = int(security["first_index_j"])
    dividends = {
        _date(day): Fraction(str(amount))
        for day, amount in security["dividends_per_share_split_adjusted"].items()
    }
    out: list[Fraction] = []
    for j in range(first_j, last_j + 1):
        prev_close, close = security["closes"][j - 1 - base], security["closes"][j - base]
        prev_flag, flag = security["flags"][j - 1 - base], security["flags"][j - base]
        if flags_matter and (prev_flag != "." or flag != "."):
            continue
        if prev_close is None or close is None:
            continue
        dividend = dividend_weight * dividends.get(sessions[j], Fraction(0))
        out.append((Fraction(close) + dividend) / Fraction(prev_close) - 1)
    return out


def annualised(returns: list[Fraction]) -> Fraction:
    return 252 * deviation_variance(returns)


# =========================================================================== calendar


@pytest.mark.parametrize(
    "name", [n for n in EXPECTED_FILES if n.endswith(".yaml") and n[:2] != "05"]
)
def test_fixture_session_dates_are_real_nyse_sessions(name: str) -> None:
    fx = _load(name)
    by_index = session_by_index(fx)
    first, last = by_index[min(by_index)], by_index[max(by_index)]
    assert tuple(by_index[j] for j in sorted(by_index)) == nyse.sessions(first, last)
    for holiday in (
        fx["calendar"]["holidays_excluded_2023"] + fx["calendar"]["holidays_excluded_2024"]
    ):
        assert not nyse.is_session(_date(holiday))


def test_formation_windows_equal_the_fixture_windows() -> None:
    fx = _load("01_vol_definition.yaml")
    by_index = session_by_index(fx)
    for formation in fx["formations"]:
        window = lowvol_window(_date(formation["formation_close"]))
        assert window.anchor_session == _date(formation["anchor_session"])
        assert window.return_sessions[0] == _date(formation["first_session"])
        assert window.return_sessions[-1] == _date(formation["last_session"])
        assert len(window.return_sessions) == formation["return_observation_slots"] == 252
        if formation["last_index_j"] in by_index:
            expected = [
                by_index[j]
                for j in range(formation["first_index_j"], formation["last_index_j"] + 1)
            ]
            assert list(window.return_sessions) == expected


def test_formations_are_month_end_sessions() -> None:
    assert month_end_session(FORMATION_MONTH["F1"]) == F1
    assert month_end_session(FORMATION_MONTH["F2"]) == F2
    assert formation_session(FORMATION_MONTH["F1"]) == F1
    fx = _load("05_ranking.yaml")
    assert fx["formation"]["is_last_session_of_month"] is True
    assert _date(fx["formation"]["formation_close"]) == F1


# =========================================================================== fixture 01


@pytest.fixture(scope="module")
def fx01() -> dict[str, Any]:
    return _load("01_vol_definition.yaml")


def test_01_daily_total_return_cases(fx01: dict[str, Any]) -> None:
    cases = {c["id"]: c for c in fx01["daily_total_return_definition_cases"]}
    dr1 = cases["DR1_plain"]
    assert daily_total_return(Fraction(50), Fraction(51), None) == frac(dr1["expected_return"])
    dr2 = cases["DR2_dividend_on_ex_date"]
    got = daily_total_return(Fraction(50), Fraction(51), Fraction(1))
    assert got == frac(dr2["expected_return"])
    assert got != frac(dr2["price_only_trap_return"])  # the price-only trap is a different value
    assert daily_total_return(Fraction(50), Fraction(51)) == frac(dr2["price_only_trap_return"])
    dr3 = cases["DR3_two_for_one_split"]
    split_adjusted_prev = Fraction(
        dr3["inputs"]["raw_prev_close"], dr3["inputs"]["split_ratio_new_shares_per_old"]
    )
    assert daily_total_return(split_adjusted_prev, Fraction(dr3["inputs"]["raw_close"])) == frac(
        dr3["expected_return"]
    )
    ignored = daily_total_return(
        Fraction(dr3["inputs"]["raw_prev_close"]), Fraction(dr3["inputs"]["raw_close"])
    )
    assert ignored == frac(dr3["split_ignored_trap_return"])  # what ignoring the split gives
    assert ignored != frac(dr3["expected_return"])
    dr4 = cases["DR4_vendor_adjusted_series_used_alone"]
    assert daily_total_return(
        Fraction(dr4["inputs"]["adj_prev_close"]), Fraction(dr4["inputs"]["adj_close"])
    ) == frac(dr4["expected_return"])


def test_01_adjusted_series_plus_explicit_dividend_is_rejected_dr5(fx01: dict[str, Any]) -> None:
    case = next(c for c in fx01["daily_total_return_definition_cases"] if c["id"].startswith("DR5"))
    inputs = case["inputs"]
    assert inputs["price_basis"] == "dividend_adjusted"
    window = lowvol_window(F1)
    closes = [Fraction(inputs["adj_prev_close"]), Fraction(inputs["adj_close"])] * 127
    series = {
        s: CloseObservation(
            s,
            closes[i],
            dividend_split_adjusted=Fraction(inputs["explicit_dividend"]) if i == 100 else None,
        )
        for i, s in enumerate(window.sessions)
    }
    with pytest.raises(DoubleCountedDividendError) as excinfo:
        compute_lowvol(
            "DR5", series, F1, max_gap_sessions=FROZEN_GAP, price_basis=PriceBasis.DIVIDEND_ADJUSTED
        )
    assert (
        excinfo.value.code == case["expected_rejection"]["error_code"] == "DOUBLE_COUNTED_DIVIDEND"
    )
    trap = daily_total_return(Fraction(50), Fraction(52), Fraction(1))
    assert trap == frac(case["wrong_value_if_not_rejected"])  # computing it would double count


@pytest.mark.parametrize("security_id", ["S001", "S002", "S003"])
def test_01_vol_definition_per_security(fx01: dict[str, Any], security_id: str) -> None:
    security = next(s for s in fx01["securities"] if s["id"] == security_id)
    result = run(fx01, security, "F1", FROZEN_GAP)
    assert_matches(result, security["expected"])
    assert result.valid_observation_count == 252
    # the same on a second gap value: no invalid slot exists, so the parameter is irrelevant here
    assert run(fx01, security, "F1", ILLUSTRATIVE_GAP) == dataclasses.replace(
        result, max_gap_sessions=ILLUSTRATIVE_GAP
    )


MUTATIONS: dict[str, Callable[[list[Fraction]], Fraction]] = {
    # vol^2 of the wrong implementation, each from the valid returns of the window
    "population_sd_divisor_n": lambda r: 252 * deviation_variance(r) * (len(r) - 1) / len(r),
    "annualise_with_sqrt_365": lambda r: 365 * deviation_variance(r),
    "no_annualisation_daily_sd": deviation_variance,
    "multiply_by_252_instead_of_sqrt_252": lambda r: 252 * 252 * deviation_variance(r),
    "zero_mean_rms_denominator_n_minus_1": lambda r: (
        252 * sum((x * x for x in r), Fraction(0)) / (len(r) - 1)
    ),
    "window_of_251_returns_oldest_dropped": lambda r: annualised(r[1:]),
}


@pytest.mark.parametrize("security_id", ["S001", "S002", "S003"])
def test_01_every_mutation_reference_is_reproduced_and_differs_from_the_implementation(
    fx01: dict[str, Any], security_id: str
) -> None:
    security = next(s for s in fx01["securities"] if s["id"] == security_id)
    result = run(fx01, security, "F1", FROZEN_GAP)
    returns = slot_returns(fx01, security, 1, 252)
    assert len(returns) == 252
    undetectable = {
        m["name"] for m in security.get("mutation_not_distinguishable_on_this_series", [])
    }
    seen = set()
    for reference in security["wrong_values_mutation_references"]:
        name = reference["name"]
        seen.add(name)
        if name in MUTATIONS:
            wrong = MUTATIONS[name](returns)
        elif name == "dividend_dropped_price_only_return":
            wrong = annualised(slot_returns(fx01, security, 1, 252, dividend_weight=0))
        else:
            assert name == "dividend_counted_twice"
            wrong = annualised(slot_returns(fx01, security, 1, 252, dividend_weight=2))
        assert wrong == square(reference["wrong_vol"])  # the helper reproduces the fixture value
        assert wrong != result.variance_annualised  # ... and the implementation does not
    for name in undetectable:  # S001: indistinguishable by exact algebra, stated in the fixture
        assert name not in seen
        assert MUTATIONS[name](returns) == result.variance_annualised
    assert seen | undetectable >= set(MUTATIONS)


# =========================================================================== fixture 02


@pytest.fixture(scope="module")
def fx02() -> dict[str, Any]:
    return _load("02_obs_boundary.yaml")


def test_02_every_case_at_both_gap_values(fx02: dict[str, Any]) -> None:
    checked = 0
    for security in fx02["securities"]:
        for expected in security["expected_by_max_gap_sessions"]:
            gap = expected["max_gap_sessions"]
            assert gap in (ILLUSTRATIVE_GAP, FROZEN_GAP)
            assert_matches(run(fx02, security, "F1", gap), expected)
            checked += 1
    assert checked == 16  # 8 securities x 2 parameter values


def test_02_frozen_gap_5_outcomes(fx02: dict[str, Any]) -> None:
    """The frozen expectations (D37, gap 5): only S002 (239 valid) and S006 (gap 6) are excluded."""
    outcomes = {s["id"]: run(fx02, s, "F1", FROZEN_GAP) for s in fx02["securities"]}
    assert {k for k, r in outcomes.items() if r.status is LowVolStatus.EXCLUDED} == {"S002", "S006"}
    assert outcomes["S001"].valid_observation_count == 240  # exactly 240 is kept
    assert outcomes["S002"].valid_observation_count == 239  # 239 is excluded
    assert outcomes["S005"].longest_gap_sessions == 5  # equality at the maximum is allowed
    assert outcomes["S006"].longest_gap_sessions == 6  # one more is excluded
    assert outcomes["S007"].gap_runs[0].first_session == _date("2023-01-31")  # leading run counts
    assert outcomes["S008"].gap_runs[0].last_session == F1  # trailing run counts


def test_02_parameter_absent_is_rejected_before_any_signal(fx02: dict[str, Any]) -> None:
    case = fx02["parameter_absent_rejection"]
    assert case["input"] == {"max_gap_sessions": None}
    assert case["expected"]["signals"] == []
    security = fx02["securities"][0]
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol(
            "S001",
            observations(fx02, security),
            F1,
            max_gap_sessions=case["input"]["max_gap_sessions"],
            price_basis=BASIS,
        )
    assert excinfo.value.code.value == case["expected"]["error_code"]
    assert excinfo.value.code is FactorErrorCode.MAX_GAP_SESSIONS_NOT_SPECIFIED


def test_02_the_not_proposed_interior_only_rule_is_not_implemented(fx02: dict[str, Any]) -> None:
    """Edge runs count (P-L2): S007 and S008 are excluded at 2, unlike the informational rule."""
    informational = {c["security"]: c for c in fx02["informational_alternative_rules"]}
    for security_id in ("S007", "S008"):
        case = informational[security_id]
        assert case["longest_interior_gap"] == 0
        security = next(s for s in fx02["securities"] if s["id"] == security_id)
        at_two = run(fx02, security, "F1", ILLUSTRATIVE_GAP)
        alt = next(o for o in case["outcome_by_max_gap_sessions"] if o["max_gap_sessions"] == 2)
        assert alt["status"] == "eligible"
        assert at_two.status is LowVolStatus.EXCLUDED  # the interior-only rule would keep it


# =========================================================================== fixture 03


@pytest.fixture(scope="module")
def fx03() -> dict[str, Any]:
    return _load("03_zero_and_stale.yaml")


def test_03_every_case_at_both_gap_values(fx03: dict[str, Any]) -> None:
    for security in fx03["securities"]:
        for expected in security["expected_by_max_gap_sessions"]:
            assert_matches(run(fx03, security, "F1", expected["max_gap_sessions"]), expected)


def test_03_zero_vol_name_is_eligible_and_stale_twin_is_not(fx03: dict[str, Any]) -> None:
    genuine = run(fx03, fx03["securities"][0], "F1", FROZEN_GAP)
    stale = run(fx03, fx03["securities"][1], "F1", FROZEN_GAP)
    assert genuine.status is LowVolStatus.ELIGIBLE
    assert genuine.variance_sample == 0
    assert genuine.vol_annualised_float == 0.0
    assert stale.status is LowVolStatus.EXCLUDED
    assert stale.valid_observation_count == 0
    for pair in fx03["pairs"]:
        assert pair["same_close_list"] is True
        a = next(s for s in fx03["securities"] if s["id"] == pair["genuine"])
        b = next(s for s in fx03["securities"] if s["id"] == pair["stale"])
        assert a["closes"] == b["closes"]  # identical close lists, only the flags differ


def test_03_mutation_references_are_reproduced_and_differ_from_the_implementation(
    fx03: dict[str, Any],
) -> None:
    for security in fx03["securities"]:
        result = run(fx03, security, "F1", FROZEN_GAP)
        for reference in security["mutation_references"]:
            name = reference["name"]
            if name == "stale_or_carried_bars_counted_as_valid_zero_returns":
                returns = slot_returns(fx03, security, 1, 252, flags_matter=False)
                assert len(returns) == reference["wrong_valid_observation_count"] == 252
                wrong = annualised(returns)
                node = reference["wrong_vol"]
                assert wrong == (frac(node) if "fraction" in node else square(node))
                if result.status is LowVolStatus.ELIGIBLE:  # S005 at gap 5
                    assert result.variance_annualised != wrong
                else:  # S002 and S004: the wrong implementation would have given them a vol
                    assert result.variance_annualised is None
                    assert result.valid_observation_count != 252
            else:
                assert name == "genuine_zero_returns_dropped_as_if_missing"
                kept = [r for r in slot_returns(fx03, security, 1, 252) if r != 0]
                assert len(kept) == reference["wrong_valid_observation_count"]
                assert result.valid_observation_count == 252  # zeros are valid observations
                if security["id"] == "S001":
                    assert kept == []  # all-zero returns dropped: 0 observations, wrongly excluded
                    assert result.status is LowVolStatus.ELIGIBLE
                else:
                    assert annualised(kept) == square(reference["wrong_vol"])
                    assert result.variance_annualised != annualised(kept)


# =========================================================================== fixture 04


@pytest.fixture(scope="module")
def fx04() -> dict[str, Any]:
    return _load("04_forward_leakage_trap.yaml")


class GuardedMapping(Mapping[date, CloseObservation]):
    """Fails the test on any lookup after the formation close, any iteration and any ``len``."""

    def __init__(self, data: Mapping[date, CloseObservation], cutoff: date) -> None:
        self._data = data
        self._cutoff = cutoff
        self.lookups: list[date] = []

    def __getitem__(self, key: date) -> CloseObservation:
        assert key <= self._cutoff, f"LOOK-AHEAD: {key} is after the formation close {self._cutoff}"
        self.lookups.append(key)
        return self._data[key]

    def __iter__(self) -> Any:
        raise AssertionError("the observation mapping must never be iterated")

    def __len__(self) -> int:
        raise AssertionError("the observation mapping must never be measured")


def test_04_forward_vol_leakage_trap_calm_equals_wild_at_f1(fx04: dict[str, Any]) -> None:
    calm, wild = fx04["variants"]
    assert calm["closes"][:254] == wild["closes"][:254]  # identical to the formation close j = 252
    assert calm["closes"][254:] != wild["closes"][254:]  # and different after it
    expected = fx04["expected"]["F1"]
    assert expected["calm_equals_wild"] is True
    results = {}
    for name, variant in (("calm", calm), ("wild", wild)):
        guarded = GuardedMapping(observations(fx04, variant), F1)
        results[name] = run(fx04, variant, "F1", FROZEN_GAP, mapping=guarded)
        assert_matches(results[name], expected[name])
        assert max(guarded.lookups) == F1  # the formation close is read, nothing after it
        assert len(guarded.lookups) == 253
    assert results["calm"] == results["wild"]  # the future cannot change the signal at all


def test_04_at_f2_the_former_future_is_past_information_and_differs(fx04: dict[str, Any]) -> None:
    calm, wild = fx04["variants"]
    expected = fx04["expected"]["F2"]
    assert expected["calm_differs_from_wild"] is True
    results = {}
    for name, variant in (("calm", calm), ("wild", wild)):
        results[name] = run(fx04, variant, "F2", FROZEN_GAP)
        assert_matches(results[name], expected[name])
    assert results["calm"].variance_sample != results["wild"].variance_sample


def test_04_mutation_references_are_reproduced_and_differ_from_the_implementation(
    fx04: dict[str, Any],
) -> None:
    calm, wild = fx04["variants"]
    f1_result = run(fx04, calm, "F1", FROZEN_GAP)
    mutations = fx04["mutation_references"]
    # window ending at t-1 (the formation close excluded by mistake): slots j = 0..251
    lagged = mutations["window_ending_at_t_minus_1_formation_close_excluded"]
    for variant in (calm, wild):
        wrong = annualised(slot_returns(fx04, variant, 0, 251))
        assert wrong == square(lagged["vol"])
        assert wrong != f1_result.variance_annualised
    # window shifted forward onto the future (j = 21..272 evaluated at F1): a leak
    shifted = mutations["window_shifted_forward_onto_future"]
    leaked = {}
    for name, variant in (("calm", calm), ("wild", wild)):
        leaked[name] = annualised(slot_returns(fx04, variant, 21, 272))
        assert leaked[name] == square(shifted[name]["vol"])
        assert leaked[name] != f1_result.variance_annualised
    assert leaked["calm"] != leaked["wild"]  # any calm/wild difference at F1 would be a leak


# =========================================================================== fixture 05


@pytest.fixture(scope="module")
def fx05() -> dict[str, Any]:
    return _load("05_ranking.yaml")


def eligible_result(security_id: str, vol: Fraction) -> LowVolResult:
    """A ranked name whose vol is an exact input: variance = vol^2 / 252, a full valid window."""
    variance = vol * vol / 252
    return LowVolResult(
        security_id=security_id,
        formation_session=F1,
        anchor_session=_date("2023-01-30"),
        first_return_session=_date("2023-01-31"),
        max_gap_sessions=FROZEN_GAP,
        status=LowVolStatus.ELIGIBLE,
        reason_code=None,
        details=(),
        valid_observation_count=252,
        invalid_return_count=0,
        gap_runs=(),
        longest_gap_sessions=0,
        mean_return=Fraction(0),
        sum_squared_deviations=variance * 251,
        variance_sample=variance,
    )


def excluded_results() -> dict[str, LowVolResult]:
    """S101 (terminal event), S102 (239 valid), S103 (gap 6): real inputs of fixtures 06 and 02."""
    fx02, fx06 = _load("02_obs_boundary.yaml"), _load("06_terminal_event.yaml")
    sources = {
        "S101": (fx06, next(s for s in fx06["securities"] if s["id"] == "S002")),
        "S102": (fx02, next(s for s in fx02["securities"] if s["id"] == "S002")),
        "S103": (fx02, next(s for s in fx02["securities"] if s["id"] == "S006")),
        "S050": (fx02, next(s for s in fx02["securities"] if s["id"] == "S002")),
    }
    return {
        name: compute_lowvol(
            name,
            observations(fx, security),
            F1,
            max_gap_sessions=FROZEN_GAP,
            price_basis=BASIS,
            terminal_events=terminal_events(security),
        )
        for name, (fx, security) in sources.items()
    }


def vols(fx05: Mapping[str, Any]) -> dict[str, Fraction]:
    return {row["id"]: frac(row["vol"]) for row in fx05["eligible"]}


def results_for(
    fx05: Mapping[str, Any], *, extra_excluded: tuple[str, ...] = ()
) -> list[LowVolResult]:
    bad = excluded_results()
    replaced = set(extra_excluded)
    out = [eligible_result(n, v) for n, v in vols(fx05).items() if n not in replaced]
    out += [bad[n] for n in ("S101", "S102", "S103")]
    out += [dataclasses.replace(bad["S050"], security_id=n) for n in sorted(replaced)]
    return out


def form05(results: list[LowVolResult], order: str) -> LowVolFormation:
    ids = [r.security_id for r in results]
    if order == "ascending":
        ordered = sorted(ids)
    elif order == "descending":
        ordered = sorted(ids, reverse=True)
    else:
        ordered = list(ids)
        random.Random("wp10-fixture-05").shuffle(ordered)  # noqa: S311 - fixed seed, test data
    by_id = {r.security_id: r for r in results}
    return form_lowvol_portfolio_from_results(
        [by_id[n] for n in ordered],
        ordered,
        FORMATION_MONTH["F1"],
        max_gap_sessions=FROZEN_GAP,
        synthetic=True,
    )


ORDERS = ("ascending", "descending", "shuffled")


def test_05_inputs_are_what_the_fixture_says(fx05: dict[str, Any]) -> None:
    assert len(fx05["eligible"]) == fx05["eligible_count"] == 100
    assert fx05["universe_count"] == 103
    assert [r["pos"] for r in fx05["eligible"]] == list(range(1, 101))


@pytest.mark.parametrize("order", ORDERS)
def test_05_counts_exclusions_and_available_rebalance(fx05: dict[str, Any], order: str) -> None:
    outcome = form05(results_for(fx05), order)
    assert outcome.universe_count == fx05["universe_count"]
    assert outcome.eligible_count == fx05["eligible_count"]
    assert outcome.fraction_excluded == frac(fx05["fraction_excluded"])
    assert outcome.post_screen_count == 103
    by_id = {r.security_id: r for r in outcome.signal_exclusions}
    assert sorted(by_id) == [e["id"] for e in fx05["excluded"]]
    for expected in fx05["excluded"]:
        result = by_id[expected["id"]]
        assert result.reason_code is not None
        assert result.reason_code.value == expected["reason_code"]
        assert [d.value for d in result.details] == expected["details"]
        assert expected["vol"] is None
        assert result.vol_annualised_float is None  # never 0
        if "valid_observation_count" in expected:
            assert result.valid_observation_count == expected["valid_observation_count"]
        if "longest_gap_sessions" in expected:
            assert result.longest_gap_sessions == expected["longest_gap_sessions"]
    rebalance = outcome.rebalance
    assert rebalance.status.value == "available"
    assert rebalance.leg_size == fx05["expected"]["k"] == 20


@pytest.mark.parametrize("order", ORDERS)
def test_05_full_ranking_order_ties_and_signs(fx05: dict[str, Any], order: str) -> None:
    ranking = form05(results_for(fx05), order).rebalance.ranking
    assert [r.id for r in ranking] == [row["id"] for row in fx05["eligible"]]
    assert [r.position for r in ranking] == [row["pos"] for row in fx05["eligible"]]
    legs = {"long_low_vol": "winner", "middle": "middle", "short_high_vol": "loser"}
    assert [r.leg.value for r in ranking] == [legs[row["leg"]] for row in fx05["eligible"]]
    by_id = vols(fx05)
    for ranked in ranking:
        # signal = -vol^2/252 on the exact path: the order of -vol (never of float vols)
        assert ranked.signal == -(by_id[ranked.id] ** 2) / 252
    for group in fx05["tie_groups"]:
        positions = dict(group["assignment"])
        assert {r.id: r.position for r in ranking if r.id in group["ids"]} == positions
        assert group["ids"] == sorted(group["ids"])  # ties by id ascending


@pytest.mark.parametrize("order", ORDERS)
def test_05_legs_boundary_ties_and_weights(fx05: dict[str, Any], order: str) -> None:
    rebalance = form05(results_for(fx05), order).rebalance
    expected = fx05["expected"]
    assert list(rebalance.winners or ()) == expected["long_low_vol_in_ranking_order"]
    assert list(rebalance.losers or ()) == expected["short_high_vol_in_ranking_order"]
    resolution = fx05["tie_resolution"]
    assert resolution["in_long_leg"] == [
        i for i in resolution["long_boundary_group_ids"] if i in (rebalance.winners or ())
    ]
    assert resolution["out_of_long_leg"] == [
        i for i in resolution["long_boundary_group_ids"] if i not in (rebalance.winners or ())
    ]
    assert resolution["in_short_leg"] == [
        i for i in resolution["short_boundary_group_ids"] if i in (rebalance.losers or ())
    ]
    assert resolution["out_of_short_leg"] == [
        i for i in resolution["short_boundary_group_ids"] if i not in (rebalance.losers or ())
    ]
    economic = rebalance.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = rebalance.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    weights = expected["weights"]
    assert economic.winner_weight == frac(weights["economic_factor_spread"]["long_weight"])
    assert economic.loser_weight == frac(weights["economic_factor_spread"]["short_weight"])
    assert economic.gross_exposure == weights["economic_factor_spread"]["gross_exposure"]
    assert funded.winner_weight == frac(weights["funded_research_portfolio"]["long_weight"])
    assert funded.loser_weight == frac(weights["funded_research_portfolio"]["short_weight"])
    assert funded.gross_exposure == weights["funded_research_portfolio"]["gross_exposure"]
    assert expected["middle_count"] == 100 - 2 * rebalance.leg_size


def test_05_availability_cases(fx05: dict[str, Any]) -> None:
    cases = {c["id"]: c for c in fx05["availability_cases"]}
    available = cases["N100_available"]
    outcome = form05(results_for(fx05), "shuffled")
    assert outcome.universe_count == available["universe_count"]
    assert outcome.eligible_count == available["eligible_count"]
    assert outcome.fraction_excluded == frac(available["fraction_excluded"])
    assert list(outcome.rebalance.winners or ()) == available["expected"]["long_low_vol"]
    assert list(outcome.rebalance.losers or ()) == available["expected"]["short_high_vol"]
    unavailable = cases["N99_unavailable_after_one_more_exclusion"]
    extra = tuple(e["id"] for e in unavailable["additional_excluded"])
    worse = form05(results_for(fx05, extra_excluded=extra), "descending")
    assert worse.universe_count == unavailable["universe_count"]
    assert worse.eligible_count == unavailable["eligible_count"] == 99
    assert worse.fraction_excluded == frac(unavailable["fraction_excluded"])
    rebalance = worse.rebalance
    expected = unavailable["expected"]
    assert rebalance.status.value == expected["status"]
    assert rebalance.reason_code is not None
    assert rebalance.reason_code.value == expected["reason_code"]
    assert [d.value for d in rebalance.details] == expected["details"]
    assert rebalance.leg_size == unavailable["k_floor_0_2_N"] == 19
    assert rebalance.winners is None
    assert rebalance.losers is None
    assert expected["weights"] is None
    assert worse.signal_exclusions_by_reason[MissingReason.NO_TRADE] == 2  # S102 and S050
    with pytest.raises(FactorError) as excinfo:  # no target is invented (U1)
        worse.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
    assert excinfo.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_05_a_wp8_gate_changes_nothing_but_the_record(fx05: dict[str, Any]) -> None:
    """D54 (review M1, m5): the production gate (an empty one: the screens were applied and nothing
    failed) gives the fixture's legs, records the spec hash it was given, and a gate of another
    date or universe is refused; the synthetic formation differs only in the record."""
    results = results_for(fx05)
    by_id = {r.security_id: r for r in results}
    ids = sorted(by_id)
    spec_hash = hashlib.sha256(b"calibration spec stand-in for the WP10 fixture tests").hexdigest()
    month = FORMATION_MONTH["F1"]
    gate = Wp8Gate(F1, tuple(ids), {}, spec_hash)
    gated = form_lowvol_portfolio_from_results(
        [by_id[n] for n in ids], ids, month, max_gap_sessions=FROZEN_GAP, gate=gate
    )
    synthetic = form05(results, "ascending")
    assert gated.rebalance.ranking == synthetic.rebalance.ranking
    assert gated.rebalance.winners == synthetic.rebalance.winners
    assert (gated.wp8_screens_applied, gated.calibration_spec_sha256) == (True, spec_hash)
    assert (synthetic.wp8_screens_applied, synthetic.calibration_spec_sha256) == (False, None)
    frozen = gated.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)  # no synthetic flag needed
    assert frozen.calibration_spec_sha256 == spec_hash
    with pytest.raises(FactorError) as screened_only:  # the synthetic one needs the flag again
        synthetic.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert screened_only.value.code is FactorErrorCode.WP8_GATE_REQUIRED
    wrong_day = Wp8Gate(date(2024, 2, 29), tuple(ids), {}, spec_hash)
    with pytest.raises(FactorError) as caught:
        form_lowvol_portfolio_from_results(
            [by_id[n] for n in ids], ids, month, max_gap_sessions=FROZEN_GAP, gate=wrong_day
        )
    assert caught.value.code is FactorErrorCode.WP8_GATE_DATE_MISMATCH
    wrong_universe = Wp8Gate(F1, tuple(ids[:-1]), {}, spec_hash)
    with pytest.raises(FactorError) as caught2:
        form_lowvol_portfolio_from_results(
            [by_id[n] for n in ids], ids, month, max_gap_sessions=FROZEN_GAP, gate=wrong_universe
        )
    assert caught2.value.code is FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH


def test_05_frozen_targets_of_the_available_formation(fx05: dict[str, Any]) -> None:
    outcome = form05(results_for(fx05), "ascending")
    frozen = outcome.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
    assert frozen.decision_date == F1
    assert frozen.holding_month == FORMATION_MONTH["F1"] + 1
    assert fx05["formation"]["holding_month"] == "2024-02" == outcome.month_label()
    assert set(frozen.weights) == set(fx05["expected"]["long_low_vol_in_ranking_order"]) | set(
        fx05["expected"]["short_high_vol_in_ranking_order"]
    )


def _legs(order: list[str], k: int = 20) -> tuple[list[str], list[str]]:
    return order[:k], order[-k:]


def test_05_every_mutation_reference_is_reproduced_and_differs_from_the_implementation(
    fx05: dict[str, Any],
) -> None:
    by_id = vols(fx05)
    mutations = fx05["mutation_references"]
    implementation = form05(results_for(fx05), "shuffled").rebalance
    winners, losers = list(implementation.winners or ()), list(implementation.losers or ())

    flipped = sorted(by_id, key=lambda n: (-by_id[n], n))  # rank +vol: high risk long
    long_leg, short_leg = _legs(flipped)
    assert long_leg == mutations["sign_flipped_rank_plus_vol"]["long_leg_in_ranking_order"]
    assert short_leg == mutations["sign_flipped_rank_plus_vol"]["short_leg_in_ranking_order"]
    assert long_leg != winners
    assert set(long_leg).isdisjoint(winners)  # the legs are swapped (ties move one name)
    assert len(set(long_leg) & set(losers)) == 19

    id_descending = sorted(by_id, key=lambda n: (by_id[n], [-ord(c) for c in n]))
    long_leg, short_leg = _legs(id_descending)
    assert long_leg == mutations["ties_by_id_descending"]["long_leg_in_ranking_order"]
    assert short_leg == mutations["ties_by_id_descending"]["short_leg_in_ranking_order"]
    assert long_leg != winners
    assert short_leg != losers

    separately = sorted(by_id, key=lambda n: (-by_id[n], n))[
        :20
    ]  # short leg ranked from the bottom
    assert separately == mutations["short_leg_ranked_separately_from_the_bottom"]["short_leg"]
    assert set(separately) != set(losers)

    zero = mutations["missing_vol_treated_as_zero"]
    with_zeros = {**by_id, "S101": Fraction(0), "S102": Fraction(0), "S103": Fraction(0)}
    assert len(with_zeros) == zero["universe_with_zero_vols"] == 103
    order = sorted(with_zeros, key=lambda n: (with_zeros[n], n))
    k = len(with_zeros) // 5
    assert k == zero["k"] == 20
    long_leg, short_leg = _legs(order, k)
    assert long_leg == zero["long_leg_in_ranking_order"]
    assert short_leg == zero["short_leg_in_ranking_order"]
    assert long_leg != winners
    assert {"S101", "S102", "S103"} <= set(long_leg)
    assert not {"S101", "S102", "S103"} & set(winners)  # the implementation never ranks them
    assert frac(zero["fraction_excluded_reported"]) == 0
    assert implementation.eligible_count == 100


# =========================================================================== fixture 06


@pytest.fixture(scope="module")
def fx06() -> dict[str, Any]:
    return _load("06_terminal_event.yaml")


def test_06_every_case_at_both_gap_values_and_both_formations(fx06: dict[str, Any]) -> None:
    checked = 0
    for security in fx06["securities"]:
        for expected in security["expected"]:
            formation = expected["formation"]
            gap = expected["max_gap_sessions"]
            assert_matches(run(fx06, security, formation, gap), expected)
            checked += 1
    assert checked == 10  # S001..S003 at F1 x 2 gaps, S004 at F1 and F2 x 2 gaps


def test_06_terminal_rule_alone_decides_at_the_frozen_gap(fx06: dict[str, Any]) -> None:
    by_id = {s["id"]: s for s in fx06["securities"]}
    s002 = run(fx06, by_id["S002"], "F1", FROZEN_GAP)
    assert (s002.valid_observation_count, s002.longest_gap_sessions) == (
        248,
        4,
    )  # count and gap pass
    assert s002.status is LowVolStatus.EXCLUDED
    assert s002.reason_code is MissingReason.TERMINATED
    assert [d.value for d in s002.details] == ["UNRESOLVED_TERMINAL_EVENT"]
    without_event = compute_lowvol(
        "S002",
        observations(fx06, by_id["S002"]),
        F1,
        max_gap_sessions=FROZEN_GAP,
        price_basis=BASIS,
    )
    assert without_event.status is LowVolStatus.ELIGIBLE  # only the event excludes it
    s003 = run(fx06, by_id["S003"], "F1", FROZEN_GAP)
    assert (s003.valid_observation_count, s003.invalid_return_count) == (251, 1)
    assert s003.reason_code is MissingReason.TERMINATED


def test_06_event_after_the_formation_close_is_invisible_then_decisive(
    fx06: dict[str, Any],
) -> None:
    s004 = next(s for s in fx06["securities"] if s["id"] == "S004")
    event = s004["terminal_events"][0]
    assert event["known_by_formation_close"] is False
    guarded = GuardedMapping(observations(fx06, s004), F1)
    at_f1 = run(fx06, s004, "F1", FROZEN_GAP, mapping=guarded)
    assert at_f1.status is LowVolStatus.ELIGIBLE  # the leakage guard of terminal information
    control = run(fx06, next(s for s in fx06["securities"] if s["id"] == "S001"), "F1", FROZEN_GAP)
    assert at_f1.variance_sample == control.variance_sample
    at_f2 = run(fx06, s004, "F2", FROZEN_GAP)
    assert at_f2.status is LowVolStatus.EXCLUDED
    assert at_f2.reason_code is MissingReason.TERMINATED


def test_06_resolved_event_probe_is_not_silently_decided(fx06: dict[str, Any]) -> None:
    """S005 (U-L2): nothing is asserted by the fixture; the implementation refuses to choose."""
    probe = fx06["unspecified_probe"]
    assert probe["expected"]["status"] == "UNSPECIFIED_NOT_ASSERTED"
    with pytest.raises(FactorError) as excinfo:
        run(fx06, probe, "F1", FROZEN_GAP)
    assert excinfo.value.code is FactorErrorCode.UNSPECIFIED_RESOLVED_TERMINAL_EVENT
    diagnostics = probe["expected"]["literal_rule_diagnostics"]
    bare = compute_lowvol(  # the count and gap diagnostics of the literal rule, event not given
        "S005",
        observations(fx06, probe),
        F1,
        max_gap_sessions=FROZEN_GAP,
        price_basis=BASIS,
    )
    assert bare.valid_observation_count == diagnostics["valid_observation_count"]
    assert bare.longest_gap_sessions == diagnostics["longest_gap_sessions"]
