"""The phase-2b account report: ``reports/runner/account_performance.{json,md}``.

The JSON is the committed aggregate of the account path (schema ``runner_phase2b_account_v1``):
sorted keys, no wall-clock time, no float, integers, strings and exact-number objects only. The
numbers use the runner's existing encodings (:mod:`aiquant.runs.numbers`): a computed non-count
number is ``{fraction, decimal, decimal_is_exact}``, a fraction longer than
:data:`aiquant.runs.phase2b.MAX_FRACTION_CHARS` characters is replaced by its length and SHA-256,
and an irrational square (the Sharpe ratio and its standard error) is published as its EXACT square
plus a 25-significant-digit decimal.

Two rules of the packet are structural, not cosmetic:

* **[G p.20] "Minimum result packet"** is published PER SEGMENT. ``U21`` of
  ``specs/wp3_conventions.md`` v1.3 (D73) leaves "how labelled segments of one account are combined
  for Sharpe, drawdown and turnover" UNRESOLVED, so no statistic combines segments: the account
  level publishes only the arithmetic facts of the continuous ledger (levels, totals, the session
  count and the digest of the daily series) and the report carries an explicit
  ``segment_combination`` block naming U21.
* **D55/D76: no headline selects a recovery variant.** Every variant is a peer entry with
  ``is_headline: false``, and the summary states ``headline_available: false``.

The per-session detail (gitignored, ``data/reports/runner/account_daily.parquet``) is built by
:func:`detail_frame`.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any, Final

import polars as pl

from aiquant.runs.numbers import (
    SQRT_SIGNIFICANT_DIGITS,
    decimal_text,
    sha256_text,
    sqrt_decimal_text,
)
from aiquant.runs.phase2b import (
    ACCOUNT_PATH_LABEL,
    MAX_FRACTION_CHARS,
    STATUS_COMPLETE,
    AccountStatistics,
    MonthlyReturn,
    Phase2bResult,
    SegmentStatistics,
    Sharpe,
    fraction_text_large,
)

__all__ = [
    "ACCOUNT_SCOPE",
    "DETAIL_SCHEMA",
    "LIMITATIONS",
    "REPORT_SCHEMA",
    "SEGMENT_COMBINATION",
    "account_json",
    "build_report",
    "detail_frame",
    "detail_rows",
    "exact_number",
    "render_markdown",
    "sqrt_number",
    "summary_json",
]

REPORT_SCHEMA: Final = "runner_phase2b_account_v1"
ACCOUNT_SCOPE: Final = (
    "the NEXT_OPEN_EXECUTION account path of one continuous segmented WP3 account per factor and "
    "portfolio label ([G p.8] execution at the next session's open with costs; D69)"
)
LIMITATIONS: Final = (
    "One continuous account per factor and label at 1x/2x/3x; the three D76 recovery variants are "
    "published side by side and no headline selects one (D55). U21 (how labelled segments of one "
    "account are combined for Sharpe, drawdown and turnover) is UNRESOLVED: every statistic is "
    "published per segment and no account-level combination is published. U23 (corporate actions "
    "and terminal events inside a flat segment, and the end-of-sample liquidation) is PARTIALLY "
    "RESOLVED (D123, conventions v1.5 C30): a ZERO position is recorded and economically inert "
    "(the split still reports its mark rebase) and the decision-to-fill interior case is "
    "attributed to the OLD segment's prior_close_to_open leg; a stale residual position, a held "
    "resolved terminal event and the end-of-sample liquidation stay UNRESOLVED and raise, and the "
    "raise is recorded, never resolved. U26 (b)(c)(d) are UNRESOLVED and "
    "would raise the same way. U-2 of the account fixture (no spec names an account-level GROSS "
    "series) is unresolved: no gross account series is published. The end-of-sample liquidation is "
    "reported separately and never folds into the last segment (D52)."
)
#: The U21 statement every report carries: segments are never combined here.
SEGMENT_COMBINATION: Final = {
    "status": "withheld",
    "unresolved": "U21",
    "reason": (
        "conventions v1.3 U21 (D73) leaves how labelled segments of one account are combined for "
        "Sharpe, drawdown and turnover UNDECIDED; every statistic of the [G p.20] packet is "
        "published per segment and the account level carries only the arithmetic facts of the "
        "continuous ledger, so nothing is combined"
    ),
    "segments_reported_separately": True,
}
#: The D49 gross-results sentence cannot be met by an account series (fixture SCHEMA U-2).
GROSS_REPORT: Final = {
    "reported_separately": False,
    "reason": (
        "D49 says gross results are always reported separately but names no account-level GROSS "
        "series; fixture SCHEMA U-2 leaves the naming unresolved. The D49 cost scenarios (1x/2x/"
        "3x) and the labelled academic ACADEMIC_CLOSE_TO_CLOSE_GROSS path are separate deliverables"
    ),
    "academic_path_label": "ACADEMIC_CLOSE_TO_CLOSE_GROSS",
}

DETAIL_SCHEMA: Final[dict[str, pl.DataType | type[pl.DataType]]] = {
    "factor": pl.Utf8,
    "portfolio_label": pl.Utf8,
    "cost_multiplier": pl.Int64,
    "recovery_fraction": pl.Utf8,
    "session": pl.Utf8,
    "segment_id": pl.Int64,
    "segment_tag": pl.Utf8,
    "equity_fraction_text": pl.Utf8,
    "equity_decimal": pl.Utf8,
    "cash_decimal": pl.Utf8,
    "net_market_value_decimal": pl.Utf8,
    "gross_market_value_decimal": pl.Utf8,
    "short_notional_decimal": pl.Utf8,
    "borrow_accrued_decimal": pl.Utf8,
    "period_return_decimal": pl.Utf8,
    "is_execution": pl.Boolean,
    "execution_kind": pl.Utf8,
    "costs_decimal": pl.Utf8,
    "traded_notional_decimal": pl.Utf8,
}


def exact_number(value: Fraction | None, limit: int | None = MAX_FRACTION_CHARS) -> Any:
    """The runner's exact-number JSON of ``value``, safe beyond CPython's integer digit limit.

    Same encoding as :func:`aiquant.runs.numbers.exact_number_json`
    (``{fraction, decimal, decimal_is_exact}``, a fraction longer than ``limit`` replaced by its
    length and SHA-256), but the fraction text goes through
    :func:`aiquant.runs.phase2b.fraction_text_large`, because an account series produces fractions
    far above ``sys.get_int_max_str_digits()`` (4300 digits). ``None`` stays ``None``: missing is
    never zero.
    """
    if value is None:
        return None
    decimal, exact = decimal_text(value)
    out: dict[str, Any] = {"decimal": decimal, "decimal_is_exact": exact}
    if limit is None:
        out["fraction"] = fraction_text_large(value)
        return out
    text = fraction_text_large(value)
    if len(text) > limit:
        out["fraction_chars"] = len(text)
        out["fraction_sha256"] = sha256_text(text)
    else:
        out["fraction"] = text
    return out


def sqrt_number(square: Fraction) -> dict[str, Any]:
    """``sqrt(square)`` of any size: a rational for a perfect square, else square + 25 digits.

    Same encoding as :func:`aiquant.runs.numbers.sqrt_json`, with the exact square's text going
    through :func:`aiquant.runs.phase2b.fraction_text_large` (an account series produces squares far
    above CPython's integer digit limit). An exact square longer than
    :data:`~aiquant.runs.phase2b.MAX_FRACTION_CHARS` is replaced by its length and SHA-256.
    """
    root = _perfect_root(square)
    if root is not None:
        exact: dict[str, Any] = exact_number(root)
        return exact
    out: dict[str, Any] = {
        "decimal": sqrt_decimal_text(square),
        "decimal_is_exact": False,
        "decimal_significant_digits": SQRT_SIGNIFICANT_DIGITS,
    }
    text = fraction_text_large(square)
    if len(text) > MAX_FRACTION_CHARS:
        out["exact_square_chars"] = len(text)
        out["exact_square_sha256"] = sha256_text(text)
    else:
        out["exact_square"] = text
    return out


def _perfect_root(square: Fraction) -> Fraction | None:
    """The rational square root of ``square`` when it is a perfect square, else ``None``."""
    from math import isqrt

    if square < 0:
        raise ValueError("a square root needs a non-negative square")
    num_root, den_root = isqrt(square.numerator), isqrt(square.denominator)
    if num_root * num_root == square.numerator and den_root * den_root == square.denominator:
        return Fraction(num_root, den_root)
    return None


def _num(value: Fraction | None, limit: int | None = MAX_FRACTION_CHARS) -> Any:
    """The exact-number JSON of ``value`` (``None`` stays ``None``)."""
    return exact_number(value, limit)


def _ratio(value: Fraction | None) -> Any:
    """A small ratio (an exposure, a return), the same encoding as :func:`_num`."""
    return exact_number(value, MAX_FRACTION_CHARS)


def _sharpe_json(stat: Sharpe) -> dict[str, Any]:
    """The Sharpe ratio with its uncertainty ([G p.20])."""
    out: dict[str, Any] = {
        "observations": stat.observations,
        "confidence_level": _ratio(stat.confidence_level),
        "z": _ratio(stat.z),
        "method": (
            "annualised ratio sqrt(252) x mean/sd with the sample standard deviation (n-1) and "
            "the i.i.d. closed-form standard error sqrt(252 x (1 + SR_daily**2 / 2) / n); the "
            "interval is ratio +- z x standard_error"
        ),
        "mean_daily": _ratio(stat.mean_daily),
        "sd_daily": _ratio(stat.sd_daily),
        "annualised_mean": _ratio(stat.annualised_mean),
        "annualised_volatility": (
            None
            if stat.annualised_volatility_square is None
            else sqrt_number(stat.annualised_volatility_square)
        ),
        "annualised": (
            None if stat.annualised_square is None else sqrt_number(stat.annualised_square)
        ),
        "standard_error": (
            None if stat.standard_error_square is None else sqrt_number(stat.standard_error_square)
        ),
        "reason": stat.reason,
    }
    if stat.annualised_square is not None and stat.standard_error_square is not None:
        low, high = _sharpe_interval(stat.annualised_square, stat.standard_error_square, stat.z)
        out["interval_low_decimal"] = low
        out["interval_high_decimal"] = high
        out["interval_method"] = (
            "normal approximation around the annualised ratio with its closed-form standard "
            "error; a DISPLAY decimal at 25 significant digits, not an exact rational (a Sharpe "
            "ratio is irrational)"
        )
    return out


def _sharpe_interval(
    ratio_square: Fraction, error_square: Fraction, z: Fraction
) -> tuple[str, str]:
    """``(low, high)`` decimals of ``sqrt(ratio_square) +- z x sqrt(error_square)``."""
    from decimal import Decimal, localcontext

    with localcontext() as ctx:
        ctx.prec = 40
        ratio = (Decimal(ratio_square.numerator) / Decimal(ratio_square.denominator)).sqrt()
        error = (Decimal(error_square.numerator) / Decimal(error_square.denominator)).sqrt()
        factor = Decimal(z.numerator) / Decimal(z.denominator)
        low, high = ratio - factor * error, ratio + factor * error
    return _quantize(low), _quantize(high)


def _quantize(value: Any) -> str:
    """A 25-significant-digit plain decimal of ``value`` (a display decimal)."""
    from decimal import Decimal, localcontext

    if value == 0:
        return "0"
    with localcontext() as ctx:
        ctx.prec = 40
        return format(
            Decimal(value).quantize(Decimal(1).scaleb(Decimal(value).adjusted() - 24)), "f"
        )


def _drawdown_json(segment: SegmentStatistics) -> dict[str, Any] | None:
    drawdown = segment.drawdown
    if drawdown is None:
        return None
    return {
        "amount_usd": _ratio(drawdown.amount_usd),
        "fraction_of_peak": _ratio(drawdown.fraction_of_peak),
        "peak_session": drawdown.peak_session,
        "trough_session": drawdown.trough_session,
        "peak_to_trough_sessions": drawdown.peak_to_trough_sessions,
        "recovery_sessions": drawdown.recovery_sessions,
        "note": (
            "recovery_sessions counts sessions from the peak to the first session that regains the "
            "peak within the segment; null when the segment ends first (never 0)"
        ),
    }


def _monthly_json(month: MonthlyReturn) -> dict[str, Any]:
    return {
        "month": month.month,
        "sessions": month.sessions,
        "first_session": month.first_session,
        "last_session": month.last_session,
        "complete": month.complete,
        "return": _ratio(month.return_fraction),
        "complete_note": (
            "complete means the segment holds the account's first AND last session of that month; "
            "a partial month is the segment boundary, not a missing observation"
        ),
    }


def segment_json(segment: SegmentStatistics) -> dict[str, Any]:
    """The [G p.20] packet of one segment (U21: one segment at a time)."""
    return {
        "segment_id": segment.segment_id,
        "tag": segment.tag,
        "labels": list(segment.labels),
        "opened_at_session": segment.opened_at_session,
        "closed_at_open_of_session": segment.closed_at_session,
        "close_sessions": segment.close_sessions,
        "first_close_session": segment.first_close_session,
        "last_close_session": segment.last_close_session,
        "start_equity": _num(segment.start_equity),
        "end_equity": _num(segment.end_equity),
        "cumulative_equity": _num(segment.end_equity),
        "return": _ratio(segment.return_fraction),
        "executions": segment.executions,
        "retries": segment.retries,
        "short_held_at_a_close": segment.short_held_at_a_close,
        "not_fully_flat": segment.not_fully_flat,
        "residual_exposure_closes": list(segment.residual_exposure_closes),
        "maximum_drawdown": _drawdown_json(segment),
        "daily": {
            "observations": segment.daily_observations,
            "mean": _ratio(segment.daily_mean),
            "standard_deviation": _ratio(segment.daily_sd),
            "autocorrelation_lag_1": _ratio(segment.daily_autocorrelation),
            "worst_day": _ratio(segment.worst_day),
            "worst_week": _ratio(segment.worst_week),
            "frequency_convention": "252 sessions per equity year ([G p.20])",
            "note": (
                "one observation per close of the segment (C27 rule 3); the opening session "
                "contributes its open_to_close leg, a segment switch's prior_close_to_open leg "
                "belongs to the previous segment (D71)"
            ),
        },
        "sharpe": _sharpe_json(segment.sharpe),
        "exposure": {
            "closing_gross": _ratio(segment.closing_gross_exposure),
            "closing_net": _ratio(segment.closing_net_exposure),
            "maximum_gross": _ratio(segment.maximum_gross_exposure),
            "basis": "|market value| and market value over the close equity of the segment",
        },
        "turnover": {
            "traded_notional": _num(segment.traded_notional),
            "per_execution_ratio": (
                "turnover_realized = traded_notional / E_pre and turnover_intended = "
                "sum |target - pre-trade weight| are published at each execution of the run's "
                "detail frame (C06, P9); no segment-aggregated turnover RATIO is "
                "published, because U21 leaves its denominator undecided"
            ),
        },
        "costs": {
            "execution_costs": _num(segment.costs_total),
            "cost_components": (
                "D49 fixes ONE total execution cost per scenario (10 / 20 / 30 bp per side); the "
                "[G p.18] fee/half-spread/slippage split is illustrative and is not a project cost "
                "scenario (C05 P8), so the runner books the whole amount as the fee component and "
                "publishes no invented split"
            ),
        },
        "funding": {
            "borrow": _num(segment.borrow_total),
            "rate_per_session": "0.0025/252 per listed session (D49)",
        },
        "contributions": {
            "long": _num(segment.long_contribution),
            "short": _num(segment.short_contribution),
            "dividends": _num(segment.dividends_total),
            "basis": (
                "price P&L by asset from the C19 identity attributed by the sign of the shares "
                "held at that close, plus the dividends on the entitled shares ([G p.20] "
                "'long-only and short-only contributions so market direction cannot hide a "
                "failing leg')"
            ),
        },
        "monthly_returns": [_monthly_json(month) for month in segment.monthly],
    }


def account_json(account: AccountStatistics) -> dict[str, Any]:
    """One account entry: the continuous-ledger facts and one packet per segment."""
    run_id = {
        "factor": account.plan.factor,
        "portfolio_label": account.plan.label,
        "cost_scenario": {
            "multiplier": account.multiplier,
            "key": f"{account.multiplier}x",
        },
        "recovery_variant": {
            "fraction": fraction_text_large(account.recovery_fraction),
            "is_headline": False,
        },
    }
    return {
        **run_id,
        "status": account.status,
        "path": ACCOUNT_PATH_LABEL,
        "labels": list(account.labels),
        "precision": account.precision,
        "identical_by_construction": account.identical_by_construction,
        "account": {
            "assets": len(account.plan.assets),
            "sessions": len(account.plan.sessions),
            "sessions_published": account.sessions_published,
            "first_session": account.plan.sessions[0].isoformat(),
            "last_session": account.plan.sessions[-1].isoformat(),
            "months": len(account.plan.months),
            "final_equity": _num(account.final_equity),
            "final_cash": _num(account.final_cash),
            "total_traded_notional": _num(account.total_traded_notional),
            "total_execution_costs": _num(account.total_costs),
            "total_borrow": _num(account.total_borrow),
            "total_dividends": _num(account.total_dividends),
            "executions": account.executions,
            "retries": account.retries,
            "corporate_actions": dict(sorted(account.corporate_actions.items())),
            "corporate_action_dispositions": dict(
                sorted(account.corporate_action_dispositions.items())
            ),
            "daily_series_sha256": account.daily_series_sha256,
            "daily_observations": len(account.daily),
            "segment_count": len(account.segments),
            "ledger_identity": {
                "max_abs_residual": _num(account.ledger_residual_max_abs),
                "rule": "dE = dividends - costs - borrow + price_pnl at every close (C19, P21)",
            },
            "continuity": {
                key: (value if isinstance(value, bool) else _num(value))
                for key, value in sorted(account.continuity.items())
            },
            "engine_metadata": dict(sorted(account.metadata.items())),
            "note": (
                "the account level publishes arithmetic facts of the CONTINUOUS ledger only "
                "(levels, totals, counts, the daily-series digest): every scale-dependent "
                "statistic is published per segment because U21 is unresolved"
            ),
        },
        "segments": [segment_json(segment) for segment in account.segments],
        "engine_raises": [
            {
                "code": recorded.code,
                "session": recorded.session,
                "decision_date": recorded.decision_date,
                "message": recorded.message,
                "affected_assets": list(recorded.affected_assets),
                "affected_asset_count": len(recorded.affected_assets),
            }
            for recorded in account.raises
        ],
    }


def months_json(result: Phase2bResult) -> list[dict[str, Any]]:
    """The segment plan of every factor and decision date (the D69 reporting split)."""
    by_factor: dict[str, list[dict[str, Any]]] = {}
    for plan in result.plans:
        rows = by_factor.setdefault(plan.factor, [])
        for month in plan.months:
            rows.append(
                {
                    "factor": plan.factor,
                    "portfolio_label": plan.label,
                    "decision_date": month.decision_date.isoformat(),
                    "execution_session": month.execution_session.isoformat(),
                    "segment_tag": month.segment_tag,
                    "available": month.available,
                    "eligible_count": month.eligible_count,
                    "leg_size": month.leg_size,
                    "reason_code": month.reason_code,
                    "details": list(month.details),
                    "assets": month.asset_count,
                }
            )
    out: list[dict[str, Any]] = []
    for factor in sorted(by_factor):
        out.extend(
            sorted(
                by_factor[factor],
                key=lambda row: (str(row["decision_date"]), str(row["portfolio_label"])),
            )
        )
    return out


def summary_json(result: Phase2bResult) -> dict[str, Any]:
    """Totals and the two structural statements (D55/D76 no headline, U21 no combination)."""
    raises = [recorded for account in result.accounts for recorded in account.raises]
    codes: dict[str, int] = {}
    for recorded in raises:
        codes[recorded.code] = codes.get(recorded.code, 0) + 1
    return {
        "runs": len(result.accounts),
        "complete_runs": sum(1 for a in result.accounts if a.status == STATUS_COMPLETE),
        "unavailable_runs": sum(1 for a in result.accounts if a.status != STATUS_COMPLETE),
        "segments": sum(len(a.segments) for a in result.accounts),
        "flat_segments": sum(
            1 for a in result.accounts for s in a.segments if s.tag == "FLAT_UNAVAILABLE"
        ),
        "not_fully_flat_segments": sum(
            1 for a in result.accounts for s in a.segments if s.not_fully_flat
        ),
        "headline_available": False,
        "headline_note": (
            "no headline value selects one of the recovery variants (D55/D76); a material "
            "unresolved terminal exposure blocks an investment-grade performance claim"
        ),
        "engine_raises": {
            "total": len(raises),
            "by_code": dict(sorted(codes.items())),
            "recorded_not_swallowed": True,
            "policy": (
                "a U23_* / U26_* rejection is recorded with its code, session, decision date, "
                "message and affected names; the affected month is unavailable and the run "
                "continues with every other factor, label, cost scenario and recovery variant "
                "(D74, D77)"
            ),
        },
        "unavailable_months": sum(1 for month in months_json(result) if not month["available"]),
        "end_of_sample_liquidation": (
            "reported separately and never relabelled: no liquidation target exists and none is "
            "folded into the last segment (D52)"
        ),
        "gross_results": GROSS_REPORT,
    }


def build_report(
    result: Phase2bResult, header: Mapping[str, Any], *, max_fraction_chars: int | None = None
) -> dict[str, Any]:
    """The report document: header, every account, the segment plan, the raises and the summary."""
    del max_fraction_chars  # the encodings are fixed by the module's LIMIT constant
    return {
        "schema": REPORT_SCHEMA,
        "scope": ACCOUNT_SCOPE,
        "header": dict(sorted(header.items())),
        "spec_sha256": result.spec_sha256,
        "spec_status": result.spec_status,
        "export_first_date": result.export_first_date.isoformat(),
        "export_last_date": result.export_last_date.isoformat(),
        "decision_dates": [day.isoformat() for day in result.decision_dates],
        "phases": list(result.phases),
        "accounts": [account_json(account) for account in result.accounts],
        "months": months_json(result),
        "segment_combination": SEGMENT_COMBINATION,
        "limitations": LIMITATIONS,
        "summary": summary_json(result),
    }


def detail_rows(result: Phase2bResult) -> list[dict[str, Any]]:
    """One row per (factor, label, cost multiplier, recovery variant, session), sorted."""
    rows: list[dict[str, Any]] = []
    for account in result.accounts:
        rows.extend(
            {
                "factor": account.plan.factor,
                "portfolio_label": account.plan.label,
                "cost_multiplier": account.multiplier,
                "recovery_fraction": fraction_text_large(account.recovery_fraction),
                "session": row.session,
                "segment_id": row.segment_id,
                "segment_tag": row.segment_tag,
                "equity_fraction_text": fraction_text_large(row.equity),
                "equity_decimal": str(_decimal_of(row.equity)),
                "cash_decimal": str(_decimal_of(row.cash)),
                "net_market_value_decimal": str(_decimal_of(row.net_market_value)),
                "gross_market_value_decimal": str(_decimal_of(row.gross_market_value)),
                "short_notional_decimal": str(_decimal_of(row.short_notional)),
                "borrow_accrued_decimal": str(_decimal_of(row.borrow_accrued)),
                "period_return_decimal": str(_decimal_of(row.period_return)),
                "is_execution": row.is_execution,
                "execution_kind": row.execution_kind,
                "costs_decimal": str(_decimal_of(row.costs)),
                "traded_notional_decimal": str(_decimal_of(row.traded_notional)),
            }
            for row in account.daily
        )
    rows.sort(
        key=lambda row: (
            str(row["factor"]),
            str(row["portfolio_label"]),
            int(row["cost_multiplier"]),
            str(row["recovery_fraction"]),
            str(row["session"]),
        )
    )
    return rows


def _decimal_of(value: Fraction) -> str:
    return decimal_text(value)[0]


def detail_frame(result: Phase2bResult) -> pl.DataFrame:
    """The typed detail frame (written to the gitignored parquet)."""
    rows = detail_rows(result)
    frame = pl.DataFrame(rows, schema=DETAIL_SCHEMA) if rows else pl.DataFrame(schema=DETAIL_SCHEMA)
    return frame


def _md_number(value: Mapping[str, Any] | None) -> str:
    """The display decimal of a published number node, ``n/a`` when the value is undefined."""
    if value is None:
        return "n/a"
    return str(value["decimal"])


def render_markdown(report: Mapping[str, Any]) -> str:
    """The human-readable companion of the JSON report (same numbers, no clock)."""
    lines: list[str] = []
    header = report["header"]
    lines.append("# Runner phase 2b: the equity account path")
    lines.append("")
    lines.append(f"Schema `{report['schema']}`. {report['scope']}")
    lines.append("")
    lines.append(
        f"Code commit `{header.get('code_commit', 'n/a')}`; calibration spec "
        f"`{report['spec_status']}` sha256 `{report['spec_sha256'][:16]}...`; "
        f"window {report['export_first_date']} .. {report['export_last_date']}."
    )
    lines.append("")
    summary = report["summary"]
    lines.append(
        f"{summary['runs']} account runs, {summary['segments']} segments "
        f"({summary['flat_segments']} flat, {summary['not_fully_flat_segments']} not fully flat), "
        f"{summary['engine_raises']['total']} recorded engine raise(s)."
    )
    lines.append("")
    lines.append(f"**{summary['headline_note']}**")
    lines.append("")
    lines.append(f"Segment combination: {SEGMENT_COMBINATION['reason']}")
    lines.append("")
    lines.append("## Accounts")
    lines.append("")
    lines.append("| factor | label | cost | recovery | status | final equity | segments |")
    lines.append("|---|---|---|---|---|---|---|")
    for account in report["accounts"]:
        variant = account["recovery_variant"]["fraction"]
        lines.append(
            f"| {account['factor']} | {account['portfolio_label']} "
            f"| {account['cost_scenario']['key']} | {variant} | {account['status']} "
            f"| {_md_number(account['account']['final_equity'])} "
            f"| {len(account['segments'])} |"
        )
    lines.append("")
    lines.append("## Segments (the [G p.20] packet, reported separately: U21)")
    lines.append("")
    for account in report["accounts"]:
        if account["factor"] != "momentum" or account["portfolio_label"] != (
            "FUNDED_RESEARCH_PORTFOLIO"
        ):
            continue
        lines.append(
            f"### {account['factor']} {account['portfolio_label']} "
            f"{account['cost_scenario']['key']} recovery {account['recovery_variant']['fraction']}"
        )
        lines.append("")
        lines.append(
            "| segment | tag | labels | return | max drawdown | worst day | Sharpe |"
            " long | short | borrow |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for segment in account["segments"]:
            drawdown = segment["maximum_drawdown"]
            month = segment["monthly_returns"]
            _ = month
            lines.append(
                f"| {segment['segment_id']} | {segment['tag']} "
                f"| {', '.join(segment['labels'])} | {_md_number(segment['return'])} "
                f"| {_md_number(None if drawdown is None else drawdown['amount_usd'])} "
                f"| {_md_number(segment['daily']['worst_day'])} "
                f"| {_md_number(segment['sharpe']['annualised'])} "
                f"| {_md_number(segment['contributions']['long'])} "
                f"| {_md_number(segment['contributions']['short'])} "
                f"| {_md_number(segment['funding']['borrow'])} |"
            )
        lines.append("")
    lines.append("## Recorded engine raises (D74/U26, U23)")
    lines.append("")
    raised = [
        (account, recorded)
        for account in report["accounts"]
        for recorded in account["engine_raises"]
    ]
    if not raised:
        lines.append("None: no U23/U26 case occurred in this run.")
    else:
        lines.append("| factor | label | cost | recovery | code | session | affected |")
        lines.append("|---|---|---|---|---|---|---|")
        for account, recorded in raised:
            lines.append(
                f"| {account['factor']} | {account['portfolio_label']} "
                f"| {account['cost_scenario']['key']} | {account['recovery_variant']['fraction']} "
                f"| {recorded['code']} | {recorded['session']} "
                f"| {recorded['affected_asset_count']} |"
            )
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(str(report["limitations"]))
    lines.append("")
    return "\n".join(lines)
