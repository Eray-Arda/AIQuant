"""Ledger identity, total-return helpers, canonical hash and the fixture-report CLI."""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.engine import fixture_report
from aiquant.engine.canonical import canonical_json, events_hash
from aiquant.engine.errors import DoubleCountedDividendError, LedgerIdentityError
from aiquant.engine.ledger import check_equity_balance, check_ledger_identity, ledger_residual
from aiquant.equity.returns import (
    guard_against_double_counted_dividend,
    split_adjusted_total_return,
    total_return,
    total_return_from_series,
)

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp3"
F = Fraction

# ------------------------------------------------------------------------------- ledger


def test_residual_is_zero_for_a_balanced_ledger_exact_and_float() -> None:
    assert ledger_residual(F(3), F(2), F(1), F(1), F(3)) == 0
    assert ledger_residual(3.0, 2.0, 1.0, 1.0, 3.0) == 0.0


def test_check_returns_residual_within_tolerance() -> None:
    residual = check_ledger_identity(
        context="x",
        equity_change=1.0 + 1e-12,
        dividends=0.0,
        costs=0.0,
        borrow=0.0,
        price_pnl=1.0,
        tolerance=1e-10,
    )
    assert abs(residual) <= 1e-10


def test_exact_identity_raises_on_any_residual() -> None:
    with pytest.raises(LedgerIdentityError, match="ledger identity failed at 2024-02-01"):
        check_ledger_identity(
            context="2024-02-01",
            equity_change=F(1),
            dividends=F(0),
            costs=F(0),
            borrow=F(0),
            price_pnl=F(1) + F(1, 10**30),
            tolerance=F(0),
        )


def test_negative_tolerance_rejected() -> None:
    with pytest.raises(ValueError, match="tolerance"):
        check_ledger_identity(
            context="x",
            equity_change=F(0),
            dividends=F(0),
            costs=F(0),
            borrow=F(0),
            price_pnl=F(0),
            tolerance=F(-1),
        )
    with pytest.raises(ValueError, match="tolerance"):
        check_equity_balance(
            context="x", equity=1.0, cash=1.0, market_value_sum=0.0, tolerance=-1.0
        )


def test_equity_balance() -> None:
    check_equity_balance(
        context="x", equity=F(10), cash=F(4), market_value_sum=F(6), tolerance=F(0)
    )
    with pytest.raises(LedgerIdentityError, match="equity balance failed"):
        check_equity_balance(
            context="x", equity=F(10), cash=F(4), market_value_sum=F(7), tolerance=F(0)
        )


# ------------------------------------------------------------------------------- returns


def test_total_return_matches_the_guide_formula_exactly() -> None:
    # fixture 05: (126 + 3) / 128 - 1
    assert total_return(F(128), F(126), F(3)) == F(1, 128)
    # short-side sign comes from the position, not the asset: fixture 05b asset return +1 percent
    assert total_return(F(100), F(99), F(2)) == F(1, 100)
    assert total_return(100.0, 99.0, 2.0) == pytest.approx(0.01)


def test_total_return_guards() -> None:
    with pytest.raises(ValueError, match="strictly positive"):
        total_return(F(0), F(1), F(0))
    with pytest.raises(ValueError, match="negative"):
        total_return(F(1), F(1), F(-1))
    with pytest.raises(ValueError, match="both"):
        total_return(F(1), F(1), F(0), shares_start=F(1))
    with pytest.raises(ValueError, match="share count changed"):
        total_return(F(1), F(1), F(0), shares_start=F(1), shares_end=F(2))
    assert total_return(F(2), F(3), F(0), shares_start=F(5), shares_end=F(5)) == F(1, 2)


def test_split_adjusted_return_is_zero_when_value_is_unchanged() -> None:
    # 2-for-1 split, raw price halves 100 -> 50: no economic change (fixture 04 shape)
    assert split_adjusted_total_return(F(100), F(50), F(2)) == 0
    assert split_adjusted_total_return(F(100), F(55), F(2)) == F(1, 10)
    with pytest.raises(ValueError, match="ratio"):
        split_adjusted_total_return(F(100), F(50), F(0))
    with pytest.raises(ValueError, match="prices"):
        split_adjusted_total_return(F(0), F(50), F(2))


def test_dividend_adjusted_series_plus_dividend_is_rejected() -> None:
    with pytest.raises(DoubleCountedDividendError) as excinfo:
        total_return_from_series("SEC_A", "dividend_adjusted", F(98), F(98), F(2))
    assert excinfo.value.code == "DOUBLE_COUNTED_DIVIDEND"
    # the correct combination: raw prices with the explicit dividend (fixture 13 counterpart)
    assert total_return_from_series("SEC_A", "raw", F(100), F(98), F(2)) == 0
    # a verified adjusted series with no explicit dividend is used as supplied
    assert total_return_from_series("SEC_A", "dividend_adjusted", F(98), F(98)) == 0
    assert total_return_from_series("SEC_A", "raw", F(100), F(110)) == F(1, 10)
    with pytest.raises(ValueError, match="prices"):
        total_return_from_series("SEC_A", "dividend_adjusted", F(0), F(98))
    guard_against_double_counted_dividend("SEC_A", "raw", True)
    guard_against_double_counted_dividend("SEC_A", "total_return", False)


# ------------------------------------------------------------------------------- canonical


def test_canonical_json_is_exact_sorted_and_rejects_floats() -> None:
    events = [{"b": F(3, 2), "a": [F(5), None, True, "x", 7], "c": {"z": F(-1, 3)}}]
    assert canonical_json(events) == '[{"a":["5",null,true,"x",7],"b":"3/2","c":{"z":"-1/3"}}]'
    assert events_hash(events) == hashlib.sha256(canonical_json(events).encode()).hexdigest()
    with pytest.raises(TypeError, match="floats"):
        canonical_json([{"x": 0.5}])


# ------------------------------------------------------------------------------- CLI


def test_fixture_report_is_reproducible_and_flags_the_rejected_fixture(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert fixture_report.main(["--fixture-dir", str(FIXTURE_DIR)]) == 0
    first = capsys.readouterr().out
    assert fixture_report.main(["--fixture-dir", str(FIXTURE_DIR)]) == 0
    second = capsys.readouterr().out
    assert first == second
    assert "13_double_counted_dividend_trap  REJECTED DOUBLE_COUNTED_DIVIDEND" in first
    assert first.strip().splitlines()[-1].startswith("OVERALL  ")
    assert "14_terminated_quote_without_event  REJECTED TERMINATED_WITHOUT_EVENT" in first
    assert "14b_terminated_quote_targeted_without_event  REJECTED TERMINATED_WITHOUT_EVENT" in first
    for name, code in (
        ("16a_reject_labelled_segment_net_nonzero", "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"),
        ("16b_reject_flat_segment_nonzero_target", "FLAT_SEGMENT_NONZERO_TARGET"),
        ("16c_reject_flat_segment_carries_label", "FLAT_SEGMENT_CARRIES_LABEL"),
    ):
        assert f"{name}  REJECTED {code}" in first
    # v1.3: the original 18 fixtures keep their own overall line next to the full-set one
    lines = first.strip().splitlines()
    assert lines[-2].startswith("OVERALL_LEGACY18  ")
    assert lines[-2].endswith("4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71")
    assert len(lines) == 26 + 2  # 26 fixtures (19 added, U5/D112), OVERALL_LEGACY18 and OVERALL


def test_fixture_report_fails_loudly_on_a_modified_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = tmp_path / "wp3"
    shutil.copytree(FIXTURE_DIR, copy)
    victim = copy / "01_cash_only.yaml"
    victim.write_text(victim.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    (copy / "99_extra.yaml").write_text("x: 1\n", encoding="utf-8")
    (copy / "02_one_asset.yaml").unlink()
    assert fixture_report.main(["--fixture-dir", str(copy)]) == 1
    err = capsys.readouterr().err
    assert "01_cash_only.yaml: SHA-256 differs" in err
    assert "99_extra.yaml: not listed" in err
    assert "02_one_asset.yaml: listed but missing" in err


def _copy_fixtures_with_edit(tmp_path: Path, name: str, old: str, new: str) -> Path:
    """Copy the fixtures, edit one, and regenerate MANIFEST so only the edit's effect remains."""
    copy = tmp_path / "wp3"
    shutil.copytree(FIXTURE_DIR, copy)
    victim = copy / f"{name}.yaml"
    text = victim.read_text(encoding="utf-8")
    assert text.count(old) == 1, (name, old)
    victim.write_text(text.replace(old, new), encoding="utf-8")
    lines = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}"
        for p in sorted(copy.glob("*.yaml"))
    ]
    (copy / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return copy


def test_fixture_report_is_clean_when_the_regenerated_manifest_matches(tmp_path: Path) -> None:
    """Control for the cases below: an unedited copy with a regenerated manifest passes."""
    copy = _copy_fixtures_with_edit(tmp_path, "05b_short_dividend_debit", "# WP3", "# WP3")
    assert fixture_report.main(["--fixture-dir", str(copy)]) == 0


@pytest.mark.parametrize(
    ("name", "old", "new", "problem"),
    [
        (
            "02_one_asset",
            "  cash_rate_daily: 0\n",
            "  cash_rate_daily: 0.1\n",
            "02_one_asset: expected outcome 'ok' but it was REJECTED U7_CASH_INTEREST",
        ),
        (
            "13_double_counted_dividend_trap",
            'price_basis: "dividend_adjusted"',
            'price_basis: "raw"',
            "13_double_counted_dividend_trap: expected outcome 'rejected'",
        ),
        (
            "14_terminated_quote_without_event",
            'error_code: "TERMINATED_WITHOUT_EVENT"',
            'error_code: "SOMETHING_ELSE"',
            "14_terminated_quote_without_event: rejected with TERMINATED_WITHOUT_EVENT, "
            "expected SOMETHING_ELSE",
        ),
        (
            "05b_short_dividend_debit",
            'labels: ["cost_scenario"]',
            "labels: []",
            "05b_short_dividend_debit: engine labels ['cost_scenario'] differ from the "
            "fixture's []",
        ),
        (
            "01_cash_only",
            'outcome: "ok"',
            'outcome: "perhaps"',
            "01_cash_only: expected.outcome must be 'ok' or 'rejected'",
        ),
    ],
)
def test_fixture_report_exits_non_zero_when_an_outcome_differs_from_the_fixture(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    old: str,
    new: str,
    problem: str,
) -> None:
    copy = _copy_fixtures_with_edit(tmp_path, name, old, new)
    assert fixture_report.main(["--fixture-dir", str(copy)]) == 1
    err = capsys.readouterr().err
    assert f"PROBLEM: {problem}" in err
    assert err.count("PROBLEM:") == 1  # nothing else is wrong: the manifest was regenerated


def test_fixture_report_runs_fixture_14_at_run_time_and_14b_at_load(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert fixture_report.main(["--fixture-dir", str(FIXTURE_DIR)]) == 0
    out = capsys.readouterr().out
    assert out.count("REJECTED TERMINATED_WITHOUT_EVENT") == 2


@pytest.mark.parametrize(
    ("name", "old", "new", "problem"),
    [
        ("02_one_asset", "schema_version: 1", "schema_version: [1", "cannot read the fixture"),
        (
            "13_double_counted_dividend_trap",
            'error_code: "DOUBLE_COUNTED_DIVIDEND"',
            "error_code: 5",
            "a rejected fixture needs expected.error_code",
        ),
        (
            "05b_short_dividend_debit",
            'labels: ["cost_scenario"]',
            'labels: "cost_scenario"',
            "labels must be a list of strings",
        ),
    ],
)
def test_fixture_report_flags_an_unreadable_expectation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    old: str,
    new: str,
    problem: str,
) -> None:
    copy = _copy_fixtures_with_edit(tmp_path, name, old, new)
    assert fixture_report.main(["--fixture-dir", str(copy)]) == 1
    assert f"PROBLEM: {name}: {problem}" in capsys.readouterr().err


def test_fixture_report_flags_a_ledger_failure_and_nondeterminism(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    only = tmp_path / "wp3"
    only.mkdir()
    for name in ("01_cash_only.yaml", "13_double_counted_dividend_trap.yaml"):
        shutil.copy(FIXTURE_DIR / name, only / name)
    lines = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in sorted(only.glob("*"))
    ]
    (only / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert fixture_report.run(only)[1] == []

    def broken(_scenario: object) -> object:
        raise LedgerIdentityError("residual 1 exceeds tolerance 0")

    monkeypatch.setattr(fixture_report, "simulate", broken)
    report, problems = fixture_report.run(only)
    assert "01_cash_only  LEDGER_IDENTITY_ERROR" in report
    assert any("01_cash_only: ledger identity failed" in p for p in problems)
    monkeypatch.undo()

    real = fixture_report._simulate_fixture
    calls: dict[str, int] = {}

    def flaky(path: Path) -> tuple[object, str | None]:
        calls[path.stem] = calls.get(path.stem, 0) + 1
        result, code = real(path)
        if calls[path.stem] % 2 == 0:  # the second run of every fixture differs
            if result is not None:
                return dataclasses.replace(result, events=result.events[:-1]), code
            return None, "DIFFERENT"
        return result, code

    monkeypatch.setattr(fixture_report, "_simulate_fixture", flaky)
    _report, problems = fixture_report.run(only)
    assert "01_cash_only: two runs produced different hashes" in problems
    assert (
        "13_double_counted_dividend_trap: two runs were rejected with different codes" in problems
    )
