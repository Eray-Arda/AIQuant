"""Common-date alignment and the missing-month case (WP12 plan: alignment, missing months).

The comparison set is exactly the overlapping labelled months; a month where either side is
undefined is SKIPPED and recorded with its side and reason code; flat and unlabelled months are
reported separately. Nothing is ever filled, and neither table enters a metric (U21, D117 (a)).
"""

from __future__ import annotations

import wp12_fixture as fx

from aiquant.recon import compare

ALIGNMENT_FILE = fx.load("01_alignment.yaml")
INPUTS = fx.load("00_inputs.yaml")


def _main_alignment() -> compare.Alignment:
    return compare.align(
        fx.observations(INPUTS["main_series"]["candidate"]["months"]),
        fx.observations(INPUTS["main_series"]["benchmark"]["months"]),
    )


def test_comparison_set_is_the_overlapping_labelled_months() -> None:
    """The 11 overlapping months, in the fixture's own order (FR1)."""
    alignment = _main_alignment()
    expected = ALIGNMENT_FILE["main_alignment"]
    assert list(alignment.overlapping_months) == expected["overlapping_months"]
    assert alignment.n_overlap == expected["counts"]["overlapping_months"] == 11
    assert len(alignment.calendar_months) == expected["counts"]["calendar_months"] == 15


def test_missing_months_are_recorded_with_side_and_reason() -> None:
    """2023-10 (candidate, late_publication) and 2024-01 (benchmark, outage), never filled."""
    alignment = _main_alignment()
    expected = ALIGNMENT_FILE["main_alignment"]["missing_months"]
    got = [(item.month, item.series, item.reason) for item in alignment.missing_months]
    assert got == [(item["month"], item["series"], item["reason"]) for item in expected]
    assert "2023-10" not in alignment.overlapping_months
    assert "2024-01" not in alignment.overlapping_months


def test_flat_and_unlabelled_months_are_reported_separately() -> None:
    """The unlabelled 2023-01 and the flat 2023-07 enter no metric (D69/U19, FR2)."""
    alignment = _main_alignment()
    expected = ALIGNMENT_FILE["main_alignment"]["flat_or_unlabelled_months"]
    got = [
        (item.month, item.series, item.label, item.state)
        for item in alignment.flat_or_unlabelled_months
    ]
    assert got == [
        (item["month"], item["series"], item["label"], item["state"]) for item in expected
    ]
    assert "2023-01" not in alignment.overlapping_months
    assert "2023-07" not in alignment.overlapping_months
    # A flat month is reported, not silently dropped, and its value never reaches a metric.
    assert not any(item.month == "2023-07" for item in alignment.missing_months)


def test_the_two_reports_are_disjoint_and_cover_the_skipped_months() -> None:
    """A skipped month is never also a flat month: the recorded sets do not overlap."""
    alignment = _main_alignment()
    missing = {(item.month, item.series) for item in alignment.missing_months}
    separate = {(item.month, item.series) for item in alignment.flat_or_unlabelled_months}
    assert not (missing & separate)


def test_metrics_use_only_the_overlapping_months() -> None:
    """Adding an undefined month to either side changes no metric (FR1, FR2)."""
    alignment = _main_alignment()
    months = dict(INPUTS["main_series"]["candidate"]["months"])
    months["2025-01"] = {"value": None, "reason": "outage", "state": "missing", "label": None}
    extended = compare.align(
        fx.observations(months),
        fx.observations(INPUTS["main_series"]["benchmark"]["months"]),
    )
    assert extended.overlapping_months == alignment.overlapping_months
    assert compare.mean(extended.candidate_values) == compare.mean(alignment.candidate_values)
    assert compare.top_disagreements(extended) == compare.top_disagreements(alignment)


def test_long_series_alignment_and_the_obs_indexed_window() -> None:
    """The 40-overlap long series: the 36-observation window first closes at the 36th overlap."""
    long_inputs = INPUTS["long_series"]
    alignment = compare.align(
        fx.observations(long_inputs["candidate"]["months"], with_state=False),
        fx.observations(long_inputs["benchmark"]["months"], with_state=False),
    )
    expected = ALIGNMENT_FILE["long_alignment"]
    assert alignment.n_overlap == expected["overlapping_months"] == 40
    assert alignment.overlapping_months[0] == expected["first_overlap_month"]
    assert alignment.overlapping_months[-1] == expected["last_overlap_month"]
    assert alignment.overlapping_months[35] == expected["thirty_sixth_overlap_month"] == "2022-02"


def test_no_overlap_alignment_is_empty() -> None:
    """Two series that share no month overlap in nothing; the status is recorded, not 0."""
    case = INPUTS["no_overlap_case"]
    alignment = compare.align(
        {
            month: compare.Observation(month, fx.fraction(record["value"]), None, record["label"])
            for month, record in case["candidate_months"].items()
        },
        {
            month: compare.Observation(month, fx.fraction(record["value"]), None, record["label"])
            for month, record in case["benchmark_months"].items()
        },
    )
    assert alignment.overlapping_months == ()
    assert ALIGNMENT_FILE["no_overlap_case"]["status"] == "NO_OVERLAPPING_MONTHS"
