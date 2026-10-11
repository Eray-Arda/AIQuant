"""Unit tests of the phase-2b report: encodings, the U21 statement and the no-headline rule."""

from __future__ import annotations

import json
from datetime import date
from fractions import Fraction
from types import MappingProxyType

import pytest

from aiquant.runs.numbers import decimal_text, sha256_text
from aiquant.runs.phase2b import (
    CONFIDENCE_LEVEL,
    MAX_FRACTION_CHARS,
    STATUS_COMPLETE,
    STATUS_UNAVAILABLE,
    AccountPlan,
    AccountStatistics,
    DailyRow,
    Drawdown,
    FactorMonthPlan,
    MonthlyReturn,
    Phase2bResult,
    RecordedRaise,
    SegmentStatistics,
    Sharpe,
    fraction_text_large,
    sharpe,
)
from aiquant.runs.report2b import (
    GROSS_REPORT,
    REPORT_SCHEMA,
    SEGMENT_COMBINATION,
    account_json,
    build_report,
    detail_frame,
    detail_rows,
    exact_number,
    render_markdown,
    segment_json,
    sqrt_number,
    summary_json,
)


def _plan(status_tag: str = "FUNDED_RESEARCH_PORTFOLIO") -> AccountPlan:
    months = (
        FactorMonthPlan(
            decision_date=date(2024, 2, 29),
            execution_session=date(2024, 3, 1),
            segment_tag=status_tag,
            available=True,
            eligible_count=100,
            leg_size=20,
            reason_code=None,
            details=(),
            weights={"A": Fraction(1, 40), "B": Fraction(-1, 40)},
            winner_weight=Fraction(1, 40),
            loser_weight=Fraction(-1, 40),
        ),
    )
    return AccountPlan(
        factor="momentum",
        label=status_tag,
        sessions=(date(2024, 2, 29), date(2024, 3, 1)),
        assets=("A", "B"),
        months=months,
    )


def _segment(segment_id: int = 1, tag: str = "FUNDED_RESEARCH_PORTFOLIO") -> SegmentStatistics:
    returns = [Fraction(1, 1000), Fraction(-1, 2000), Fraction(3, 1000)]
    return SegmentStatistics(
        segment_id=segment_id,
        tag=tag,
        labels=(tag, "cost_scenario"),
        opened_at_session="2024-03-01",
        closed_at_session=None,
        close_sessions=3,
        first_close_session="2024-03-01",
        last_close_session="2024-03-05",
        start_equity=Fraction(1_000_000),
        end_equity=Fraction(1_001_499, 1000),
        return_fraction=Fraction(1499, 1_000_000),
        costs_total=Fraction(1000),
        borrow_total=Fraction(5),
        traded_notional=Fraction(1_000_000),
        executions=1,
        retries=0,
        short_held_at_a_close=True,
        not_fully_flat=False,
        residual_exposure_closes=(),
        daily_observations=len(returns),
        daily_mean=Fraction(1, 1000),
        daily_sd=Fraction(1, 1000),
        daily_autocorrelation=Fraction(1, 10),
        worst_day=min(returns),
        worst_week=Fraction(-1, 1000),
        drawdown=Drawdown(
            amount_usd=Fraction(50),
            fraction_of_peak=Fraction(1, 20_000),
            peak_session="2024-03-01",
            trough_session="2024-03-04",
            peak_to_trough_sessions=2,
            recovery_sessions=None,
        ),
        sharpe=sharpe(returns),
        monthly=(
            MonthlyReturn(
                month="2024-03",
                sessions=3,
                first_session="2024-03-01",
                last_session="2024-03-05",
                complete=True,
                return_fraction=Fraction(1499, 1_000_000),
            ),
        ),
        closing_gross_exposure=Fraction(1),
        closing_net_exposure=Fraction(0),
        maximum_gross_exposure=Fraction(1),
        long_contribution=Fraction(7),
        short_contribution=Fraction(-3),
        dividends_total=Fraction(2),
    )


def _daily() -> tuple[DailyRow, ...]:
    return (
        DailyRow(
            session="2024-03-01",
            segment_id=1,
            segment_tag="FUNDED_RESEARCH_PORTFOLIO",
            equity=Fraction(999_000),
            cash=Fraction(-1_000),
            net_market_value=Fraction(1_000_000),
            gross_market_value=Fraction(4_000_000),
            short_notional=Fraction(500_000),
            borrow_accrued=Fraction(5),
            period_return=Fraction(-1, 1000),
            is_execution=True,
            execution_kind="decision",
            costs=Fraction(1000),
            traded_notional=Fraction(1_000_000),
        ),
    )


def _statistics(*, status: str = STATUS_COMPLETE) -> AccountStatistics:
    plan = _plan()
    complete = status == STATUS_COMPLETE
    return AccountStatistics(
        plan=plan,
        multiplier=2,
        recovery_fraction=Fraction(7, 10),
        status=status,
        labels=("cost_scenario",),
        precision="exact",
        identical_by_construction=False,
        sessions_published=1 if complete else 0,
        final_equity=Fraction(1_001_499, 1000) if complete else None,
        final_cash=Fraction(1_000) if complete else None,
        total_costs=Fraction(1000),
        total_borrow=Fraction(5),
        total_traded_notional=Fraction(1_000_000),
        total_dividends=Fraction(2),
        executions=1,
        retries=0,
        corporate_actions=MappingProxyType({"dividend": 1}),
        # D123(a): the account report publishes the disposition of a flat-window corporate action.
        corporate_action_dispositions=(
            MappingProxyType({"recorded_inert_zero_position": 1})
            if complete
            else MappingProxyType({})
        ),
        segments=(_segment(),) if complete else (),
        daily_series_sha256="sha256:" + "ab" * 32,
        daily=_daily() if complete else (),
        continuity=MappingProxyType(
            {
                "first_segment_start_equity": Fraction(1_000_000),
                "final_equity": Fraction(1_001_499, 1000),
                "account_return_from_equities": Fraction(1499, 1_000_000),
                "account_return_from_segment_chain": Fraction(1499, 1_000_000),
                "agrees": True,
            }
        ),
        ledger_residual_max_abs=Fraction(0),
        metadata=MappingProxyType({"precision": "exact", "inexact_operations": 0}),
        raises=(),
    )


def _replace(statistics: AccountStatistics, **changes: object) -> AccountStatistics:
    """A copy of ``statistics`` with the named fields replaced (a frozen dataclass)."""
    values = {field: getattr(statistics, field) for field in statistics.__dataclass_fields__}
    values.update(changes)
    return AccountStatistics(**values)  # type: ignore[arg-type]


def _result(
    *, status: str = STATUS_COMPLETE, raises: tuple[RecordedRaise, ...] = ()
) -> Phase2bResult:
    statistics = _replace(_statistics(status=status), raises=raises)
    return Phase2bResult(
        spec_sha256="f" * 64,
        spec_status="FROZEN_v2",
        export_first_date=date(2024, 2, 29),
        export_last_date=date(2024, 3, 1),
        decision_dates=(date(2024, 2, 29),),
        accounts=(statistics,),
        plans=(_plan(),),
        phases=("phase1_legs", "account_plans", "engine_accounts", "statistics"),
    )


# --------------------------------------------------------------------------- encodings
def test_exact_number_short_and_long() -> None:
    short = exact_number(Fraction(1, 40))
    assert short == {"fraction": "1/40", "decimal": "0.025", "decimal_is_exact": True}
    assert exact_number(None) is None
    long_value = Fraction(2**521 - 1, 3**200)
    node = exact_number(long_value)
    assert "fraction" not in node
    assert node["fraction_chars"] > MAX_FRACTION_CHARS
    assert node["fraction_sha256"] == sha256_text(fraction_text_large(long_value))
    assert node["decimal"] == decimal_text(long_value)[0]


def test_exact_number_without_a_limit() -> None:
    node = exact_number(Fraction(5, 2), None)
    assert node == {"fraction": "5/2", "decimal": "2.5", "decimal_is_exact": True}


def test_sqrt_number_of_a_perfect_square_and_of_a_long_square() -> None:
    assert sqrt_number(Fraction(9, 4)) == {
        "fraction": "3/2",
        "decimal": "1.5",
        "decimal_is_exact": True,
    }
    irrational = sqrt_number(Fraction(2))
    assert irrational["decimal"].startswith("1.4142135")
    assert irrational["decimal_significant_digits"] == 25
    assert irrational["exact_square"] == "2"
    huge = sqrt_number(Fraction((2**521 - 1) ** 2 + 1, 3))
    assert "exact_square" not in huge
    assert huge["exact_square_chars"] > MAX_FRACTION_CHARS
    assert huge["exact_square_sha256"]


def test_sqrt_number_rejects_a_negative_square() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        sqrt_number(Fraction(-1))


def test_segment_json_sharpe_and_interval() -> None:
    node = segment_json(_segment())
    assert node["segment_id"] == 1
    assert node["cumulative_equity"] == node["end_equity"]
    assert node["maximum_drawdown"]["recovery_sessions"] is None
    sharpe_node = node["sharpe"]
    assert sharpe_node["observations"] == 3
    assert sharpe_node["annualised"]["decimal"]
    assert sharpe_node["standard_error"]["exact_square"]
    assert sharpe_node["interval_low_decimal"]
    assert sharpe_node["interval_high_decimal"]
    assert sharpe_node["interval_method"].startswith("normal approximation")
    assert sharpe_node["confidence_level"]["fraction"] == fraction_text_large(CONFIDENCE_LEVEL)
    assert node["daily"]["autocorrelation_lag_1"]["fraction"] == "1/10"
    assert node["turnover"]["traded_notional"]["fraction"] == "1000000"
    assert "U21" in node["turnover"]["per_execution_ratio"]
    assert node["funding"]["borrow"]["fraction"] == "5"
    assert node["contributions"]["long"]["fraction"] == "7"
    assert node["monthly_returns"][0]["complete"] is True
    assert node["labels"] == ["FUNDED_RESEARCH_PORTFOLIO", "cost_scenario"]


def test_segment_json_of_an_undefined_statistic() -> None:
    segment = _segment()
    undefined = SegmentStatistics(
        **{
            **{field: getattr(segment, field) for field in segment.__dataclass_fields__},
            "daily_observations": 0,
            "daily_mean": None,
            "daily_sd": None,
            "daily_autocorrelation": None,
            "worst_day": None,
            "worst_week": None,
            "drawdown": None,
            "monthly": (),
            "sharpe": Sharpe(
                observations=0,
                mean_daily=None,
                sd_daily=None,
                annualised_mean=None,
                annualised_volatility_square=None,
                annualised_square=None,
                standard_error_square=None,
                confidence_level=CONFIDENCE_LEVEL,
                z=Fraction(2),
                reason="no_observations",
            ),
        }
    )
    node = segment_json(undefined)
    assert node["maximum_drawdown"] is None
    assert node["daily"]["mean"] is None
    assert node["daily"]["worst_week"] is None
    assert node["daily"]["autocorrelation_lag_1"] is None
    assert node["sharpe"]["annualised"] is None
    assert node["sharpe"]["reason"] == "no_observations"
    assert node["monthly_returns"] == []


# --------------------------------------------------------------------------- the account entry
def test_account_json_carries_no_headline_and_no_combined_statistic() -> None:
    node = account_json(_statistics())
    assert node["recovery_variant"]["is_headline"] is False
    assert node["cost_scenario"]["key"] == "2x"
    assert node["path"] == "NEXT_OPEN_EXECUTION"
    assert node["account"]["segment_count"] == 1
    assert node["account"]["ledger_identity"]["max_abs_residual"]["fraction"] == "0"
    assert node["account"]["continuity"]["agrees"] is True
    assert "only" in node["account"]["note"]
    assert node["engine_raises"] == []
    assert "sharpe" not in node["account"]


def test_account_json_of_an_unavailable_run() -> None:
    node = account_json(_statistics(status=STATUS_UNAVAILABLE))
    assert node["status"] == STATUS_UNAVAILABLE
    assert node["account"]["final_equity"] is None
    assert node["segments"] == []
    # an unavailable run has no event log, so it records no disposition either (D123(a))
    assert node["account"]["corporate_action_dispositions"] == {}


def test_account_json_publishes_the_corporate_action_dispositions() -> None:
    """D123(a): the run-report record of a flat-window corporate action's disposition (the name
    is the fixture author's PROPOSED default, user review pending)."""
    node = account_json(_statistics())
    assert node["account"]["corporate_action_dispositions"] == {"recorded_inert_zero_position": 1}


def test_account_json_reports_the_recorded_raises() -> None:
    recorded = RecordedRaise(
        code="U26_NEW_DECISION_AT_PENDING_RETRY",
        session="2024-05-02",
        decision_date="2024-05-01",
        message="a new decision at a pending retry (U26, D74)",
        factor="momentum",
        label="FUNDED_RESEARCH_PORTFOLIO",
        multiplier=1,
        recovery_fraction=Fraction(1),
        affected_assets=("STL1", "W15"),
    )
    node = account_json(_replace(_statistics(), raises=(recorded,)))
    assert node["engine_raises"][0]["code"] == "U26_NEW_DECISION_AT_PENDING_RETRY"
    assert node["engine_raises"][0]["affected_asset_count"] == 2
    assert node["engine_raises"][0]["affected_assets"] == ["STL1", "W15"]


# --------------------------------------------------------------------------- the document
def test_build_report_document() -> None:
    report = build_report(_result(), {"run_kind": "unit"})
    assert report["schema"] == REPORT_SCHEMA
    assert report["header"] == {"run_kind": "unit"}
    assert report["spec_status"] == "FROZEN_v2"
    assert report["decision_dates"] == ["2024-02-29"]
    assert report["segment_combination"] == SEGMENT_COMBINATION
    assert report["summary"]["headline_available"] is False
    assert report["summary"]["gross_results"] == GROSS_REPORT
    assert report["summary"]["unavailable_months"] == 0
    assert report["months"][0]["factor"] == "momentum"
    assert report["months"][0]["segment_tag"] == "FUNDED_RESEARCH_PORTFOLIO"


def test_summary_counts_the_raises_and_the_flat_segments() -> None:
    recorded = RecordedRaise(
        code="U23_CORPORATE_ACTION_IN_FLAT_SEGMENT",
        session=None,
        decision_date=None,
        message="a dividend inside a flat segment (U23)",
        factor="momentum",
        label="FUNDED_RESEARCH_PORTFOLIO",
        multiplier=1,
        recovery_fraction=Fraction(1),
        affected_assets=("DV1",),
    )
    result = _result(status=STATUS_UNAVAILABLE, raises=(recorded,))
    summary = summary_json(result)
    assert summary["runs"] == 1
    assert summary["complete_runs"] == 0
    assert summary["unavailable_runs"] == 1
    assert summary["engine_raises"]["total"] == 1
    assert summary["engine_raises"]["by_code"] == {"U23_CORPORATE_ACTION_IN_FLAT_SEGMENT": 1}
    assert summary["engine_raises"]["recorded_not_swallowed"] is True


def test_report_is_json_serialisable_without_floats() -> None:
    text = json.dumps(build_report(_result(), {"run_kind": "unit"}), sort_keys=True)
    assert "." in text
    payload = json.loads(text)
    assert _no_float(payload)


def _no_float(value: object) -> bool:
    if isinstance(value, float):
        return False
    if isinstance(value, dict):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_float(item) for item in value)
    return True


def test_render_markdown_of_an_unavailable_account() -> None:
    """Every undefined metric renders as ``n/a``, never as 0 (C22)."""
    result = _result(status=STATUS_UNAVAILABLE)
    text = render_markdown(build_report(result, {"run_kind": "unit"}))
    # no equity is invented for a refused run: the account row shows "n/a" and no segment
    assert "| unavailable | n/a | 0 |" in text
    segment_table = text.split("## Segments", 1)[1].split("## Recorded", 1)[0]
    assert segment_table.strip().endswith("|---|---|---|---|---|---|---|---|---|---|")
    account = account_json(_statistics(status=STATUS_UNAVAILABLE))
    assert account["account"]["final_equity"] is None
    assert account["segments"] == []


def test_quantize_of_a_zero_bound() -> None:
    """A zero interval bound renders as ``"0"``, not as a 25-digit zero."""
    from decimal import Decimal

    from aiquant.runs.report2b import _quantize

    assert _quantize(Decimal(0)) == "0"
    assert _quantize(Decimal("1.25")).startswith("1.25")


def test_md_number_of_an_undefined_value() -> None:
    from aiquant.runs.report2b import _md_number

    assert _md_number(None) == "n/a"
    assert _md_number({"decimal": "1.5"}) == "1.5"


def test_render_markdown_with_and_without_raises() -> None:
    first = render_markdown(build_report(_result(), {"run_kind": "unit"}))
    assert "# Runner phase 2b" in first
    assert "None: no U23/U26 case occurred in this run." in first
    assert "U21" in first
    recorded = RecordedRaise(
        code="U26_NEW_DECISION_AT_PENDING_RETRY",
        session="2024-05-02",
        decision_date="2024-05-01",
        message="a new decision at a pending retry (U26, D74)",
        factor="momentum",
        label="FUNDED_RESEARCH_PORTFOLIO",
        multiplier=1,
        recovery_fraction=Fraction(1),
        affected_assets=("STL1",),
    )
    second = render_markdown(build_report(_result(raises=(recorded,)), {"run_kind": "unit"}))
    assert "U26_NEW_DECISION_AT_PENDING_RETRY" in second
    assert second != first


# --------------------------------------------------------------------------- the detail frame
def test_detail_rows_and_frame() -> None:
    rows = detail_rows(_result())
    assert len(rows) == 1
    assert rows[0]["factor"] == "momentum"
    assert rows[0]["execution_kind"] == "decision"
    frame = detail_frame(_result())
    assert frame.height == 1
    assert frame["equity_decimal"][0] == "999000"
    assert frame["cost_multiplier"][0] == 2


def test_detail_frame_of_an_empty_run() -> None:
    frame = detail_frame(_result(status=STATUS_UNAVAILABLE))
    assert frame.height == 0
    assert "session" in frame.columns
    assert detail_rows(_result(status=STATUS_UNAVAILABLE)) == []


def test_detail_rows_are_sorted() -> None:
    row = _daily()[0]
    second = DailyRow(
        session="2024-03-04",
        segment_id=1,
        segment_tag="FUNDED_RESEARCH_PORTFOLIO",
        equity=Fraction(1),
        cash=Fraction(1),
        net_market_value=Fraction(0),
        gross_market_value=Fraction(0),
        short_notional=Fraction(0),
        borrow_accrued=Fraction(0),
        period_return=Fraction(0),
        is_execution=False,
        execution_kind=None,
        costs=Fraction(0),
        traded_notional=Fraction(0),
    )
    result = _result()
    account = result.accounts[0]
    extended = _replace(account, daily=(second, row))
    extended_result = Phase2bResult(
        spec_sha256=result.spec_sha256,
        spec_status=result.spec_status,
        export_first_date=result.export_first_date,
        export_last_date=result.export_last_date,
        decision_dates=result.decision_dates,
        accounts=(extended,),
        plans=result.plans,
        phases=result.phases,
    )
    sessions = [entry["session"] for entry in detail_rows(extended_result)]
    assert sessions == ["2024-03-01", "2024-03-04"]
