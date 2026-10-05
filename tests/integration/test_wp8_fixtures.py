"""WP8 universe and liquid diagnostic screen against the hand fixtures (independent oracle).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.34]).
2. Fixture 04: month-end sessions, the 60-session windows and the published closure lists against
   the production NYSE calendar.
3. Fixture 02: the price screen on the rebuilt raw close (21 cases) through the production
   ``reconstruct_raw_close``; the straddle outcome is D58 (excluded).
4. Fixture 03: the trailing 60-session median dollar volume (19 cases) on exact fractions.
5. Fixture 01: security-type declarations, identifier decisions (production ``build_identifier_map``
   on the fixture pair evidence), the quote condition, the financial flags.
6. Fixture 05: two formation dates, 137 securities: ``U``, ``N``, ``fraction_excluded``, breakdown,
   incidence, base exclusions, flags, the 100/20 rule, per-security rows; the straddle sensitivity.
7. Fixture 06: no back-fill and no hindsight.
8. Every mutation reference of the fixtures is reproduced by a deliberately wrong helper and shown
   to differ from what the implementation produces.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction``); nothing is loosened.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from collections.abc import Mapping
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.calendar import nyse
from aiquant.equity.universe import (
    DOLLAR_VOLUME_MINIMUM_USD,
    MonthUniverse,
    PriceEvidence,
    SecurityMonthInput,
    SecurityRecord,
    SessionQuote,
    build_month,
    decision_window,
    dollar_volume_screen,
    price_screen,
    rebalance_preview,
    window_from_rows,
)


def _load_world() -> Any:
    path = Path(__file__).resolve().parents[1] / "unit" / "equity" / "wp8_world.py"
    spec = importlib.util.spec_from_file_location("wp8_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp8_world"] = module
    spec.loader.exec_module(module)
    return module


W = _load_world()
FIXTURE_DIR: Path = W.FIXTURE_DIR
EXPECTED_FILES = (
    "01_security_types.yaml",
    "02_price_screen.yaml",
    "03_dollar_volume.yaml",
    "04_month_end_dates.yaml",
    "05_monthly_counts.yaml",
    "06_no_backfill.yaml",
    "SCHEMA.md",
    "verify_oracle.py",
)
frac = W.frac
d = W.d


# --------------------------------------------------------------------------- manifest guard
def test_manifest_guard_runs_first_and_matches() -> None:
    lines = (FIXTURE_DIR / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    listed = {}
    for line in lines:
        digest, name = line.split(maxsplit=1)
        listed[name.strip().lstrip("*")] = digest
    assert set(listed) == set(EXPECTED_FILES)
    on_disk = {p.name for p in FIXTURE_DIR.iterdir() if p.name != "MANIFEST.sha256"}
    assert on_disk == set(EXPECTED_FILES), "a fixture file was added or removed"
    for name, digest in listed.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest, name


# --------------------------------------------------------------------------- fixture 04
def test_fixture_04_month_ends_windows_and_closures() -> None:
    fx = W.load_fixture("04_month_end_dates.yaml")
    for entry in [*fx["month_ends"], *fx["probes"]]:
        year, month = (int(x) for x in entry["calendar_month"].split("-"))
        expected = d(entry["month_end_session"])
        assert nyse.last_session_of_month(year, month) == expected
        assert nyse.month_end_sessions(date(year, month, 1), expected)[-1] == expected
    for entry in fx["month_ends"]:
        end = d(entry["month_end_session"])
        window = decision_window(end)
        assert len(window) == 60
        assert window[-1] == end
        assert window[0] == d(entry["window_60"]["first_session"])
        assert nyse.next_session(end) == d(entry["next_session_for_reference"])
        closures = entry["window_60"]["closures_in_range"]
        weekdays = [
            window[0] + timedelta(days=k)
            for k in range((end - window[0]).days + 1)
            if (window[0] + timedelta(days=k)).weekday() < 5
        ]
        assert [x.isoformat() for x in weekdays if not nyse.is_session(x)] == closures
        assert len(weekdays) - len(closures) == 60
    for year, listed in fx["calendar"]["holidays_excluded"].items():
        days = [date(int(year), 1, 1) + timedelta(days=k) for k in range(366)]
        closed = [
            x.isoformat()
            for x in days
            if x.year == int(year) and x.weekday() < 5 and not nyse.is_session(x)
        ]
        assert closed == listed
    for session in fx["calendar"]["early_close_sessions"]:
        assert nyse.is_session(d(session))


# --------------------------------------------------------------------------- fixture 02
def _price_case_result(case: Mapping[str, Any]) -> tuple[PriceEvidence, Any]:
    close = frac(case["adjusted_close"]) if case.get("adjusted_close") is not None else None
    pc = W.PriceCase(
        case["id"],
        d(case["decision_date"]),
        close,
        W.split_specs(case["splits"]),
        bool(case["splits_not_assessable"]),
    )
    evidence = W.price_evidence_batch([pc])[case["id"]]
    return evidence, price_screen(evidence)


def _wrong_factor(case: Mapping[str, Any], factor: int) -> Any:
    return price_screen(PriceEvidence(frac(case["adjusted_close"]), factor, "ok"))


def _mutation_factor(case: Mapping[str, Any], name: str) -> int:
    specs = [s for s in W.split_specs(case["splits"]) if s.status == "accepted"]
    decision = d(case["decision_date"])

    def product(items: list[Any]) -> int:
        out = 1
        for s in items:
            out *= s.factor
        return out

    if name == "adjusted_level_only" or name == "later_splits_ignored":
        return 1
    if name == "all_splits_applied":
        return product(specs)
    if name == "split_on_decision_date_applied":
        return product(
            [s for s in specs if s.effective_date is not None and s.effective_date >= decision]
        )
    if name == "adjusted_level_fallback":
        return 1
    raise AssertionError(f"unknown mutation {name}")


PRICE_CASES = W.load_fixture("02_price_screen.yaml")["cases"]


@pytest.mark.parametrize("case", PRICE_CASES, ids=[c["id"] for c in PRICE_CASES])
def test_fixture_02_price_case(case: Mapping[str, Any]) -> None:
    exp = case["expected"]
    if case["id"] == "P21":
        # no usable quote on the decision session: outside U (B3), no price screen
        window = (None,) * 59 + (SessionQuote(None, 0, "no_trade", "zero_ohlc_zero_volume"),)
        item = SecurityMonthInput("Z021", None, None, None, window, W.DATA_START, None)
        month = build_month(
            d(case["decision_date"]), decision_window(d(case["decision_date"])), [item]
        )
        rec = month.records[0]
        assert rec.in_universe is exp["in_base_universe"] is False
        assert rec.base_exclusion_reason == exp["base_exclusion_reason"]
        assert rec.base_exclusion_data_reason is not None
        assert (
            rec.base_exclusion_data_reason.reason_code
            == exp["base_exclusion_data_reason"]["reason_code"]
        )
        assert rec.base_exclusion_data_reason.detail == exp["base_exclusion_data_reason"]["detail"]
        assert month.universe_count == 0
        return
    _, result = _price_case_result(case)
    assert result.status == exp["price_screen_status"]
    assert (result.raw_close_status == "ok") == (exp["raw_close_status"] == "ok")
    for key in ("cumulative_factor", "raw_close", "band", "band_low", "band_high"):
        got = {
            "cumulative_factor": result.cumulative_factor,
            "raw_close": result.raw_close,
            "band": result.band,
            "band_low": result.band_low,
            "band_high": result.band_high,
        }[key]
        if exp[key] is None:
            assert got is None, key
        else:
            assert got == frac(exp[key]), key
    if exp["raw_close_status"] == "unsupported":
        assert result.raw_close_missing is not None
        assert result.raw_close_missing.reason_code == exp["raw_close_missing"]["reason_code"]
        assert result.raw_close_missing.detail == exp["raw_close_missing"]["detail"]
    if exp["screen_outcome"] == "undecided":
        # D58: a straddling band is EXCLUDED with price_band_straddles_5usd
        assert exp["flags"] == ["price_band_straddles_5usd"]
        decided = exp["outcome_if_straddle_excluded"]
        assert result.exclusion_code == decided["exclusion_reason"] == "price_band_straddles_5usd"
        assert decided["screen_outcome"] == "excluded"
    else:
        assert result.exclusion_code == exp["exclusion_reason"]
        assert (result.exclusion_code is None) == (exp["screen_outcome"] == "eligible")
    # the unapplied splits are exactly the ones not dated strictly after the decision session
    if "splits_not_applied" in exp:
        applied = {
            s.effective_date
            for s in W.split_specs(case["splits"])
            if s.status == "accepted"
            and s.effective_date is not None
            and s.effective_date > d(case["decision_date"])
        }
        not_applied = {
            s.effective_date.isoformat()
            for s in W.split_specs(case["splits"])
            if s.effective_date is not None
            and s.effective_date not in applied
            and s.status == "accepted"
        }
        assert not_applied == set(exp["splits_not_applied"])


@pytest.mark.parametrize(
    "case",
    [c for c in PRICE_CASES if c.get("mutation_references")],
    ids=[c["id"] for c in PRICE_CASES if c.get("mutation_references")],
)
def test_fixture_02_mutations_are_wrong_and_detected(case: Mapping[str, Any]) -> None:
    _, correct = _price_case_result(case)
    for name, mutation in case["mutation_references"].items():
        wrong = _wrong_factor(case, _mutation_factor(case, name))
        value = mutation.get("raw_close") or mutation["value"]
        assert wrong.raw_close == frac(value), name
        if mutation.get("outcome_unchanged"):
            assert wrong.status == correct.status
            assert wrong.raw_close != correct.raw_close  # the raw close is still wrong
        else:
            assert wrong.status == mutation["status_if_applied"], name
            assert wrong.status != correct.status or wrong.exclusion_code != correct.exclusion_code
            assert mutation["wrong_screen_outcome"] != (
                "eligible" if correct.exclusion_code is None else "excluded"
            )


# --------------------------------------------------------------------------- fixture 03
DV_FIXTURE = W.load_fixture("03_dollar_volume.yaml")
DV_SESSIONS = [d(s) for s in DV_FIXTURE["window"]["sessions"]]
DV_CASES = DV_FIXTURE["cases"]


def _dv_quotes(case: Mapping[str, Any]) -> tuple[SessionQuote | None, ...]:
    series = case["series"]
    out: list[SessionQuote | None] = []
    for flag, close, volume in zip(series["flags"], series["close"], series["volume"], strict=True):
        if flag == ".":
            out.append(SessionQuote(frac(close), int(volume)))
        elif flag == "Z":
            out.append(
                SessionQuote(
                    None,
                    int(volume),
                    "no_trade" if int(volume) == 0 else "unknown",
                    "zero_ohlc_zero_volume"
                    if int(volume) == 0
                    else "zero_ohlc_with_positive_volume",
                )
            )
        else:
            assert flag == "A"
            out.append(None)
    return tuple(out)


def _dv_first_row(case: Mapping[str, Any]) -> date | None:
    if case.get("first_row_session"):
        return d(case["first_row_session"])
    flags = case["series"]["flags"]
    # a security that traded before the window (no leading absent run) has its first row earlier
    assert not flags.startswith("A")
    return DV_SESSIONS[0]


@pytest.mark.parametrize("case", DV_CASES, ids=[c["id"] for c in DV_CASES])
def test_fixture_03_dollar_volume_case(case: Mapping[str, Any]) -> None:
    exp = case["expected"]
    screen = dollar_volume_screen(
        _dv_quotes(case), DV_SESSIONS, first_row_session=_dv_first_row(case)
    )
    assert screen.n_usable == exp["n_usable"]
    assert screen.n_missing == exp["n_missing"]
    assert screen.status == exp["status"]
    expected_series = [None if v is None else Fraction(v) for v in exp["dollar_volume_by_session"]]
    assert list(screen.dollar_volume_by_session) == expected_series
    assert screen.exclusion_code == exp["exclusion_reason"]
    assert (screen.exclusion_code is None) == (exp["screen_outcome"] == "eligible")
    if exp["status"] == "available":
        assert screen.x30 == frac(exp["x30"])
        assert screen.x31 == frac(exp["x31"])
        assert screen.median == frac(exp["median"])
        assert screen.passes is exp["passes"]
        alt = exp["alternative_middle_values"]
        assert (screen.x30 >= DOLLAR_VOLUME_MINIMUM_USD) is alt["lower_x30_passes"]
        assert (screen.x31 >= DOLLAR_VOLUME_MINIMUM_USD) is alt["upper_x31_passes"]
        assert screen.passes is alt["mean_passes"]
    else:
        assert screen.median is None
        assert screen.passes is None
        got = [(m.session.isoformat(), m.reason_code, m.detail) for m in screen.missing_sessions]
        want = [(m["session"], m["reason_code"], m["detail"]) for m in exp["missing_sessions"]]
        assert got == want
    # rows outside the window are never read: the window built by key lookup ignores them
    rows = dict(zip(DV_SESSIONS, _dv_quotes(case), strict=True))
    for extra in case.get("extra_rows_outside_window", []):
        rows[d(extra["session"])] = SessionQuote(frac(extra["close"]), int(extra["volume"]))
    rebuilt = window_from_rows({k: v for k, v in rows.items() if v is not None}, DV_SESSIONS)
    again = dollar_volume_screen(rebuilt, DV_SESSIONS, first_row_session=_dv_first_row(case))
    assert again.median == screen.median
    assert again.status == screen.status


def _values(case: Mapping[str, Any]) -> list[Fraction]:
    return [
        frac(c) * int(v)
        for f, c, v in zip(
            case["series"]["flags"], case["series"]["close"], case["series"]["volume"], strict=True
        )
        if f == "."
    ]


def _mutated_value(case: Mapping[str, Any], name: str) -> Fraction:
    vals = _values(case)
    srt = sorted(vals)
    if name == "upper_middle_only":
        return srt[30]
    if name == "lower_middle_only":
        return srt[29]
    if name == "zero_volume_sessions_dropped":
        nz = sorted(v for v in vals if v != 0)
        mid = len(nz) // 2
        return (nz[mid - 1] + nz[mid]) / 2 if len(nz) % 2 == 0 else nz[mid]
    if name == "median_of_59_usable":
        mid = len(srt) // 2
        return srt[mid]  # 59 values: the single middle value
    if name == "zero_ohlc_counted_as_zero_dollar_volume":
        full = vals + [Fraction(0)] * (60 - len(vals))
        full.sort()
        return (full[29] + full[30]) / 2
    if name == "window_ends_at_next_session":
        extra = case["extra_rows_outside_window"][0]
        shifted = [*vals[1:], frac(extra["close"]) * int(extra["volume"])]
        shifted.sort()
        return (shifted[29] + shifted[30]) / 2
    if name == "window_excludes_decision_session":
        extra = case["extra_rows_outside_window"][0]
        shifted = [frac(extra["close"]) * int(extra["volume"]), *vals[:-1]]
        shifted.sort()
        return (shifted[29] + shifted[30]) / 2
    if name == "raw_close_times_adjusted_volume":
        raw_close = [frac(c) for c in case["raw_basis_cross_check"]["raw_basis_close"]]
        out = [rc * int(v) for rc, v in zip(raw_close, case["series"]["volume"], strict=True)]
        out.sort()
        return (out[29] + out[30]) / 2
    raise AssertionError(f"unknown mutation {name}")


@pytest.mark.parametrize(
    "case",
    [c for c in DV_CASES if c.get("mutation_references")],
    ids=[c["id"] for c in DV_CASES if c.get("mutation_references")],
)
def test_fixture_03_mutations_are_wrong_and_detected(case: Mapping[str, Any]) -> None:
    screen = dollar_volume_screen(
        _dv_quotes(case), DV_SESSIONS, first_row_session=_dv_first_row(case)
    )
    for name, mutation in case["mutation_references"].items():
        wrong = _mutated_value(case, name)
        assert wrong == frac(mutation["median"] if "median" in mutation else mutation["value"]), (
            name
        )
        wrong_status = "pass" if wrong >= DOLLAR_VOLUME_MINIMUM_USD else "fail"
        correct_pass = screen.exclusion_code is None
        if "status_if_applied" not in mutation:
            # the outcome happens to agree; the value is still wrong
            assert (wrong_status == "pass") == correct_pass, name
            assert wrong != screen.median, name
            continue
        assert wrong_status == mutation["status_if_applied"], name
        correct_outcome = "eligible" if correct_pass else "excluded"
        assert mutation["wrong_screen_outcome"] != correct_outcome, name
        assert (wrong_status == "pass") != correct_pass, name


# --------------------------------------------------------------------------- fixture 01
def _fx01_inputs(fx: Mapping[str, Any]) -> list[SecurityMonthInput]:
    attrs = {s["id"]: s for s in fx["securities"]}
    status = W.identifier_exclusions(attrs, fx["same_cik_pair_evidence"])
    decision = d(fx["parameters"]["decision_date"])
    out = []
    for s in fx["securities"]:
        quote = s["quote_at_decision"]
        window: list[SessionQuote | None] = [None] * 59
        if quote["status"] == "ok":
            window.append(SessionQuote(Fraction(10), 100000))
        elif quote["reason_code"] == "no_trade":
            window.append(SessionQuote(None, 0, "no_trade", "zero_ohlc_zero_volume"))
        else:
            window.append(None)
        evidence = None
        if window[-1] is not None and window[-1].is_usable:
            evidence = PriceEvidence(Fraction(10), 1, "ok")
        out.append(
            SecurityMonthInput(
                security_id=s["id"],
                type_exclusion=W.TYPE_CODE[s["security_type"]],
                identifier_exclusion=status[s["id"]],
                financial_class=s["financial_class"],
                window=tuple(window),
                first_row_session=d(s["first_quote"]),
                price=evidence,
            )
        )
    assert decision == d("2024-01-31")
    return out


def test_fixture_01_security_types_identifiers_and_quotes() -> None:
    fx = W.load_fixture("01_security_types.yaml")
    decision = d(fx["parameters"]["decision_date"])
    month = build_month(decision, decision_window(decision), _fx01_inputs(fx))
    records: dict[str, SecurityRecord] = {r.security_id: r for r in month.records}
    for exp in fx["expected"]:
        rec = records[exp["id"]]
        assert rec.in_universe is exp["in_base_universe"], exp["id"]
        assert rec.base_exclusion_reason == exp["base_exclusion_reason"], exp["id"]
        assert list(rec.all_failing_base_conditions) == exp["all_failing_base_conditions"], exp[
            "id"
        ]
        data = exp["base_exclusion_data_reason"]
        if data is None:
            assert rec.base_exclusion_data_reason is None
        else:
            assert rec.base_exclusion_data_reason is not None
            assert rec.base_exclusion_data_reason.reason_code == data["reason_code"], exp["id"]
            if data["reason_code"] == "no_trade":
                assert rec.base_exclusion_data_reason.detail == data["detail"]
        acc = exp["accounting_recipes"]
        if acc is None:
            assert rec.accounting_recipes_status is None
        else:
            assert rec.accounting_recipes_status == acc["status"], exp["id"]
            assert rec.accounting_recipes_reason == acc["reason"], exp["id"]
    summary = fx["summary"]
    members = sorted(r.security_id for r in month.records if r.in_universe)
    assert members == summary["in_base_universe_ids"]
    assert month.universe_count == summary["n_in_base_universe"]
    assert sum(month.base_exclusions_by_reason.values()) == summary["n_base_exclusions"]
    assert dict(month.base_exclusions_by_reason) == summary["base_exclusions_by_reason"]
    flags = summary["financial_flags_among_members"]
    assert {k: list(v) for k, v in month.financial_flags_in_universe.items()} == {
        "bank": flags["bank"],
        "insurer": flags["insurer"],
    }


# --------------------------------------------------------------------------- fixtures 05, 06
def _row_string(rec: SecurityRecord) -> str:
    if rec.in_universe:
        if rec.eligible:
            return "eligible"
        return "excluded:" + "+".join(rec.failing_reasons)
    if rec.base_exclusion_reason == "no_quote_on_formation_session":
        assert rec.base_exclusion_data_reason is not None
        return (
            f"not_in_U:no_quote_on_formation_session({rec.base_exclusion_data_reason.reason_code})"
        )
    return f"base_excluded:{rec.base_exclusion_reason}"


def _check_month(month: MonthUniverse, exp: Mapping[str, Any]) -> None:
    if "window_first_session" in exp:
        assert month.window_first_session == d(exp["window_first_session"])
    assert month.universe_count == exp["U_base_universe_count"]
    assert month.eligible_count == exp["N_eligible_count"]
    if "excluded_count" in exp:
        assert month.excluded_count == exp["excluded_count"]
    assert month.fraction_excluded == frac(exp["fraction_excluded"])
    assert dict(month.primary_reason_breakdown) == exp["primary_reason_breakdown"]
    assert (
        sum(month.primary_reason_breakdown.values()) == month.universe_count - month.eligible_count
    )
    if "incidence_by_reason" in exp:
        assert dict(month.incidence_by_reason) == exp["incidence_by_reason"]
    if "base_exclusions_by_reason" in exp:
        # fixture 05 lists the type and identifier exclusions here; the listing condition (B3) is
        # published as ``outside_U_no_quote_on_formation_session`` (checked below)
        no_quote = "no_quote_on_formation_session"
        by_reason = {k: v for k, v in month.base_exclusions_by_reason.items() if k != no_quote}
        assert by_reason == exp["base_exclusions_by_reason"]
        ids = {k: list(v) for k, v in month.base_exclusion_ids.items() if k != no_quote}
        assert ids == exp["base_exclusion_ids"]
        assert month.base_exclusions_by_reason.get(no_quote, 0) == len(
            exp["outside_U_no_quote_on_formation_session"]
        )
    got_outside = [{"id": i, "data_reason": r.reason_code} for i, r in month.outside_universe]
    assert got_outside == exp["outside_U_no_quote_on_formation_session"]
    if "financial_flags_in_U" in exp:
        assert {k: list(v) for k, v in month.financial_flags_in_universe.items()} == exp[
            "financial_flags_in_U"
        ]
        assert {k: list(v) for k, v in month.financial_flags_in_eligible.items()} == exp[
            "financial_flags_in_N"
        ]
    if "eligible_ids" in exp:
        assert list(month.eligible_ids) == sorted(exp["eligible_ids"])
        assert list(exp["eligible_ids"]) == sorted(exp["eligible_ids"])  # fixture order = id order
        got = {i: (p, list(f)) for i, p, f in month.excluded}
        want = {e["id"]: (e["primary_reason"], e["failing_reasons"]) for e in exp["excluded"]}
        assert got == want
    preview = rebalance_preview(month.eligible_count)
    avail = exp["rebalance_availability"]
    assert preview.status == avail["status"]
    assert list(preview.details) == avail["details"]
    assert preview.leg_size_floor_0_2_n == avail["k_floor_0_2_N"]
    assert preview.reason_code == avail.get("reason_code")


FX05 = W.load_fixture("05_monthly_counts.yaml")


def _fx05_month(label: str, extra_groups: list[Any] | None = None) -> tuple[MonthUniverse, Any]:
    groups = list(FX05["groups"]) + (extra_groups or [])
    attrs = {
        i: {**a, "first": a["first"], "last": a["last"]}
        for i, a in FX05["identifier_attributes"].items()
    }
    status = W.identifier_exclusions(attrs, FX05["same_cik_pair_evidence"])
    decision = d(FX05["parameters"]["months"][label])
    inputs = W.month_inputs(groups, decision, status)
    return build_month(decision, decision_window(decision), inputs), inputs


@pytest.mark.parametrize("label", ["A", "B"])
def test_fixture_05_month(label: str) -> None:
    month, _ = _fx05_month(label)
    exp = FX05["expected"][label]
    _check_month(month, exp)
    rows = {r.security_id: _row_string(r) for r in month.records}
    for row in FX05["security_rows"]:
        assert rows[row["id"]] == row[label], row["id"]
    assert set(rows) == {r["id"] for r in FX05["security_rows"]}
    for g in FX05["group_expectations"]:
        for member in g["ids"]:
            assert rows[member] == g[label], (g["group"], member)


def test_fixture_05_group_a_b_flip_cases_match_the_regimes() -> None:
    a, _ = _fx05_month("A")
    b, _ = _fx05_month("B")
    ra = {r.security_id: r for r in a.records}
    rb = {r.security_id: r for r in b.records}
    assert ra["Z092"].eligible  # passes at A ...
    assert not rb["Z092"].eligible  # ... fails at B
    assert not ra["Z095"].eligible
    assert rb["Z095"].eligible
    price_a, price_b = ra["Z109"].price, rb["Z109"].price
    assert price_a is not None
    assert price_b is not None
    assert price_a.raw_close == Fraction(8)  # split after A: raw = 4 x 2
    assert price_b.raw_close == Fraction(4)  # split before B: already post-split


def test_fixture_05_straddle_sensitivity_d58_and_the_alternative() -> None:
    sens = FX05["straddle_sensitivity"]
    month, _ = _fx05_month("A", [sens["added_group"]])
    excluded = sens["STRADDLE_EXCLUDED"]
    assert month.universe_count == excluded["U_base_universe_count"]
    assert month.eligible_count == excluded["N_eligible_count"]
    assert month.fraction_excluded == frac(excluded["fraction_excluded"])
    assert dict(month.primary_reason_breakdown) == excluded["primary_reason_breakdown"]
    # the other reading (U3 rejected by D58): straddling names counted as eligible
    straddlers = [r for r in month.records if r.failing_reasons == ("price_band_straddles_5usd",)]
    included = sens["STRADDLE_INCLUDED"]
    n_included = month.eligible_count + len(straddlers)
    assert n_included == included["N_eligible_count"]
    assert n_included != month.eligible_count
    assert Fraction(month.universe_count - n_included, month.universe_count) == frac(
        included["fraction_excluded"]
    )


FX06 = W.load_fixture("06_no_backfill.yaml")


@pytest.mark.parametrize("scenario", FX06["scenarios"], ids=[s["id"] for s in FX06["scenarios"]])
def test_fixture_06_no_backfill_and_no_hindsight(scenario: Mapping[str, Any]) -> None:
    decision = d(scenario["decision_date"])
    inputs = W.month_inputs(
        FX06["groups"], decision, {}, only=set(scenario["security_ids_explicit"])
    )
    month = build_month(decision, decision_window(decision), inputs)
    exp = scenario["expected"]
    _check_month(month, {**exp, "primary_reason_breakdown": exp["primary_reason_breakdown"]})
    assert month.eligible_count == exp["eligible_count_check"]
    later = {"Z101", "Z102", "Z103"}
    assert later.isdisjoint(month.eligible_ids) == (exp["later_listed_names_in_eligible_set"] == [])
    records = {r.security_id: r for r in month.records}
    if exp["terminated_later_name_status"] == "eligible":
        assert records["Z100"].eligible  # no hindsight exclusion of a later-terminated name
    else:
        assert not records["Z100"].in_universe
    for name, n_usable in exp.get("incomplete_sessions", {}).items():
        screen = records[name].dollar_volume
        assert screen is not None
        assert screen.n_usable == n_usable
    for name, mutation in scenario["mutation_references"].items():
        wrong_n = mutation["N"]
        wrong = rebalance_preview(wrong_n)
        assert wrong.status == mutation["status_if_applied"], name
        assert wrong.status != exp["rebalance_availability"]["status"], name
        if name == "backfill_with_later_listed_names":
            assert wrong_n == month.eligible_count + len(later)
        if name == "drop_names_that_terminate_later":
            assert wrong_n == month.eligible_count - 1
