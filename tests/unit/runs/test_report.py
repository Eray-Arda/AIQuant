"""Report building: canonical JSON, long exact numbers, detail rows, markdown, atomic writes."""

from __future__ import annotations

import json
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.runs.counts_cli import write_outputs
from aiquant.runs.numbers import summarize_exact
from aiquant.runs.report import (
    DETAIL_SCHEMA,
    LIMITATIONS,
    REPORT_SCHEMA,
    SCOPE,
    _lowvol_distribution_json,
    build_report,
    canonical_json,
    detail_frame,
    detail_rows,
    month_json,
    no_performance_keys,
    open_case_totals,
    render_markdown,
    sha256_bytes,
    write_atomic,
)
from aiquant.runs.results import FACTOR_LOWVOL, FACTOR_MOMENTUM, Phase1Result

FIRST = date(2023, 1, 30)  # the first date of the fixture data


def test_report_structure_and_scope(run_result: Phase1Result) -> None:
    report = build_report(run_result, {"run_kind": "synthetic"})
    assert report["schema"] == REPORT_SCHEMA
    assert report["scope"] == SCOPE
    assert "no return, spread or performance" in SCOPE
    assert report["limitations"] == list(LIMITATIONS)
    header = report["header"]
    assert header["run_kind"] == "synthetic"
    assert header["calibration_spec_sha256"] == run_result.spec_sha256
    assert header["max_gap_sessions"] == 5
    assert header["export_first_date"] == "2023-01-30"
    assert header["export_last_date"] == "2024-05-31"
    assert header["decision_dates"] == {"first": "2024-01-31", "last": "2024-04-30", "count": 4}
    assert header["open_cases"] == open_case_totals(run_result)
    assert [m["decision_date"] for m in report["months"]] == [
        "2024-01-31",
        "2024-02-29",
        "2024-03-28",
        "2024-04-30",
    ]
    summary = report["summary"]
    assert summary["n_months"] == 4
    assert summary["first_month"] == {"decision_date": "2024-01-31", "U": 119, "post_screen_N": 110}
    assert summary["last_month"]["U"] == 120
    assert summary["post_screen_N_min"] == 108
    assert summary["post_screen_N_max"] == 112
    momentum = summary[FACTOR_MOMENTUM]
    assert momentum["unavailable_months"] == ["2024-02-29"]
    assert momentum["n_available_months"] == 3
    assert momentum["first_available_month"] == "2024-01-31"
    assert momentum["last_available_month"] == "2024-04-30"
    assert momentum["eligible_count_min"] == 99
    assert momentum["eligible_count_max"] == 104
    assert momentum["eligible_count_min_available"] == 100
    assert momentum["stale_mark_total"] == 2
    assert momentum["terminal_event_total"] == 2
    assert momentum["months_with_holding_month_beyond_data"] == []
    lowvol = summary[FACTOR_LOWVOL]
    assert lowvol["unavailable_months"] == ["2024-03-28"]
    assert lowvol["stale_mark_total"] == 2
    assert lowvol["terminal_event_total"] == 2


def test_months_hold_counts_fractions_and_distributions(run_result: Phase1Result) -> None:
    month = month_json(run_result.months[0], export_first_date=FIRST)
    assert month["U"] == 119
    assert month["base_exclusions"]["count"] == 4
    assert month["base_exclusions"]["by_reason"] == {
        "no_quote_on_formation_session": 3,
        "security_type_etf": 1,
    }
    assert month["base_exclusions"]["no_quote_data_reasons"] == {"no_trade": 1, "pre_listing": 2}
    assert month["wp8_screens"]["fraction_excluded_post_screen"]["fraction"] == "9/119"
    assert month["financial_flags"]["in_U"] == {"bank": 1, "insurer": 1}
    assert month["gate"]["universe_count"] == 119
    assert month["gate"]["pre_exclusions"] == 9
    assert month["gate"]["calibration_spec_sha256"] == run_result.spec_sha256
    momentum = month[FACTOR_MOMENTUM]
    assert momentum["eligible_count"] == 100
    assert momentum["fraction_excluded"]["fraction"] == "19/119"
    assert momentum["rebalance"] == {"status": "available", "reason_code": None, "details": []}
    assert momentum["holding_month_events"] == {
        "status": "counted",
        "stale_mark_count": 1,
        "terminal_event_count": 1,
    }
    assert momentum["open_cases"]["u_r12_no_valid_formation_close"] == 0
    assert momentum["open_cases"]["flat_month_precounts"] is None
    assert momentum["signal_distribution"]["median"]["fraction"] == "3355/46512"
    lowvol = month[FACTOR_LOWVOL]["signal_distribution"]
    assert lowvol["signal_max"] == {"decimal": "0", "decimal_is_exact": True, "fraction": "0"}
    assert lowvol["signal_min"]["sign"] == "negative"
    assert "signal_median" in lowvol
    unavailable = month_json(run_result.months[1], export_first_date=FIRST)[FACTOR_MOMENTUM]
    assert unavailable["rebalance"]["status"] == "unavailable"
    assert unavailable["rebalance"]["reason_code"] == "unknown"
    assert unavailable["rebalance"]["details"] == ["BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"]
    assert unavailable["holding_month_events"]["status"] == "unavailable_rebalance"
    precount = unavailable["open_cases"]["flat_month_precounts"]
    assert precount["held_names"] == 40
    assert precount["execution_session"] == "2024-03-01"
    assert precount["d74_u26_c_unfilled_override_retries"] == 0


def test_even_count_low_vol_median_is_a_decimal_of_the_mean_of_two_roots(
    run_result: Phase1Result,
) -> None:
    node = month_json(run_result.months[1], export_first_date=FIRST)[FACTOR_LOWVOL][
        "signal_distribution"
    ]
    assert node["signal_median_decimal"].startswith("-0.17596543804277417966338")
    assert len(node["signal_median_middle_values"]) == 2
    assert "even count" in node["median_rule"]


def test_the_report_is_canonical_and_byte_stable(run_result: Phase1Result) -> None:
    report = build_report(run_result, {"a": 1})
    text = canonical_json(report)
    assert text.endswith("\n")
    assert json.loads(text) == json.loads(json.dumps(report))
    assert text == canonical_json(build_report(run_result, {"a": 1}))
    assert sha256_bytes(text.encode()) == sha256_bytes(canonical_json(report).encode())
    assert "NaN" not in text
    assert all(ord(ch) < 128 for ch in text)


def test_long_exact_numbers_are_published_as_length_and_digest(run_result: Phase1Result) -> None:
    full = month_json(run_result.months[0], export_first_date=FIRST)
    limited = month_json(run_result.months[0], export_first_date=FIRST, max_fraction_chars=40)
    variance = full[FACTOR_LOWVOL]["signal_distribution"]["annualised_variance_distribution"]["max"]
    short = limited[FACTOR_LOWVOL]["signal_distribution"]["annualised_variance_distribution"]["max"]
    assert "fraction" in variance
    assert "fraction" not in short
    assert short["fraction_chars"] == len(variance["fraction"])
    assert short["decimal"] == variance["decimal"]
    signal = limited[FACTOR_LOWVOL]["signal_distribution"]["signal_min"]
    assert "exact_square" not in signal
    assert signal["exact_square_chars"] == len(
        full[FACTOR_LOWVOL]["signal_distribution"]["signal_min"]["exact_square"]
    )
    assert len(signal["exact_square_sha256"]) == 64
    assert signal["decimal"] == full[FACTOR_LOWVOL]["signal_distribution"]["signal_min"]["decimal"]


def test_an_empty_distribution_has_no_statistics_not_zeros() -> None:
    node = _lowvol_distribution_json(summarize_exact([]), None)
    assert node["count"] == 0
    assert node["signal_min"] is None
    assert node["signal_max"] is None
    assert node["signal_median"] is None
    assert node["annualised_variance_distribution"]["min"] is None


def test_odd_count_low_vol_distribution_has_an_exact_median_square() -> None:
    node = _lowvol_distribution_json(
        summarize_exact([Fraction(1, 4), Fraction(1, 9), Fraction(2)]), None
    )
    # the median 1/4 is a perfect square: the rational form, sign negative (signal = -vol)
    assert node["signal_median"] == {
        "decimal": "-0.5",
        "decimal_is_exact": True,
        "fraction": "-1/2",
    }
    assert node["signal_min"]["exact_square"] == "2"
    assert node["signal_max"]["fraction"] == "-1/3"
    assert "odd count" in node["median_rule"]


def test_no_performance_keys_scans_keys_not_prose() -> None:
    clean = {"counts": {"N": 1}, "MISSING_RETURN_IN_WINDOW": 3, "text": "a return is prose"}
    assert no_performance_keys(clean) == []
    dirty = {"a": [{"holding_return": 1}], "economic_spread": 2, "x": {"Sharpe": 1}}
    assert sorted(no_performance_keys(dirty)) == [
        "a[0].holding_return",
        "economic_spread",
        "x.Sharpe",
    ]
    assert no_performance_keys([1, "r_high"]) == []
    assert no_performance_keys({"r_high": 1}) == ["r_high"]


def test_open_case_totals_shape(run_result: Phase1Result) -> None:
    totals = open_case_totals(run_result)
    for factor in (FACTOR_MOMENTUM, FACTOR_LOWVOL):
        entry = totals[factor]
        assert entry["u_r12_no_valid_formation_close"] == 0
        assert entry["d74_u26"]["flat_months"] == 1
        assert entry["d74_u26"]["flat_months_with_held_names"] == 1
        assert entry["d74_u26"]["held_name_exposures"] == 40
        assert entry["d74_u26"]["c_unfilled_override_retries"] == 0
        assert set(entry["u23"]) == {
            "dividend_events_in_flat_periods",
            "split_events_in_flat_periods",
            "terminal_events_in_flat_periods",
        }


def test_detail_rows(run_result: Phase1Result) -> None:
    rows = detail_rows(run_result)
    assert len(rows) == sum(m.universe.universe_count for m in run_result.months)
    assert [(r["decision_date"], r["security_id"]) for r in rows] == sorted(
        (r["decision_date"], r["security_id"]) for r in rows
    )
    first = next(r for r in rows if r["security_id"] == "HLT1" and r["decision_date"].month == 1)
    assert first["momentum_leg"] == "winner"
    assert first["momentum_position"] == 1
    assert first["momentum_signal"] == "55/111"
    assert first["momentum_holding_event"] == "stale_mark"
    assert first["lowvol_leg"] == "loser"
    assert first["lowvol_holding_event"] == "stale_mark"
    assert first["lowvol_vol_decimal"] is not None
    assert len(first["lowvol_variance_sha256"]) == 64
    terminal = next(r for r in rows if r["security_id"] == "TRM1" and r["decision_date"].month == 1)
    assert terminal["momentum_holding_event"] == "terminal_event"
    screened = next(
        r for r in rows if r["security_id"] == "PX499" and r["decision_date"].month == 1
    )
    assert screened["wp8_eligible"] is False
    assert screened["wp8_primary_reason"] == "price_below_min"
    assert screened["momentum_status"] == "screened"
    assert screened["momentum_signal"] is None
    assert screened["lowvol_status"] == "screened"
    excluded = next(r for r in rows if r["security_id"] == "E401" and r["decision_date"].month == 1)
    assert excluded["momentum_status"] == "excluded"
    assert excluded["momentum_reason_code"] == "pre_listing"
    assert excluded["momentum_detail"] == "MISSING_RETURN_IN_WINDOW"
    assert excluded["lowvol_details"] == "BELOW_MIN_VALID_OBSERVATIONS,MAX_GAP_EXCEEDED"
    flat = detail_rows(run_result)[0]
    assert set(flat) >= {"decision_date", "security_id", "wp8_eligible", "financial_class"}


def test_markdown_has_header_months_and_summary(run_result: Phase1Result) -> None:
    report = build_report(run_result, {"run_kind": "synthetic", "release_ids": {"t": "t@v1"}})
    text = render_markdown(report)
    assert text.startswith("# Runner phase 1: counts and signal distributions")
    assert SCOPE in text
    assert "- run_kind: `synthetic`" in text
    assert '`{"t": "t@v1"}`' in text
    assert "| 2024-01-31 | 119 | 110 |" in text
    assert "1/1" in text  # stale/terminal counts of the first month
    assert "unavailable" in text
    assert "## Summary" in text
    assert text.endswith("\n")
    assert "n/a/n/a" not in text  # every holding month of the fixture is inside the data


def test_markdown_marks_holding_months_beyond_the_data(
    run_result: Phase1Result,
) -> None:
    report = build_report(run_result, {})
    report["months"][0][FACTOR_MOMENTUM]["holding_month_events"] = {
        "status": "holding_month_beyond_data",
        "stale_mark_count": None,
        "terminal_event_count": None,
    }
    assert "n/a/n/a" in render_markdown(report)
    report["months"][0]["wp8_screens"]["fraction_excluded_post_screen"] = None
    assert "| n/a |" in render_markdown(report)


def test_write_atomic_replaces_and_cleans_up(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "out.json"
    write_atomic(target, b"one")
    write_atomic(target, b"two")
    assert target.read_bytes() == b"two"
    assert target.stat().st_mode & 0o777 == 0o644  # a published report, not mkstemp's 0600
    assert [p.name for p in target.parent.iterdir()] == ["out.json"]


def test_write_atomic_failure_leaves_no_temporary_file(tmp_path: Path) -> None:
    target = tmp_path / "dir"
    target.mkdir()  # a directory cannot be replaced by a file: the rename fails
    with pytest.raises(OSError, match=r"[Dd]irectory"):
        write_atomic(target, b"x")
    assert [p.name for p in tmp_path.iterdir()] == ["dir"]
    assert list(target.iterdir()) == []


def test_report_header_cannot_hide_a_return_key(run_result: Phase1Result) -> None:
    report: dict[str, Any] = build_report(run_result, {})
    assert no_performance_keys(report) == []


def test_detail_frame_has_the_explicit_schema_even_when_the_first_rows_are_null(
    run_result: Phase1Result,
) -> None:
    frame = detail_frame(run_result)
    assert dict(frame.schema) == DETAIL_SCHEMA
    assert frame.height == len(detail_rows(run_result))
    # the first rows of the table are screened names: their signal columns are null, the later
    # rows are not; a schema inferred from the first rows alone would fail on the later ones
    assert frame["momentum_signal"].null_count() > 0
    assert frame["momentum_signal"].drop_nulls().len() > 0
    assert frame["lowvol_n_valid"].dtype == pl.Int64
    assert frame["decision_date"].dtype == pl.Date
    ordered = frame.select("decision_date", "security_id")
    assert ordered.equals(ordered.sort(["decision_date", "security_id"]))


def test_write_outputs_writes_three_artifacts_and_returns_their_hashes(
    run_result: Phase1Result, tmp_path: Path
) -> None:
    hashes = write_outputs(run_result, {"run_kind": "synthetic"}, tmp_path / "out", tmp_path / "d")
    json_path = tmp_path / "out" / "counts_and_distributions.json"
    assert sha256_bytes(json_path.read_bytes()) == hashes["json"]
    assert (
        sha256_bytes((tmp_path / "out" / "counts_and_distributions.md").read_bytes())
        == hashes["md"]
    )
    detail = tmp_path / "d" / "security_months.parquet"
    assert pl.read_parquet(detail).height == detail_frame(run_result).height
    assert len(hashes["detail"]) == 64
    assert not list((tmp_path / "d").glob("*.tmp"))
    again = write_outputs(run_result, {"run_kind": "synthetic"}, tmp_path / "out", tmp_path / "d")
    assert again == hashes  # byte-identical on a second run, including the parquet
    assert no_performance_keys(json.loads(json_path.read_text("utf-8"))) == []


def test_left_censoring_flags_follow_the_export_start(run_result: Phase1Result) -> None:
    month = run_result.months[0]  # D1 2024-01-31: every window starts at or after 2023-01-30
    clean = month_json(month, export_first_date=FIRST)["left_censored"]
    assert clean == {
        "lowvol_window_starts_before_export": False,
        "momentum_window_starts_before_export": False,
        "wp8_window_starts_before_export": False,
    }
    # a later export start leaves the same windows starting before it (left-censored data)
    late = month_json(month, export_first_date=date(2023, 6, 1))["left_censored"]
    assert late == {
        "lowvol_window_starts_before_export": True,
        "momentum_window_starts_before_export": True,
        "wp8_window_starts_before_export": False,
    }
