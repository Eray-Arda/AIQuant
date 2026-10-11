"""The triage alerts as investigation triggers, never acceptance gates (plan WP12; FR10, D118 (5)).

``SCHEMA.md`` section 9.5 and D118 (5) fix the reading: FR10 is read literally, so equality at a
bound is NOT flagged — correlation exactly 0.7 and volatility ratio exactly 0.5 or exactly 2.0 pass,
while 0.4999 and 2.0004 are flagged. The comparisons are made on the exact square, so no square root
is ever approximated.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
import wp12_fixture as fx

from aiquant.recon import compare

METRICS = fx.load("02_metrics.yaml")
INPUTS = fx.load("00_inputs.yaml")


def _case(case_id: str) -> tuple[list[Fraction], list[Fraction]]:
    node = next(item for item in INPUTS["boundary_cases"] if item["id"] == case_id)
    return fx.series(node["candidate"]), fx.series(node["benchmark"])


def test_thresholds_and_bounds_are_the_preregistered_reading() -> None:
    """``corr < 0.7`` and vol ratio outside ``[0.5, 2.0]``, exactly."""
    assert Fraction(7, 10) == compare.CORR_THRESHOLD
    assert (Fraction(1, 2), Fraction(2)) == compare.VOL_RATIO_BOUNDS


@pytest.mark.parametrize(
    ("case_id", "corr_flag", "vol_flag"),
    [
        ("CORR_AT_0.7", False, False),
        ("CORR_AT_MINUS_0.7", True, False),
        ("VOL_RATIO_AT_0.5", False, False),
        ("VOL_RATIO_BELOW", False, True),
        ("VOL_RATIO_AT_2.0", False, False),
        ("VOL_RATIO_ABOVE", False, True),
        ("TRIAGE_POSITIVE", True, True),
    ],
)
def test_the_boundary_readings(case_id: str, corr_flag: bool, vol_flag: bool) -> None:
    """Equality at a bound is not flagged; just inside and just outside behave as stated."""
    candidate, benchmark = _case(case_id)
    triage = compare.triage_flags(
        compare.correlation(candidate, benchmark), compare.vol_ratio(candidate, benchmark)
    )
    assert triage.corr_below_0_7 is corr_flag, case_id
    assert triage.vol_ratio_outside_0_5_2_0 is vol_flag, case_id
    assert triage.flag_status == "computed"
    expected = next(item for item in METRICS["boundary_and_refusal_cases"] if item["id"] == case_id)
    assert triage.corr_below_0_7 is expected["triage"]["corr_below_0.7"]
    assert triage.vol_ratio_outside_0_5_2_0 is expected["triage"]["vol_ratio_outside_0.5_2.0"]


def test_the_flags_are_never_acceptance_gates() -> None:
    """Every computed flag set carries ``is_acceptance_gate: false`` ([G p.12])."""
    for case_id, _corr, _vol in (
        ("CORR_AT_0.7", False, False),
        ("TRIAGE_POSITIVE", True, True),
    ):
        candidate, benchmark = _case(case_id)
        triage = compare.triage_flags(
            compare.correlation(candidate, benchmark), compare.vol_ratio(candidate, benchmark)
        )
        assert triage.is_acceptance_gate is False


def test_a_refused_metric_yields_a_null_flag() -> None:
    """A refused input metric gives ``null`` flags with the status recorded, never a guess."""
    candidate, benchmark = _case("VOL_RATIO_BENCHMARK_SD_ZERO")
    triage = compare.triage_flags(
        compare.correlation(candidate, benchmark), compare.vol_ratio(candidate, benchmark)
    )
    assert triage.corr_below_0_7 is None
    assert triage.vol_ratio_outside_0_5_2_0 is None
    assert triage.flag_status == "not_computable"
    assert triage.is_acceptance_gate is False


def test_no_overlap_yields_null_flags() -> None:
    """No comparable month: no flag at all, and the status says why."""
    triage = compare.triage_flags(None, None)
    assert triage.corr_below_0_7 is None
    assert triage.vol_ratio_outside_0_5_2_0 is None
    assert triage.flag_status == "not_computable"


def test_one_flag_can_be_computed_while_the_other_is_not() -> None:
    """A zero benchmark mean refuses the mean ratio but leaves both triage inputs computable."""
    candidate, benchmark = _case("MEAN_RATIO_BENCHMARK_MEAN_ZERO")
    ratio = compare.mean_ratio(candidate, benchmark)
    triage = compare.triage_flags(
        compare.correlation(candidate, benchmark), compare.vol_ratio(candidate, benchmark)
    )
    assert isinstance(ratio, compare.Refusal)
    assert ratio.code == compare.MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO
    assert triage.flag_status == "computed"
    assert triage.corr_below_0_7 is False


def test_the_square_comparison_matches_the_value_comparison() -> None:
    """The exact-square comparisons are the ones FR10 states, on both sides of a bound."""
    for case_id in ("VOL_RATIO_AT_0.5", "VOL_RATIO_BELOW", "VOL_RATIO_AT_2.0", "VOL_RATIO_ABOVE"):
        _candidate, benchmark = _case(case_id)
        value = compare.vol_ratio(_case(case_id)[0], benchmark)
        assert not isinstance(value, compare.Refusal)
        below = value.square < Fraction(1, 4)
        above = value.square > Fraction(4)
        assert compare.vol_ratio_outside_bounds(value) == (below or above)
