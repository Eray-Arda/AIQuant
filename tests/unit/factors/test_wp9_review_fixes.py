"""WP9 review fixes: D53 exact decisions, D54 WP8 gate in the pipeline, MINOR 1-3 and NITs.

* D53 (M1): vendor float64 prices are converted with ``Fraction(Decimal(repr(x)))``; an analytic tie
  that straddles a leg boundary is ordered by D33 (signal descending, id ascending) on the
  production path even though the float64 products of the same names differ in the last bits.
* D54 (M2): WP8 screen failures are injected, counted in U, never ranked, listed with their reason;
  the 100/20 rule applies to the per-factor eligible count.
* MINOR 1: the float identity tolerance is not reachable from the production path.
* MINOR 3: ``MomentumFormation.freeze``.
* NITs: ``month_ordinal`` argument types, ``identity_abs_tol`` validated for ``Fraction`` inputs.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.exact import exact_from_vendor_float, exact_history, exact_observation
from aiquant.factors.momentum import (
    MissingMonth,
    MomentumFormation,
    ScreenExclusion,
    SignalResult,
    compute_signal,
    compute_universe_signals,
    form_momentum_portfolio,
    signal_window,
)
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.factors.portfolios import (
    ExclusionRecord,
    PortfolioLabel,
    PreExclusionReason,
    UnavailableDetail,
    Wp8Gate,
    freeze_targets,
)
from aiquant.factors.tr_index import MonthEndObservation, PriceBasis, build_month_end_tr_index
from aiquant.storage.reasons import MissingReason

F = month_ordinal(2024, 1)
TR_MONTHS = signal_window(F).tr_months


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


# ====================================================================== exact conversion (D53)


def test_vendor_float_converts_to_the_decimal_the_vendor_published() -> None:
    assert exact_from_vendor_float(10.2) == fr(51, 5)
    assert Fraction(10.2) != fr(51, 5)  # the binary approximation is NOT the vendor's number
    assert exact_from_vendor_float(0.1) == fr(1, 10)
    assert exact_from_vendor_float(1e-05) == fr(1, 100000)
    assert exact_from_vendor_float(1.5e22) == fr(15 * 10**21)
    assert exact_from_vendor_float(-2.25) == fr(-9, 4)
    assert exact_from_vendor_float(-0.0) == 0
    assert exact_from_vendor_float(123456789.123456) == fr(123456789123456, 10**6)


def test_a_float_subclass_converts_by_its_value_not_its_repr() -> None:
    class Tagged(float):
        def __repr__(self) -> str:
            return f"Tagged({float.__repr__(self)})"

    assert exact_from_vendor_float(Tagged(10.2)) == fr(51, 5)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_vendor_values_are_rejected(bad: float) -> None:
    with pytest.raises(FactorError) as caught:
        exact_from_vendor_float(bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [1, True, "10.2", None, Fraction(1, 2), Decimal("1.5")])
def test_only_floats_are_converted(bad: Any) -> None:
    with pytest.raises(TypeError):
        exact_from_vendor_float(bad)


def _observation(month_offset: int, close: float | None, **kwargs: Any) -> MonthEndObservation[Any]:
    month = month_ordinal(2023, 1) + month_offset
    return MonthEndObservation(
        month, month_end_session(month), close, kwargs.pop("reason", None), **kwargs
    )


def test_exact_observation_feeds_the_tr_builder_with_decimal_exact_values() -> None:
    """(11.11 + 0.05)/10.1 - 1 = 11.16/10.1 - 1 = 1.06/10.1 = 53/505, exactly."""
    floats = [_observation(0, 10.1), _observation(1, 11.11, dividends_split_adjusted=(0.05,))]
    exact = [exact_observation(o) for o in floats]
    assert exact[1].close_split_adjusted == fr(1111, 100)
    assert exact[1].dividends_split_adjusted == (fr(1, 20),)
    index = build_month_end_tr_index(
        "X", exact, price_basis=PriceBasis.SPLIT_ADJUSTED, base_level=fr(100)
    )
    month = month_ordinal(2023, 1)
    assert index[month + 1] / index[month] - 1 == fr(53, 505)


def test_exact_observation_keeps_reasons_and_maps_non_finite_values_to_schema_error() -> None:
    missing = exact_observation(_observation(0, None, reason=MissingReason.NO_TRADE))
    assert (missing.close_split_adjusted, missing.missing_reason) == (None, MissingReason.NO_TRADE)
    bad_close = exact_observation(_observation(1, math.nan))
    assert (bad_close.close_split_adjusted, bad_close.missing_reason) == (
        None,
        MissingReason.SCHEMA_ERROR,
    )
    bad_dividend = exact_observation(
        _observation(2, 10.0, dividends_split_adjusted=(0.1, math.inf))
    )
    assert bad_dividend.missing_reason is MissingReason.SCHEMA_ERROR
    assert bad_dividend.close_split_adjusted is None
    # a month that is already missing keeps its own reason; only finite dividends are converted
    kept = exact_observation(
        _observation(3, None, reason=MissingReason.OUTAGE, dividends_split_adjusted=(0.5, math.nan))
    )
    assert kept.missing_reason is MissingReason.OUTAGE
    assert kept.dividends_split_adjusted == (fr(1, 2),)


def test_exact_history_converts_levels_and_keeps_missing_markers() -> None:
    marker = MissingMonth(MissingReason.PRE_LISTING)
    converted = exact_history({1: 10.2, 2: marker, 3: math.nan, 4: -1.0})
    assert converted == {
        1: fr(51, 5),
        2: marker,
        3: MissingMonth(MissingReason.SCHEMA_ERROR),
        4: fr(-1),  # non-positive levels are classified by the signal code (B3), not here
    }
    with pytest.raises(TypeError):
        exact_history({1: 5})  # type: ignore[dict-item]


# ================================================ analytic tie straddling the leg boundary (M1)


def _path(prefix: float, interior: float, last: float) -> list[float]:
    """Twelve month-end TR levels t-13 .. t-2: ``prefix`` x10, one interior level, the last."""
    return [prefix] * 10 + [interior, last]


def _flat_then(last: float) -> list[float]:
    return [1000.0] * 11 + [last]


def _tie_world() -> dict[str, list[float]]:
    """100 names; two analytic tie groups whose float64 signals differ in the last bits.

    Group A: 10 -> ... -> 15, analytic signal 15/10 - 1 = 1/2 for all four, straddling the winner
    boundary (positions 19..22, winners are positions 1..20). Group B: 10 -> ... -> 12, analytic
    signal 1/5, straddling the loser boundary (positions 79..82, losers are positions 81..100).
    The interior levels are chosen so that in float64 A3, A4 come out ABOVE and A1, A2 BELOW 1/2 and
    B3, B4 above and B1, B2 below 1/5, which reverses the id order inside each group.
    """
    world: dict[str, list[float]] = {}
    for i in range(18):  # signals 0.60 .. 0.77: above group A
        world[f"H{i:02d}"] = _flat_then(1600.0 + 10 * i)
    for name, interior in (("A1", 10.3), ("A2", 11.1), ("A3", 10.2), ("A4", 10.6)):
        world[name] = _path(10.0, interior, 15.0)
    for i in range(56):  # 0.21 .. 0.43: strictly between the groups
        world[f"M{i:02d}"] = _flat_then(1210.0 + 4 * i)
    for name, interior in (("B1", 10.1), ("B2", 10.2), ("B3", 10.9), ("B4", 11.7)):
        world[name] = _path(10.0, interior, 12.0)
    for i in range(18):  # -0.30 .. -0.13: below group B
        world[f"L{i:02d}"] = _flat_then(700.0 + 10 * i)
    assert len(world) == 100
    return world


def _vendor_histories(world: dict[str, list[float]]) -> dict[str, dict[int, Any]]:
    return {name: dict(zip(TR_MONTHS, levels, strict=True)) for name, levels in world.items()}


def test_tie_straddling_the_leg_boundary_follows_d33_on_the_production_path() -> None:
    world = _tie_world()
    vendor = _vendor_histories(world)
    exact_histories = {name: exact_history(h) for name, h in vendor.items()}
    formation = form_momentum_portfolio(exact_histories, sorted(world), F, synthetic=True)

    # (1) the analytic ties are exact ties on the exact path
    by_id = {s.security_id: s.signal for s in formation.signals}
    assert {by_id[n] for n in ("A1", "A2", "A3", "A4")} == {fr(1, 2)}
    assert {by_id[n] for n in ("B1", "B2", "B3", "B4")} == {fr(1, 5)}

    # (2) D33: signal descending, id ascending, winners = first 20, losers = last 20
    expected_order = (
        [f"H{i:02d}" for i in range(17, -1, -1)]
        + ["A1", "A2", "A3", "A4"]  # positions 19..22 (tie, id ascending)
        + [f"M{i:02d}" for i in range(55, -1, -1)]
        + ["B1", "B2", "B3", "B4"]  # positions 79..82 (tie, id ascending)
        + [f"L{i:02d}" for i in range(17, -1, -1)]
    )
    assert [r.id for r in formation.rebalance.ranking] == expected_order
    assert [r.position for r in formation.rebalance.ranking] == list(range(1, 101))
    winners = formation.rebalance.winners
    losers = formation.rebalance.losers
    assert winners == (*[f"H{i:02d}" for i in range(17, -1, -1)], "A1", "A2")
    assert losers == ("B3", "B4", *[f"L{i:02d}" for i in range(17, -1, -1)])
    assert {"A3", "A4"}.isdisjoint(winners or ())
    assert {"B1", "B2"}.isdisjoint(losers or ())

    # (3) the trap is real: the float64 statistics path orders the SAME names differently
    stats = compute_universe_signals(vendor, sorted(world), F, identity_abs_tol=1e-10)
    float_signal = {s.security_id: s.signal for s in stats}
    assert len({float_signal[n] for n in ("A1", "A2", "A3", "A4")}) > 1
    assert len({float_signal[n] for n in ("B1", "B2", "B3", "B4")}) > 1
    float_order = sorted(float_signal, key=lambda n: (-float_signal[n], n))  # type: ignore[operator]
    assert set(float_order[:20]) != set(winners or ())  # float legs would pick A3, A4 over A1, A2
    assert {"A3", "A4"} <= set(float_order[:20])
    assert set(float_order[-20:]) != set(losers or ())  # and B1, B2 over B3, B4
    assert {"B1", "B2"} <= set(float_order[-20:])
    # ... but the values agree within the project tolerance, which is why only exactness helps
    for name in ("A1", "A2", "A3", "A4"):
        assert abs(float_signal[name] - 0.5) <= 1e-10  # type: ignore[operator]


def test_tie_world_is_permutation_invariant_and_both_labels_freeze() -> None:
    world = _tie_world()
    histories = {name: exact_history(h) for name, h in _vendor_histories(world).items()}
    ids = sorted(world)
    a = form_momentum_portfolio(histories, ids, F, synthetic=True)
    b = form_momentum_portfolio(
        dict(reversed(list(histories.items()))), list(reversed(ids)), F, synthetic=True
    )
    assert a == b
    funded = a.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
    assert funded.weights["A1"] == fr(1, 40)
    assert "A3" not in funded.weights
    assert funded.weights["B3"] == fr(-1, 40)
    assert "B1" not in funded.weights


# ========================================================== D54: the gate in the pipeline (M2)


def synthetic(n: int, no_history: dict[str, MissingReason] | None = None) -> dict[str, Any]:
    """``n`` names S001..: flat 1000 then 1000 + i, so the signal of S<i> is i/1000."""
    out: dict[str, Any] = {}
    for i in range(1, n + 1):
        series: dict[int, Any] = {m: fr(1000) for m in TR_MONTHS}
        series[TR_MONTHS[-1]] = fr(1000 + i)
        out[f"S{i:03d}"] = series
    for name, reason in (no_history or {}).items():
        out[name][TR_MONTHS[3]] = MissingMonth(reason)
    return out


def screened(reason: PreExclusionReason = PreExclusionReason.PRICE_BELOW_MIN) -> ExclusionRecord:
    return ExclusionRecord(reason)


#: A stand-in for the canonical SHA-256 of the frozen calibration spec (the runner supplies it).
SPEC_SHA = hashlib.sha256(b"calibration spec stand-in for the WP9 review-fix tests").hexdigest()


def gate_for(
    histories: Mapping[str, Any],
    screens: Mapping[str, ExclusionRecord] | None = None,
    session: date = date(2024, 1, 31),
) -> Wp8Gate:
    """A WP8 gate for the universe ``histories`` evaluated at ``session`` (default: F's close)."""
    return Wp8Gate(session, tuple(histories), dict(screens or {}), SPEC_SHA)


def test_a_screened_name_with_a_valid_signal_never_enters_ranking_or_legs() -> None:
    histories = synthetic(105)  # S105 has the highest signal 105/1000 and a valid history
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, gate=gate_for(histories, {"S105": screened()})
    )
    rebalance = formation.rebalance
    assert "S105" not in {r.id for r in rebalance.ranking}
    assert rebalance.winners == tuple(f"S{i:03d}" for i in range(104, 84, -1))
    assert (formation.universe_count, formation.post_screen_count, formation.eligible_count) == (
        105,
        104,
        104,
    )
    assert formation.fraction_excluded == fr(1, 105)
    assert "S105" not in {s.security_id for s in formation.signals}
    (excluded,) = formation.exclusions
    assert isinstance(excluded, ScreenExclusion)
    assert (excluded.security_id, excluded.reason) == ("S105", PreExclusionReason.PRICE_BELOW_MIN)
    assert formation.screen_exclusions == (excluded,)
    assert formation.signal_exclusions == ()
    unscreened = form_momentum_portfolio(histories, sorted(histories), F, synthetic=True)
    assert unscreened.rebalance.winners is not None
    assert unscreened.rebalance.winners[0] == "S105"
    assert unscreened.fraction_excluded == 0
    assert unscreened.rebalance.wp8_screens_applied is False
    assert formation.rebalance.wp8_screens_applied is True


def test_screen_and_history_exclusions_are_listed_together_with_a_breakdown_that_sums() -> None:
    """U = 107: 100 ranked, 4 screened (valid histories) and 3 names without a valid signal."""
    histories = synthetic(
        107,
        {
            "S001": MissingReason.NO_TRADE,
            "S002": MissingReason.NO_TRADE,
            "S003": MissingReason.PRE_LISTING,
        },
    )
    pre = {
        "S050": screened(PreExclusionReason.PRICE_BELOW_MIN),
        "S060": screened(PreExclusionReason.PRICE_BELOW_MIN),
        "S070": screened(PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN),
        "S002": screened(PreExclusionReason.PRICE_BAND_STRADDLES_5USD),  # screen wins over history
    }
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, gate=gate_for(histories, pre)
    )
    assert formation.eligible_count == 107 - 4 - 2  # S001 and S003 lack a signal
    # S002 is screened (not a history exclusion): history exclusions are S001 and S003 only
    assert formation.signal_exclusions_by_reason == {
        MissingReason.NO_TRADE: 1,
        MissingReason.PRE_LISTING: 1,
    }
    assert dict(formation.screen_exclusions_by_reason) == {
        PreExclusionReason.PRICE_BELOW_MIN: 2,
        PreExclusionReason.PRICE_BAND_STRADDLES_5USD: 1,
        PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN: 1,
    }
    assert [e.security_id for e in formation.exclusions] == [
        "S001",
        "S002",
        "S003",
        "S050",
        "S060",
        "S070",
    ]
    assert isinstance(formation.exclusions[0], SignalResult)
    assert isinstance(formation.exclusions[1], ScreenExclusion)
    n_excluded = formation.universe_count - formation.eligible_count
    assert n_excluded == len(formation.exclusions) == 6
    assert formation.fraction_excluded == fr(6, 107)
    assert formation.rebalance.available  # 101 ranked names


def test_the_100_20_rule_uses_the_per_factor_eligible_count_not_the_post_screen_count() -> None:
    """103 names, 2 screened (post-screen 101), 2 more without a signal: N = 99 -> unavailable."""
    histories = synthetic(103, {"S001": MissingReason.NO_TRADE, "S002": MissingReason.NO_TRADE})
    pre = {"S100": screened(), "S101": screened(PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN)}
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, gate=gate_for(histories, pre)
    )
    assert formation.post_screen_count == 101  # >= 100, yet the rule does not use it
    assert formation.eligible_count == 99
    assert not formation.rebalance.available
    assert formation.rebalance.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert formation.rebalance.winners is None  # never back-filled with the screened names
    assert formation.fraction_excluded == fr(4, 103)


def test_the_gate_is_mandatory_and_pre_exclusions_must_belong_to_the_universe() -> None:
    histories = synthetic(100)
    with pytest.raises(FactorError) as neither:  # no gate and no synthetic=True
        form_momentum_portfolio(histories, sorted(histories), F)
    assert neither.value.code is FactorErrorCode.WP8_GATE_REQUIRED
    for missing in (None, "none", [], 0, {}, {"S001": screened()}):  # {} is NOT a gate (M1)
        with pytest.raises(FactorError) as caught:
            form_momentum_portfolio(
                histories,
                sorted(histories),
                F,
                gate=missing,  # type: ignore[arg-type]
            )
        assert caught.value.code is FactorErrorCode.WP8_GATE_REQUIRED
    with pytest.raises(FactorError) as outside:  # refused when the gate is built (D54)
        gate_for(histories, {"NOT_IN_U": screened()})
    assert outside.value.code is FactorErrorCode.SCHEMA_ERROR
    assert "NOT_IN_U" in str(outside.value)
    done = form_momentum_portfolio(histories, sorted(histories), F, gate=gate_for(histories))
    assert done.rebalance.wp8_screens_applied is True
    assert done.wp8_screens_applied is True
    assert done.calibration_spec_sha256 == SPEC_SHA  # the hash the gate carried
    assert done.rebalance.wp8_decision_date == date(2024, 1, 31)


def test_the_gate_must_be_of_the_formation_session_and_of_the_universe() -> None:
    histories = synthetic(100)
    ids = sorted(histories)
    wrong_day = gate_for(histories, session=date(2024, 2, 29))
    with pytest.raises(FactorError) as day:
        form_momentum_portfolio(histories, ids, F, gate=wrong_day)
    assert day.value.code is FactorErrorCode.WP8_GATE_DATE_MISMATCH
    with pytest.raises(FactorError) as universe:
        form_momentum_portfolio(histories, ids[:-1], F, gate=gate_for(histories))
    assert universe.value.code is FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH
    with pytest.raises(FactorError) as universe2:
        form_momentum_portfolio(histories, [*ids, "S999"], F, gate=gate_for(histories))
    assert universe2.value.code is FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH
    with pytest.raises(FactorError) as both:
        form_momentum_portfolio(histories, ids, F, gate=gate_for(histories), synthetic=True)
    assert both.value.code is FactorErrorCode.WP8_GATE_REQUIRED


def test_screened_names_are_not_read_so_their_history_cannot_break_the_formation() -> None:
    histories = synthetic(100)
    histories["S001"] = dict.fromkeys(TR_MONTHS, 100.0)  # float64: would be refused if read
    with pytest.raises(FactorError) as caught:
        form_momentum_portfolio(histories, sorted(histories), F, gate=gate_for(histories))
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, gate=gate_for(histories, {"S001": screened()})
    )
    assert formation.eligible_count == 99
    assert formation.fraction_excluded == fr(1, 100)


def test_float_histories_after_the_formation_month_are_not_read() -> None:
    """No look-ahead also for the exact-path check: only months <= f are scanned."""
    histories = synthetic(100)
    histories["S001"][F + 1] = 1.0  # a float in the future is never read
    formation = form_momentum_portfolio(histories, sorted(histories), F, synthetic=True)
    assert formation.eligible_count == 100


# =============================================================================== MINOR 1, 3, NITs


def test_freeze_uses_the_formations_own_month() -> None:
    histories = synthetic(100)
    formation: MomentumFormation = form_momentum_portfolio(
        histories, sorted(histories), F, synthetic=True
    )
    for label in PortfolioLabel:
        frozen = formation.freeze(label, synthetic=True)
        assert frozen == freeze_targets(
            formation.rebalance, formation_month=F, label=label, synthetic=True
        )
        assert frozen.decision_date == date(2024, 1, 31)
        assert (frozen.formation_month, frozen.holding_month) == (F, F + 1)
    assert formation.freeze("FUNDED_RESEARCH_PORTFOLIO", synthetic=True).portfolio_label is (
        PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    )
    with pytest.raises(FactorError) as unknown:
        formation.freeze("nope", synthetic=True)
    assert unknown.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL
    small = synthetic(50)
    unavailable = form_momentum_portfolio(small, sorted(small), F, synthetic=True)
    with pytest.raises(FactorError) as caught:
        unavailable.freeze(PortfolioLabel.ECONOMIC_FACTOR_SPREAD, synthetic=True)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


@pytest.mark.parametrize(("year", "month"), [(2024.0, 1), (2024, 1.0), (True, 1), (2024, True)])
def test_month_ordinal_rejects_bool_and_float_arguments(year: Any, month: Any) -> None:
    with pytest.raises(TypeError):
        month_ordinal(year, month)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0, 1, True, "1e-10"])
def test_identity_tolerance_is_validated_even_for_exact_inputs(bad: Any) -> None:
    history: dict[int, Any] = {m: fr(100) for m in TR_MONTHS}
    with pytest.raises(FactorError) as caught:
        compute_signal("X", history, F, identity_abs_tol=bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as caught2:
        compute_universe_signals({"X": history}, ["X"], F, identity_abs_tol=bad)
    assert caught2.value.code is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as caught3:
        compute_universe_signals({}, [], F, identity_abs_tol=bad)  # empty universe too
    assert caught3.value.code is FactorErrorCode.SCHEMA_ERROR


def test_a_valid_tolerance_is_accepted_and_unused_for_exact_inputs() -> None:
    history: dict[int, Any] = {m: fr(100) for m in TR_MONTHS}
    assert compute_signal("X", history, F, identity_abs_tol=1e-10) == compute_signal(
        "X", history, F
    )
    assert compute_signal("X", history, F, identity_abs_tol=0.0).signal == 0
