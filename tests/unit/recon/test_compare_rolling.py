"""The rolling correlation and its short tail (plan WP12; FR3, D118 (7)).

The window is the last 36 OVERLAPPING-PAIR observations, obs-indexed and never calendar-locked. A
point exists only with all 36 observations; every earlier overlap index produces a ``no_point``
record instead of a partial or filled value.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

ROLLING = fx.load("03_rolling.yaml")
INPUTS = fx.load("00_inputs.yaml")


def _long_alignment() -> compare.Alignment:
    long_inputs = INPUTS["long_series"]
    return compare.align(
        fx.observations(long_inputs["candidate"]["months"], with_state=False),
        fx.observations(long_inputs["benchmark"]["months"], with_state=False),
    )


def test_parameters_are_the_frozen_reading() -> None:
    """36 observations, all required, obs-indexed (FR3)."""
    assert ROLLING["parameters"]["window_obs"] == compare.ROLLING_WINDOW_OBS == 36
    assert ROLLING["parameters"]["requires_all_obs"] is True
    assert ROLLING["parameters"]["indexing"] == "obs-indexed trailing window"


def test_every_point_matches_its_hand_values() -> None:
    """The five points, their window bounds, sums and signed exact squares."""
    alignment = _long_alignment()
    points, short = compare.rolling_correlations(
        alignment.overlapping_months, alignment.candidate_values, alignment.benchmark_values
    )
    expected = ROLLING["points"]
    assert len(points) == len(expected) == 5
    assert len(short) == len(ROLLING["no_point_records"]) == 35
    for point, node in zip(points, expected, strict=True):
        assert point.point_index == node["point_index"]
        assert point.overlap_start == node["overlap_start"]
        assert point.overlap_end == node["overlap_end"]
        assert point.first_month == node["first_month"]
        assert point.last_month == node["last_month"]
        assert point.window_obs == node["window_obs"] == 36
        assert point.mean_benchmark == fx.fraction(node["mean_benchmark"])
        assert point.mean_candidate == fx.fraction(node["mean_candidate"])
        assert point.sxx == fx.fraction(node["Sxx"])
        assert point.syy == fx.fraction(node["Syy"])
        assert point.sxy == fx.fraction(node["Sxy"])
        assert point.correlation.square == fx.fraction(node["correlation"]["exact_square"])
        assert point.correlation.negative == (node["correlation"]["sign"] == "negative")


def test_the_short_tail_is_recorded_never_filled() -> None:
    """Overlap indices 1..35 give ``no_point`` with the available count (FR3)."""
    alignment = _long_alignment()
    _points, short = compare.rolling_correlations(
        alignment.overlapping_months, alignment.candidate_values, alignment.benchmark_values
    )
    for (index, available, last_month), node in zip(
        short, ROLLING["no_point_records"], strict=True
    ):
        assert index == node["overlap_index"]
        assert available == node["window_obs_available"] == index
        assert last_month == node["last_month"]
        assert node["status"] == "no_point"
        assert node["reason"] == compare.INSUFFICIENT_OVERLAP_WINDOW_36


def test_the_window_is_obs_indexed_not_calendar_locked() -> None:
    """The mutation reference: a calendar-locked 36-month window holds only 34 overlaps."""
    mutation = ROLLING["mutation_reference_calendar_locked"]
    assert mutation["overlaps_in_window"] == 34 < 36
    assert mutation["status"] == "no_point"
    alignment = _long_alignment()
    points, _short = compare.rolling_correlations(
        alignment.overlapping_months, alignment.candidate_values, alignment.benchmark_values
    )
    assert len(points) == 5, "the obs-indexed window does form the point the calendar window cannot"


def test_a_window_one_observation_short_produces_no_point() -> None:
    """35 observations cannot form a point: the guard is ``end < window_obs`` (FR3)."""
    alignment = _long_alignment()
    points, short = compare.rolling_correlations(
        alignment.overlapping_months[:35],
        alignment.candidate_values[:35],
        alignment.benchmark_values[:35],
    )
    assert points == ()
    assert len(short) == 35
    assert {available for _index, available, _month in short} == set(range(1, 36))


def test_the_window_length_is_configurable_but_defaults_to_the_reading() -> None:
    """A shorter window is a parameter, never a silent change of the frozen reading (FR3)."""
    alignment = _long_alignment()
    points, short = compare.rolling_correlations(
        alignment.overlapping_months,
        alignment.candidate_values,
        alignment.benchmark_values,
        window_obs=12,
    )
    assert len(points) == 29
    assert len(short) == 11
    assert points[0].window_obs == 12


def test_unaligned_series_are_refused() -> None:
    """Months, candidate and benchmark must be aligned; a mismatch is an error."""
    with pytest.raises(ValueError, match="aligned"):
        compare.rolling_correlations(["2020-01"], [Fraction(1)], [])
