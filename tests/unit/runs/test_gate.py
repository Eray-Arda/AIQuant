"""WP8 month to the typed gate: conversion and the drift test against the universe constants."""

from __future__ import annotations

import dataclasses

import pytest

import aiquant.equity.universe as universe_module
from aiquant.equity.calibration import CalibrationSpec
from aiquant.equity.universe import MonthUniverse
from aiquant.factors.errors import FactorError
from aiquant.factors.portfolios import PreExclusionReason, Wp8Gate
from aiquant.runs.errors import RunnerError
from aiquant.runs.gate import UNIVERSE_CODE_TO_REASON, build_wp8_gate, pre_exclusion_reason
from aiquant.runs.results import Phase1Result


def _universe_screen_codes() -> set[str]:
    """Every screen code constant of ``equity.universe`` (named ``PRICE_*`` or ``DV_*``)."""
    codes: set[str] = set()
    for name in universe_module.__all__:
        value = getattr(universe_module, name)
        if isinstance(value, str) and name.startswith(("PRICE_", "DV_")):
            codes.add(value)
    return codes


def test_drift_the_map_covers_exactly_the_universe_screen_codes() -> None:
    codes = _universe_screen_codes()
    assert len(codes) == 6
    assert set(UNIVERSE_CODE_TO_REASON) == codes
    # and the factor-layer enum is the same closed set (P-W2, D65, D70)
    assert {reason.value for reason in PreExclusionReason} == codes
    assert {r.value for r in UNIVERSE_CODE_TO_REASON.values()} == codes
    for code, reason in UNIVERSE_CODE_TO_REASON.items():
        assert reason.value == code


def test_unknown_code_is_refused() -> None:
    assert pre_exclusion_reason("price_below_min") is PreExclusionReason.PRICE_BELOW_MIN
    for bad in ("no_quote_on_formation_session", "security_type_etf", "", "PRICE_BELOW_MIN"):
        with pytest.raises(RunnerError, match="unknown WP8 screen code"):
            pre_exclusion_reason(bad)


def _month(result: Phase1Result, index: int) -> MonthUniverse:
    return result.months[index].universe


def test_gate_content_follows_the_month(run_result: Phase1Result, spec: CalibrationSpec) -> None:
    month = _month(run_result, 0)
    gate = build_wp8_gate(month, spec.sha256)
    assert isinstance(gate, Wp8Gate)
    assert gate.decision_date == month.decision_date
    members = [r.security_id for r in month.records if r.in_universe]
    assert list(gate.universe_ids) == sorted(members)
    # screen failures stay inside U with every failing reason in the P-W4 order; base exclusions
    # (outside U) are never injected (D59 U9)
    failing = {r.security_id: r for r in month.records if r.in_universe and not r.eligible}
    assert set(gate.pre_exclusions) == set(failing)
    for name, record in gate.pre_exclusions.items():
        assert record.reason.value == failing[name].primary_reason
        assert [r.value for r in record.failing_reasons] == list(failing[name].failing_reasons)
        assert record.data_level_reason is None
    outside = {r.security_id for r in month.records if not r.in_universe}
    assert outside
    assert outside.isdisjoint(gate.universe_ids)
    assert gate.calibration_spec_sha256 == spec.sha256
    # the multi-failure case keeps all reasons, primary first
    assert [r.value for r in gate.pre_exclusions["MF01"].failing_reasons] == [
        "price_below_min",
        "dollar_volume_below_min",
    ]


def test_gate_equals_the_gate_the_run_used(run_result: Phase1Result, spec: CalibrationSpec) -> None:
    for month in run_result.months:
        rebuilt = build_wp8_gate(month.universe, spec.sha256)
        assert rebuilt.universe_ids == month.gate.universe_ids
        assert dict(rebuilt.pre_exclusions) == dict(month.gate.pre_exclusions)


def test_a_bad_spec_hash_is_refused_by_the_gate(run_result: Phase1Result) -> None:
    with pytest.raises(FactorError, match="SHA-256"):
        build_wp8_gate(_month(run_result, 0), "not-a-hash")


def test_a_screened_member_without_failing_reasons_is_refused(run_result: Phase1Result) -> None:
    month = _month(run_result, 0)
    broken = tuple(
        dataclasses.replace(r, failing_reasons=()) if r.security_id == "PX499" else r
        for r in month.records
    )
    with pytest.raises(RunnerError, match="failing reasons whose first is the primary"):
        build_wp8_gate(dataclasses.replace(month, records=broken), "0" * 64)


def test_an_unknown_screen_code_in_a_record_is_refused(run_result: Phase1Result) -> None:
    month = _month(run_result, 0)
    broken = tuple(
        dataclasses.replace(r, failing_reasons=("surprise",), primary_reason="surprise")
        if r.security_id == "PX499"
        else r
        for r in month.records
    )
    with pytest.raises(RunnerError, match="unknown WP8 screen code"):
        build_wp8_gate(dataclasses.replace(month, records=broken), "0" * 64)
